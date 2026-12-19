# Flicker plugins

Plugins add features to Flicker: control-bar buttons, menu items (main menus, the
right-click menu and the circular menu), keyboard shortcuts, settings pages, sidebar
panels, windows and forms, themes, conversion presets and right-click tools. They're
written in **Python** and can react to everything the player does.

> **Building a plugin with an AI assistant (Claude, Codex, ...)?** Point it at
> [PLUGIN_AUTHORING_FOR_AI.md](PLUGIN_AUTHORING_FOR_AI.md): the complete reference
> (every call, event, widget, permission and limit, with a full example and a
> checklist). This page is the overview.

Four example plugins ship with Flicker (in `plugins/`). Read them; they're short and
commented:

| Plugin | Shows how to |
|---|---|
| **Bookmarks** | the plugin UI: control-bar buttons (one with a drop-down), a panel with a list, slider, checkbox, progress bar and buttons, a form, the right-click and circular menus, a shortcut, the clipboard |
| **Sleep Timer** | menu items, a control-bar button whose text changes, a circular-menu slice, a shortcut, a settings page, timers, input dialogs |
| **Auto-skip Intro** | events, seeking, persistent storage, a sidebar panel with buttons and a checkbox kept in sync with the settings |
| **Now Playing Exporter** | a permission (`files`), file and text settings, a file picker, reacting to settings changes |

Turn plugins on in **Settings → Plugins** (Ctrl+P). They're all off by default.

## How plugins run (and why they can't break the player)

All plugins run in a separate **plugin host** process, not in the player. The player and
the host talk over a pipe, so:

- A plugin that **raises an exception** shows an error, and the plugin keeps working.
- A plugin whose callback runs **longer than 5 seconds** is turned off automatically, and
  the host restarts without it. Use `api.background()` for long work.
- If the host process **crashes**, Flicker restarts it and turns off the plugin that was
  running at the time.
- Plugins load **in the background** after the window appears, so they never slow down
  startup.

## Write your first plugin

