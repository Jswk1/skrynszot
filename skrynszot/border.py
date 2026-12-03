"""Red frame around the area being recorded.

Runs as a separate GTK3 process using wlr-layer-shell (overlay layer, no
keyboard focus), which is the only way on Wayland to put something
always-on-top at exact screen coordinates. The frame is four thin solid
strips placed just outside the recorded rect, so it never appears in the video.

    python -m skrynszot.border MON_X MON_Y X Y W H
MON_X/MON_Y identify the monitor (its logical position); X Y W H is the
recorded rect in that monitor's logical coordinates.
"""
import os
import signal
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gdk, GLib, Gtk, GtkLayerShell  # noqa: E402

LINE = 2  # px
GAP = 1  # px between the recorded area and the line
CSS = b"window { background-color: rgba(229, 57, 53, 0.95); }"


def strip(monitor, left, top, width, height):
    win = Gtk.Window()
    GtkLayerShell.init_for_window(win)
    GtkLayerShell.set_namespace(win, "skrynszot-frame")
    GtkLayerShell.set_layer(win, GtkLayerShell.Layer.OVERLAY)
    GtkLayerShell.set_keyboard_mode(win, GtkLayerShell.KeyboardMode.NONE)
    GtkLayerShell.set_exclusive_zone(win, -1)  # ignore panels: margins from the monitor corner
    if monitor is not None:
        GtkLayerShell.set_monitor(win, monitor)
    GtkLayerShell.set_anchor(win, GtkLayerShell.Edge.LEFT, True)
    GtkLayerShell.set_anchor(win, GtkLayerShell.Edge.TOP, True)
    GtkLayerShell.set_margin(win, GtkLayerShell.Edge.LEFT, left)
    GtkLayerShell.set_margin(win, GtkLayerShell.Edge.TOP, top)
    win.set_size_request(width, height)
    win.set_default_size(width, height)
    win.show_all()
    return win


def main():
    mon_x, mon_y, x, y, w, h = (int(v) for v in sys.argv[1:7])
    if not GtkLayerShell.is_supported():
        sys.exit("layer-shell not supported by this compositor")

    provider = Gtk.CssProvider()
    provider.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    display = Gdk.Display.get_default()
    monitor, mw, mh = None, 1 << 16, 1 << 16
    for i in range(display.get_n_monitors()):
        m = display.get_monitor(i)
        g = m.get_geometry()
        if (g.x, g.y) == (mon_x, mon_y):
            monitor, mw, mh = m, g.width, g.height
            break

    o = GAP + LINE  # distance from the rect to the outer edge of the line
    wins = []
    # skip a side if it would fall off-screen (it would overlap the recording)
    if y - o >= 0:
        wins.append(strip(monitor, max(0, x - o), y - o, w + 2 * o, LINE))  # top
    if y + h + GAP + LINE <= mh:
        wins.append(strip(monitor, max(0, x - o), y + h + GAP, w + 2 * o, LINE))  # bottom
    if x - o >= 0:
        wins.append(strip(monitor, x - o, max(0, y - o), LINE, h + 2 * o))  # left
    if x + w + GAP + LINE <= mw:
        wins.append(strip(monitor, x + w + GAP, max(0, y - o), LINE, h + 2 * o))  # right

    # exit if the recorder goes away without telling us
    parent = os.getppid()
    GLib.timeout_add_seconds(1, lambda: os.getppid() == parent or Gtk.main_quit())
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, lambda: Gtk.main_quit() or False)
    Gtk.main()


if __name__ == "__main__":
    main()
