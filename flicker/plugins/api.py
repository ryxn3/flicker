"""The ``api`` object every plugin's ``activate(api)`` receives. Runs inside the plugin host.

Everything here is non-blocking for the player: calls become messages to the player
process. Callbacks you pass (for events, menu items, buttons, shortcuts, panels, timers)
run on your plugin's own worker thread, one at a time. Keep them short (< 5 s) - the
watchdog disables plugins that hang. Use ``api.background(fn)`` for long work.

Plugins never get Qt objects: UI is described with plain dicts (see ui_schema.py) and
the player sends events back.

Full reference: PLUGIN_AUTHORING_FOR_AI.md (complete) and PLUGINS.md (overview).
"""
from __future__ import annotations

import itertools
import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any, Callable

from flicker.plugins import ui_schema
from flicker.plugins.ui_schema import UIError

API_VERSION = 2               # 1: Flicker 0.1 first plugin API; 2: + controls, views, forms
EVENTS = ("app_start", "app_close", "file_loaded", "playback_started", "paused", "resumed",
          "ended", "stopped", "seek", "track_changed", "position", "settings_changed")
MENUS = ("tools", "media", "playback", "audio", "video", "subtitle", "view", "help",
         "context")
FIELD_TYPES = ("toggle", "text", "number", "dropdown", "slider", "file", "folder")
LIMITS = {"menu_items": 50, "controls": 8, "shortcuts": 20, "panels": 4, "windows": 4,
          "radial": 4}
_ITEM_ID = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_cb_ids = itertools.count(1)


def _check_id(kind: str, value: Any) -> str:
    if not isinstance(value, str) or not _ITEM_ID.match(value):
        raise ValueError(f"{kind} id must be 1-64 letters, digits, '_', '.' or '-' "
                         f"(got {value!r})")
    return value


class _Host:
    """What the API needs from the host (set by host.py)."""
    send: Callable[[dict], None]
    request: Callable[[str, str, dict], Any]
    callbacks: dict[int, tuple[str, Callable]]
    state: dict
    actions: dict[tuple[str, str], Callable]

    def enqueue(self, plugin_id: str, fn: Callable, *args, label: str = "") -> None: ...
    def spawn(self, plugin_id: str, fn: Callable, *args) -> threading.Thread: ...
    def grant(self, plugin_id: str, path: str, write: bool, tree: bool) -> None: ...


class Player:
    def __init__(self, api: "PluginAPI") -> None:
        self._api = api

    def _cmd(self, name: str, **args) -> None:
        self._api._send("cmd", name=name, args=args)

    def play(self) -> None: self._cmd("play")
    def pause(self) -> None: self._cmd("pause")
    def toggle_pause(self) -> None: self._cmd("toggle")
    def stop(self) -> None: self._cmd("stop")
    def next(self) -> None: self._cmd("next")
    def previous(self) -> None: self._cmd("previous")

    def seek(self, seconds: float, relative: bool = False) -> None:
        self._cmd("seek", seconds=float(seconds), relative=bool(relative))

    def set_speed(self, speed: float) -> None: self._cmd("speed", value=float(speed))
    def set_volume(self, percent: float) -> None: self._cmd("volume", value=float(percent))

    def load(self, paths: list[str] | str, append: bool = False) -> None:
        paths = [paths] if isinstance(paths, str) else list(paths)
        self._cmd("load", paths=[str(p) for p in paths], append=bool(append))

    def select_track(self, kind: str, track_id: int | None) -> None:
        self._cmd("track", kind=kind, id=track_id)

    def quit(self) -> None: self._cmd("quit")

    def state(self) -> dict:
        """Snapshot: path, title, artist, album, position, duration, paused, volume, speed,
        playing (bool), tracks, playlist_count, playlist_index."""
        return json.loads(json.dumps(self._api._host.state))   # deep copy


