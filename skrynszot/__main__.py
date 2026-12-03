import argparse
import os
import sys
import time

os.environ.setdefault("QT_LOGGING_RULES", "qt.multimedia*=false")

from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication, QMessageBox

from . import __version__
from .capture import CaptureError, capture_screen
from .editor import Editor
from .icons import app_icon
from .selector import RegionSelector

CLIPBOARD_LINGER_MS = 15 * 60 * 1000


def dark_theme(app):
    app.setStyle("Fusion")
    p = QPalette()
    base, window, text = QColor("#232323"), QColor("#2d2d2d"), QColor("#e8e8e8")
    accent = QColor("#3daee9")
    for role, c in [
        (QPalette.ColorRole.Window, window), (QPalette.ColorRole.WindowText, text),
        (QPalette.ColorRole.Base, base), (QPalette.ColorRole.AlternateBase, window),
        (QPalette.ColorRole.Text, text), (QPalette.ColorRole.Button, QColor("#353535")),
        (QPalette.ColorRole.ButtonText, text), (QPalette.ColorRole.ToolTipBase, base),
        (QPalette.ColorRole.ToolTipText, text), (QPalette.ColorRole.Highlight, accent),
        (QPalette.ColorRole.HighlightedText, QColor("black")),
    ]:
        p.setColor(role, c)
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor("#777"))
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor("#777"))
    app.setPalette(p)


def offer_shortcuts(app):
    """First run on COSMIC/GNOME: offer to bind Print / Shift+Print (asked only once)."""
    from . import shortcuts
    from .paths import load_state, save_state
    state = load_state()
    if state.get("shortcuts_offered") or not shortcuts.supported() or shortcuts.installed():
        return
    state["shortcuts_offered"] = True
    save_state(state)
    r = QMessageBox.question(
        None, "Skrynszot – keyboard shortcuts",
        "Use Print Screen for Skrynszot?\n\n"
        "  Print  →  region screenshot + editor\n"
        "  Shift+Print  →  start / stop region recording\n\n"
        "This replaces the desktop's built-in screenshot key. You can undo it any time with "
        "'skrynszot remove-shortcuts' or in the keyboard settings.",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.Yes)
    if r == QMessageBox.StandardButton.Yes:
        try:
            shortcuts.install()
        except (OSError, RuntimeError) as e:
            QMessageBox.warning(None, "Skrynszot", str(e))
    # let the dialog disappear before the screen is captured
    end = time.monotonic() + 0.4
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.02)


def main():
    ap = argparse.ArgumentParser(prog="skrynszot", description="Region screenshots and screen recording.")
    ap.add_argument("mode", nargs="?", default="shot",
                    choices=["shot", "record", "setup-shortcuts", "remove-shortcuts"],
                    help="'shot' (default): screenshot + editor; 'record': start/stop a region "
                         "recording; 'setup-shortcuts' / 'remove-shortcuts': Print / Shift+Print on COSMIC or GNOME")
    ap.add_argument("--full", action="store_true", help="skip region selection, edit the whole screen")
    ap.add_argument("--delay", type=float, default=0, metavar="SEC", help="wait before capturing")
    ap.add_argument("--version", action="version", version=__version__)
    args = ap.parse_args()

    if args.mode in ("setup-shortcuts", "remove-shortcuts"):
        from . import shortcuts
        try:
            if args.mode == "setup-shortcuts":
                cmd = shortcuts.install()
                print(f"Print -> {cmd}\nShift+Print -> {cmd} record\n(written to {shortcuts.CONFIG})")
            else:
                print("Shortcuts removed." if shortcuts.remove() else "No Skrynszot shortcuts found.")
        except (OSError, RuntimeError) as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1
        return 0

    if args.mode == "record":
        from .record_ui import signal_running_recorder
        if signal_running_recorder():  # second press of the hotkey stops the recording
            return 0

    app = QApplication(sys.argv)
    app.setApplicationName("Skrynszot")
    app.setDesktopFileName("skrynszot")
    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(False)
    dark_theme(app)

    keep = {}

    def on_editor_closed(owns_clipboard):
        if not owns_clipboard:
            app.quit()
            return
        # Without wl-copy, Wayland clipboard data lives only as long as this
        # process, so stay alive (invisible) until another app takes the clipboard.
        from .paths import log
        log("clipboard: editor closed, keeping the copied image available")

        ed = keep.get("editor")
        copied_size = ed.last_copy_size if ed is not None else None

        def on_clipboard_changed():
            # Wayland also reports changes about our *own* selection (e.g. when the
            # window goes away), so only quit once someone else really owns it.
            cb = app.clipboard()
            if cb.ownsClipboard():
                return
            img = cb.image()
            if copied_size is not None and not img.isNull() and img.size() == copied_size:
                return  # still our image (ownership isn't reported on every platform)
            log("clipboard: another app took the clipboard, exiting")
            app.quit()

        app.clipboard().dataChanged.connect(on_clipboard_changed)
        QTimer.singleShot(CLIPBOARD_LINGER_MS, app.quit)

    offer_shortcuts(app)

    if args.delay > 0:
        time.sleep(args.delay)

    if args.mode == "record":
        from .record_ui import RecordController
        ctl = RecordController(app)
        ctl.done.connect(on_editor_closed)
        keep["ctl"] = ctl
        QTimer.singleShot(0, ctl.run)
        return app.exec()

    try:
        image = capture_screen()
    except CaptureError as e:
        QMessageBox.critical(None, "Skrynszot", str(e))
        return 1

    def open_editor(img, dpr):
        ed = Editor(img, dpr)
        ed.closed.connect(on_editor_closed)
        keep["editor"] = ed
        ed.show()
        ed.raise_()
        ed.activateWindow()

    selector = RegionSelector(image)
    if args.full:
        open_editor(image, selector.scale)
    else:
        selector.selected.connect(lambda r: open_editor(image.copy(r), selector.scale))
        selector.cancelled.connect(app.quit)
        selector.start()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
