"""Install / remove desktop keyboard shortcuts (Print, Shift+Print).

Supported: COSMIC (config file merge) and GNOME, e.g. Ubuntu (gsettings).

COSMIC keeps user shortcuts in a RON map in
~/.config/cosmic/com.system76.CosmicSettings.Shortcuts/v1/custom and they
override the defaults (Print -> system screenshot). We merge into that file:
existing entries are kept, except ones already bound to Print / Shift+Print
or pointing at skrynszot. A timestamped backup is written first.
"""
import ast
import os
import re
import shutil
import subprocess
import time

CONFIG = os.path.join(
    os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
    "cosmic", "com.system76.CosmicSettings.Shortcuts", "v1", "custom")


def is_cosmic():
    return "COSMIC" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper()


def _command():
    exe = shutil.which("skrynszot")
    return exe or "skrynszot"


def _split_entries(body):
    """Split the inside of a RON map on top-level commas (respecting nesting and strings)."""
    entries, depth, cur, in_str, esc = [], 0, [], False, False
    for ch in body:
        cur.append(ch)
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "," and depth == 0:
            cur.pop()
            entries.append("".join(cur).strip())
            cur = []
    tail = "".join(cur).strip()
    if tail:
        entries.append(tail)
    return [e for e in entries if e and not e.startswith("//")]


def _binding(entry):
    """Return (modifiers:set, key:str, value:str) for one map entry, or None."""
    norm = re.sub(r"\s+", "", entry)
    split = norm.find("):")
    if split < 0:
        return None
    key_part, value = norm[:split + 1], norm[split + 2:]
    m = re.search(r"modifiers:\[([^\]]*)\]", key_part)
    k = re.search(r'key:"([^"]*)"', key_part)
    if not k:
        return None
    mods = {x for x in (m.group(1).split(",") if m else []) if x}
    return mods, k.group(1), value


def _read():
    """Return the list of existing entries, or None if the file can't be parsed."""
    if not os.path.exists(CONFIG):
        return []
    text = open(CONFIG).read()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return [] if not text.strip() else None
    return _split_entries(text[start + 1:end])


def _write(entries):
    os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
    if os.path.exists(CONFIG):
        backup = CONFIG + time.strftime(".bak-%Y%m%d-%H%M%S")
        n = 1
        while os.path.exists(backup):
            backup = CONFIG + time.strftime(".bak-%Y%m%d-%H%M%S") + f"-{n}"
            n += 1
        shutil.copyfile(CONFIG, backup)
    body = "".join(f"    {e},\n" for e in entries)
    with open(CONFIG, "w") as f:
        f.write("{\n" + body + "}\n")


def _keep(entry):
    b = _binding(entry)
    if b is None:
        return True
    mods, key, value = b
    if "skrynszot" in value:
        return False
    return not (key == "Print" and mods in (set(), {"Shift"}))


def _cosmic_installed():
    entries = _read() or []
    return any("skrynszot" in (_binding(e) or (None, None, ""))[2] for e in entries)


def _cosmic_install():
    entries = _read()
    if entries is None:
        raise RuntimeError(f"Could not understand {CONFIG}; add the shortcuts in COSMIC Settings instead.")
    cmd = _command()
    kept = [e for e in entries if _keep(e)]
    kept += [
        f'(modifiers: [], key: "Print"): Spawn("{cmd}")',
        f'(modifiers: [Shift], key: "Print"): Spawn("{cmd} record")',
    ]
    _write(kept)
    return cmd


def _cosmic_remove():
    entries = _read()
    if entries is None:
        raise RuntimeError(f"Could not understand {CONFIG}.")
    kept = [e for e in entries if "skrynszot" not in (_binding(e) or (None, None, ""))[2]]
    if len(kept) != len(entries):
        _write(kept)
        return True
    return False


# --- GNOME (Ubuntu) ------------------------------------------------------------
MEDIA_KEYS = "org.gnome.settings-daemon.plugins.media-keys"
CUSTOM = MEDIA_KEYS + ".custom-keybinding"
CUSTOM_BASE = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/"
SHELL_KEYS = "org.gnome.shell.keybindings"
OUR_BINDINGS = ("Print", "<Shift>Print")


def is_gnome():
    return "GNOME" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper()


