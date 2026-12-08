"""xdg-desktop-portal ScreenCast session (async, runs on the GLib/Qt main loop).

Flow: CreateSession -> SelectSources -> Start (user may get a picker dialog)
-> OpenPipeWireRemote, which yields a PipeWire fd + node id per stream.
"""
import itertools
import time

import dbus
from dbus.mainloop.glib import DBusGMainLoop

from .paths import load_state, log, save_state

SOURCE_MONITOR = 1
CURSOR_EMBEDDED = 2
PERSIST_UNTIL_REVOKED = 2

_counter = itertools.count()


class ScreenCastSession:
    def __init__(self, on_ready, on_error, restore_token=None):
        """on_ready(fd, streams, restore_token) with
        streams = [(node_id, {"position": (x, y), "size": (w, h)})].
        restore_token: a saved token to reuse a previous screen choice (no picker),
        or None to let the user pick. The new token is passed to on_ready and the
        caller decides whether to save it (only once the right screen was shared)."""
        DBusGMainLoop(set_as_default=True)
        self.bus = dbus.SessionBus()
        obj = self.bus.get_object("org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop")
        self.portal = dbus.Interface(obj, "org.freedesktop.portal.ScreenCast")
        self.sender = self.bus.get_unique_name()[1:].replace(".", "_")
        self.on_ready, self.on_error = on_ready, on_error
        self.session = None
        self.restore_token = restore_token

    # --- plumbing ---------------------------------------------------------
    def _token(self):
        return "skrynszot_%d_%d" % (int(time.time()), next(_counter))

    def _request(self, method, args, options, callback):
        token = self._token()
        options = dict(options)
        options["handle_token"] = dbus.String(token)
        path = f"/org/freedesktop/portal/desktop/request/{self.sender}/{token}"

        def on_response(code, results):
            match.remove()
            log(f"portal: {method} -> response {int(code)}")
            if int(code) == 0:
                callback(results)
            elif int(code) == 1:
                self._fail("Screen recording was cancelled.")
            else:
                self._fail("The screen recording request failed.")

        log(f"portal: {method} requested")
        match = self.bus.add_signal_receiver(
            on_response, "Response", "org.freedesktop.portal.Request", path=path)
        try:
            getattr(self.portal, method)(*args, options)
        except dbus.DBusException as e:
            match.remove()
            self._fail(f"Screen recording portal error: {e.get_dbus_message()}")

    def _fail(self, msg):
        self.close()
        self.on_error(msg)

    # --- steps ------------------------------------------------------------
    def start(self):
        self._request("CreateSession", (), {"session_handle_token": dbus.String(self._token())},
                      self._created)

    def _created(self, results):
        self.session = dbus.ObjectPath(str(results["session_handle"]))
        opts = {
            "types": dbus.UInt32(SOURCE_MONITOR),
            "multiple": dbus.Boolean(False),
            "cursor_mode": dbus.UInt32(CURSOR_EMBEDDED),
            "persist_mode": dbus.UInt32(PERSIST_UNTIL_REVOKED),
        }
        if self.restore_token:
            opts["restore_token"] = dbus.String(self.restore_token)
        self._request("SelectSources", (self.session,), opts, self._selected)

    def _selected(self, _results):
        self._request("Start", (self.session, ""), {}, self._started)

    def _started(self, results):
        new_token = str(results["restore_token"]) if "restore_token" in results else None
        streams = []
        for node, props in results.get("streams", []):
            info = {}
            if "position" in props:
                info["position"] = tuple(int(v) for v in props["position"])
            if "size" in props:
                info["size"] = tuple(int(v) for v in props["size"])
            streams.append((int(node), info))
        if not streams:
            self._fail("No screen was shared.")
            return
        try:
            fd = self.portal.OpenPipeWireRemote(self.session, {}).take()
        except dbus.DBusException as e:
            self._fail(f"Could not open the PipeWire stream: {e.get_dbus_message()}")
            return
        self.on_ready(fd, streams, new_token)

    def close(self):
        if self.session is not None:
            try:
                obj = self.bus.get_object("org.freedesktop.portal.Desktop", self.session)
                dbus.Interface(obj, "org.freedesktop.portal.Session").Close()
            except dbus.DBusException:
                pass
            self.session = None


# --- remembered screen choices, one per monitor ------------------------------------
def monitor_key(screen):
    g = screen.geometry()
    return f"{screen.name()}@{g.x()},{g.y()}"


def saved_token(key, single_monitor):
    state = load_state()
    token = state.get("screencast_restore_tokens", {}).get(key)
    if token is None and single_monitor:  # token saved by 0.1.x (single monitor)
        token = state.get("screencast_restore_token")
    return token


def save_token(key, token):
    state = load_state()
    state.setdefault("screencast_restore_tokens", {})[key] = token
    state.pop("screencast_restore_token", None)  # old single-monitor token
    save_state(state)


def forget_token(key):
    state = load_state()
    state.get("screencast_restore_tokens", {}).pop(key, None)
    state.pop("screencast_restore_token", None)
    save_state(state)


def notify(title, body):
    """Desktop notification (works while no Skrynszot window is shown)."""
    try:
        bus = dbus.SessionBus()
        obj = bus.get_object("org.freedesktop.Notifications", "/org/freedesktop/Notifications")
        dbus.Interface(obj, "org.freedesktop.Notifications").Notify(
            "Skrynszot", dbus.UInt32(0), "skrynszot", title, body, [], {}, dbus.Int32(8000))
    except dbus.DBusException as e:
        log(f"notify failed: {e.get_dbus_message()}")
