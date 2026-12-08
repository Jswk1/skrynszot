# Changelog

## 0.1.3 – 2026-12-08

### Fixed
- Multi-monitor: recording could capture the wrong screen (and then the whole screen at the
  wrong size) because the remembered screen choice from a single-monitor setup was reused.
  The choice is now remembered per monitor and checked against the screen you selected on;
  if the wrong screen is shared, Skrynszot asks again and a notification tells you which
  screen to pick in COSMIC's dialog.

## 0.1.2 – 2026-12-03

### Added
- Recording window: play/pause button, seek bar with time, `Space` to play/pause, click the
  video to pause, and "Open in player" to open the MP4 in your default video player.
- If the preview can't play on a system, the window now says so instead of showing a black box.
- Trim recordings: "Set start" (`I`) and "Set end" (`O`) at the current position, "Reset trim".
  The kept part is highlighted on the seek bar and the preview loops inside it. Copy/Save of
  both GIF and MP4 export only the trimmed part (frame-accurate cut).

### Fixed
- Recordings could contain minutes of frozen video and take long to stop: when the screen was
  idle, PipeWire repeated frames with timestamps far in the future and the frame-rate
  conversion filled the gap. Frames are now written on a wall-clock schedule, so the video is
  exactly as long as the recording and stopping is instant.
- Clicking the timeline now jumps to that position (it used to move only one step).
- Setting the trim start/end no longer moves the playhead back to the beginning.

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
