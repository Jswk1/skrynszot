import json
import os
import time

from PyQt6.QtCore import QStandardPaths

APP = "skrynszot"


def cache_dir():
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    d = os.path.join(base, APP)
    os.makedirs(d, exist_ok=True)
    return d


def log(msg):
    """Append a line to ~/.cache/skrynszot/log.txt (kept small)."""
    p = os.path.join(cache_dir(), "log.txt")
    try:
        if os.path.exists(p) and os.path.getsize(p) > 256 * 1024:
            os.replace(p, p + ".old")
        with open(p, "a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{os.getpid()}] {msg}\n")
    except OSError:
        pass


def clean_cache(max_age_days=3):
    cutoff = time.time() - max_age_days * 86400
    for root, _dirs, files in os.walk(cache_dir()):
        for name in files:
            p = os.path.join(root, name)
            try:
                if name not in ("log.txt", "log.txt.old") and os.path.getmtime(p) < cutoff:
                    os.remove(p)
            except OSError:
                pass


def _state_file():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, APP, "state.json")


def load_state():
    try:
        with open(_state_file()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state):
    p = _state_file()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        json.dump(state, f, indent=2)


def runtime_file(name):
    base = os.environ.get("XDG_RUNTIME_DIR") or cache_dir()
    return os.path.join(base, f"{APP}-{name}")


def default_save_dir(kind="Screenshots"):
    loc = (QStandardPaths.StandardLocation.MoviesLocation if kind == "Videos"
           else QStandardPaths.StandardLocation.PicturesLocation)
    base = QStandardPaths.writableLocation(loc) or os.path.expanduser("~")
    return os.path.join(base, "Screencasts" if kind == "Videos" else "Screenshots")