class Menu:
    """Menu items in the main menus and the video's right-click menu."""

    def __init__(self, api: "PluginAPI") -> None:
        self._api = api
        self._ids: set[str] = set()
        self._radial = 0

    def add(self, item_id: str, label: str, callback: Callable[..., None],
            menu: str = "tools", checkable: bool = False, checked: bool = False,
            icon: str = "", radial: bool = False, enabled: bool = True) -> None:
        """Add a menu item.

        ``menu``: tools (Tools > Plugins > your plugin), media, playback, audio, video,
        subtitle, view, help, or context (only in the video's right-click menu). Items in
        the main menus are in the right-click menu too, because it contains them.
        ``radial=True`` also puts the item on the circular right-click menu (if the user
        turned that on). ``callback()`` - or ``callback(checked)`` for checkable items.
        """
        _check_id("menu item", item_id)
        if menu not in MENUS:
            raise ValueError(f"menu must be one of {', '.join(MENUS)}")
        if item_id not in self._ids and len(self._ids) >= LIMITS["menu_items"]:
            raise ValueError(f"a plugin can add at most {LIMITS['menu_items']} menu items")
        if radial and item_id not in self._ids:
            if self._radial >= LIMITS["radial"]:
                raise ValueError(f"at most {LIMITS['radial']} circular-menu slices per plugin")
            self._radial += 1
        self._ids.add(item_id)
        self._api._send("cmd", name="menu_add", args={
            "id": item_id, "label": str(label)[:ui_schema.MAX_LABEL], "menu": menu,
            "checkable": bool(checkable), "checked": bool(checked),
            "icon": ui_schema.check_icon(icon), "radial": bool(radial),
            "enabled": bool(enabled), "cb": self._api._callback(callback)})

    def update(self, item_id: str, *, label: str | None = None, checked: bool | None = None,
               enabled: bool | None = None, visible: bool | None = None,
               icon: str | None = None) -> None:
        """Change an item you added. Only the arguments you pass change."""
        props = {k: v for k, v in (("label", label), ("checked", checked),
                                   ("enabled", enabled), ("visible", visible)) if v is not None}
        if icon is not None:
            props["icon"] = ui_schema.check_icon(icon)
        if item_id not in self._ids:
            raise ValueError(f"no menu item {item_id!r} (add it first)")
        self._api._send("cmd", name="menu_update", args={"id": item_id, **props})

    def set_checked(self, item_id: str, checked: bool) -> None:
        self._api._send("cmd", name="menu_check", args={"id": item_id, "checked": checked})

    def remove(self, item_id: str) -> None:
        self._ids.discard(item_id)
        self._api._send("cmd", name="menu_remove", args={"id": item_id})