1. **Make a folder** in your plugins folder:

   | OS | Plugins folder |
   |---|---|
   | Windows | `%APPDATA%\Flicker\plugins\` |
   | macOS | `~/Library/Application Support/Flicker/plugins/` |
   | Linux | `~/.config/flicker/plugins/` |

   **Settings → Plugins → Open plugins folder** takes you there. Create `hello-world/` in it.

2. **Add `plugin.json`:**

   ```json
   {
     "id": "hello-world",
     "name": "Hello World",
     "version": "1.0",
     "author": "You",
     "description": "Says hello when a file starts.",
     "min_flicker_version": "0.1",
     "permissions": [],
     "entry": "main.py"
   }
   ```

3. **Add `main.py`:**

   ```python
   def activate(api):
       def hello(data):
           api.ui.osd(f"Hello! Now playing {data['title']}")

       api.on("file_loaded", hello)
       api.menu.add("say-hi", "Say hi", lambda: api.ui.osd("Hi!"))
   ```

4. In **Settings → Plugins**, click **Reload plugins**, tick **Hello World**, and play a file.
   Your menu item is under **Tools → Plugins → Hello World** (and in the right-click menu).

That's a complete plugin. If something goes wrong, the error and its traceback appear in
**Settings → Plugins → Error details**, and anything you `print()` goes to
`%APPDATA%\Flicker\plugins.log`.

## The manifest (`plugin.json`)

| Field | Required | Meaning |
|---|---|---|
| `id` | yes | Unique id: 2–64 lowercase letters, digits, `.`, `-`, `_`. Use it as the folder name. |
| `name` | yes | Shown to users |
| `version` | yes | Your version, e.g. `1.0` or `1.2.3` |
| `author`, `description`, `homepage` | no | Shown in Settings → Plugins |
| `min_flicker_version` | no | Oldest Flicker it works with (default `0.1`). Newer requirements show "Needs a newer Flicker". |
| `permissions` | no | List from the table below (default: none) |
| `entry` | no | Python file with `activate(api)` (default `main.py`). Must be inside the folder. |
| `icon` | no | A `.svg`, `.png` or `.ico` in the folder, shown in Settings → Plugins |

Your entry file must define `activate(api)`. It may define `deactivate()`, called when
Flicker closes or the plugin is turned off. A plugin folder is a Python package, so you
can split code into files and use relative imports (`from . import helpers`).

## Permissions

Without any permission, a plugin can do everything in the API (including all the UI),
read its own folder, read and write its **data folder** (`api.data_dir`), and use files
and folders the user picks in its `api.ui.choose_file` / `choose_folder` dialogs.
Anything more must be declared:

| Permission | Allows |
|---|---|
| `network` | Internet and local network connections |
| `files` | Reading and writing files anywhere the user can |
| `programs` | Running other programs, and native code (`ctypes`, the registry) |
| `clipboard` | Reading the clipboard (`api.ui.paste()`); writing it with `api.ui.copy()` needs nothing |

Flicker asks the user before turning on a plugin with any of these. A blocked operation
raises `PermissionError` with a message naming the missing permission.

> **Honest note:** the permission checks use Python's audit hooks. They reliably stop
> accidents and make a plugin's intentions visible, but a determined, malicious plugin
> could get around them. Only install plugins you trust, as with any program.

Threads you start yourself with `threading.Thread` run with **no** permissions. Use
`api.background(fn)` instead; it keeps your plugin's permissions.

## API reference

`activate(api)` receives an object with these parts. Callbacks you pass to the API run on
your plugin's own thread, one at a time, so you don't need locks for your own state.
`api.api_version` is `2`. The tables here are a summary; every argument, limit and
widget is in [PLUGIN_AUTHORING_FOR_AI.md](PLUGIN_AUTHORING_FOR_AI.md).

Plugins never get Qt objects: UI is described with plain dicts (a *UI description*),
and the player builds the widgets and sends events back.

### Events: `api.on(event, handler)` / `api.off(event, handler)`

`handler(data)` gets a dict. Most events include the player state (see
`api.player.state()` below).

| Event | When | Extra data |
|---|---|---|
| `app_start` | All plugins are loaded | |
| `app_close` | Flicker is closing (you get ~1.5 s) | |
| `file_loaded` | A file or stream opened | |
| `playback_started` | It started playing | |
| `paused` / `resumed` | | |
| `seek` | The user (or a plugin) jumped | `position` |
| `track_changed` | Audio/subtitle/video track changed | `kind`, `id` |
| `ended` | Reached the end of the file | |
| `stopped` | Playback stopped (nothing loaded) | |
| `position` | Every second while playing (only if you subscribe) | `position`, `duration` |
| `settings_changed` | The user saved your settings page | the new values |

### Player: `api.player`

| Call | Does |
|---|---|
| `play()`, `pause()`, `toggle_pause()`, `stop()` | |
| `next()`, `previous()` | Playlist navigation |
| `seek(seconds, relative=False)` | Jump to a time (or by an offset) |
| `set_speed(1.5)`, `set_volume(80)` | Speed 0.25–4, volume 0–200 |
| `load(paths, append=False)` | Open files/URLs (or add them to the playlist) |
| `select_track("audio" \| "sub" \| "video", id or None)` | |
| `quit()` | Close Flicker |
| `state()` | Dict: `path`, `title`, `artist`, `album`, `position`, `duration`, `paused`, `playing`, `volume`, `speed`, `playlist_count`, `playlist_index`, `tracks` |

### On-screen messages and dialogs: `api.ui`

| Call | Does |
|---|---|
| `osd(text, ms=2000)` | Message over the video (a small toast when nothing plays) |
| `message(title, text)` | Information dialog (doesn't wait) |
| `ask(title, text, buttons=["Yes", "No"])` | Waits; returns the clicked button's text or `None` |
| `input(title, label, default="")` | Waits; returns the text or `None` |
| `form(title, items, ok="OK", cancel="Cancel")` | Waits; a dialog built from a UI description; returns `{id: value}` or `None` |
| `choose_file(title, filter="", save=False)` / `choose_folder(title)` | Waits; returns a path or `None`. Your plugin may use what the user picked, even without `files`. |
| `copy(text)` / `paste()` | Clipboard (`paste` waits and needs the `clipboard` permission) |
| `open_url(url)` | Opens an `http(s)://` or `mailto:` link in the browser |
| `panel(id, title, on_event=None)` | A sidebar tab next to the playlist (below) |
| `window(id, title, on_event=None, width=360)` | A window of its own, same content format |

