# Writing Flicker plugins: a guide for AI coding assistants

This file is written for AI coding assistants (Claude, Codex, Copilot and others) that are
asked to build a plugin for **Flicker**, a media player for Windows. It's meant to be
complete: if you follow it, the plugin should work the first time. People can read it
too. [PLUGINS.md](PLUGINS.md) is the shorter overview.

Read sections 1 to 4 before you write any code. Use section 13 as a checklist before you
hand the plugin over.

**Plugin API version: 2** (`api.api_version`). Version 1 had events, player control,
menus, shortcuts, settings pages, simple panels, dialogs, storage, themes and tools.
Version 2 adds control-bar buttons, the `context` and other menus, circular-menu slices,
menu/button updates, the full widget set for panels, windows, forms, file and folder
pickers, the clipboard, `open_url`, `api.every`, `settings.set/open`, the
`slider`/`file`/`folder` setting types and plugin icons.

---

## 1. What a plugin is (and the rules that follow from it)

- A plugin is a **folder** with a `plugin.json` manifest and **Python** code. Its entry
  file defines `activate(api)`, and may define `deactivate()`.
- All plugins run in a separate **plugin host process**, not in the player. Your code
  never runs in the player and **never gets Qt objects**. You *describe* UI as plain
  Python dicts and lists (which travel as JSON), and the player builds the real widgets
  and sends you events.
- Every API call is a **message** to the player. Calls that change something (OSD, menus,
  panels, seeking) don't wait and return `None`. Calls that ask the user something
  (`ask`, `input`, `form`, `choose_file`, `choose_folder`, `paste`) wait for the answer.
- Each plugin has **one worker thread**. Everything you register (event handlers, menu
  items, buttons, shortcuts, panel events, timers) runs on that thread, **one at a time**.
  Your own state doesn't need locks.
- **5-second rule:** if one callback runs longer than 5 seconds, Flicker turns the plugin
  off and restarts the host without it. Waiting for a dialog doesn't count. Right-click
  tools (`api.tools.add_action`) don't count either. Anything slow goes in
  `api.background(fn)`.
- Plugins load **after** the window appears (about 0.8 s later), so a file may already be
  playing. Flicker replays `file_loaded`/`playback_started` for you after `app_start`.
- If a callback raises an exception, the user sees a short error, the plugin **keeps
  running**, and the traceback shows in **Settings → Plugins → Error details**.

## 2. Language, runtime and what's available

| | |
|---|---|
| Language | Python only. No C extensions, no compiled code, no other languages. |
| Python version | Flicker needs Python **3.12 or newer**. The release build uses the Python it was compiled with (currently **3.13**). Write code that works on 3.12. |
| Standard library (release build) | Only the modules Flicker uses itself plus this list (`PLUGIN_STDLIB` in `scripts/build.py`): `json`, `csv`, `datetime`, `calendar`, `random`, `statistics`, `math`, `hashlib`, `hmac`, `base64`, `uuid`, `secrets`, `string`, `textwrap`, `difflib`, `urllib.request`, `urllib.parse`, `http.client`, `ssl`, `socket`, `email`, `xml.etree.ElementTree`, `html`, `html.parser`, `sqlite3`, `zipfile`, `gzip`, `shutil`, `glob`, `fnmatch`, `tempfile`, `dataclasses`, `enum`, `collections`, `itertools`, `functools`, `typing`, `logging`, `threading`, `queue`, `time`, `re`, `pathlib`, `os`, `io`, `struct`, `copy`, `pprint`, `decimal`, `fractions`. Stay within this list. Other stdlib modules may be missing in the installed app even though they work when Flicker runs from source. |
| Third-party packages | **Not available.** No `pip`, no `requests`, no `numpy`, no `PySide6`/`PyQt` for you. If you need a small pure-Python library, copy it into the plugin folder and import it relatively (`from . import mylib`). |
| Flicker's own modules | Don't import `flicker.*`. That's internal and may change. Use only the `api` object. |
| Encoding | Read and write text with `encoding="utf-8"`. |
| `print()` | Goes to the log file (`plugins.log`), not to a console. |

## 3. Folder layout and `plugin.json`

```
my-plugin/                ← folder name = the plugin id
  plugin.json             ← manifest (required)
  main.py                 ← entry file with activate(api) (required)
  icon.svg                ← optional: shown in Settings → Plugins
  icons/thing.svg         ← optional: images for buttons, menu items, list rows
  helpers.py              ← optional: more modules (from . import helpers)
```

The folder is a Python package (named `flicker_plugin_<id>`), so relative imports work and
two plugins never clash.

```json
{
  "id": "my-plugin",
  "name": "My Plugin",
  "version": "1.0.0",
  "author": "Your name",
  "description": "One or two sentences shown in Settings → Plugins.",
  "homepage": "https://example.com/my-plugin",
  "min_flicker_version": "0.1",
  "permissions": [],
  "entry": "main.py",
  "icon": "icon.svg"
}
```

| Field | Required | Rules |
|---|---|---|
| `id` | yes | 2–64 characters: lowercase letters, digits, `.`, `-`, `_`; must start with a letter or digit. Use the same text as the folder name (otherwise you get a warning). |
| `name` | yes | Non-empty text shown to users |
| `version` | yes | Like `1.0` or `1.2.3` (optionally `-beta.1` / `+build`) |
| `author`, `description`, `homepage` | no | Text |
| `min_flicker_version` | no | Default `0.1`. If the running Flicker is older, the plugin shows as incompatible and doesn't run. |
| `permissions` | no | List of names from section 7. Unknown names make the manifest **invalid**. |
| `entry` | no | Default `main.py`. Must be a `.py` file inside the folder. |
| `icon` | no | A `.svg`, `.png` or `.ico` inside the folder. A missing file is a warning, not an error. |

