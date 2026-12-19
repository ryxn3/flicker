<p align="center">
  <img src="assets/logo/flicker.svg" width="112" alt="Flicker logo: an amber play triangle with a flame inside">
</p>

<h1 align="center">Flicker</h1>

<p align="center">A fast, simple media player and media toolbox.<br>
Plays everything. Converts, compresses, trims and tags from the right-click menu.<br>
Everything runs on your computer; nothing is ever uploaded.</p>

---

> **Screenshots:** *(placeholder; add `docs/screenshot-player.png`,
> `docs/screenshot-tools.png` and `docs/screenshot-themes.png` here)*

Flicker feels like VLC: open a file and it plays, with a clean window and no setup. The
depth lives in menus, the right-click menu and Settings: hardware decoding, subtitles,
equalizer, playlists, five themes, plugins, and a full set of local media tools (convert,
compress to a target size, trim, merge, edit tags, strip metadata...).

- [Features](#features)
- [Install](#install)
- [Build from source](#build-from-source) (Windows, Linux, macOS)
- [Keyboard shortcuts](#keyboard-shortcuts)
- [Right-click menu](#right-click-menu-windows)
- [Command line](#command-line)
- [Settings, data and logs](#settings-data-and-logs)
- [Performance](#performance)
- [Project layout](#project-layout) · [Dependencies](#dependencies) · [License](#license)

More: [TOOLS.md](TOOLS.md) (converter, editor, CLI) · [THEMES.md](THEMES.md) ·
[PLUGINS.md](PLUGINS.md) · [SHUTTER.md](SHUTTER.md) (the photo app) ·
[REEL.md](REEL.md) (the timeline video editor)

> **Photos live in Shutter.** Flicker is for video and music. Its sister app
> [Shutter](SHUTTER.md) (installed alongside) is a photo viewer with the photo editor,
> photo info, resize, remove location, AI image upscaling and slideshows.

> **Editing lives in Reel.** [Reel](REEL.md) (installed alongside, Start menu → Reel) is a
> multi-track timeline video editor: media pool, source and timeline viewers, inspector,
> cuts, trims, ripple edits, transitions, titles, colour, and export through the GPU
> encoder. See [Reel](#reel-timeline-video-editor) below.

## Features

**Playback** (libmpv: every common and obscure format, no codec packs)
- Open files, folders (natural sort: ep2 before ep10), playlists (M3U/M3U8/PLS/XSPF),
  network streams (HTTP, HLS, DASH, RTSP, RTMP), drag and drop, command line, "Open with"
- Seek bar with hover time and thumbnail preview; chapter and A-B loop markers
- Frame stepping, speed 0.25×–4× with pitch correction, A-B loop, loop file/playlist, shuffle
- Resume where you left off; remembers volume and window size/position
- Hardware decoding (D3D11/DXVA2, NVDEC, VideoToolbox, VAAPI) with automatic fallback
- Aspect ratio, crop, zoom, pan, rotate, flip, deinterlace, brightness/contrast/
  saturation/gamma/hue, HDR tone-mapping or passthrough, screenshots
- Audio track and output device, audio delay, volume to 200 %, normalization,
  10-band equalizer with presets, cover art or a visualizer for music
- Subtitles: embedded and external (SRT, ASS/SSA, VTT, SUB/IDX, PGS), auto-loaded by name,
  drag-and-drop, delay, size, font, colours, position, secondary subtitle track
- Subtitle tools: **sync subtitles to the audio** (fixes delay and 23.976/25 fps drift
  automatically) and, optionally, **AI subtitles** for any video (whisper.cpp on your PC,
  in its language or translated to English)
- **Cast to TV** (Chromecast and DLNA TVs on your network) and **GIF/WebP clips** from
  the A-B loop or any part of the video
- Optional extras, all off until you turn them on in **Settings → Extras**: live anime
  upscaling while watching (Anime4K), smooth motion, a "Continue from?" prompt, and
  update checks against this repository's releases
- Fullscreen with auto-hiding controls, always on top, mini player, compact borderless
- OSD messages, full keyboard shortcuts (remappable), media keys and Windows media
  controls, single-instance mode

**Flicker Tools** (right-click menu, Tools menu, Flicker Tools window and CLI)
- Convert video, audio and images (MP4, MOV, MKV, WebM, AVI, GIF, MP3, FLAC, Opus, ALAC,
  PNG, JPG, WebP, AVIF, HEIC, ICO...). Remuxes in seconds when the codecs fit; otherwise
  uses the GPU (NVENC, Quick Sync, AMF) with software fallback
- Compress to a size (8, 10, 25, 50 MB or custom), trim (lossless or precise), merge,
  rotate/flip (lossless where possible), normalize loudness (EBU R128), thumbnails,
  frame extraction, rename by metadata
- Edit tags, cover art and chapters losslessly, in batches, with undo
- Photo tools (resize, photo info, remove location, slideshows) are in [Shutter](SHUTTER.md)
- Batch job queue with progress, pause/cancel, notifications and friendly error messages

**Editors and AI** (on your GPU, nothing uploaded; see [TOOLS.md](TOOLS.md))
- **Photo editor:** now part of [Shutter](SHUTTER.md)
- **Video editor:** split/remove parts on a timeline, live colour grading and LUTs,
  crop/rotate, speed, fades, volume, export to MP4/MKV/MOV/WebM with the GPU encoder
- **AI upscaling 2x–16x** for videos (Real-ESRGAN, Real-CUGAN for anime, Anime4K for very
  fast anime), all on the GPU: bigger *and* sharper (photos: Shutter)
- **Rendered motion blur** (RIFE in-between frames blended over a real shutter angle)

**Make it yours:** 5 themes (Flicker Dark/Light, Midnight, Classic, High Contrast) plus
your own TOML themes; Python plugins that run isolated from the player and can add
control-bar buttons, menu items, sidebar panels, windows, shortcuts and settings pages
([PLUGINS.md](PLUGINS.md); building one with an AI assistant:
[PLUGIN_AUTHORING_FOR_AI.md](PLUGIN_AUTHORING_FOR_AI.md)).

**Reel: timeline video editor** <a id="reel-timeline-video-editor"></a>
- Layout like a professional editor: media pool, source viewer, timeline viewer,
  inspector, and a full-width multi-track timeline with a timecode ruler
- Any number of video and audio tracks (hide/mute, solo, lock); thumbnails on video
  clips, waveforms on audio clips
- Select, blade and trim tools; move, trim, ripple trim, slip, split, ripple delete,
  snapping, linked video/audio, insert/overwrite/append from the source viewer with
  In/Out marks, J/K/L shuttle, unlimited undo
- Cross dissolves, dips, wipes and slides; titles with fonts, outlines and boxes;
  per-clip transform, crop, speed, opacity, fades, colour and volume
- The timeline viewer plays the real render (background-rendered chunks), so what you
  see is what you export; export to MP4/MKV/MOV/WebM in the job window
- **Remove silence**: cuts the pauses out of a talking-head recording in one go,
  keeping picture and sound in sync (Undo puts them back)
- Projects saved as JSON (`.reel`). Start it with `Reel.exe`, `Flicker.exe --reel` or
  `python -m reel`. Everything in [REEL.md](REEL.md)

## Install

Download from the [**Releases**](https://github.com/ryxn3/flicker/releases/latest) page:

- **[`Flicker-web-setup.exe`](https://github.com/ryxn3/flicker/releases/latest/download/Flicker-web-setup.exe)**
  (about 30 KB): the easiest to send to someone. It downloads the newest installer
  below from this repository, checks its size and SHA-256 against the release, and
  starts it. Source: [`packaging/websetup/`](packaging/websetup/).
- **`Flicker-x.y.z-setup.exe`**: per-user installer (no admin). Optionally adds the
  right-click menu and "Open with" entries; the uninstaller removes them again, and asks
  whether to keep your settings.
- **`Flicker-x.y.z-windows-portable.zip`**: unzip anywhere and run `Flicker.exe`. Add the
  right-click menu from **Settings → Integration** if you want it.

The programs aren't code-signed yet, so Windows SmartScreen may say it "protected your
PC": click **More info → Run anyway**.

Requires Windows 10 (1809) or 11, 64-bit. Sizes: installer ~240 MB (it includes the AI
upscalers), installed ~650 MB.

**Linux** (64-bit; built by GitHub Actions on Ubuntu 24.04):

- **`flicker_x.y.z_amd64.deb`** for Ubuntu 24.04+, Debian 13+, Mint 22+ and similar:
  `sudo apt install ./flicker_x.y.z_amd64.deb` (pulls in libmpv and FFmpeg). Adds
  Flicker, Shutter and Reel to the app menu.
- **`Flicker-x.y.z-x86_64.AppImage`** for other distributions: `chmod +x` it and run it.
  It carries its own libmpv and FFmpeg.

Then run `flicker --install-menu` once for right-click menus in Files (Nautilus, under
*Scripts*), Dolphin and Nemo (with the AppImage this also adds the app-menu entries).
The GPU AI video tools (upscaling, motion blur, AI subtitles) are Windows-only for now;
Shutter's AI photo tools work on Linux too.

## Build from source

You need **Python 3.12+** (3.13 recommended) and Git.

### Windows

```powershell
git clone <repository-url> flicker; cd flicker
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .[dev]
.\.venv\Scripts\python.exe scripts\setup_deps.py     # downloads libmpv + FFmpeg into vendor\
.\.venv\Scripts\flicker.exe path\to\video.mp4         # or just: .\.venv\Scripts\flicker.exe
```

`setup_deps.py` fetches libmpv from [zhongfly/mpv-winbuild](https://github.com/zhongfly/mpv-winbuild)
and a GPL FFmpeg build from [BtbN/FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds)
using Windows' built-in `curl` and `tar`.

**Optional, for the Windows 11 right-click menu:** install Visual Studio 2022+ with
*Desktop development with C++*, then `native\shell\build.cmd`.

**Release build** (Flicker.exe, portable zip and installer):

```powershell
.\.venv\Scripts\python.exe -m pip install nuitka ordered-set zstandard
.\.venv\Scripts\python.exe scripts\build.py
```

Needs the C++ tools above (Nuitka compiles to native code) and, for the installer,
[Inno Setup 6](https://jrsoftware.org/isinfo.php). Output lands in `build\`. CI does the
same on every push (`.github/workflows/build.yml`).

### Linux

```bash
sudo apt install python3 python3-venv ffmpeg libmpv-dev      # Fedora: ffmpeg mpv-libs
python3 -m venv .venv && .venv/bin/pip install -e .[dev]
.venv/bin/flicker path/to/video.mkv
```

### macOS

```bash
brew install python@3.13 mpv ffmpeg
python3.13 -m venv .venv && .venv/bin/pip install -e .[dev]
.venv/bin/flicker path/to/video.mp4
```

Linux and macOS run the player, tools, themes and plugins. **Linux release build** (on
Ubuntu 24.04, as CI does): `sudo apt install ffmpeg libmpv-dev patchelf`, then
`pip install -e . nuitka ordered-set zstandard` and `python scripts/build_linux.py`
(makes the .deb and the AppImage in `build/`). Linux right-click menus:
`flicker --install-menu`. macOS packaging, MPRIS and Now Playing are still to come.

### Tests

```powershell
.\.venv\Scripts\python.exe -m pytest                     # 263 tests, 1-3 minutes
.\.venv\Scripts\python.exe scripts\smoke_test.py samples\test.mp4   # opens, plays, seeks
```

## Keyboard shortcuts

VLC-like defaults. **Help → Keyboard Shortcuts** lists them all, and **Settings →
Shortcuts** (Ctrl+P) remaps them and warns about keys used twice.

| Key | Action | Key | Action |
|---|---|---|---|
| Space | Play / pause | S | Stop |
| N / P | Next / previous | Ctrl+O / Ctrl+F / Ctrl+N | Open file / folder / URL |
| Left / Right | Seek ∓5 s | Shift+Left / Right | ∓1 s |
| Ctrl+Left / Right | ∓1 min | Ctrl+T | Jump to time |
| Up / Down, wheel | Volume | M | Mute |
| E / Shift+E (or . / ,) | Next / previous frame | [ ] = | Slower / faster / normal speed |
| L | Loop off / file / playlist | Shift+L | A-B loop (A, B, clear) |
| R | Shuffle | Shift+N / Shift+P | Next / previous chapter |
| B | Next audio track | J / K | Audio delay ∓50 ms |
| V / Shift+V | Next subtitle / show-hide | G / H | Subtitle delay ∓50 ms |
| F, double-click | Fullscreen | Esc | Leave fullscreen / mini player |
| Ctrl+M | Mini player | Ctrl+H | Compact (borderless) |
| Ctrl+Shift+T | Always on top | Ctrl+L | Playlist panel |
| Shift+S | Screenshot | Ctrl+Shift+S | Screenshot without subtitles |
| Alt+= / Alt+- / Alt+0 | Zoom in / out / reset | Alt+arrows | Pan |
| A | Cycle aspect ratio | Ctrl+R | Rotate 90° |
| D | Cycle deinterlace | Ctrl+E | Effects (video, equalizer, sync) |
| Ctrl+I | Media info | T | Show time |
| Ctrl+P | Settings | Home | Restart from the beginning |

Mouse: double-click = fullscreen, wheel = volume, right-click = full menu, back/forward
buttons = previous/next. Drop files, folders, playlists or subtitle files onto the window
(Ctrl+drop appends to the playlist).

## Right-click menu (Windows)

Right-click a video or music file → **Flicker** → Play, Convert to ▸, Convert with
options…, Compress…, Trim / Cut…, Edit info…, Remove metadata, Media info, More tools ▸.
Only options that fit the selected file type are shown. Photos get **Shutter**'s menu
instead (see [SHUTTER.md](SHUTTER.md)). Details in [TOOLS.md](TOOLS.md).

```powershell
Flicker.exe --install-menu      # classic menus (Flicker + Shutter), per user, no admin
Flicker.exe --uninstall-menu    # removes every key it created
```

**Settings → Integration** also has:

- **Add to the first page** (Windows 11): registers the signed menu package so "Flicker"
  and "Shutter" show without *Show more options*. The first time, Windows asks once for
  admin approval to trust the signing certificate (development checkouts run
  `scripts\register_modern_menu.ps1`, which does the same).
- **Remove Copilot from the menu:** hides "Ask Copilot" / "Ask M365 Copilot" for your
  account by listing their handlers under
  `HKCU\Software\Microsoft\Windows\CurrentVersion\Shell Extensions\Blocked`. Nothing
  is uninstalled; **Bring it back** removes only the entries Flicker added. Explorer
  picks it up after a restart (Flicker offers to restart it).

How the two menus work:

- **Classic menu** (Windows 10, and Windows 11 → *Show more options*): plain registry keys
  under `HKCU\Software\Classes`. Each media extension gets one small
  `SystemFileAssociations\.ext\shell\Flicker` key whose `ExtendedSubCommandsKey` points at
  a shared menu (`Flicker.Menu.video` / `.audio`; photos use `Shutter.Menu`). Explorer draws it without
  loading any Flicker code, so it appears instantly. Windows caps these cascades at 16
  entries, so the classic menu lists the most used formats and *Convert with options…* has
  the rest. Explorer starts one helper per selected file; the first becomes a server
  (named mutex + named pipe) and the rest hand over their file within milliseconds, so a
  50-file selection becomes one batch.
- **Windows 11 menu:** Explorer only shows `IExplorerCommand` handlers from apps with
  *package identity*. `native/shell/FlickerShell.dll` (C++, ~300 lines) implements the
  handler, and a tiny *sparse* MSIX package gives Flicker that identity while pointing at
  the normal install folder. The DLL reads the menu from `%APPDATA%\Flicker\shellmenu.txt`
  (so presets and plugin tools show up immediately) and launches the helper once with the
  whole selection. The package must be signed by a trusted certificate: release builds sign
  it in CI (see the workflow); for development, `scripts\register_modern_menu.ps1` creates
  and trusts a local certificate (one UAC prompt).

`build\shell\menutest.exe` prints either menu without Explorer:
`menutest.exe build\shell\FlickerShell.dll video.mp4` (modern) or
`menutest.exe --classic video.mp4` (installed classic menu).

## Command line

`Flicker.exe` (or `flicker` from source) is also the command line tool:

```powershell
flicker convert video.mp4 --to mov              # remuxes in seconds when codecs fit
flicker compress video.mp4 --size 25MB          # two-pass, fits the size
flicker tag song.mp3 --artist "Name" --title "Song"
flicker strip-metadata video.mp4
flicker --help                                  # all commands; TOOLS.md has the rest
```

## Settings, data and logs

All in `%APPDATA%\Flicker\` (`~/.config/flicker` on Linux, `~/Library/Application
Support/Flicker` on macOS):

| File | What |
|---|---|
| `settings.json` | All settings, readable JSON. A damaged file is set aside as `settings.broken.json`. |
| `history.json` | Recent files and resume positions |
| `presets.json` | Your conversion presets |
| `themes\`, `plugins\` | Your own themes and plugins |
| `plugin-data\<id>\` | Each plugin's private data |
| `flicker.log`, `plugins.log` | Logs (rotated). `--debug` adds startup timing. |

**Help → About → Copy debug info** puts versions, system details and recent warnings on
the clipboard for bug reports (your user folder is replaced by `~`).

## Performance

Measured on Windows 11 (Ryzen, RTX 5080), running from source (the compiled release
starts faster):

| | |
|---|---|
| Window visible | ~0.55 s |
| Playing (file given on the command line) | ~0.76 s |
| Memory while playing 1080p | ~140 MB private, including video buffers |
| CPU playing 1080p (hardware decoding) | ~5 % of one core |
| CPU paused / stopped | 0.3 % / 0 % of one core |

How: libmpv is mapped on a background thread while Qt builds the window; mpv starts and
opens the file before the window is shown; plugins, media controls and thumbnails start
in the background; conversion, probing, folder scans and tag reads never run on the UI
thread.

## Project layout

```
flicker/
  engine/      player interface + libmpv backend (the UI only uses the interface)
  app/         main window, playlist, dialogs, settings, about, plugin bridge
  tools/       conversion engine, job queue, tags, images, CLI (no Qt)
  toolsui/     Flicker Tools windows (job queue, dialogs, editors)
  shell/       right-click menus, Copilot switch, single-instance IPC, Open with
  themes/      theme engine, built-in themes, icon sets
  plugins/     plugin host, API, sandbox, manifests
  platform/    window styles, Windows media controls
shutter/       Shutter photo app: viewer, settings, photo editor, photo info, photo jobs, CLI
reel/          Reel timeline video editor: model, edit ops, FFmpeg renderer, preview, UI
native/shell/  FlickerShell.dll (Windows 11 menu for Flicker and Shutter, C++)
plugins/       the four example plugins
assets/        logo SVGs and generated icons
packaging/     Nuitka entry point, Inno Setup script
scripts/       setup_deps, build, make_icons, smoke_test, register_modern_menu
tests/         pytest suite
```

## Dependencies

| Dependency | Why |
|---|---|
| PySide6-Essentials (Qt 6) | User interface. "Essentials" avoids ~400 MB of unused Qt add-ons. |
| python-mpv + libmpv | Playback engine (bundled `libmpv-2.dll` on Windows) |
| FFmpeg / ffprobe (bundled GPL build) | Conversion, remux, compression, media info, thumbnails |
| Pillow, pillow-heif | Image conversion (WebP, AVIF, HEIC, ICO...), photo metadata |
| mutagen | Lossless tag and cover-art editing (pure Python) |
| send2trash | "Replace original" moves originals to the Recycle Bin |
| numpy | Subtitle sync, duplicate photos |
| pychromecast | Cast to TV (Chromecast) |
| onnxruntime (DirectML on Windows), opencv-python-headless | Shutter's AI photo tools |
| winrt-Windows.Media(.Playback) + deps (Windows) | Windows media controls and background media keys |
| pytest (dev) | Tests |
| Nuitka, Inno Setup (build) | Compiled Flicker.exe and the installer |

## License

Flicker is free software under the **GNU General Public License v3.0** ([LICENSE](LICENSE)).

Why GPL: Flicker bundles a GPL build of FFmpeg (it includes x264/x265, the best H.264/H.265
encoders) and a libmpv build that includes GPL parts. Distributing them together makes
the whole package GPL. A more permissive license (e.g. MIT) would require LGPL-only builds
of both and giving up x264/x265. Qt/PySide6 (LGPL) and the other libraries are compatible
with this. Bundled third-party components and their licenses:
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
