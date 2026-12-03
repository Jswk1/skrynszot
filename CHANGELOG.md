# Changelog

## 0.1.1 – 2026-12-03

### Changed
- `Esc` in the screenshot editor now copies the image to the clipboard and closes the window.

### Fixed
- Small screenshots opened the editor narrower than its toolbar, hiding the Copy / Save buttons.
  The window is now always wide enough for the whole toolbar.
- A copied screenshot could disappear right after closing the editor (without `wl-clipboard`
  installed): the app quit on a clipboard notification about its own image.

## 0.1.0 – 2026-12-03

First release.

- Region screenshots via the desktop portal (Wayland/COSMIC, GNOME, X11).
- Editor: rectangle, ellipse, arrow, line, pen, highlighter, text, step numbers, pixelate;
  undo/redo, zoom, copy to clipboard, save as PNG/JPEG.
- Region screen recording (ScreenCast portal + PipeWire) with a red frame around the area
  (COSMIC/KDE) and a tray icon to stop.
- Recording result window: preview, copy or save as GIF or MP4; copied clips paste straight
  into web editors and chats.
- `skrynszot setup-shortcuts` / `remove-shortcuts` for Print / Shift+Print on COSMIC and GNOME.
- `.deb` package for Pop!_OS / Ubuntu 24.04+.