Other fields are ignored (with a warning). An invalid manifest shows in Settings →
Plugins with the reason, and the plugin doesn't run.

## 4. The entry file

```python
def activate(api):
    """Called once when the plugin starts. Register everything here."""
    api.menu.add("hello", "Say hello", lambda: api.ui.osd("Hello!"))

def deactivate():
    """Optional. Called when Flicker closes or the plugin is turned off (≈1.5 s max)."""
```

- `activate` is a callback like any other: the 5-second rule applies. Don't do network
  or heavy file work in it; start that with `api.background`.
- If `activate` raises, the plugin shows as "error" with your traceback, and nothing it
  registered is kept.
- Contributions (menu items, buttons, panels...) are removed automatically when the
  plugin stops, and registered again when it starts. Don't try to clean them up yourself.

## 5. API reference

Every part of `api`. "Waits" means the call blocks your callback until the user answers;
that time doesn't count against the 5-second rule.

### 5.1 Basics

| Attribute / call | Meaning |
|---|---|
| `api.id` | Your plugin id (`str`) |
| `api.api_version` | `2` in this Flicker. Use `getattr(api, "api_version", 1)` to check. |
| `api.folder` | `pathlib.Path` of your plugin folder (read-only for you) |
| `api.data_dir` | `pathlib.Path` of your private data folder (always readable and writable) |
| `api.permissions` | List of the permissions from your manifest |
| `api.log` | `logging.Logger` writing to `plugins.log` |
| `api.on(event, handler)` | Subscribe; `handler(data: dict)` |
| `api.off(event, handler)` | Unsubscribe |
| `api.after(seconds, fn)` | Run `fn()` once later, on your thread. Returns an object with `.cancel()`. |
| `api.every(seconds, fn)` | Run `fn()` every `seconds` (min 0.2) on your thread until `.cancel()` |
| `api.background(fn, *args)` | Run `fn(*args)` on a new thread with your permissions; not covered by the 5-second rule. Returns the `threading.Thread`. |

### 5.2 Events: `api.on(name, handler)`

`handler(data)` gets a dict. Unless stated otherwise, `data` is the **player state** (5.3),
plus any extra keys.

| Event | When | Extra keys |
|---|---|---|
| `app_start` | All plugins finished `activate` | |
| `app_close` | Flicker is closing (you have ≈1.5 s) | |
| `file_loaded` | A file or stream opened (also replayed at startup) | |
| `playback_started` | It started playing | |
| `paused` / `resumed` | | |
| `seek` | Someone jumped | `position` |
| `track_changed` | Audio/subtitle/video track changed | `kind` (`"audio"`/`"sub"`/`"video"`), `id` |
| `ended` | Reached the end of the file | |
| `stopped` | Playback stopped, nothing loaded | |
| `position` | Once a second while playing, **only if you subscribe to it** | Data is **only** `{"position", "duration"}` |
| `settings_changed` | The **user** saved your settings page | Data is the new settings dict (not the player state) |

Unknown event names raise `ValueError`. Each handler is called separately: one failing
doesn't stop the others.

### 5.3 Player: `api.player`

| Call | Does |
|---|---|
| `play()`, `pause()`, `toggle_pause()`, `stop()` | |
| `next()`, `previous()` | Playlist navigation |
| `seek(seconds, relative=False)` | Jump to a time, or by an offset (`relative=True`) |
| `set_speed(x)` | 0.25–4.0 |
| `set_volume(percent)` | 0–200 |
| `load(paths, append=False)` | Open a path/URL or a list of them (`append=True` adds to the playlist) |
| `select_track(kind, id_or_None)` | `kind`: `"audio"`, `"sub"`, `"video"`. `None` turns subtitles/video off. |
| `quit()` | Close Flicker |
| `state()` | Copy of the player state (doesn't wait; it's kept up to date for you) |

Player state keys: `path` (str, `""` when nothing is loaded), `title`, `artist`, `album`,
`position` (seconds, float), `duration`, `paused` (bool), `playing` (bool), `volume`
(0–200), `speed`, `playlist_count`, `playlist_index` (−1 = none), `tracks` (list of
`{"type", "id", "title", "lang", "selected"}`). `position` in `state()` is refreshed about
once a second while playing.

### 5.4 Messages and dialogs: `api.ui`

| Call | Waits | Returns | Notes |
|---|---|---|---|
| `osd(text, ms=2000)` | no | | Text over the video, or a small toast when nothing plays. `ms` is limited to 500–30000; the text is cut at 300 characters. `notify` is the same function. |
| `message(title, text)` | no | | Information dialog |
| `ask(title, text, buttons=["Yes", "No"])` | yes | clicked button's text, or `None` | Up to 6 buttons |
| `input(title, label, default="")` | yes | text, or `None` if cancelled | |
| `form(title, items, ok="OK", cancel="Cancel", text="")` | yes | `{id: value}` of every input, or `None` | `items` is a UI description (section 6). Buttons aren't allowed in a form. Widgets in a form send no events. |
| `choose_file(title="Choose a file", filter="", save=False, start="")` | yes | path or `None` | `filter` like `"Text files (*.txt);;All files (*)"`. The chosen file becomes **readable** by your plugin (with `save=True`, also **writable**) for the rest of the session, even without the `files` permission. |
| `choose_folder(title="Choose a folder", start="")` | yes | path or `None` | Your plugin may then **read and write inside** that folder for the rest of the session, even without `files`. |
| `copy(text)` | no | | Puts text on the clipboard. No permission needed. |
| `paste()` | yes | clipboard text or `None` | Needs the `clipboard` permission. Without it, raises `PermissionError`. |
| `open_url(url)` | no | | Opens `http://`, `https://` or `mailto:` links in the user's browser. Anything else raises `ValueError`. |
| `panel(id, title, on_event=None)` | no | `Panel` | A sidebar tab (5.8). Calling it again with the same id returns the same object. |
| `window(id, title, on_event=None, width=360, height=0)` | no | `Window` | A window of its own (5.8). `width` 200–1600, `height` 0 (fit the content) to 1200. |