class Controls:
    """Buttons on the player's control bar (next to Settings, or wherever the user puts
    "Plugin buttons" in View > Customize Controls)."""

    def __init__(self, api: "PluginAPI") -> None:
        self._api = api
        self._ids: set[str] = set()

    def add(self, button_id: str, label: str, callback: Callable[..., None], *,
            icon: str = "", text: str = "", checkable: bool = False, checked: bool = False,
            menu: list | None = None, enabled: bool = True) -> None:
        """Add (or replace) a button. ``label`` is its tooltip and accessible name.
        ``icon``: a built-in icon id or an image file in your plugin folder; ``text``:
        short text shown instead of/next to the icon (at least one of them is needed).

        Callback arguments: ``callback()`` for a plain button, ``callback(checked)`` for
        ``checkable=True``, ``callback(entry_id)`` when ``menu`` is given (the button then
        opens a drop-down; entries are {"id", "label", "checkable", "checked", "enabled"}
        or "-" for a separator)."""
        _check_id("button", button_id)
        icon = ui_schema.check_icon(icon)
        text = str(text or "")[:24]
        if not icon and not text:
            raise ValueError("a control-bar button needs an icon or a text")
        if checkable and menu:
            raise ValueError("a button can be checkable or have a menu, not both")
        if button_id not in self._ids and len(self._ids) >= LIMITS["controls"]:
            raise ValueError(f"a plugin can add at most {LIMITS['controls']} buttons")
        self._ids.add(button_id)
        self._api._send("cmd", name="control_add", args={
            "id": button_id, "label": str(label)[:ui_schema.MAX_LABEL], "icon": icon,
            "text": text, "checkable": bool(checkable), "checked": bool(checked),
            "menu": ui_schema.menu_entries(menu) if menu else [], "enabled": bool(enabled),
            "cb": self._api._callback(callback)})

    def update(self, button_id: str, *, label: str | None = None, icon: str | None = None,
               text: str | None = None, checked: bool | None = None,
               enabled: bool | None = None, visible: bool | None = None,
               menu: list | None = None) -> None:
        """Change a button you added. Only the arguments you pass change."""
        if button_id not in self._ids:
            raise ValueError(f"no button {button_id!r} (add it first)")
        props: dict[str, Any] = {k: v for k, v in (
            ("label", label), ("checked", checked), ("enabled", enabled),
            ("visible", visible)) if v is not None}
        if icon is not None:
            props["icon"] = ui_schema.check_icon(icon)
        if text is not None:
            props["text"] = str(text)[:24]
        if menu is not None:
            props["menu"] = ui_schema.menu_entries(menu)
        self._api._send("cmd", name="control_update", args={"id": button_id, **props})

    def remove(self, button_id: str) -> None:
        self._ids.discard(button_id)
        self._api._send("cmd", name="control_remove", args={"id": button_id})


class Shortcuts:
    def __init__(self, api: "PluginAPI") -> None:
        self._api = api
        self._ids: set[str] = set()

    def add(self, shortcut_id: str, keys: str | list[str], callback: Callable[[], None],
            label: str = "") -> None:
        """e.g. add("skip", "Ctrl+Shift+K", fn, label="Skip intro"). Listed (and the user
        can change the keys) in Settings > Shortcuts as "<plugin name>: <label>"."""
        _check_id("shortcut", shortcut_id)
        keys = [keys] if isinstance(keys, str) else list(keys)
        if not all(isinstance(k, str) and k for k in keys):
            raise ValueError("keys must be text like \"Ctrl+Shift+K\"")
        if shortcut_id not in self._ids and len(self._ids) >= LIMITS["shortcuts"]:
            raise ValueError(f"a plugin can add at most {LIMITS['shortcuts']} shortcuts")
        self._ids.add(shortcut_id)
        self._api._send("cmd", name="shortcut_add", args={
            "id": shortcut_id, "keys": keys, "label": str(label or shortcut_id)[:80],
            "cb": self._api._callback(callback)})

    def remove(self, shortcut_id: str) -> None:
        self._ids.discard(shortcut_id)
        self._api._send("cmd", name="shortcut_remove", args={"id": shortcut_id})


