"""Full-screen capture.

On Wayland (COSMIC, GNOME, KDE...) applications cannot read the screen
directly, so we ask xdg-desktop-portal for a non-interactive screenshot.
On X11 we fall back to Qt's own grab if the portal is unavailable.
"""
import os
import time
import urllib.parse

from PyQt6.QtGui import QGuiApplication, QImage, QPainter


class CaptureError(Exception):
    pass


def _portal_screenshot(timeout_s=20):
    import dbus
    from dbus.mainloop.glib import DBusGMainLoop
    from gi.repository import GLib

    DBusGMainLoop(set_as_default=True)
    bus = dbus.SessionBus()
    obj = bus.get_object("org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop")
    iface = dbus.Interface(obj, "org.freedesktop.portal.Screenshot")

    token = "skrynszot%d" % int(time.time() * 1000)
    sender = bus.get_unique_name()[1:].replace(".", "_")
    request_path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"

    loop = GLib.MainLoop()
    result = {}

    def on_response(code, results):
        result["code"] = int(code)
        result["results"] = results
        loop.quit()

    def on_timeout():
        result.setdefault("code", -1)
        loop.quit()
        return False

    match = bus.add_signal_receiver(
        on_response, "Response", "org.freedesktop.portal.Request", path=request_path
    )
    GLib.timeout_add_seconds(timeout_s, on_timeout)
    iface.Screenshot(
        "",
        {
            "handle_token": dbus.String(token),
            "interactive": dbus.Boolean(False),
            "modal": dbus.Boolean(False),
        },
    )
    loop.run()
    match.remove()

    code = result.get("code", -1)
    if code == -1:
        raise CaptureError("The screenshot portal did not answer in time.")
    if code != 0:
        raise CaptureError("The screenshot request was denied or cancelled.")

    uri = str(result["results"]["uri"])
    path = "/" + urllib.parse.unquote(urllib.parse.urlparse(uri).path).lstrip("/")
    img = QImage(path)
    try:
        os.remove(path)
    except OSError:
        pass
    if img.isNull():
        raise CaptureError(f"Could not read the screenshot file: {path}")
    return img


def _qt_grab():
    """X11-only fallback: stitch all screens together."""
    screens = QGuiApplication.screens()
    virt = screens[0].virtualGeometry()
    out = QImage(virt.size(), QImage.Format.Format_ARGB32)
    p = QPainter(out)
    for s in screens:
        g = s.geometry()
        p.drawPixmap(g.topLeft() - virt.topLeft(), s.grabWindow(0))
    p.end()
    return out


def capture_screen():
    """Return a QImage with the whole desktop (all monitors, physical pixels)."""
    try:
        return _portal_screenshot()
    except CaptureError:
        raise
    except Exception as e:  # portal missing / dbus broken
        if os.environ.get("XDG_SESSION_TYPE") == "x11":
            return _qt_grab()
        raise CaptureError(f"Screenshot portal unavailable: {e}")
