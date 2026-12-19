# Flicker themes

Flicker's look is defined by small **TOML** theme files. Five themes are built in, and you
can add your own without touching any code. Switching themes is instant; no restart needed.

| Built-in theme | Look |
|---|---|
| **Flicker Dark** (default) | Dark gray, warm amber accent |
| **Flicker Light** | Clean light theme, same amber accent |
| **Midnight** | Near-black (OLED friendly), cool blue accent, line icons |
| **Classic** | Silver, square and bevelled, like early-2000s desktop players |
| **High Contrast** | Black and white, yellow highlights, thick borders, cyan focus ring, larger text and controls |

Pick one in **Settings → Themes** (Ctrl+P). Clicking a theme previews it immediately;
**Cancel** goes back. Tick **Follow Windows light/dark mode** to switch automatically between
a light and a dark theme of your choice when Windows changes its mode.

## Making your own theme

1. **Settings → Themes → Create new theme…** copies the fully commented example
   (`flicker/themes/example/theme.toml`) into your themes folder as `my-theme.toml`.
2. Open it in any text editor. Every option is explained inside the file.
3. Click **Reload themes** and select it.

Themes folder:

| OS | Folder |
|---|---|
| Windows | `%APPDATA%\Flicker\themes\` |
| macOS | `~/Library/Application Support/Flicker/themes/` |
| Linux | `~/.config/flicker/themes/` |

A theme is either a single file (`themes/sunset.toml`) or a folder with a `theme.toml`
inside (`themes/sunset/theme.toml`). Use a folder when the theme brings its own icons or
stylesheet file. The file or folder name is the theme's **id** (used by `extends`).

If a theme has a mistake, Flicker skips it and lists the problem in **Settings → Themes**.
A broken theme never stops Flicker from starting.

## Format reference

Every key is optional. Whatever you leave out comes from the theme named in `extends`
(or from Flicker Dark). Colours are `"#RRGGBB"` or `"#RRGGBBAA"`.

### `[theme]`

| Key | Meaning |
|---|---|
| `name` | Name shown in the picker |
| `author`, `description` | Shown under the picker |
| `extends` | Id of a theme to start from, e.g. `"flicker-dark"` or `"midnight"` |
| `dark` | `true` for dark themes (used for the light/dark choices and by plugins) |

### `[colors]`

| Key | Used for |
|---|---|
| `window` | Window and dialog background |
| `surface` | Inputs, lists, menus, buttons |
| `surface_alt` | Hover backgrounds, alternate list rows |
| `text` | Normal text |
| `text_muted` | Secondary text, disabled items, column headers |
| `accent` | Selection, seek progress, focused tab |
| `accent_text` | Text drawn on the accent colour |
| `border` | Frames around inputs, lists and menus |
| `video` | Behind the video (letterbox bars) |
| `seek_groove` | Unplayed part of the seek bar |
| `seek_played` | Played part (default: `accent`) |
| `seek_handle` | Seek bar knob (default: `accent`) |
| `focus` | Keyboard focus outline (default: `accent`) |
| `danger` | Errors and failed jobs |

Keep `text` against `window`/`surface` at a contrast ratio of at least **4.5:1** (the WCAG
minimum for normal text). Flicker's tests check every built-in theme for this; High Contrast
meets 7:1.

### `[font]`

| Key | Meaning |
|---|---|
| `family` | Font name, e.g. `"Segoe UI"`; empty = system default |
| `size` | Size in points (6–30) |

### `[shape]`

| Key | Meaning |
|---|---|
| `radius` | Corner rounding in pixels (0 = square, up to 30) |
| `border_width` | Border thickness in pixels (0–6) |

### `[icons]`

| Key | Meaning |
|---|---|
| `set` | `"rounded"` (filled), `"outline"` (line icons), `"square"` (sharp corners), or the name of a folder next to your `theme.toml` holding your own SVG icons |
| `color` | Icon colour (default: `text`) |
| `size` | Icon size in pixels (12–48) |

**Custom icon packs:** put SVG files named `play.svg`, `pause.svg`, `stop.svg`, `prev.svg`,
`next.svg`, `volume.svg`, `muted.svg`, `playlist.svg`, `fullscreen.svg`,
`fullscreen_exit.svg` and `settings.svg` in a folder (e.g. `themes/sunset/icons/`) and set
`set = "icons"`. Use `viewBox="0 0 24 24"` and write `currentColor` wherever the theme's
icon colour should go. Any icon you don't provide falls back to the rounded set.

### `[controls]`

`layout` lists the control bar buttons from left to right, under the seek bar. Leave an
item out to hide it. For more than one row, or to place the seek bar yourself, use `rows`
instead (top to bottom, up to 3; it wins over `layout`).

Users can override a theme's layout in **View → Customize Controls** (or right-click the
control bar). Their layout is kept when they switch themes, until they click **Reset to
Theme Default**.

| Group | Items |
|---|---|
| Playback | `play` `stop` `prev` `next` `seek-back` `seek-fwd` `frame-prev` `frame-next` `restart` `chapter-prev` `chapter-next` `loop` `shuffle` `ab-loop` `slower` `faster` `speed-menu` `speed` |
| Time | `seekbar` `time` `elapsed` `remaining` |
| Audio and subtitles | `mute` `volume` `audio-track` `subtitles` |
| View | `fullscreen` `mini` `on-top` `playlist` `effects` `screenshot` `rotate` `aspect` |
| Other | `open` `media-info` `settings` |
| Layout (may repeat) | `spacer` (stretchy gap; in compact mode you can drag the window by it), `gap`, `separator` |

Unknown names are ignored, and `layout` always keeps `play`. An icon pack can provide any
of the new buttons' icons too (`seek_back.svg`, `loop.svg`, `loop_one.svg`, `shuffle.svg`,
… — the full list is `ICON_IDS` in `flicker/themes/icons.py`).

```toml
[controls]
layout = ["prev", "play", "next", "time", "spacer", "volume", "fullscreen"]

# or, two rows:
rows = [["elapsed", "seekbar", "remaining"],
        ["play", "separator", "prev", "stop", "next", "spacer", "mute", "volume"]]
```

### `[seekbar]`

| Key | Meaning |
|---|---|
| `height` | Groove thickness in pixels (1–30) |
| `handle` | `"circle"`, `"bar"` or `"none"` |
| `handle_size` | Knob size in pixels (0–40) |

### `[stylesheet]` (advanced)

Extra [Qt stylesheet](https://doc.qt.io/qt-6/stylesheet-reference.html) rules, applied
after Flicker's own:

| Key | Meaning |
|---|---|
| `file` | A `.qss` file next to the theme file |
| `inline` | QSS text right in the theme (use `"""triple quotes"""`) |

Useful object names: `#ControlBar`, `#SeekBar`, `#EmptyState`, `#EmptyHint`,
`#FullscreenBar`, `#SeekPreview`, `#VideoSurface`. The Classic theme uses this for its
bevelled buttons, so it's a good example.

## Example

A complete theme that only changes what it needs:

```toml
[theme]
name = "Forest"
extends = "flicker-dark"

[colors]
accent = "#4CAF7A"
accent_text = "#0B1A12"

[icons]
set = "outline"
```

## For plugin authors

Plugins can add themes at runtime with `ThemeManager.register(theme_id, toml_text)`. The
plugin API (Phase 8) exposes this and documents it in `PLUGINS.md`.