class Settings:
    """A settings page in Settings > Plugins > Plugin settings, with simple fields.

    page([{"key": "minutes", "label": "Default time", "type": "number", "default": 30,
           "min": 1, "max": 600, "suffix": " min"},
          {"key": "action", "label": "Then", "type": "dropdown",
           "options": ["pause", "stop"], "default": "pause"},
          {"key": "warn", "label": "Warn 1 minute before", "type": "toggle",
           "default": True},
          {"key": "file", "label": "Output file", "type": "file", "default": ""}])
    """

    def __init__(self, api: "PluginAPI", values: dict) -> None:
        self._api = api
        self._values = dict(values)
        self._fields: list[dict] = []

    def page(self, fields: list[dict]) -> None:
        clean, keys = [], set()
        for i, f in enumerate(fields):
            if not isinstance(f, dict):
                raise ValueError(f"settings field {i} must be a dict")
            if f.get("type") not in FIELD_TYPES:
                raise ValueError(f"field type must be one of {', '.join(FIELD_TYPES)} "
                                 f"(field {i}: {f.get('type')!r})")
            key = f.get("key")
            if not isinstance(key, str) or not key:
                raise ValueError(f"every field needs a 'key' (field {i})")
            if key in keys:
                raise ValueError(f"settings key {key!r} is used twice")
            keys.add(key)
            f = dict(f)
            if f["type"] == "dropdown":
                f["options"] = ui_schema.options(f.get("options"), f"field {key!r} options")
            if f["type"] in ("number", "slider"):
                lo, hi = f.get("min", 0 if f["type"] == "slider" else -1e9), \
                    f.get("max", 100 if f["type"] == "slider" else 1e9)
                if not (isinstance(lo, (int, float)) and isinstance(hi, (int, float))
                        and hi > lo):
                    raise ValueError(f"field {key!r}: max must be a number above min")
            clean.append(f)
            self._values.setdefault(key, f.get("default"))
        self._fields = clean
        self._api._send("cmd", name="settings_page", args={"fields": clean})

    def get(self, key: str, default: Any = None) -> Any:
        v = self._values.get(key)
        if v is None:
            v = next((f.get("default") for f in self._fields if f["key"] == key), default)
        return default if v is None else v

    def set(self, key: str, value: Any) -> None:
        """Change and save one of your settings (e.g. from a panel). Doesn't fire
        settings_changed (that's for changes the user makes)."""
        json.dumps(value)                       # must be JSON-serializable
        self._values[key] = value
        self._api._send("cmd", name="settings_set", args={"values": {key: value}})

    def values(self) -> dict:
        return dict(self._values)

    def open(self) -> None:
        """Open your settings page (e.g. from a menu item or button)."""
        if not self._fields:
            raise ValueError("call api.settings.page([...]) first")
        self._api._send("cmd", name="settings_open", args={})

    def _update(self, values: dict) -> None:
        self._values.update(values)


class Storage:
    """Small persistent key/value store (JSON in the plugin's data folder)."""

    def __init__(self, folder: Path) -> None:
        self._file = folder / "storage.json"
        self._lock = threading.Lock()
        try:
            self._data = json.loads(self._file.read_text("utf-8"))
        except (OSError, ValueError):
            self._data = {}

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self._data[key] = value
            self._save()

    def delete(self, key: str) -> None:
        with self._lock:
            if self._data.pop(key, None) is not None:
                self._save()

    def all(self) -> dict:
        return dict(self._data)

    def _save(self) -> None:
        tmp = self._file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False), "utf-8")
        os.replace(tmp, self._file)


class View:
    """Shared by panels (sidebar tabs) and windows: content is a UI description (a list
    of widget dicts, see PLUGIN_AUTHORING_FOR_AI.md), events go to ``on_event(event)``:

        {"id": widget id, "action": "click" | "change" | "submit" | "select" |
         "activate" | "button" | "closed", "value": new value (for change/submit),
         "item": list row id (list events), "values": {id: value of every input}}
    """
    _kind = "view"

    def __init__(self, api: "PluginAPI", view_id: str, title: str,
                 on_event: Callable[[dict], None] | None) -> None:
        _check_id(self._kind, view_id)
        self._api, self.id, self.title = api, view_id, str(title)[:60]
        self._items: list[dict] = []
        self._values: dict = {}
        self._on_event = on_event
        self._cb = api._callback(self._event)

    def _event(self, event: dict) -> None:
        if isinstance(event, dict):
            vals = event.get("values")
            if isinstance(vals, dict):
                self._values.update(vals)
                self._items = _sync_values(self._items, vals)
        if self._on_event:
            self._on_event(event)

    def set(self, items: list[dict]) -> None:
        """Replace the whole content (validated; raises UIError if something's wrong)."""
        self._items = ui_schema.validate(items)
        self._values = ui_schema.values(self._items)
        self._send_set()

    def update(self, widget_id: str, **props) -> None:
        """Change some properties of one widget without rebuilding the rest, e.g.
        update("progress", value=40, text="40%") or update("status", text="Done")."""
        self._items, spec = ui_schema.apply_update(self._items, widget_id, props)
        if spec["type"] in ui_schema.VALUED:
            self._values[widget_id] = ui_schema.value_of(spec)
        self._api._send("cmd", name=f"{self._kind}_update", args={
            "id": self.id, "widget": widget_id, "spec": spec})

    def values(self) -> dict:
        """Last known value of every input (updated with each event)."""
        return dict(self._values)

    def _send_set(self, **extra) -> None:
        self._api._send("cmd", name=f"{self._kind}_set", args={
            "id": self.id, "title": self.title, "items": self._items, "cb": self._cb,
            **extra})


