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
    def __init__(self, on_ready, on_error):
        """on_ready(fd, streams) with streams = [(node_id, {"position": (x, y), "size": (w, h)})]"""
        DBusGMainLoop(set_as_default=True)
        self.bus = dbus.SessionBus()
        obj = self.bus.get_object("org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop")
        self.portal = dbus.Interface(obj, "org.freedesktop.portal.ScreenCast")
        self.sender = self.bus.get_unique_name()[1:].replace(".", "_")
        self.on_ready, self.on_error = on_ready, on_error
        self.session = None
        self._matches = []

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
        token = load_state().get("screencast_restore_token")
        if token:
            opts["restore_token"] = dbus.String(token)
        self._request("SelectSources", (self.session,), opts, self._selected)

    def _selected(self, _results):
        self._request("Start", (self.session, ""), {}, self._started)

    def _started(self, results):
        if "restore_token" in results:
            state = load_state()
            state["screencast_restore_token"] = str(results["restore_token"])
            save_state(state)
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
        self.on_ready(fd, streams)

    def close(self):
        if self.session is not None:
            try:
                obj = self.bus.get_object("org.freedesktop.portal.Desktop", self.session)
                dbus.Interface(obj, "org.freedesktop.portal.Session").Close()
            except dbus.DBusException:
                pass
            self.session = None
