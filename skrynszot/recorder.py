"""Record a PipeWire screencast stream, cropped to a region, into an MP4.

GStreamer pulls frames from PipeWire, resamples them to a constant frame rate
and crops; raw I420 frames are piped into ffmpeg (libx264).
"""
import os
import subprocess
import threading

import gi

gi.require_version("Gst", "1.0")
from gi.repository import GLib, Gst  # noqa: E402
from PyQt6.QtCore import QObject, pyqtSignal  # noqa: E402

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
        self.frames = 0
        self.size = None
        self.error = None
        self._lock = threading.Lock()
        self._stopping = False

    # --- pipeline -----------------------------------------------------------
    def start(self):
        source = getattr(self, "source_override", None) or (
            f"pipewiresrc fd={self.fd} path={self.node} do-timestamp=true keepalive-time=100 "
            f"always-copy=true")
        desc = (
            f"{source} ! videorate ! video/x-raw,framerate={self.fps}/1 "
            f"! videocrop name=crop ! videoconvert ! video/x-raw,format=I420 "
            f"! appsink name=sink emit-signals=true sync=false max-buffers=240 drop=false"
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

    def _start_ffmpeg(self, w, h):
        self.size = (w, h)
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "rawvideo", "-pix_fmt", "yuv420p", "-video_size", f"{w}x{h}",
            "-framerate", str(self.fps), "-i", "-",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-g", str(self.fps * 2), self.mkv_path,
        ]
        self.ffmpeg = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)

    def _on_sample(self, sink):
        sample = sink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.EOS
        with self._lock:
            if self.error:
                return Gst.FlowReturn.ERROR
            s = sample.get_caps().get_structure(0)
            w, h = s.get_value("width"), s.get_value("height")
            if self.ffmpeg is None:
                self._start_ffmpeg(w, h)
            if (w, h) != self.size:  # resolution changed mid-recording: skip
                return Gst.FlowReturn.OK
            buf = sample.get_buffer()
            ok, info = buf.map(Gst.MapFlags.READ)
            if not ok:
                return Gst.FlowReturn.OK
            try:
                data = info.data
                if len(data) >= w * h * 3 // 2:
                    self.ffmpeg.stdin.write(data[: w * h * 3 // 2])
                    self.frames += 1
            except (BrokenPipeError, OSError):
                self.error = "The video encoder (ffmpeg) stopped unexpectedly."
                GLib.idle_add(self._finish)
                return Gst.FlowReturn.ERROR
            finally:
                buf.unmap(info)
        return Gst.FlowReturn.OK

    def _on_bus(self, _bus, msg):
        if msg.type == Gst.MessageType.EOS:
            self._finish()
        elif msg.type == Gst.MessageType.ERROR:
            err, _dbg = msg.parse_error()
            if not self._stopping:
                self.error = f"Recording error: {err.message}"
            self._finish()

    # --- stopping -------------------------------------------------------------
    def stop(self):
        if self._stopping:
            return
        self._stopping = True
        self.pipeline.send_event(Gst.Event.new_eos())
        GLib.timeout_add(3000, self._finish)  # in case EOS never arrives

    def cancel(self):
        self._stopping = True
        self.error = "cancelled"
        self._finish()

    def _finish(self):
        if getattr(self, "_finished", False):
            return False
        self._finished = True
        self.pipeline.set_state(Gst.State.NULL)
        try:
            os.close(self.fd)
        except OSError:
            pass
        with self._lock:
            ff = self.ffmpeg
        if ff is not None:
            try:
                ff.stdin.close()
            except OSError:
                pass
            ff.wait()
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
