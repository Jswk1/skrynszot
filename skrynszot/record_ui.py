"""Screen recording flow and the result window (preview, copy/save as MP4/GIF)."""
import os
import shutil
import signal
import sys
import time
from datetime import datetime

from gi.repository import GLib
from PyQt6.QtCore import QObject, QProcess, QRectF, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QIcon, QKeySequence, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QHBoxLayout, QLabel, QMainWindow, QMenu,
    QMessageBox, QPushButton, QSystemTrayIcon, QVBoxLayout, QWidget,
)

from .capture import CaptureError, capture_screen
from .clipboard import copy_file
from .icons import app_icon
from .paths import cache_dir, clean_cache, default_save_dir, log, runtime_file
from .selector import RegionSelector

PIDFILE = runtime_file("record.pid")
REC_RED = "#e53935"


# --- single-instance toggle ----------------------------------------------------
def signal_running_recorder():
    """If a recording session is active, ask it to stop. Returns True if signalled."""
    try:
        pid = int(open(PIDFILE).read().strip())
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            if b"skrynszot" not in f.read():
                return False
        os.kill(pid, signal.SIGUSR1)
        return True
    except (OSError, ValueError):
        return False


def _remove_pidfile():
    try:
        if int(open(PIDFILE).read().strip()) == os.getpid():
            os.remove(PIDFILE)
    except (OSError, ValueError):
        pass


def _rec_icon(active=True):
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(REC_RED if active else "#888"))
    p.drawEllipse(QRectF(8, 8, 48, 48))
    p.setBrush(QColor("white"))
    p.drawRoundedRect(QRectF(24, 24, 16, 16), 2, 2)  # "stop" square
    p.end()
    return QIcon(pix)


def _fmt_time(sec):
    sec = int(sec)
    return f"{sec // 60:02d}:{sec % 60:02d}"


def _fmt_size(n):
    return f"{n / 1024 / 1024:.1f} MB" if n >= 1024 * 1024 else f"{n / 1024:.0f} KB"