Waiting for a dialog doesn't count against the 5-second limit.

**Panels and windows:** `panel = api.ui.panel("skips", "Intros", on_event)`, then
`panel.set(items)` to (re)build the content, `panel.update(widget_id, **changes)` to
change one widget (e.g. a progress bar) without rebuilding, `panel.show()` and
`panel.remove()`. Windows (`api.ui.window`) work the same, with `show()` and `close()`.
Widgets: `heading`, `text`, `button`, `checkbox`, `slider`, `number`, `dropdown`, `input`
(single or multi-line), `list` (rows with an optional button), `progress`, `separator`
and `row` (widgets side by side):

```python
[{"type": "heading", "text": "Intro skips"},
 {"type": "text", "id": "status", "text": "Explanations, counts, anything."},
 {"type": "slider", "id": "offset", "label": "Offset", "min": 0, "max": 10, "value": 2},
 {"type": "checkbox", "id": "auto", "label": "Skip automatically", "value": True},
 {"type": "list", "id": "folders", "items": [
     {"id": "a", "text": "Season 1 - 1:30", "button": "Remove"}]},
 {"type": "progress", "id": "scan", "value": None},          # None = busy
 {"type": "separator"},
 {"type": "row", "items": [{"type": "button", "id": "refresh", "label": "Refresh"}]}]
```

`on_event(event)` gets `{"id": ..., "action": ..., "value": ..., "item": ..., "values":
{every input's value}}`. Actions: `click` (button), `change` (checkbox, slider, number,
dropdown, input), `submit` (Enter in an input), `select` / `activate` (double-click) /
`button` (list), and `closed` (the user closed a window). Mistakes in a description
(unknown widget or key, missing `id`, `max` below `min`...) raise `UIError` naming the
widget at fault.

### Menus and shortcuts