def _gs(*args):
    r = subprocess.run(["gsettings", *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"gsettings {' '.join(args)} failed: {r.stderr.strip()}")
    return r.stdout.strip()


def _parse_list(value):
    value = value.strip()
    if value.startswith("@as"):
        value = value[3:].strip()
    try:
        v = ast.literal_eval(value)
    except (ValueError, SyntaxError):
        return None
    return list(v) if isinstance(v, (list, tuple)) else None


def _gv_str(s):
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _gv_list(items):
    return "[" + ", ".join(_gv_str(i) for i in items) + "]" if items else "@as []"


def _schemas():
    return set(_gs("list-schemas").split())


def _gnome_ours():
    cmd = _command()
    return {
        "skrynszot-shot": ("Skrynszot: region screenshot", cmd, "Print"),
        "skrynszot-record": ("Skrynszot: record region", f"{cmd} record", "<Shift>Print"),
    }


def _gnome_installed():
    try:
        paths = _parse_list(_gs("get", MEDIA_KEYS, "custom-keybindings")) or []
    except (RuntimeError, OSError):
        return False
    return any("skrynszot" in p for p in paths)


def _gnome_install():
    from .paths import load_state, save_state
    if MEDIA_KEYS not in _schemas():
        raise RuntimeError("GNOME's media-keys settings were not found.")
    state = load_state()
    freed = state.get("gnome_freed_keys", {})
    # 1. take Print / Shift+Print away from GNOME's own screenshot actions
    for schema in (SHELL_KEYS, MEDIA_KEYS):
        if schema not in _schemas():
            continue
        for line in _gs("list-recursively", schema).splitlines():
            parts = line.split(" ", 2)
            if len(parts) < 3:
                continue
            key, value = parts[1], _parse_list(parts[2])
            if not value or not all(isinstance(v, str) for v in value):
                continue
            hit = [v for v in value if v in OUR_BINDINGS]
            if hit:
                _gs("set", schema, key, _gv_list([v for v in value if v not in OUR_BINDINGS]))
                freed.setdefault(f"{schema} {key}", []).extend(h for h in hit if h not in freed.get(f"{schema} {key}", []))
    state["gnome_freed_keys"] = freed
    save_state(state)
    # 2. add our custom shortcuts
    paths = _parse_list(_gs("get", MEDIA_KEYS, "custom-keybindings")) or []
    for name, (label, command, binding) in _gnome_ours().items():
        path = f"{CUSTOM_BASE}{name}/"
        target = f"{CUSTOM}:{path}"
        _gs("set", target, "name", _gv_str(label))
        _gs("set", target, "command", _gv_str(command))
        _gs("set", target, "binding", _gv_str(binding))
        if path not in paths:
            paths.append(path)
    _gs("set", MEDIA_KEYS, "custom-keybindings", _gv_list(paths))
    return _command()


def _gnome_remove():
    from .paths import load_state, save_state
    changed = False
    paths = _parse_list(_gs("get", MEDIA_KEYS, "custom-keybindings")) or []
    kept = [p for p in paths if "skrynszot" not in p]
    if kept != paths:
        _gs("set", MEDIA_KEYS, "custom-keybindings", _gv_list(kept))
        for p in paths:
            if "skrynszot" in p:
                _gs("reset-recursively", f"{CUSTOM}:{p}")
        changed = True
    # give GNOME its screenshot keys back
    state = load_state()
    schemas = _schemas()
    for ref, bindings in state.pop("gnome_freed_keys", {}).items():
        schema, key = ref.split(" ", 1)
        if schema not in schemas:
            continue
        value = _parse_list(_gs("get", schema, key)) or []
        value += [b for b in bindings if b not in value]
        _gs("set", schema, key, _gv_list(value))
        changed = True
    save_state(state)
    return changed


# --- dispatch ---------------------------------------------------------------------
def supported():
    return is_cosmic() or is_gnome()


def _unsupported():
    raise RuntimeError("Automatic shortcut setup supports COSMIC and GNOME (Ubuntu). On other desktops, "
                       "bind Print to 'skrynszot' and Shift+Print to 'skrynszot record' in the keyboard settings.")


def installed():
    if is_cosmic():
        return _cosmic_installed()
    if is_gnome():
        return _gnome_installed()
    return False


def install():
    if is_cosmic():
        return _cosmic_install()
    if is_gnome():
        return _gnome_install()
    _unsupported()


def remove():
    if is_cosmic():
        return _cosmic_remove()
    if is_gnome():
        return _gnome_remove()
    _unsupported()