### 5.5 Menus: `api.menu`

```python
api.menu.add(item_id, label, callback, menu="tools", checkable=False, checked=False,
             icon="", radial=False, enabled=True)
api.menu.update(item_id, label=None, checked=None, enabled=None, visible=None, icon=None)
api.menu.set_checked(item_id, checked)
api.menu.remove(item_id)
```

- `item_id`: 1–64 letters, digits, `_`, `.`, `-`. Unique within your plugin. Adding the
  same id again replaces the item.
- `menu`, where the item goes:
  - `"tools"`: **Tools → Plugins → *your plugin name*** (default)
  - `"media"`, `"playback"`, `"audio"`, `"video"`, `"subtitle"`, `"view"`, `"help"`: at the end
    of that main menu, after a separator
  - `"context"`: only in the video's **right-click menu**, near the top (after
    Play/Stop/Previous/Next)
  - The classic right-click menu contains all the main menus, so items in any main menu
    are reachable there too.
- `radial=True`: the item also becomes a **slice of the circular right-click menu**,
  after the 8 built-in slices. The user has to turn that menu on (Settings → General →
  "Circular right-click menu on the video"; it's off by default), so always also put the
  item somewhere else. At most **4** slices per plugin, and **4 for all plugins
  together**. When it's full, your item still works in its menu and you get an error
  message.
- `icon`: see 5.10. It's shown in menus and on the circular-menu slice.
- **Callback arguments:** `callback()` for normal items; for `checkable=True` items the
  player sends the new checked state: write `def cb(checked):` to receive it (or
  `lambda: ...` to ignore it). See 5.11.
- At most **50** menu items per plugin.
- `update` changes only the arguments you pass. Updating an id you haven't added raises
  `ValueError`.

### 5.6 Control-bar buttons: `api.controls`

```python
api.controls.add(button_id, label, callback, *, icon="", text="", checkable=False,
                 checked=False, menu=None, enabled=True)
api.controls.update(button_id, *, label=None, icon=None, text=None, checked=None,
                    enabled=None, visible=None, menu=None)
api.controls.remove(button_id)
```

- Buttons appear in the **"Plugin buttons"** spot of the control bar. By default that's
  just left of the Settings button, or at the end of the last row if the layout has no
  Settings button. Users can move it in **View → Customize Controls** ("Plugin buttons",
  under Other). It's hidden while no plugin has buttons, and in the mini player. In
  fullscreen it goes wherever the control bar goes.
- `label`: the tooltip and accessible name. Flicker adds your plugin's name:
  `"Add bookmark (Bookmarks)"`.
- You need an `icon` (5.10) or a `text` (up to 24 characters, e.g. `"A-B"` or `"23m"`),
  or both (text beside the icon). Neither raises `ValueError`.
- Three kinds:
  - **plain**: `callback()`
  - **toggle**, `checkable=True`: `callback(checked)`. The button shows the pressed
    state by itself; use `update(id, checked=...)` to set it from code.
  - **drop-down**, `menu=[...]`: clicking opens a menu, and `callback(entry_id)` gets the
    id of the entry the user picked. Entries are
    `{"id": "x", "label": "Text", "checkable": False, "checked": False, "enabled": True}`
    (only `id` is required) or `"-"` for a separator. Up to 50 entries, ids unique.
    `update(id, menu=[...])` replaces the entries (for example a list that changes
    with the file).
  - `checkable` and `menu` can't be combined.
- At most **8** buttons per plugin. Ids follow the menu-item rules.

### 5.7 Keyboard shortcuts: `api.shortcuts`

```python
api.shortcuts.add(shortcut_id, keys, callback, label="")
api.shortcuts.remove(shortcut_id)
```

- `keys`: one key sequence or a list, in Qt's text format: `"Ctrl+Shift+K"`, `"Alt+F5"`,
  `"Ctrl+Alt+Shift+F9"`. They work while the video has focus too.
- The shortcut is listed in **Settings → Shortcuts** and **Help → Keyboard Shortcuts**
  as `"<plugin name>: <label>"`, and the user can change its keys there. The user's keys
  win over yours (Flicker saves them in `plugins.shortcuts`).
- Keys Flicker already uses are skipped, and the user sees a message. Flicker uses most
  single letters, arrows, `Space`, `Ctrl+O/F/N/Q/T/Y`, `Ctrl+Shift+U` and more (Help →
  Keyboard Shortcuts lists them). Prefer `Ctrl+Shift+<letter>` or
  `Ctrl+Alt+<letter>`, and say in your description which keys you use.
- At most **20** shortcuts per plugin. `callback()` takes no arguments.

### 5.8 Panels and windows (declarative UI)

```python
panel = api.ui.panel("main", "My tab", on_event)    # sidebar tab next to the playlist
panel.set(items)                  # (re)build the content; the tab appears on the first set
panel.update(widget_id, **props)  # change some properties of one widget
panel.values()                    # last known value of every input (dict)
panel.show()                      # open the sidebar on this tab
panel.remove()                    # remove the tab

win = api.ui.window("tool", "My tool", on_event, width=360, height=0)
win.set(items, show=True)         # (re)build and (by default) open it
win.update(widget_id, **props)
win.values()
win.show()                        # open again after the user closed it
win.close()                       # close it (no "closed" event for this)
```

- `items` is a **UI description** (section 6). `set` validates it and raises `UIError`
  (a `ValueError`) with a message naming the bad widget, e.g.
  ``items[2] (slider 'vol'): max must be greater than min``.
- `update(widget_id, **props)` merges `props` into that widget, validates the result and
  updates only that widget. You can't change `type` or `id` (use `set`). For lists,
  `value=` is the same as `selected=`. Use `update` for frequent changes (progress, a
  status line). Rebuilding with `set` resets scrolling, focus and half-typed text.
- Values the user typed or picked are remembered: a later `update` or `values()` uses
  them.
- Panels are tabs in the sidebar (the playlist's tab bar appears as soon as there's a
  second tab). The sidebar may be hidden; `panel.show()` opens it. In fullscreen or the
  mini player the sidebar stays hidden.
- Windows don't block the player. Their title is `"<your title> - <plugin name>"`.
- Limits: **4** panels and **4** windows per plugin; titles are cut at 40 (tab) and 60
  (window) characters.

**Events.** `on_event(event)` gets:

```python
{"id": "save",                 # the widget's id (None for "closed")
 "action": "click",            # see the table
 "value": ...,                 # change / submit only
 "item": "row-id",             # list events only
 "values": {"vol": 7, ...}}    # every input's current value, always present
```

| Widget | Action | When |
|---|---|---|
| `button` | `click` | clicked |
| `checkbox` | `change` | toggled; `value` = bool |
| `slider` | `change` | released after dragging, or 0.2 s after keyboard/wheel changes; `value` = number |
| `number` | `change` | 0.4 s after the last change; `value` = number |
| `dropdown` | `change` | another option picked; `value` = that option's value |
| `input` | `change` | single line: Enter or leaving the field, if the text changed; multiline: 0.5 s after typing stops. `value` = text |
| `input` (single line) | `submit` | Enter pressed; `value` = text |
| `list` | `select` | the selection changed; `item` = row id (or `None`) |
| `list` | `activate` | a row was double-clicked; `item` = row id |
| `list` | `button` | a row's button was clicked; `item` = row id |
| window | `closed` | the **user** closed the window; `id` = `None` |

Building or updating widgets never sends events, only the user does.

### 5.9 Settings page: `api.settings`

```python
api.settings.page(fields)          # declare the page (once, in activate)
api.settings.get(key, default=None)
api.settings.set(key, value)       # change + save from code (no settings_changed event)
api.settings.values()              # dict of everything
api.settings.open()                # open the page (e.g. from a menu item or button)
```

The page opens from **Settings → Plugins → Plugin settings...** (or `open()`). Flicker
stores the values, passes them to your plugin when it starts, and sends
`settings_changed` when the user clicks OK. Values must be JSON-serializable.

| Field `type` | Keys (besides `key`, `label`, `default`, `help`) | Value |
|---|---|---|
| `toggle` | | bool |
| `text` | `placeholder` | str |
| `number` | `min` (default −1e9), `max` (1e9), `decimals` (0), `suffix` | int, or float with `decimals` |
| `slider` | `min` (0), `max` (100), `step` (1), `decimals` (0), `suffix` | int, or float with `decimals` |
| `dropdown` | `options`: `["a", "b"]`, `[["Label", value], ...]` or `[{"label", "value"}]` | the option's value |
| `file` | `placeholder`, `filter` | str (text field + Browse... save dialog) |
| `folder` | `placeholder` | str (text field + Browse...) |

`key` must be unique and non-empty; `help` shows a hint under the field. Errors raise
`ValueError` in `page()`. A path the user types or picks on the settings page does
**not** grant file access. Writing to it still needs `files` (or use
`api.ui.choose_file`).

### 5.10 Icons

Wherever an `icon` is accepted (buttons, menu items, list rows, panel buttons):

- a **built-in icon id**, drawn in the current theme's colour: `play`, `pause`, `stop`,
  `prev`, `next`, `volume`, `muted`, `playlist`, `fullscreen`, `fullscreen_exit`,
  `settings`, `seek_back`, `seek_fwd`, `frame_prev`, `frame_next`, `restart`,
  `chapter_prev`, `chapter_next`, `loop`, `loop_one`, `shuffle`, `ab_loop`, `slower`,
  `faster`, `audio_track`, `subtitles`, `mini`, `on_top`, `effects`, `screenshot`,
  `rotate`, `aspect`, `open`, `info`
- or a **relative path** to a `.svg`, `.png`, `.ico`, `.jpg` or `.jpeg` file **inside your
  plugin folder** (`"icons/star.svg"`; backslashes become `/`). Absolute paths and `..`
  are rejected. Your files are shown as they are, without theme colours, so use a
  medium grey like `#9aa4b2`, which reads on dark and light themes. Use a 24×24 viewBox
  for SVGs.

### 5.11 How callbacks receive values

The player sends some callbacks a value: checkable menu items and toggle buttons send
`checked`, drop-down buttons send the entry id, and panels/windows send the event dict.
Flicker passes the value **only if your function has a required positional parameter
for it**:

```python
api.menu.add("a", "A", lambda: do())                      # gets nothing
api.menu.add("b", "B", on_b, checkable=True)              # def on_b(checked): ...
api.menu.add("c", "C", lambda m=m: start(m))              # closure default: gets nothing
```

Parameters with a default value never receive it, so the `lambda x=x:` closure idiom is
safe.

### 5.12 Storage: `api.storage`

A small JSON key/value store in `data_dir/storage.json`, saved on every change.

| Call | |
|---|---|
| `get(key, default=None)` | |
| `set(key, value)` | value must be JSON-serializable |
| `delete(key)` | |
| `all()` | copy of everything |

`get` returns the stored object itself. If you change a list or dict you got from it,
call `set` again to save it. For bigger data, write your own files in `api.data_dir`
(`sqlite3` works there too).

### 5.13 Themes: `api.themes`

`api.themes.register(theme_id, "theme.toml")` adds a theme from a TOML file inside your
plugin folder (format: [THEMES.md](THEMES.md)).

### 5.14 Flicker Tools: `api.tools`

```python
api.tools.add_preset(name, to, options=None, kinds=("video",))
api.tools.add_action(action_id, label, callback, kinds=("video", "audio", "image"))
```

- Presets appear under **Flicker → Convert to** in Windows' right-click menu. `options`
  use the names of `flicker convert` (`quality`, `crf`, `height`, `fps`, `video_codec`,
  `audio_bitrate`, ...; see TOOLS.md).
- Actions appear under **Flicker → More tools** and in the Flicker Tools window.
  `callback(files)` gets the selected paths and may run as long as it needs (no 5-second
  rule). It can also run while the **player isn't open**, in a helper that only runs
  your plugin. There, `api.ui.osd` becomes a tray notification, dialogs (`ask`, `input`,
  `form`, pickers) work, and **player-window UI** (menus, buttons, panels, windows,
  shortcuts) is ignored. Reading the selected files needs `files`, unless they're in
  your data folder.
- Register them inside `activate()`. Kinds: `"video"`, `"audio"`, `"image"`.

## 6. The UI description format

A UI description is a **list of widget dicts**. Rules that apply to every widget:

- `type` is required. Unknown types and **unknown keys** raise `UIError`, so typos like
  `"lable"` are caught right away.
- `id`: required for interactive widgets (`button`, `checkbox`, `slider`, `number`,
  `dropdown`, `input`, `list`), optional for the others (give one to anything you want
  to `update` later). 1–64 letters, digits, `_`, `.`, `:`, `-`; **unique within the
  whole description**, rows included.
- Common optional keys: `visible` (bool, default `true`), `enabled` (bool, default
  `true`), `tooltip` (text).
- Booleans must be real `True`/`False`, numbers must be real numbers (not strings).
- Labels and tooltips are cut at 200 characters, text and input values at 5000.
- At most **200 widgets** per description (row children count), lists up to 1000 rows,
  dropdowns up to 200 options.
- Text is always shown as plain text (no HTML).

| `type` | Keys (default) | Value in `values` |
|---|---|---|
| `heading` | `text` ("") | |
| `text` | `text` (""), `muted` (false: greyed), `selectable` (false) | |
| `button` | **`label`**, `icon` (""), `primary` (false: bold) | |
| `checkbox` | `label` (""), `value` (false) | bool |
| `slider` | `label`, `min` (0), `max` (100), `step` (1), `decimals` (0), `value` (= min), `suffix` (""), `show_value` (true) | number |
| `number` | `label`, `min` (0), `max` (1000000), `step` (1), `decimals` (0), `value` (= min), `suffix` | number |
| `dropdown` | `label`, **`options`**, `value` (first option) | option value |
| `input` | `label`, `value` (""), `placeholder`, `multiline` (false), `password` (false) | str |
| `list` | `label`, **`items`**, `height` (160 px, 40–1000), `selected` (None) | selected row id or None |
| `progress` | `label`, `value` (0; `None` = busy, moving bar), `max` (100), `text` ("" = percent) | |
| `separator` | | |
| `row` | **`items`**: widgets side by side (rows can't contain rows) | |

Bold keys are required. More rules:

- `slider`/`number`: `max` must be greater than `min`, and `step` greater than 0. `value`
  is clamped to `[min, max]`. With `decimals: 0` every number must be whole; for
  fractions set `decimals` (1–6), e.g. `{"min": 0, "max": 1, "step": 0.05, "decimals": 2}`.
- `dropdown.options`: `["a", "b"]` (label = value), `[["Label", value], ...]` or
  `[{"label": "Label", "value": value}]`. Values may be text, numbers or bools. `value`
  must be one of them.
- `list.items`: dicts `{"id": ..., "text": ..., "button": "", "icon": ""}`. `id` (text or
  number) is required and unique; `text` defaults to the id; `button` adds a small
  button to the row. Plain strings are allowed too (`"x"` = `{"id": "x", "text": "x"}`).
  If `selected` names a row that no longer exists, nothing is selected.
- `progress.value` is clamped to `[0, max]`.
- `input` can't be both `multiline` and `password`. `password` only hides the text on
  screen.

Example:

```python
panel.set([
    {"type": "heading", "text": "Mixer"},
    {"type": "text", "id": "status", "text": "Idle", "muted": True},
    {"type": "slider", "id": "gain", "label": "Gain", "min": 0, "max": 200, "value": 100,
     "suffix": " %"},
    {"type": "dropdown", "id": "mode", "label": "Mode",
     "options": [["Normal", "n"], ["Night", "night"]], "value": "n"},
    {"type": "checkbox", "id": "auto", "label": "Apply automatically", "value": True},
    {"type": "input", "id": "name", "label": "Preset name", "placeholder": "My preset"},
    {"type": "list", "id": "presets", "items": [{"id": 1, "text": "Loud", "button": "Use"}]},
    {"type": "progress", "id": "job", "value": None, "text": "Working...",
     "visible": False},
    {"type": "separator"},
    {"type": "row", "items": [
        {"type": "button", "id": "save", "label": "Save", "primary": True},
        {"type": "button", "id": "reset", "label": "Reset"}]},
])
panel.update("status", text="Saved")
panel.update("job", visible=True)
```

## 7. Permissions

Without any permission, a plugin can use the whole API, **read** its own folder and the
Python standard library, and **read and write** its data folder (`api.data_dir`), plus
any file or folder the user picks in its `choose_file`/`choose_folder` dialogs. Anything
else must be declared in `plugin.json`. Flicker asks the user to approve every
permission before it turns the plugin on.

| Permission | Allows | Without it |
|---|---|---|
| `network` | Internet and local-network connections (`socket`, `urllib.request`, `http.client`, `ftplib`, `smtplib`, ...) | `PermissionError` |
| `files` | Reading and writing files anywhere the user can | `PermissionError` naming the path |
| `programs` | Running programs (`subprocess`, `os.system`, `os.startfile`, ...), native code (`ctypes`), the registry (`winreg`), `os.kill` | `PermissionError` |
| `clipboard` | Reading the clipboard (`api.ui.paste()`) | `PermissionError` in your plugin; checked again by the player |

- The UI features (buttons, menus, panels, windows, forms, OSD, `copy`, `open_url`)
  need no permission.
- Ask only for what you need. Every permission makes the user less likely to install
  your plugin.
- `PermissionError` messages tell you the missing permission, e.g. `Plugin 'x' tried to
  read C:\... but doesn't have the "files" permission (add it to plugin.json).`
- **Threads:** a thread you start with `threading.Thread` runs with **no** permissions
  and outside your plugin's context. Use `api.background(fn)`: it keeps your
  permissions and reports exceptions. `api.after` and `api.every` callbacks run on your
  plugin thread.
- **Honesty:** file, network and program checks use Python audit hooks inside the host.
  They stop accidents and make intent visible, but determined code could get around
  them. Don't try to: it's against the purpose, and Flicker's users are told to install
  only plugins they trust. The `clipboard` check is also enforced in the player process.

## 8. What is NOT possible

- **No direct Qt / GUI access.** No `PySide6`, no `tkinter`, no windows of your own. Only
  the widgets in section 6 exist. There's no custom drawing, canvas, image widget, web
  view, HTML, colour picker or video overlay beyond `osd`.
- **No access to the player's internals:** no mpv properties or commands, no video
  frames, no audio samples, no playlist editing beyond `load(..., append=True)`, and
  `next`/`previous`.
- **No native code** without `programs`, and no compiled extension modules at all.
- **No third-party packages** (section 2).
- **No long blocking work** on your plugin thread (5-second rule). No `time.sleep()`
  loops; use `api.after`/`api.every`.
- **No network** without `network`; **no files** outside your folders without `files`
  (or a user pick).
- **No keeping UI after the plugin stops.** Everything it added disappears.
- **No more than the limits:** 50 menu items, 8 control-bar buttons, 20 shortcuts,
  4 panels, 4 windows, 4 circular-menu slices (4 for all plugins together), 200 widgets
  per description.
- **No talking to other plugins** through the API (each plugin is separate).
- **No running before the window:** plugins start about 0.8 s after the window appears,
  and can't change startup.
- **No changes to Flicker's own settings, menus or shortcuts.**

## 9. Threading and lifecycle in detail

1. The player starts the host and sends each enabled plugin's spec.
2. On your thread: your entry file is imported, then `activate(api)` runs. Commands you
   send during `activate` (menu items, panels...) take effect right away.
3. `loaded` is reported, then `app_start` reaches you. If a file is already open,
   `file_loaded` (and `playback_started` if it's playing) follow.
4. Events, callbacks and timers are queued and run **one at a time**, in order.
5. When the user opens Settings → Plugins → Plugin settings and clicks OK,
   `api.settings.get` returns the new values **before** `settings_changed` runs.
6. On exit or when the plugin is turned off, `app_close` is sent (exit only), then
   `deactivate()` runs, then the host stops (≈1.5 s in total).
7. **Turning a plugin off or on, or clicking "Reload plugins", restarts the whole host**:
   every plugin's `activate` runs again with fresh state. Keep anything that must
   survive in `api.storage` or `api.settings`.

Crash handling: an exception in a callback is reported and the plugin keeps running. A
callback that runs over 5 s turns the plugin off ("stopped responding"). A plugin that
crashes the host process (`os._exit`, a hard crash) is turned off. The host restarts
itself up to 3 times per session.

`api.background(fn)` threads may call any `api.*` function. They're just messages, and
UI updates from there are fine. Don't touch the same Python objects from a background
thread and your callbacks without a lock, or (simpler) hand results back with
`api.after(0, lambda: use(result))`.

## 10. Testing locally

1. **Where plugins go:** `%APPDATA%\Flicker\plugins\<your-id>\` on Windows
   (`~/Library/Application Support/Flicker/plugins/` on macOS,
   `~/.config/flicker/plugins/` on Linux). **Settings → Plugins → Open plugins folder**
   opens it. A user plugin with the same id as a bundled example replaces it.
2. **Enable:** Settings → Plugins (`Ctrl+P`) → **Reload plugins** → tick your plugin
   (approve permissions if asked). Plugins are off by default.
3. **After editing code:** click **Reload plugins** (or untick and tick the plugin). That
   restarts the host and re-imports your files.
4. **Errors:** the plugin list shows the state (running / error / turned off), and
   **Error details** shows the last traceback. Invalid UI descriptions show the exact
   widget at fault, e.g. ``panel_set: items[3] (slider 'x'): max must be greater than
   min``.
5. **Logs:** `%APPDATA%\Flicker\plugins.log` gets `print()`, `api.log`, warnings and full
   tracebacks. `flicker.log` is the player's own log.
6. **Your data:** `%APPDATA%\Flicker\plugin-data\<your-id>\` (Settings → Plugins → Open
   data folder). Delete it to start fresh. Settings values are in Flicker's
   `settings.json` under `plugins.settings.<id>`.
7. **From source** (developers): `python -m flicker` runs the player with plugins from
   `%APPDATA%\Flicker\plugins` and the bundled `plugins/` folder. Flicker's own tests
   show how to drive a real plugin host without the UI: see `tests/plugin_fixtures.py`
   (`HostProcess`, `make_plugin`), `tests/test_plugin_api_v2.py` and
   `tests/test_plugin_bridge.py` (the whole UI end to end).
8. **Check the circular menu** by turning on Settings → General → "Circular right-click
   menu on the video", and the control bar with View → Customize Controls.

## 11. Common pitfalls

| Pitfall | Do this instead |
|---|---|
| `time.sleep()`, network calls or big file loops in a callback, so the plugin gets turned off | `api.background(fn)`, `api.after`, `api.every` |
| `threading.Thread(...)`, so the thread gets `PermissionError` | `api.background(fn)` |
| Expecting `api.ui.osd(...)` etc. to return something | Only the waiting calls return values |
| Rebuilding a panel with `set` every second (focus and scroll jump, typing is lost) | `panel.update(id, ...)` |
| Missing `id` on a button/slider/..., or the same id twice in one description | Every interactive widget needs a unique `id` |
| `"min": 0, "max": 1, "step": 0.1` without `decimals` | Add `"decimals": 1` |
| A string `"true"` or `"5"` where a bool or number is needed | Real `True`/`5` |
| `def on_toggle(checked=False)` never receiving the state | Make the parameter required: `def on_toggle(checked):` |
| An item only on the circular menu | It's off by default. Also put it in a main or `context` menu. |
| Built-in shortcut keys (`S`, `M`, `Space`, `Ctrl+O`, ...) being skipped | `Ctrl+Shift+<key>`, `Ctrl+Alt+<key>` |
| Mutating `api.storage.get("x")` and expecting it saved | Call `api.storage.set("x", value)` again |
| Absolute or `..` icon paths, or icons outside the folder | `"icons/name.svg"` inside the plugin folder |
| Reading a file path from the user's settings page without `files` | Declare `files`, or use `api.ui.choose_file()` (grants access) |
| Assuming `state()["path"]` is a local file | It can be a URL (`"://"` in it) or `""` |
| Using stdlib modules outside the `PLUGIN_STDLIB` list | They may be missing in the installed app |
| Calling `api.controls.update`/`api.menu.update` on an id you never added | `add` it first (or catch `ValueError`) |
| Doing UI work in `deactivate()` | It's removed automatically; only save data there |
| Heavy work in `activate()` | Register UI, then start the work with `api.background` |

## 12. A complete, annotated example

A "Practice loop" plugin: a toggle button on the control bar, a panel with sliders to
pick a loop range, a drop-down button for the speed, a context-menu item and a
shortcut. No permissions needed.

`practice-loop/plugin.json`:

```json
{
  "id": "practice-loop",
  "name": "Practice Loop",
  "version": "1.0.0",
  "author": "Example",
  "description": "Repeat a part of a song or video to practise it. Use the loop button on the control bar, the Practice tab, or Ctrl+Shift+R.",
  "min_flicker_version": "0.1",
  "permissions": [],
  "entry": "main.py"
}
```

`practice-loop/main.py`:

```python
"""Practice Loop: repeat a range of the current file, optionally slower."""

SPEEDS = (0.5, 0.75, 1.0)


def fmt(seconds):
    seconds = int(seconds or 0)
    return f"{seconds // 60}:{seconds % 60:02d}"


def activate(api):
    # All callbacks run one at a time on this plugin's thread: a dict is enough state.
    loop = {"on": False, "start": 0.0, "end": 10.0}

    # --------------------------------------------------------------- settings page
    api.settings.page([
        {"key": "gap", "label": "Pause before repeating", "type": "slider",
         "min": 0, "max": 3, "step": 0.5, "decimals": 1, "default": 0.5, "suffix": " s"},
    ])

    # --------------------------------------------------------------- behaviour
    def set_on(on):
        loop["on"] = bool(on)
        api.controls.update("loop", checked=loop["on"])     # keep the button in sync
        api.menu.update("toggle", checked=loop["on"])
        panel.update("state", text="Looping" if loop["on"] else "Off")
        if loop["on"]:
            api.player.seek(loop["start"])
            api.player.play()
        api.ui.osd(f"Practice loop {'on' if loop['on'] else 'off'}")

    def on_position(data):                  # once a second while playing
        if loop["on"] and data["position"] >= loop["end"]:
            api.player.pause()
            # Wait the chosen gap without blocking this thread.
            api.after(float(api.settings.get("gap", 0.5)),
                      lambda: (api.player.seek(loop["start"]), api.player.play()))

    def on_file(data):
        duration = float(data.get("duration") or 0)
        loop.update(on=False, start=0.0, end=min(10.0, duration) or 10.0)
        build_panel(duration)
        api.controls.update("loop", checked=False, enabled=duration > 0)

    # --------------------------------------------------------------- control bar
    # Toggle button: callback(checked). Built-in icon id "loop".
    api.controls.add("loop", "Practice loop on/off", set_on, icon="loop",
                     checkable=True, enabled=False)

    # Drop-down button: callback(entry_id).
    api.controls.add("speed", "Practice speed", lambda entry: api.player.set_speed(
        float(entry)), text="1x", menu=[{"id": str(s), "label": f"{s:g}x"} for s in SPEEDS])

    # --------------------------------------------------------------- menus, shortcut
    api.menu.add("toggle", "Practice loop", set_on, menu="playback", checkable=True)
    api.menu.add("here", "Loop from here", lambda: set_start_here(), menu="context",
                 radial=True, icon="loop")
    api.shortcuts.add("toggle", "Ctrl+Shift+R",
                      lambda: set_on(not loop["on"]), label="Practice loop on/off")

    def set_start_here():
        pos = float(api.player.state().get("position", 0))
        loop.update(start=pos, end=pos + 10)
        build_panel(float(api.player.state().get("duration") or 0))
        set_on(True)

    # --------------------------------------------------------------- panel
    def on_panel(event):
        if event["action"] == "change" and event["id"] in ("start", "end"):
            loop[event["id"]] = float(event["value"])
            if loop["end"] <= loop["start"]:             # keep the range sensible
                loop["end"] = loop["start"] + 1
                panel.update("end", value=loop["end"])
            panel.update("range", text=f"{fmt(loop['start'])} - {fmt(loop['end'])}")
        elif event["id"] == "go" and event["action"] == "click":
            set_on(True)
        elif event["id"] == "stop" and event["action"] == "click":
            set_on(False)

    panel = api.ui.panel("practice", "Practice", on_panel)

    def build_panel(duration):
        top = max(1, int(duration))
        panel.set([
            {"type": "heading", "text": "Practice loop"},
            {"type": "text", "id": "state", "text": "Off", "muted": True},
            {"type": "text", "id": "range",
             "text": f"{fmt(loop['start'])} - {fmt(loop['end'])}"},
            {"type": "slider", "id": "start", "label": "From", "min": 0, "max": top,
             "value": min(int(loop["start"]), top), "suffix": " s"},
            {"type": "slider", "id": "end", "label": "To", "min": 0, "max": top,
             "value": min(int(loop["end"]), top), "suffix": " s"},
            {"type": "row", "items": [
                {"type": "button", "id": "go", "label": "Start", "primary": True,
                 "enabled": duration > 0},
                {"type": "button", "id": "stop", "label": "Stop"}]},
        ])

    # --------------------------------------------------------------- events
    api.on("file_loaded", on_file)          # also replayed at startup if a file is open
    api.on("position", on_position)         # subscribing turns the 1 s event on
    api.on("stopped", lambda _d: set_on(False) if loop["on"] else None)
    build_panel(0)
```

What to notice: each widget has a unique `id`; frequent changes use `update`; button,
menu item and panel all share one `set_on`; the toggle button and the checkable menu item
receive `checked` because their callback (`set_on(on)`) has a required parameter; no
callback blocks (`api.after` handles the gap); and the plugin needs no permissions. For
a bigger real example, read `plugins/bookmarks/main.py`, which ships with Flicker.

## 13. Checklist before shipping

- [ ] Folder name equals `id`; `plugin.json` is valid JSON with `id`, `name`, `version`.
- [ ] `permissions` lists exactly what the code needs (and nothing else). Each one is
      explained in `description` or a README.
- [ ] Only stdlib modules from section 2; no third-party imports; no `flicker.*` imports.
- [ ] No callback can run near 5 s: network, disk scans and processing are in
      `api.background`.
- [ ] No `threading.Thread`, no `time.sleep` loops.
- [ ] Every interactive widget has a unique `id`; numbers with fractions use `decimals`;
      bools and numbers are real types.
- [ ] Frequent UI changes use `update`, not `set`.
- [ ] Anything on the circular menu is also in a normal menu.
- [ ] Shortcuts avoid Flicker's keys (check Help → Keyboard Shortcuts) and are named
      with a clear `label`.
- [ ] Icons are relative paths inside the folder (or built-in ids) and read on dark and
      light themes.
- [ ] Works with nothing open (`state()["path"] == ""`), with a stream URL and while
      paused.
- [ ] State that must survive a restart is in `api.storage`/`api.settings`, because
      reloading plugins re-runs `activate`.
- [ ] Turned it off and on in Settings → Plugins: no errors, nothing left behind.
- [ ] `plugins.log` shows no tracebacks after normal use.
- [ ] Stayed within the limits (50 menu items, 8 buttons, 20 shortcuts, 4 panels,
      4 windows, 4 circular slices, 200 widgets).