# --- recording flow ----------------------------------------------------------------
class RecordController(QObject):
    done = pyqtSignal(bool)  # owns_clipboard

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.state = "idle"
        self.session = self.recorder = self.selector = self.tray = self.result = None
        self.t0 = 0

    def run(self):
        clean_cache()
        with open(PIDFILE, "w") as f:
            f.write(str(os.getpid()))
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, self._on_toggle_signal)
        log("record: capturing frozen screen")
        try:
            image = capture_screen()
        except CaptureError as e:
            self._fail(str(e))
            return
        self.state = "selecting"
        self.selector = RegionSelector(
            image, accent=REC_RED,
            hint="Select the area to RECORD  ·  Enter: whole screen  ·  Esc: cancel")
        self.selector.selected.connect(lambda _r: self._region_chosen())
        self.selector.cancelled.connect(lambda: self._quit())
        self.selector.start()
        log(f"record: selector shown on {len(self.selector.overlays)} screen(s)")

    def _on_toggle_signal(self):
        """Shift+Print pressed again (another skrynszot process sent SIGUSR1)."""
        log(f"record: toggle signal in state {self.state}")
        if self.state == "selecting":
            self.selector.finish(None)
        elif self.state == "portal":
            if self.session:
                self.session.close()
            self._quit()
        elif self.state == "recording":
            self.stop()
        return True  # keep handler installed

    def _region_chosen(self):
        from .screencast import ScreenCastSession  # imports dbus lazily
        self.state = "portal"
        log(f"record: region {self.selector.result_logical} chosen, opening screencast portal")
        self.session = ScreenCastSession(self._portal_ready, self._fail)
        # small delay so the closing overlay is not in the first frames
        QTimer.singleShot(150, self.session.start)

    def _portal_ready(self, fd, streams):
        from .recorder import Recorder
        log(f"record: portal ready, streams={streams}")
        screen = self.selector.result_screen
        region = self.selector.result_logical
        g = screen.geometry()
        node, info = streams[0]
        for n, i in streams:
            if i.get("position") == (g.x(), g.y()):
                node, info = n, i
                break
        crop = (region.x(), region.y(), region.width(), region.height())
        pos = info.get("position")
        note = None
        if len(QApplication.screens()) > 1 and pos is not None and pos != (g.x(), g.y()):
            crop, note = None, "A different screen was shared than the one you selected on, so the whole screen is recorded."
        size = info.get("size") or (g.width(), g.height())

        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        self.base_name = f"Skrynszot_{stamp}"
        out = os.path.join(cache_dir(), self.base_name + ".mp4")
        self.recorder = Recorder(fd, node, crop, size, out)
        self.recorder.started.connect(lambda: self._recording_started(note))
        self._frame_ctx = ((g.x(), g.y()), size)
        self.recorder.crop_ready.connect(self._show_frame)
        self.recorder.finished.connect(self._recording_finished)
        self.recorder.failed.connect(self._fail)
        self.recorder.start()

    def _recording_started(self, note):
        log("record: pipeline playing")
        self.state = "recording"
        self.t0 = time.monotonic()
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(_rec_icon(), self)
            menu = QMenu()
            menu.addAction("Stop recording", self.stop)
            menu.addAction("Cancel (discard)", self.cancel)
            self.tray.setContextMenu(menu)
            self._tray_menu = menu
            self.tray.activated.connect(self._tray_activated)
            self.tray.show()
        else:  # no tray on this desktop (e.g. plain GNOME): small control window instead
            self.stop_win = StopWindow(self.stop, self.cancel)
            self.stop_win.show()
        self._tick = QTimer(self)
        self._tick.timeout.connect(self._update_tray)
        self._tick.start(1000)
        self._update_tray()
        if self.tray:
            msg = "Press Shift+Print again or click the red tray icon to stop."
            if note:
                msg = note + "\n" + msg
            self.tray.showMessage("Skrynszot is recording", msg, _rec_icon(), 4000)
        elif note:
            self._notify(note)

    def _show_frame(self, x, y, w, h, fw, fh):
        """Spawn the red layer-shell frame around the actual cropped area."""
        if self.state not in ("portal", "recording") or getattr(self, "frame_proc", None):
            return
        if w >= fw - 2 and h >= fh - 2:
            return  # whole screen: nowhere to draw it without being recorded
        (mx, my), (lw, lh) = self._frame_ctx
        log(f"record: crop px {x},{y} {w}x{h} of {fw}x{fh}")
        sx, sy = lw / fw, lh / fh  # pixels -> logical
        args = [round(x * sx), round(y * sy), round(w * sx), round(h * sy)]
        self.frame_proc = QProcess(self)
        self.frame_proc.finished.connect(self._frame_exited)
        self.frame_proc.start(sys.executable, ["-m", "skrynszot.border", str(mx), str(my)] + [str(a) for a in args])

    def _frame_exited(self, code, _status):
        if self.state != "recording" or code == 0:
            return
        log(f"record: frame helper exited with {code} (no layer-shell support?)")
        self.frame_proc = None
        self._notify("The red frame around the recorded area isn't available on this desktop "
                     "(it needs layer-shell, e.g. COSMIC or KDE). Recording continues normally.")

    def _notify(self, msg):
        if self.tray is not None and self.tray.isVisible():
            self.tray.showMessage("Skrynszot", msg, _rec_icon(), 6000)
        elif getattr(self, "stop_win", None) is not None:
            self.stop_win.note.setText(msg)
            self.stop_win.note.show()
            self.stop_win.adjustSize()

    def _hide_frame(self):
        p = getattr(self, "frame_proc", None)
        if p is not None:
            p.terminate()
            if not p.waitForFinished(500):
                p.kill()
            self.frame_proc = None

    def _tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                      QSystemTrayIcon.ActivationReason.DoubleClick):
            self.stop()

    def _update_tray(self):
        elapsed = _fmt_time(time.monotonic() - self.t0)
        if self.tray:
            self.tray.setToolTip(f"Skrynszot – recording {elapsed} (click to stop)")
        if getattr(self, "stop_win", None):
            self.stop_win.time.setText(f"● Recording  {elapsed}")

    def stop(self):
        if self.state != "recording":
            return
        self.state = "stopping"
        self.duration = time.monotonic() - self.t0
        self._end_tray()
        self.recorder.stop()

    def cancel(self):
        if self.state != "recording":
            return
        self.state = "stopping"
        self._end_tray()
        self.recorder.cancel()

    def _end_tray(self):
        self._hide_frame()
        if self.session:
            self.session.close()
        if self.tray or getattr(self, "stop_win", None):
            self._tick.stop()
        if self.tray:
            self.tray.hide()
        if getattr(self, "stop_win", None):
            self.stop_win.close()
            self.stop_win = None
        _remove_pidfile()

    def _recording_finished(self, path):
        log(f"record: finished {path}")
        self.state = "done"
        _remove_pidfile()
        self.result = ResultWindow(path, self.base_name)
        self.result.closed.connect(self.done.emit)
        self.result.show()
        self.result.raise_()
        self.result.activateWindow()

    def _fail(self, msg):
        log(f"record: failed: {msg}")
        self._hide_frame()
        _remove_pidfile()
        if self.tray:
            self.tray.hide()
        if msg != "cancelled" and "cancelled" not in msg.lower():
            QMessageBox.warning(None, "Skrynszot", msg)
        self._quit()

    def _quit(self):
        _remove_pidfile()
        self.done.emit(False)