def _sync_values(items: list[dict], vals: dict) -> list[dict]:
    """Remember what the user typed/picked, so a later update() keeps it."""
    out = []
    for w in items:
        w = dict(w)
        if w.get("type") == "row":
            w["items"] = _sync_values(w["items"], vals)
        elif w.get("id") in vals and w["type"] in ui_schema.VALUED:
            w["selected" if w["type"] == "list" else "value"] = vals[w["id"]]
        out.append(w)
    return out


class Panel(View):
    """A sidebar tab next to the playlist."""
    _kind = "panel"

    def show(self) -> None:
        """Open the sidebar on this tab."""
        self._api._send("cmd", name="panel_show", args={"id": self.id})

    def remove(self) -> None:
        self._api._send("cmd", name="panel_remove", args={"id": self.id})


class Window(View):
    """A small window of its own (not modal: the player keeps working). Closing it sends
    {"action": "closed"}; set()/show() opens it again."""
    _kind = "window"

    def __init__(self, api, view_id, title, on_event, width: int, height: int) -> None:
        super().__init__(api, view_id, title, on_event)
        self.width, self.height = width, height

    def set(self, items: list[dict], show: bool = True) -> None:
        self._items = ui_schema.validate(items)
        self._values = ui_schema.values(self._items)
        self._send_set(width=self.width, height=self.height, show=bool(show))

    def show(self) -> None:
        self._send_set(width=self.width, height=self.height, show=True)

    def close(self) -> None:
        self._api._send("cmd", name="window_close", args={"id": self.id})


