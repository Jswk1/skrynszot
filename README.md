<p align="center"><img src="data/skrynszot.svg" width="128" alt="Skrynszot"></p>

# Skrynszot

Region screenshots with quick annotation, and region screen recording to GIF/MP4 — for Pop!_OS and Ubuntu 24.04+.

| Screenshot editor | After recording |
| --- | --- |
| ![Screenshot editor with annotations](docs/editor.png) | ![Recording result with GIF/MP4 copy and save](docs/recording.png) |

## Install

Download the `.deb` from [Releases](../../releases), then:

```sh
sudo apt install ./skrynszot_*_all.deb
skrynszot setup-shortcuts      # Print / Shift+Print (COSMIC or GNOME)
```

Uninstall: `skrynszot remove-shortcuts && sudo apt remove skrynszot`

## Use

| Key | Action |
| --- | --- |
| `Print` | Select a region → editor |
| `Shift+Print` | Start recording a region · press again to stop |

**Editor:** rectangle `R`, ellipse `E`, arrow `A`, line `L`, pen `P`, highlighter `H`,
text `T`, step numbers `N`, pixelate `B`, select/move `V`.
`Ctrl+C` copy · `Ctrl+S` save · `Ctrl+Z` undo · `Esc` copy & close.

**Recording:** a red frame marks the area and a tray icon stops it. Afterwards you can
play it back and trim it (`I` / `O` set start / end), then:
`Ctrl+C` copy GIF · `Ctrl+Shift+C` copy MP4 (paste straight into web editors and chats) ·
`Ctrl+S` / `Ctrl+Shift+S` save MP4 / GIF.

From a terminal: `skrynszot`, `skrynszot --full`, `skrynszot --delay 3`, `skrynszot record`.

## Notes

- Tested on Pop!_OS 24.04 (COSMIC). On Ubuntu (GNOME) the red recording frame
  isn't available, and GNOME may ask permission before each screenshot.
- Ubuntu 22.04 and older are not supported (no PyQt6).

## Build

```sh
./install.sh       # run from source (creates .venv, adds ~/.local/bin/skrynszot)
./build-deb.sh     # builds build/skrynszot_<version>_all.deb
```

See [CHANGELOG.md](CHANGELOG.md) for what changed in each version.

## License

MIT
