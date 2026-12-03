#!/bin/sh
# Build build/skrynszot_<version>_all.deb  (needs only dpkg-deb, no root)
#   MAINTAINER="Name <email>" ./build-deb.sh
set -e
umask 022
ROOT="$(dirname "$(readlink -f "$0")")"
cd "$ROOT"

VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' skrynszot/__init__.py)"
MAINTAINER="${MAINTAINER:-Jan Siwek <Jswk1@users.noreply.github.com>}"
PKG="build/skrynszot_${VERSION}_all"

rm -rf "$PKG" "$PKG.deb"
mkdir -p "$PKG/DEBIAN" "$PKG/usr/bin" "$PKG/usr/share/skrynszot/skrynszot" \
         "$PKG/usr/share/applications" "$PKG/usr/share/icons/hicolor/scalable/apps" \
         "$PKG/usr/share/doc/skrynszot"

install -m 755 packaging/skrynszot "$PKG/usr/bin/skrynszot"
install -m 644 skrynszot/*.py "$PKG/usr/share/skrynszot/skrynszot/"
install -m 644 packaging/skrynszot.desktop "$PKG/usr/share/applications/skrynszot.desktop"
install -m 644 data/skrynszot.svg "$PKG/usr/share/icons/hicolor/scalable/apps/skrynszot.svg"
install -m 644 README.md "$PKG/usr/share/doc/skrynszot/README.md"
install -m 644 CHANGELOG.md "$PKG/usr/share/doc/skrynszot/changelog"
[ -f LICENSE ] && install -m 644 LICENSE "$PKG/usr/share/doc/skrynszot/copyright"

SIZE="$(du -sk "$PKG/usr" | cut -f1)"
cat > "$PKG/DEBIAN/control" <<EOF
Package: skrynszot
Version: $VERSION
Section: graphics
Priority: optional
Architecture: all
Maintainer: $MAINTAINER
Installed-Size: $SIZE
Depends: python3 (>= 3.10), python3-pyqt6, python3-pyqt6.qtmultimedia, qt6-wayland, libqt6svg6,
 python3-dbus, python3-gi, gir1.2-gtk-3.0, gir1.2-gstreamer-1.0,
 gstreamer1.0-pipewire, gstreamer1.0-plugins-base, gstreamer1.0-plugins-good,
 ffmpeg, xdg-desktop-portal
Recommends: wl-clipboard, gir1.2-gtklayershell-0.1
Homepage: https://github.com/
Description: Region screenshots with annotation and region screen recording
 Skrynszot captures a region of the screen (Wayland/COSMIC via
 xdg-desktop-portal) and opens a quick editor with rectangles, arrows,
 text, highlighter, step counters and pixelation. It can also record a
 screen region and copy or save it as an animated GIF or MP4, ready to
 paste into web editors and chats.
EOF

# Homepage is filled in from REPO_URL if given
REPO_URL="${REPO_URL:-https://github.com/Jswk1/skrynszot}"
if [ -n "$REPO_URL" ]; then
    sed -i "s|^Homepage: .*|Homepage: $REPO_URL|" "$PKG/DEBIAN/control"
else
    sed -i "/^Homepage: /d" "$PKG/DEBIAN/control"
fi

find "$PKG" -type d -exec chmod 755 {} +
dpkg-deb --root-owner-group --build "$PKG" >/dev/null
rm -rf "$PKG"
echo "Built $PKG.deb"