class UI:
    def __init__(self, api: "PluginAPI") -> None:
        self._api = api
        self._views: dict[tuple[str, str], View] = {}

    def osd(self, text: str, ms: int = 2000) -> None:
        """Message over the video (or a short toast when nothing is playing)."""
        self._api._send("cmd", name="osd", args={"text": str(text),
                                                 "ms": max(500, min(int(ms), 30000))})

    notify = osd

    def message(self, title: str, text: str) -> None:
        """Information dialog (doesn't wait)."""
        self._api._send("cmd", name="message", args={"title": str(title), "text": str(text)})

    def ask(self, title: str, text: str, buttons: list[str] | None = None) -> str | None:
        """Show a question and wait for the answer (the button's text, or None)."""
        return self._api._request("ask", {"title": title, "text": text,
                                          "buttons": buttons or ["Yes", "No"]})

    def input(self, title: str, label: str, default: str = "") -> str | None:
        """Ask for a line of text; None if cancelled."""
        return self._api._request("input", {"title": title, "label": label,
                                            "default": default})

    def form(self, title: str, items: list[dict], ok: str = "OK", cancel: str = "Cancel",
             text: str = "") -> dict | None:
        """A dialog built from a UI description; waits. Returns {id: value} of its inputs
        when the user clicks ``ok``, None when cancelled. Widgets in a form send no
        events (buttons in a form are not allowed)."""
        clean = ui_schema.validate(items)
        if any(w["type"] == "button" for w in ui_schema.walk(clean)):
            raise UIError("forms can't contain buttons (use ok/cancel, or a window)")
        result = self._api._request("form", {"title": str(title), "text": str(text),
                                             "items": clean, "ok": str(ok),
                                             "cancel": str(cancel)})
        return result if isinstance(result, dict) else None

    def choose_file(self, title: str = "Choose a file", filter: str = "",
                    save: bool = False, start: str = "") -> str | None:
        """File dialog; waits. ``filter`` like "Text files (*.txt);;All files (*)".
        The chosen file becomes readable (and, with save=True, writable) by your plugin
        for the rest of the session, even without the "files" permission."""
        path = self._api._request("choose_file", {"title": str(title), "filter": str(filter),
                                                  "save": bool(save), "start": str(start)})
        if isinstance(path, str) and path:
            self._api._host.grant(self._api.id, path, write=bool(save), tree=False)
            return path
        return None

    def choose_folder(self, title: str = "Choose a folder", start: str = "") -> str | None:
        """Folder dialog; waits. Your plugin may then read and write inside that folder
        for the rest of the session, even without the "files" permission."""
        path = self._api._request("choose_folder", {"title": str(title), "start": str(start)})
        if isinstance(path, str) and path:
            self._api._host.grant(self._api.id, path, write=True, tree=True)
            return path
        return None

    def copy(self, text: str) -> None:
        """Put text on the clipboard (no permission needed)."""
        self._api._send("cmd", name="clipboard_set", args={"text": str(text)[:100_000]})

    def paste(self) -> str | None:
        """The clipboard's text (needs the "clipboard" permission); waits."""
        if "clipboard" not in self._api.permissions:
            raise PermissionError(f"Plugin '{self._api.id}' tried to read the clipboard but "
                                  "doesn't have the \"clipboard\" permission (add it to "
                                  "plugin.json).")
        v = self._api._request("paste", {})
        return v if isinstance(v, str) else None

    def open_url(self, url: str) -> None:
        """Open a web page (http/https) or mail link in the user's browser."""
        if not isinstance(url, str) or not re.match(r"^(https?://|mailto:)", url, re.I):
            raise ValueError("open_url only opens http://, https:// and mailto: links")
        self._api._send("cmd", name="open_url", args={"url": url[:2000]})

    def panel(self, panel_id: str, title: str,
              on_event: Callable[[dict], None] | None = None) -> Panel:
        """A sidebar tab. Call .set(items) to fill it (until then it isn't shown)."""
        return self._view(Panel, panel_id, title, on_event)

    def window(self, window_id: str, title: str,
               on_event: Callable[[dict], None] | None = None,
               width: int = 360, height: int = 0) -> Window:
        """A window of its own. Call .set(items) to fill and open it."""
        w = self._view(Window, window_id, title, on_event,
                       width=max(200, min(int(width), 1600)),
                       height=max(0, min(int(height), 1200)))
        return w

    def _view(self, cls, view_id, title, on_event, **kw) -> View:
        key = (cls._kind, view_id)
        if key in self._views:
            return self._views[key]
        if sum(1 for k in self._views if k[0] == cls._kind) >= LIMITS[cls._kind + "s"]:
            raise ValueError(f"a plugin can have at most {LIMITS[cls._kind + 's']} "
                             f"{cls._kind}s")
        v = cls(self._api, view_id, title, on_event, **kw)
        self._views[key] = v
        return v


class Themes:
    def __init__(self, api: "PluginAPI") -> None:
        self._api = api

    def register(self, theme_id: str, toml_file: str) -> None:
        """Add a theme (a TOML file inside the plugin folder; custom icon folders next to
        it work as in THEMES.md)."""
        path = (self._api.folder / toml_file).resolve()
        if self._api.folder.resolve() not in path.parents:
            raise ValueError("the theme file must be inside the plugin folder")
        self._api._send("cmd", name="theme_register", args={
            "id": theme_id, "text": path.read_text("utf-8"), "folder": str(path.parent)})