| Call | Does |
|---|---|
| `api.menu.add(id, label, callback, menu="tools", checkable=False, checked=False, icon="", radial=False)` | `menu`: `tools` (Tools → Plugins → *your plugin*), `media`, `playback`, `audio`, `video`, `subtitle`, `view`, `help`, or `context` (only the video's right-click menu). The main menus are in the right-click menu too. `radial=True` also adds a slice to the circular right-click menu (when the user turned it on). Checkable items can take `callback(checked)`. |
| `api.menu.update(id, label=, checked=, enabled=, visible=, icon=)`, `set_checked(id, True)`, `remove(id)` | |
| `api.controls.add(id, label, callback, icon="", text="", checkable=False, menu=None)` | A **control-bar button** (left of Settings, or where the user puts "Plugin buttons" in View → Customize Controls). Plain: `callback()`; toggle: `callback(checked)`; with a `menu` of entries: `callback(entry_id)`. `icon` is a built-in icon id or an image in your folder. |
| `api.controls.update(id, ...)` / `api.controls.remove(id)` | Change the text, icon, checked state, menu entries... |
| `api.shortcuts.add(id, "Ctrl+Shift+Z", callback, label="...")` / `remove(id)` | Works while the video has focus too. Listed in Settings → Shortcuts, where the user can change the keys. Keys already used by Flicker are skipped, with a message. |

### Settings page: `api.settings`

```python
api.settings.page([
    {"key": "minutes", "label": "Default time", "type": "number", "default": 30,
     "min": 1, "max": 600, "suffix": " min", "help": "Shown under the field"},
    {"key": "action", "label": "Then", "type": "dropdown", "default": "pause",
     "options": [["Pause", "pause"], ["Stop", "stop"]]},     # or plain ["a", "b"]
    {"key": "warn", "label": "Warn me first", "type": "toggle", "default": True},
    {"key": "file", "label": "Output file", "type": "text", "default": ""},
])
api.settings.get("minutes")      # current value (or the default)
```

Field types: `toggle`, `text`, `number` (with `decimals` for non-integers), `slider`,
`dropdown`, `file` and `folder` (a text field with a Browse button). The page opens from
**Settings → Plugins → Plugin settings** (or `api.settings.open()`). Flicker stores the
values, and `settings_changed` fires when the user saves. `api.settings.set(key, value)`
changes and saves a value from code (e.g. from a panel checkbox).

### Storage, files and threads

| Call | Does |
|---|---|
| `api.storage.get(key, default)`, `.set(key, value)`, `.delete(key)`, `.all()` | Small JSON key/value store, saved right away |
| `api.data_dir` | Your private folder (a `Path`); always writable |
| `api.folder` | Your plugin's folder |
| `api.after(seconds, fn)` | Run `fn` later; returns a timer with `.cancel()` |
| `api.every(seconds, fn)` | Run `fn` repeatedly (on your thread) until `.cancel()` |
| `api.background(fn, *args)` | Long work off your plugin's thread (no 5 s limit; permissions kept) |
| `api.log` | A `logging.Logger` writing to `plugins.log` |
| `api.id`, `api.permissions` | |

### Themes and icon packs: `api.themes`

`api.themes.register("my-theme", "theme.toml")` adds a theme from a TOML file in your
plugin folder (format: [THEMES.md](THEMES.md)). An icon pack is a theme whose `[icons] set`
names a folder of SVGs next to that file.

### Flicker Tools: presets and right-click tools: `api.tools`

```python
api.tools.add_preset("Discord clip", "mp4", {"quality": "smallest", "height": 720},
                     kinds=("video",))

def count_frames(files):           # runs in the plugin host, even without the player
    for f in files:
        ...
    api.ui.osd(f"Done: {len(files)} file(s)")

api.tools.add_action("count", "Count frames", count_frames, kinds=("video",))
```

- **Presets** appear under **Flicker → Convert to** in the right-click menu. `options`
  uses the same names as `flicker convert` (`quality`, `crf`, `height`, `fps`,
  `video_codec`, `audio_bitrate`, …).
- **Tools** appear under **Flicker → More tools** and in the Flicker Tools window. Your
  callback gets the selected files. It may run as long as it needs; `api.ui.osd`
  messages show as notifications.

Register both inside `activate()`. They stay in the right-click menu while your plugin is
on and disappear when it's turned off. Windows' classic menu has room for only a few
extras, so the full list is in the Windows 11 menu and the Flicker Tools window.

## Python modules available to plugins

Plugins run on the Python bundled with Flicker. The installed (compiled) build includes
the standard-library modules plugins commonly need: `json`, `csv`, `datetime`, `random`,
`math`, `hashlib`, `base64`, `uuid`, `re`, `pathlib`, `os`, `io`, `time`, `threading`,
`queue`, `collections`, `itertools`, `functools`, `dataclasses`, `enum`, `typing`,
`urllib.request`, `urllib.parse`, `http.client`, `ssl`, `socket`, `email`,
`xml.etree.ElementTree`, `html`, `sqlite3`, `zipfile`, `gzip`, `shutil`, `glob`,
`tempfile`, `logging`, `struct`, `decimal` and more (the full list is `PLUGIN_STDLIB` in
`scripts/build.py`). Third-party packages aren't available; ship pure-Python code you
need inside your plugin folder and import it relatively (`from . import mylib`).
Running from source, the whole standard library is there.

## Tips

- Keep callbacks short. Anything slow (network, big files) goes in `api.background()`.
- Read the player state when you need it (`api.player.state()`); it's always current.
- Test by turning your plugin off and on (that reloads it) or clicking **Reload plugins**.
- Change one widget with `panel.update()` instead of rebuilding the panel every second.
- Look at `tests/test_plugins_host.py`, `tests/test_plugin_api_v2.py` and
  `tests/test_plugin_bridge.py` for small, complete plugins used in Flicker's own tests.
