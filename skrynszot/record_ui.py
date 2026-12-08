"""Screen recording flow and the result window (preview, copy/save as MP4/GIF)."""
import os
import shutil
import signal
import sys
import time
from datetime import datetime

from gi.repository import GLib
from PyQt6.QtCore import QObject, QPointF, QProcess, QRectF, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QDesktopServices, QIcon, QKeySequence, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QHBoxLayout, QLabel, QMainWindow, QMenu,
    QMessageBox, QPushButton, QSlider, QSystemTrayIcon, QVBoxLayout, QWidget,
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


TRIM_COLOR = "#f5a623"


def _fmt_ms(ms):
    sec = ms / 1000
    return f"{int(sec // 60):02d}:{sec % 60:04.1f}"


class TrimSlider(QSlider):
    """Seek bar that highlights the part that will be exported."""

    def __init__(self, *a):
        super().__init__(*a)
        self._trim = (None, None)

    def set_trim(self, start, end):
        self._trim = (start, end)
        self.update()

    def mousePressEvent(self, e):
        """Clicking anywhere on the timeline jumps there (then dragging continues)."""
        if e.button() == Qt.MouseButton.LeftButton and self.maximum() > 0:
            from PyQt6.QtWidgets import QStyle, QStyleOptionSlider
            opt = QStyleOptionSlider()
            self.initStyleOption(opt)
            handle = self.style().subControlRect(QStyle.ComplexControl.CC_Slider, opt,
                                                 QStyle.SubControl.SC_SliderHandle, self)
            if not handle.contains(e.position().toPoint()):
                groove = self.style().subControlRect(QStyle.ComplexControl.CC_Slider, opt,
                                                     QStyle.SubControl.SC_SliderGroove, self)
                x = int(e.position().x() - groove.x() - handle.width() / 2)
                value = QStyle.sliderValueFromPosition(self.minimum(), self.maximum(), x,
                                                       groove.width() - handle.width())
                self.setValue(value)
                self.sliderMoved.emit(value)
        super().mousePressEvent(e)  # the handle is now under the cursor, so a drag continues

    def paintEvent(self, e):
        super().paintEvent(e)
        start, end = self._trim
        if start is None or self.maximum() <= 0:
            return
        from PyQt6.QtWidgets import QStyle, QStyleOptionSlider
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        groove = self.style().subControlRect(QStyle.ComplexControl.CC_Slider, opt,
                                             QStyle.SubControl.SC_SliderGroove, self)
        handle = self.style().subControlRect(QStyle.ComplexControl.CC_Slider, opt,
                                             QStyle.SubControl.SC_SliderHandle, self)
        span = groove.width() - handle.width()
        x0 = groove.x() + handle.width() / 2

        def x(ms):
            return x0 + span * ms / self.maximum()

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor(TRIM_COLOR)
        color.setAlpha(110)
        p.fillRect(QRectF(x(start), groove.center().y() - 5, x(end) - x(start), 10), color)
        p.setPen(QColor(TRIM_COLOR))
        for ms in (start, end):
            p.drawLine(QPointF(x(ms), groove.top() - 3), QPointF(x(ms), groove.bottom() + 3))
        p.end()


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
        self.state = "portal"
        self._portal_attempt = 0
        log(f"record: region {self.selector.result_logical} on {self.selector.result_screen.name()} "
            f"chosen, opening screencast portal")
        # small delay so the closing overlay is not in the first frames
        QTimer.singleShot(150, self._open_portal)

    def _open_portal(self, use_saved=True):
        from .screencast import ScreenCastSession, monitor_key, notify, saved_token
        screen = self.selector.result_screen
        multi = len(QApplication.screens()) > 1
        token = saved_token(monitor_key(screen), not multi) if use_saved else None
        if token is None and multi:
            notify("Choose the screen to record",
                   f"In the next dialog pick “{screen.name()}” — the screen you selected the area on.")
        log(f"record: portal attempt {self._portal_attempt + 1}, "
            f"{'reusing saved choice' if token else 'asking the user to pick a screen'}")
        self.session = ScreenCastSession(self._portal_ready, self._fail, token)
        self.session.start()

    def _match_stream(self, streams, screen):
        """Return the (node, info) shared for `screen`, or None."""
        g = screen.geometry()
        for n, i in streams:
            if i.get("position") == (g.x(), g.y()):
                return n, i
        if len(QApplication.screens()) == 1:
            return streams[0]
        # no positions reported: accept only an unambiguous size match
        if all("position" not in i for _n, i in streams):
            same = [(n, i) for n, i in streams if i.get("size") == (g.width(), g.height())]
            sizes = [(s.geometry().width(), s.geometry().height()) for s in QApplication.screens()]
            if len(same) == 1 and sizes.count((g.width(), g.height())) == 1:
                return same[0]
        return None

    def _portal_ready(self, fd, streams, new_token):
        from .recorder import Recorder
        from .screencast import forget_token, monitor_key, save_token
        log(f"record: portal ready, streams={streams}")
        screen = self.selector.result_screen
        region = self.selector.result_logical
        g = screen.geometry()
        key = monitor_key(screen)
        match = self._match_stream(streams, screen)
        if match is None:
            # the portal shared another monitor (e.g. a choice remembered from before)
            try:
                os.close(fd)
            except OSError:
                pass
            self.session.close()
            self._portal_attempt += 1
            forget_token(key)
            if self._portal_attempt == 1:
                log(f"record: wrong screen shared for {key}, asking again")
                self._open_portal(use_saved=False)
            else:
                self._fail(f"A different screen was shared than “{screen.name()}”, where you selected "
                           f"the area. Press Shift+Print again and pick “{screen.name()}” in the dialog.")
            return
        if new_token:
            save_token(key, new_token)
        node, info = match
        crop = (region.x(), region.y(), region.width(), region.height())
        note = None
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
        self.src, self.src_key = mp4_path, None  # MP4 actually exported (trimmed copy or original)
        self.trim_start, self.trim_end = 0, None  # ms; None = until the end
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
        button("Copy MP4", "Copy the MP4 video file (Ctrl+Shift+C)", ["Ctrl+Shift+C"],
               lambda: self._with_source(self._copy_mp4))
        btns.addSpacing(20)
        button("Save GIF…", "Save as animated GIF (Ctrl+Shift+S)", ["Ctrl+Shift+S"],
               lambda: self._with_gif(self._save_gif))
        button("Save MP4…", "Save the MP4 video (Ctrl+S)", ["Ctrl+S"], lambda: self._with_source(self._save_mp4))
        lay.addLayout(btns)
        self.setCentralWidget(central)

        close = QAction(self)
        close.setShortcut(QKeySequence("Escape"))
        close.triggered.connect(self.close)
        self.addAction(close)

        self.statusBar().showMessage("Ctrl+C copies a GIF — paste it straight into a web editor, chat or doc. "
                                     "Trim with I / O.")
        self._trim_changed()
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
        box = QWidget()
        col = QVBoxLayout(box)
        col.setContentsMargins(0, 0, 0, 0)

        self.video = QVideoWidget()
        self.video.setMinimumSize(320, 180)
        self.video.setStyleSheet("background:#111")
        self.video.setToolTip("Click to play / pause")
        self.video.mousePressEvent = lambda _e: self.toggle_play()
        col.addWidget(self.video, 1)

        self.preview_error = QLabel()
        self.preview_error.setStyleSheet("color:#f0a0a0")
        self.preview_error.setWordWrap(True)
        self.preview_error.hide()
        col.addWidget(self.preview_error)

        # playback controls
        ctl = QHBoxLayout()
        self.play_btn = QPushButton("⏸")
        self.play_btn.setFixedWidth(44)
        self.play_btn.setToolTip("Play / pause (Space)")
        self.play_btn.clicked.connect(self.toggle_play)
        ctl.addWidget(self.play_btn)
        self.seek = TrimSlider(Qt.Orientation.Horizontal)
        self.seek.setRange(0, 0)
        self.seek.sliderMoved.connect(lambda ms: self.player.setPosition(ms))
        self.seek.sliderPressed.connect(lambda: self.player.setPosition(self.seek.value()))
        ctl.addWidget(self.seek, 1)
        self.time_lbl = QLabel("00:00 / 00:00")
        self.time_lbl.setStyleSheet("color:#aaa")
        ctl.addWidget(self.time_lbl)
        open_btn = QPushButton("Open in player")
        open_btn.setToolTip("Open the MP4 in your default video player")
        open_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.mp4)))
        ctl.addWidget(open_btn)
        col.addLayout(ctl)

        # trim controls
        trim = QHBoxLayout()
        for text, tip, key, slot in (
            ("⟦ Set start", "Start the exported part at the current position (I)", "I", self.set_trim_start),
            ("Set end ⟧", "End the exported part at the current position (O)", "O", self.set_trim_end),
        ):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            trim.addWidget(b)
            a = QAction(self)
            a.setShortcut(QKeySequence(key))
            a.triggered.connect(slot)
            self.addAction(a)
        self.reset_trim_btn = QPushButton("Reset trim")
        self.reset_trim_btn.setToolTip("Export the whole recording again")
        self.reset_trim_btn.clicked.connect(self.reset_trim)
        trim.addWidget(self.reset_trim_btn)
        self.trim_lbl = QLabel()
        trim.addWidget(self.trim_lbl, 1)
        col.addLayout(trim)

        self.player = QMediaPlayer(self)
        self.player.setVideoOutput(self.video)
        self.player.setLoops(QMediaPlayer.Loops.Infinite)
        self.player.positionChanged.connect(self._on_position)
        self.player.durationChanged.connect(lambda d: self.seek.setRange(0, d))
        self.player.playbackStateChanged.connect(self._on_play_state)
        self.player.errorOccurred.connect(self._on_player_error)
        self.player.setSource(QUrl.fromLocalFile(self.mp4))
        self.player.play()

        space = QAction(self)
        space.setShortcut(QKeySequence("Space"))
        space.triggered.connect(self.toggle_play)
        self.addAction(space)
        return box

    def toggle_play(self):
        from PyQt6.QtMultimedia import QMediaPlayer
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def _on_position(self, ms):
        from PyQt6.QtMultimedia import QMediaPlayer
        if self.is_trimmed() and not self.seek.isSliderDown() \
                and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            start, end = self.trim_range()
            if ms >= end or ms < start - 100:  # loop inside the trimmed part
                self.player.setPosition(start)
                return
        if not self.seek.isSliderDown():
            self.seek.setValue(ms)
        self.time_lbl.setText(f"{_fmt_time(ms / 1000)} / {_fmt_time(self.player.duration() / 1000)}")

    def _on_play_state(self, state):
        from PyQt6.QtMultimedia import QMediaPlayer
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self.play_btn.setText("⏸" if playing else "▶")

    def _on_player_error(self, _err, msg):
        log(f"preview: playback error: {msg}")
        self.preview_error.setText(f"The preview can't play here ({msg}). "
                                   "Use 'Open in player' — the recording itself is fine.")
        self.preview_error.show()

    # --- trimming -------------------------------------------------------------------
    def _duration_ms(self):
        d = self.player.duration() if hasattr(self, "player") else 0
        return d if d > 0 else int(self.info["dur"] * 1000)

    def trim_range(self):
        """(start_ms, end_ms) of the part that will be exported."""
        dur = self._duration_ms()
        end = dur if self.trim_end is None else min(self.trim_end, dur)
        return max(0, min(self.trim_start, end)), end

    def is_trimmed(self):
        start, end = self.trim_range()
        return start > 30 or end < self._duration_ms() - 30

    def set_trim_start(self):
        pos = self.player.position() if hasattr(self, "player") else 0
        _, end = self.trim_range()
        if pos >= end - 200:
            self.statusBar().showMessage("Start must be before the end of the trimmed part.", 4000)
            return
        self.trim_start = pos
        self._trim_changed()

    def set_trim_end(self):
        pos = self.player.position() if hasattr(self, "player") else self._duration_ms()
        start, _ = self.trim_range()
        if pos <= start + 200:
            self.statusBar().showMessage("End must be after the start of the trimmed part.", 4000)
            return
        self.trim_end = pos
        self._trim_changed()

    def reset_trim(self):
        self.trim_start, self.trim_end = 0, None
        self._trim_changed()

    def _trim_changed(self):
        start, end = self.trim_range()
        if hasattr(self, "seek"):
            self.seek.set_trim(start, end) if self.is_trimmed() else self.seek.set_trim(None, None)
        if self.is_trimmed():
            self.trim_lbl.setText(f"Trim: {_fmt_ms(start)} – {_fmt_ms(end)}  ({(end - start) / 1000:.1f} s)")
            self.trim_lbl.setStyleSheet(f"color:{TRIM_COLOR}")
        else:
            self.trim_lbl.setText("No trim: the whole recording is exported")
            self.trim_lbl.setStyleSheet("color:#aaa")
        self.reset_trim_btn.setEnabled(self.is_trimmed())
        # the playhead stays where it is (e.g. on the end marker you just set);
        # playback still loops inside the trimmed part

    # --- export pipeline (async ffmpeg) -------------------------------------------------
    def _run_ffmpeg(self, args, busy_msg, on_ok, action):
        """Run one ffmpeg job; afterwards call on_ok() and continue with action()."""
        self.pending = action
        self.proc = QProcess(self)

        def finished(code, _status):
            err = bytes(self.proc.readAllStandardError()).decode(errors="replace")
            self.proc = None
            self._busy(False)
            if code != 0:
                QMessageBox.warning(self, "Export failed", err[-500:] or "ffmpeg failed")
                return
            on_ok()
            follow, self.pending = self.pending, None
            if follow:
                follow()

        self.proc.finished.connect(finished)
        self.proc.start("ffmpeg", ["-hide_banner", "-loglevel", "error", "-y", *args])
        self._busy(True, busy_msg)

    def _with_source(self, action):
        """Make sure self.src is the MP4 to export (trimmed copy if a trim is set)."""
        if self.proc is not None:  # a job is running: just update the follow-up action
            self.pending = action
            return
        if not self.is_trimmed():
            self.src, self.src_key = self.mp4, None
            action()
            return
        key = self.trim_range()
        out = os.path.join(cache_dir(), "trimmed", self.base + ".mp4")
        if self.src_key == key and os.path.exists(out):
            self.src = out
            action()
            return
        os.makedirs(os.path.dirname(out), exist_ok=True)
        start, end = key

        def ok():
            self.src, self.src_key = out, key

        # -ss before -i plus re-encoding = frame-accurate cut, fast for short clips
        self._run_ffmpeg(["-ss", f"{start / 1000:.3f}", "-i", self.mp4, "-t", f"{(end - start) / 1000:.3f}",
                          "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                          "-movflags", "+faststart", "-an", out],
                         "Trimming video…", ok, action)

    def _with_gif(self, action):
        self._with_source(lambda: self._make_gif(action))

    def _make_gif(self, action):
        fps, width = self.fps.currentData(), self.width_box.currentData()
        key = (fps, width, self.src_key)
        if self.gif_path and self.gif_key == key and os.path.exists(self.gif_path):
            action()
            return
        self.gif_path = os.path.join(cache_dir(), self.base + ".gif")
        self.gif_key = None
        scale = "" if width == self.info["w"] else f"scale={width}:-2:flags=lanczos,"
        vf = (f"fps={fps},{scale}split[a][b];[a]palettegen=stats_mode=diff[p];"
              f"[b][p]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle")

        def ok():
            self.gif_key = key

        self._run_ffmpeg(["-i", self.src, "-vf", vf, "-loop", "0", self.gif_path], "Creating GIF…", ok, action)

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
        copy_file(self.src)
        self.copied = True
        self._done(f"MP4 copied ({_fmt_size(os.path.getsize(self.src))}) — paste with Ctrl+V")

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
        self._save(self.src, "mp4", "MP4 video (*.mp4)")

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