class Tools:
    """Contribute to Flicker Tools (and the right-click menu)."""

    def __init__(self, api: "PluginAPI") -> None:
        self._api = api

    def add_preset(self, name: str, to: str, options: dict | None = None,
                   kinds: tuple[str, ...] = ("video",)) -> None:
        """A conversion preset in "Convert to", e.g. add_preset("Discord clip", "mp4",
        {"quality": "smallest", "height": 720})."""
        self._api._presets.append({"name": name, "to": to, "options": options or {},
                                   "kinds": list(kinds)})

    def add_action(self, action_id: str, label: str, callback: Callable[[list[str]], None],
                   kinds: tuple[str, ...] = ("video", "audio", "image")) -> None:
        """A right-click tool under Flicker > More tools. ``callback(files)`` runs in the
        plugin host (also when the player isn't open)."""
        self._api._actions.append({"id": action_id, "label": label, "kinds": list(kinds)})
        self._api._host.actions[(self._api.id, action_id)] = callback


class Timer:
    def __init__(self, timer: threading.Timer) -> None:
        self._t = timer

    def cancel(self) -> None:
        self._t.cancel()


class PluginAPI:
    api_version = API_VERSION

    def __init__(self, host: _Host, plugin_id: str, folder: Path, data_dir: Path,
                 settings: dict, permissions: list[str]) -> None:
        self._host = host
        self.id = plugin_id
        self.folder = folder
        self.data_dir = data_dir
        self.permissions = list(permissions)
        self.log = logging.getLogger(f"plugin.{plugin_id}")
        self._handlers: dict[str, list[Callable]] = {}
        self._presets: list[dict] = []
        self._actions: list[dict] = []
        self.player = Player(self)
        self.menu = Menu(self)
        self.controls = Controls(self)
        self.shortcuts = Shortcuts(self)
        self.settings = Settings(self, settings)
        self.storage = Storage(data_dir)
        self.ui = UI(self)
        self.themes = Themes(self)
        self.tools = Tools(self)

    # ---- events
    def on(self, event: str, handler: Callable[[dict], None]) -> None:
        """Subscribe: handler(data) runs on the plugin's thread. See EVENTS."""
        if event not in EVENTS:
            raise ValueError(f"unknown event '{event}'. Known: {', '.join(EVENTS)}")
        self._handlers.setdefault(event, []).append(handler)
        if event == "position":
            self._send("cmd", name="subscribe_position", args={})

    def off(self, event: str, handler: Callable) -> None:
        if handler in self._handlers.get(event, []):
            self._handlers[event].remove(handler)

    # ---- time and threads
    def after(self, seconds: float, fn: Callable[[], None]) -> Timer:
        """Run ``fn`` once after ``seconds`` (on the plugin's thread). Cancel with .cancel()."""
        t = threading.Timer(seconds, lambda: self._host.enqueue(self.id, fn, label="timer"))
        t.daemon = True
        t.name = "flicker-host-timer"
        t.start()
        return Timer(t)

    def every(self, seconds: float, fn: Callable[[], None]) -> Timer:
        """Run ``fn`` every ``seconds`` (at least 0.2) until .cancel()."""
        seconds = max(0.2, float(seconds))
        stop = threading.Event()

        def loop() -> None:
            while not stop.wait(seconds):
                self._host.enqueue(self.id, fn, label="timer")
        t = threading.Thread(target=loop, daemon=True, name="flicker-host-timer")
        t.start()

        class _Repeat:
            def cancel(self_inner) -> None:
                stop.set()
        return _Repeat()   # type: ignore[return-value]

    def background(self, fn: Callable, *args) -> threading.Thread:
        """Run long work off the plugin's thread (not subject to the 5 s watchdog).
        Use this instead of threading.Thread so permissions still apply. API calls are
        fine from there (they're just messages)."""
        return self._host.spawn(self.id, fn, *args)

    # ---- internals
    def _send(self, kind: str, **msg) -> None:
        self._host.send({"t": kind, "plugin": self.id, **msg})

    def _callback(self, fn: Callable | None) -> int:
        if fn is None:
            return 0
        if not callable(fn):
            raise TypeError(f"callback must be a function (got {fn!r})")
        cb = next(_cb_ids)
        self._host.callbacks[cb] = (self.id, fn)
        return cb

    def _request(self, name: str, args: dict) -> Any:
        return self._host.request(self.id, name, args)
