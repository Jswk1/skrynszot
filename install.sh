#!/bin/sh
# Installs Skrynszot for the current user:
#   - virtualenv with PyQt6 in ./.venv (uses system python3-dbus / python3-gi)
#   - ~/.local/bin/skrynszot launcher
#   - app-menu entry (~/.local/share/applications/skrynszot.desktop)
set -e
ROOT="$(dirname "$(readlink -f "$0")")"
cd "$ROOT"

python3 -c "import dbus, gi" 2>/dev/null || {
    echo "Missing system packages. Run: sudo apt install python3-dbus python3-gi"; exit 1; }

if [ ! -x .venv/bin/python ]; then
    python3 -m venv --system-site-packages .venv 2>/dev/null \
        || python3 -m venv --without-pip --system-site-packages .venv
fi
if ! .venv/bin/python -c "import PyQt6" 2>/dev/null; then
    if [ -x .venv/bin/pip ]; then .venv/bin/pip install -q PyQt6
    else pip3 --python .venv/bin/python install -q PyQt6; fi
fi

chmod +x bin/skrynszot
mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications" "$HOME/.local/share/icons/hicolor/scalable/apps"
ln -sf "$ROOT/bin/skrynszot" "$HOME/.local/bin/skrynszot"
cp "$ROOT/data/skrynszot.svg" "$HOME/.local/share/icons/hicolor/scalable/apps/skrynszot.svg"
cat > "$HOME/.local/share/applications/skrynszot.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Skrynszot
Comment=Region screenshots with annotation
Exec=$HOME/.local/bin/skrynszot
Icon=skrynszot
Terminal=false
Categories=Utility;
Actions=record;full;delay;

[Desktop Action record]
Name=Record screen region
Exec=$HOME/.local/bin/skrynszot record

[Desktop Action full]
Name=Whole screen
Exec=$HOME/.local/bin/skrynszot --full

[Desktop Action delay]
Name=Region after 3 seconds
Exec=$HOME/.local/bin/skrynszot --delay 3
EOF
command -v update-desktop-database >/dev/null && update-desktop-database "$HOME/.local/share/applications" || true

echo "Installed. Run 'skrynszot' or launch it from the app menu."
python3 -c "import gi; gi.require_version('GtkLayerShell','0.1')" 2>/dev/null \
    || echo "For the red frame while recording run: sudo apt install gir1.2-gtklayershell-0.1"
gst-inspect-1.0 pipewiresrc >/dev/null 2>&1 || echo "For screen recording run: sudo apt install gstreamer1.0-pipewire"
command -v wl-copy >/dev/null || echo "Tip: 'sudo apt install wl-clipboard' makes copied screenshots survive closing the editor."