class StopWindow(QWidget):
    """Fallback recording control when the desktop has no system tray."""

    def __init__(self, on_stop, on_cancel):
        super().__init__(None, Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("Skrynszot – recording")
        self.setWindowIcon(_rec_icon())
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        self.time = QLabel("● Recording  00:00")
        self.time.setStyleSheet(f"color:{REC_RED}; font-weight:bold")
        row.addWidget(self.time)
        stop = QPushButton("Stop")
        stop.setDefault(True)
        stop.clicked.connect(on_stop)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(on_cancel)
        row.addWidget(stop)
        row.addWidget(cancel)
        lay.addLayout(row)
        hint = QLabel("Move this window out of the recorded area. Shift+Print also stops.")
        hint.setStyleSheet("color:#aaa")
        lay.addWidget(hint)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.hide()
        lay.addWidget(self.note)
        self._on_stop = on_stop
        self._closing = False

    def close(self):
        self._closing = True
        return super().close()

    def closeEvent(self, e):
        # closed via the title bar: stop and keep the recording (don't discard it)
        if not self._closing:
            self._closing = True
            QTimer.singleShot(0, self._on_stop)
        super().closeEvent(e)


# --- result window ---------------------------------------------------------------------
class ResultWindow(QMainWindow):
    closed = pyqtSignal(bool)  # owns_clipboard

    def __init__(self, mp4_path, base_name):
        super().__init__()
        self.mp4 = mp4_path
        self.base = base_name
        self.exported = False
        self.copied = False
        self.gif_path = None
        self.gif_key = None
        self.proc = None
        self.pending = None
        self.info = self._probe()

        self.setWindowTitle(f"Skrynszot – recording {self.info['w']}×{self.info['h']}")
        self.setWindowIcon(app_icon())

        central = QWidget()
        lay = QVBoxLayout(central)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.addWidget(self._make_preview(), 1)

        meta = QLabel(f"{_fmt_time(self.info['dur'])}  ·  {self.info['w']}×{self.info['h']}  ·  "
                      f"MP4 {_fmt_size(os.path.getsize(self.mp4))}")
        meta.setStyleSheet("color:#aaa")
        lay.addWidget(meta)

        row = QHBoxLayout()
        row.addWidget(QLabel("GIF:"))
        self.fps = QComboBox()
        for f in (10, 15, 20, 30):
            self.fps.addItem(f"{f} fps", f)
        self.fps.setCurrentIndex(1)
        row.addWidget(self.fps)
        self.width_box = QComboBox()
        self.width_box.addItem(f"{self.info['w']} px (original)", self.info["w"])
        for w in (1280, 960, 720, 480):
            if w < self.info["w"]:
                self.width_box.addItem(f"{w} px", w)
        if self.info["w"] > 1280:
            self.width_box.setCurrentIndex(1)
        row.addWidget(self.width_box)
        row.addStretch(1)
        lay.addLayout(row)

        btns = QHBoxLayout()
        self.buttons = []

        def button(text, tip, keys, slot, primary=False):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            if primary:
                b.setDefault(True)
            btns.addWidget(b)
            self.buttons.append(b)
            if keys:
                a = QAction(self)
                a.setShortcuts([QKeySequence(k) for k in keys])
                a.triggered.connect(slot)
                self.addAction(a)
            return b

        button("Copy GIF", "Copy as animated GIF, then paste into any editor (Ctrl+C)",
               ["Ctrl+C"], lambda: self._with_gif(self._copy_gif), primary=True)
        button("Copy MP4", "Copy the MP4 video file (Ctrl+Shift+C)", ["Ctrl+Shift+C"], self._copy_mp4)
        btns.addSpacing(20)
        button("Save GIF…", "Save as animated GIF (Ctrl+Shift+S)", ["Ctrl+Shift+S"],
               lambda: self._with_gif(self._save_gif))
        button("Save MP4…", "Save the MP4 video (Ctrl+S)", ["Ctrl+S"], self._save_mp4)
        lay.addLayout(btns)
        self.setCentralWidget(central)

        close = QAction(self)
        close.setShortcut(QKeySequence("Escape"))
        close.triggered.connect(self.close)
        self.addAction(close)

        self.statusBar().showMessage("Ctrl+C copies a GIF — paste it straight into a web editor, chat or doc.")
        w = min(1100, max(560, self.info["w"] + 20))
        h = int(w * self.info["h"] / max(1, self.info["w"])) + 160
        self.resize(w, min(h, 900))

    # --- info / preview --------------------------------------------------------------
    def _probe(self):
        import json
        import subprocess
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=width,height:format=duration", "-of", "json", self.mp4],
                           capture_output=True, text=True)
        try:
            d = json.loads(r.stdout)
            s = d["streams"][0]
            return {"w": int(s["width"]), "h": int(s["height"]), "dur": float(d["format"]["duration"])}
        except (ValueError, KeyError, IndexError):
            return {"w": 0, "h": 0, "dur": 0.0}

    def _make_preview(self):
        try:
            from PyQt6.QtMultimedia import QMediaPlayer
            from PyQt6.QtMultimediaWidgets import QVideoWidget
        except ImportError:
            return QLabel("(preview unavailable)")
        self.video = QVideoWidget()
        self.video.setMinimumSize(320, 180)
        self.video.setStyleSheet("background:#111")
        self.player = QMediaPlayer(self)
        self.player.setVideoOutput(self.video)
        self.player.setLoops(QMediaPlayer.Loops.Infinite)
        self.player.setSource(QUrl.fromLocalFile(self.mp4))
        self.player.play()
        return self.video

    # --- GIF generation (async) ------------------------------------------------------
    def _gif_settings(self):
        return self.fps.currentData(), self.width_box.currentData()

    def _with_gif(self, action):
        key = self._gif_settings()
        if self.gif_path and self.gif_key == key and os.path.exists(self.gif_path):
            action()
            return
        if self.proc is not None:  # already converting: just update the follow-up action
            self.pending = action
            return
        fps, width = key
        self.gif_path = os.path.join(cache_dir(), self.base + ".gif")
        self.gif_key = None
        scale = "" if width == self.info["w"] else f"scale={width}:-2:flags=lanczos,"
        vf = (f"fps={fps},{scale}split[a][b];[a]palettegen=stats_mode=diff[p];"
              f"[b][p]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle")
        self.pending = action
        self.proc = QProcess(self)
        self.proc.finished.connect(lambda code, _st: self._gif_done(code, key))
        self.proc.start("ffmpeg", ["-hide_banner", "-loglevel", "error", "-y", "-i", self.mp4,
                                   "-vf", vf, "-loop", "0", self.gif_path])
        self._busy(True, "Creating GIF…")

    def _gif_done(self, code, key):
        err = bytes(self.proc.readAllStandardError()).decode(errors="replace")
        self.proc = None
        self._busy(False)
        if code != 0:
            QMessageBox.warning(self, "GIF failed", err[-500:] or "ffmpeg failed")
            return
        self.gif_key = key
        action, self.pending = self.pending, None
        if action:
            action()

    def _busy(self, busy, msg=""):
        for b in self.buttons:
            b.setEnabled(not busy)
        if busy:
            self.statusBar().showMessage(msg)
            QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)
        else:
            QApplication.restoreOverrideCursor()

    # --- actions --------------------------------------------------------------------
    def _done(self, msg):
        self.exported = True
        self.statusBar().showMessage(msg, 10000)

    def _copy_gif(self):
        copy_file(self.gif_path)
        self.copied = True
        self._done(f"GIF copied ({_fmt_size(os.path.getsize(self.gif_path))}) — paste with Ctrl+V")

    def _copy_mp4(self):
        copy_file(self.mp4)
        self.copied = True
        self._done(f"MP4 copied ({_fmt_size(os.path.getsize(self.mp4))}) — paste with Ctrl+V")

    def _save(self, src, ext, filt):
        d = default_save_dir("Videos")
        os.makedirs(d, exist_ok=True)
        path, _ = QFileDialog.getSaveFileName(self, f"Save {ext.upper()}",
                                              os.path.join(d, f"{self.base}.{ext}"), filt)
        if not path:
            return
        if not path.lower().endswith("." + ext):
            path += "." + ext
        try:
            shutil.copyfile(src, path)
        except OSError as e:
            QMessageBox.critical(self, "Save failed", str(e))
            return
        self._done(f"Saved: {path}")

    def _save_gif(self):
        self._save(self.gif_path, "gif", "GIF animation (*.gif)")

    def _save_mp4(self):
        self._save(self.mp4, "mp4", "MP4 video (*.mp4)")

    def closeEvent(self, e):
        if self.proc is not None:
            self.proc.kill()
            self.proc.waitForFinished(1000)
        if not self.exported:
            r = QMessageBox.question(self, "Discard recording?",
                                     "This recording hasn't been copied or saved. Discard it?",
                                     QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                                     QMessageBox.StandardButton.Cancel)
            if r != QMessageBox.StandardButton.Discard:
                e.ignore()
                return
        if hasattr(self, "player"):
            self.player.stop()
        e.accept()
        # files stay in the cache (cleaned after a few days) so pasted links keep working
        self.closed.emit(self.copied)
