"""Record a PipeWire screencast stream, cropped to a region, into an MP4.

GStreamer pulls frames from PipeWire and crops them; we keep only the newest
frame. A writer thread feeds ffmpeg (libx264) at a constant frame rate driven
by the wall clock, so the video length always equals the real recording time.

PipeWire buffer timestamps are deliberately ignored: when the screen is idle,
compositors repeat the last frame with timestamps that can jump far ahead, and
timestamp-based rate conversion then invents minutes of frozen video.
"""
import os
import subprocess
import threading
import time

import gi

gi.require_version("Gst", "1.0")
from gi.repository import GLib, Gst  # noqa: E402
from PyQt6.QtCore import QObject, pyqtSignal  # noqa: E402

from .paths import log  # noqa: E402

Gst.init(None)


class Recorder(QObject):
    started = pyqtSignal()
    crop_ready = pyqtSignal(int, int, int, int, int, int)  # x, y, w, h, frame_w, frame_h (pixels)
    finished = pyqtSignal(str)  # path to mp4
    failed = pyqtSignal(str)

    def __init__(self, fd, node_id, crop_logical, stream_logical_size, out_path, fps=30):
        """crop_logical: (x, y, w, h) relative to the stream's monitor, logical px,
        or None for the whole monitor. stream_logical_size: (w, h) logical px."""
        super().__init__()
        self.fd, self.node = fd, node_id
        self.crop_logical = crop_logical
        self.stream_size = stream_logical_size
        self.out_path = out_path
        self.mkv_path = os.path.splitext(out_path)[0] + ".part.mkv"
        self.fps = fps
        self.ffmpeg = None
        self.frames = 0  # frames written to the encoder
        self.size = None
        self.error = None
        self._latest = None  # newest frame (bytes)
        self._lock = threading.Lock()
        self._stop_at = None  # monotonic time at which recording stops
        self._writer = None
        self._stopping = False
        self._finished = False

    # --- pipeline -------------------------------------------------------------
    def start(self):
        source = getattr(self, "source_override", None) or (
            f"pipewiresrc fd={self.fd} path={self.node} always-copy=true")
        desc = (
            f"{source} ! videoconvert ! videocrop name=crop ! videoconvert ! video/x-raw,format=I420 "
            f"! appsink name=sink emit-signals=true sync=false max-buffers=2 drop=true"
        )
        try:
            self.pipeline = Gst.parse_launch(desc)
        except GLib.Error as e:
            self.failed.emit(f"Could not build the recording pipeline: {e.message}")
            return
        crop = self.pipeline.get_by_name("crop")
        crop.get_static_pad("sink").add_probe(Gst.PadProbeType.EVENT_DOWNSTREAM, self._on_caps_event, crop)
        self.pipeline.get_by_name("sink").connect("new-sample", self._on_sample)
        bus = self.pipeline.get_bus()
        bus.add_signal_watch()
        bus.connect("message", self._on_bus)
        if self.pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            self.failed.emit("Could not start recording (PipeWire stream refused).")
            return
        self.started.emit()

    def _on_caps_event(self, pad, info, crop):
        ev = info.get_event()
        if ev.type != Gst.EventType.CAPS:
            return Gst.PadProbeReturn.OK
        s = ev.parse_caps().get_structure(0)
        fw, fh = s.get_value("width"), s.get_value("height")
        if self.crop_logical is None:
            x, y, w, h = 0, 0, fw, fh
        else:
            sx = fw / max(1, self.stream_size[0])
            sy = fh / max(1, self.stream_size[1])
            lx, ly, lw, lh = self.crop_logical
            x, y = round(lx * sx), round(ly * sy)
            w, h = round(lw * sx), round(lh * sy)
        x, y = max(0, min(x, fw - 16)), max(0, min(y, fh - 16))
        # I420 rows must be tightly packed for ffmpeg: width % 8, height % 2
        w = max(16, min(w, fw - x)) // 8 * 8
        h = max(16, min(h, fh - y)) // 2 * 2
        crop.set_property("left", x)
        crop.set_property("top", y)
        crop.set_property("right", fw - x - w)
        crop.set_property("bottom", fh - y - h)
        self.crop_ready.emit(x, y, w, h, fw, fh)  # queued to the main thread
        return Gst.PadProbeReturn.OK

    def _on_sample(self, sink):
        """Streaming thread: remember the newest frame; start the encoder on the first one."""
        sample = sink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.EOS
        s = sample.get_caps().get_structure(0)
        w, h = s.get_value("width"), s.get_value("height")
        buf = sample.get_buffer()
        ok, info = buf.map(Gst.MapFlags.READ)
        if not ok:
            return Gst.FlowReturn.OK
        try:
            need = w * h * 3 // 2
            data = bytes(info.data[:need]) if len(info.data) >= need else None
        finally:
            buf.unmap(info)
        if data is None:
            return Gst.FlowReturn.OK
        with self._lock:
            if self.size is None and not self._stopping:
                self.size = (w, h)
                self._start_encoder(w, h)
            if (w, h) == self.size:  # ignore frames after a resolution change
                self._latest = data
        return Gst.FlowReturn.OK

    def _start_encoder(self, w, h):
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "rawvideo", "-pix_fmt", "yuv420p", "-video_size", f"{w}x{h}",
            "-framerate", str(self.fps), "-i", "-",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-g", str(self.fps * 2), self.mkv_path,
        ]
        self.ffmpeg = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        self._writer = threading.Thread(target=self._write_loop, name="skrynszot-writer", daemon=True)
        self._writer.start()

    def _write_loop(self):
        """Write the newest frame every 1/fps s of wall-clock time until the stop time."""
        t0 = time.monotonic()
        n = 0
        try:
            while True:
                due = t0 + n / self.fps
                stop_at = self._stop_at
                if stop_at is not None and due >= stop_at:
                    break
                delay = due - time.monotonic()
                if delay > 0:
                    time.sleep(min(delay, 0.05))
                    continue
                with self._lock:
                    frame = self._latest
                self.ffmpeg.stdin.write(frame)
                n += 1
                self.frames = n
        except (BrokenPipeError, OSError, ValueError):
            if not self._stopping:
                self.error = "The video encoder (ffmpeg) stopped unexpectedly."
                GLib.idle_add(self._finish)
        finally:
            try:
                self.ffmpeg.stdin.close()
            except OSError:
                pass

    def _on_bus(self, _bus, msg):
        if msg.type == Gst.MessageType.ERROR:
            err, _dbg = msg.parse_error()
            if not self._stopping:
                self.error = f"Recording error: {err.message}"
                log(f"recorder: pipeline error: {err.message}")
                self._finish()

    # --- stopping ---------------------------------------------------------------
    def stop(self):
        if self._stopping:
            return
        self._stopping = True
        self._stop_at = time.monotonic()
        GLib.idle_add(self._finish)

    def cancel(self):
        self._stopping = True
        self._stop_at = time.monotonic()
        self.error = "cancelled"
        GLib.idle_add(self._finish)

    def _finish(self):
        if self._finished:
            return False
        self._finished = True
        if self._stop_at is None:
            self._stop_at = time.monotonic()
        t_stop = time.monotonic()
        self.pipeline.set_state(Gst.State.NULL)
        try:
            os.close(self.fd)
        except OSError:
            pass
        if self._writer is not None:
            self._writer.join(timeout=10)
        ff = self.ffmpeg
        if ff is not None:
            ff.wait()
        log(f"recorder: stopped, {self.frames} frames ({self.frames / self.fps:.1f} s), "
            f"encoder finished in {time.monotonic() - t_stop:.2f} s")
        if self.error == "cancelled":
            self._cleanup()
            self.failed.emit("cancelled")
            return False
        if self.error and self.frames == 0:
            self._cleanup()
            self.failed.emit(self.error)
            return False
        if self.frames == 0 or ff is None:
            self._cleanup()
            self.failed.emit("No video frames were received from the screen.")
            return False
        # remux to a web-friendly MP4 (moov atom first)
        r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", self.mkv_path,
                            "-c", "copy", "-movflags", "+faststart", self.out_path],
                           stderr=subprocess.PIPE)
        self._cleanup()
        if r.returncode != 0:
            self.failed.emit("Could not finalize the MP4: " + r.stderr.decode(errors="replace")[-300:])
            return False
        self.finished.emit(self.out_path)
        return False

    def _cleanup(self):
        try:
            os.remove(self.mkv_path)
        except OSError:
            pass
