"""Bookmarks - an example Flicker plugin that shows off the plugin UI.

Save named moments in a file ("the good part", "chorus") and jump back to them.

It shows how to:
  * add control-bar buttons: a plain one with an icon from the plugin folder, and one
    with a drop-down menu that changes with the file (api.controls)
  * add a menu item to the Playback menu, the right-click menu and the circular menu
    (api.menu.add(..., radial=True)) and a keyboard shortcut (listed in Settings >
    Shortcuts, where the user can change it)
  * build a sidebar panel from a UI description - heading, text, list with buttons,
    dropdown, checkbox, slider, progress bar, buttons in a row - and react to its events
  * update one widget without rebuilding the panel (panel.update), e.g. the progress bar
    every second via the "position" event
  * ask for several values at once with a form (api.ui.form), copy to the clipboard
  * keep data between sessions (api.storage) and use a settings page with a slider

No permissions needed: everything goes through the API and the plugin's data folder.
"""
import os


def fmt(seconds):
    seconds = int(seconds or 0)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def activate(api):
    # Callbacks run one at a time on this plugin's own thread, so plain dicts are safe.
    view = {"selected": None}

    api.settings.page([
        {"key": "preroll", "label": "Start this much before a bookmark", "type": "slider",
         "min": 0, "max": 10, "default": 2, "suffix": " s",
         "help": "So you don't miss the first words."},
        {"key": "osd", "label": "Show a message when jumping", "type": "toggle",
         "default": True},
    ])

    # ---------------------------------------------------------------- data
    # storage "files": {normalized path: [{"t": seconds, "name": str, "note": str}]}
    def key(path):
        return os.path.normcase(os.path.abspath(path)) if path and "://" not in path \
            else path

    def current_path():
        return api.player.state().get("path") or ""

    def marks(path=None):
        path = current_path() if path is None else path
        return list(api.storage.get("files", {}).get(key(path), [])) if path else []

    def save(items):
        path = current_path()
        if not path:
            return
        files = api.storage.get("files", {})
        if items:
            files[key(path)] = sorted(items, key=lambda b: b["t"])
        else:
            files.pop(key(path), None)
        api.storage.set("files", files)
        refresh()

    # ---------------------------------------------------------------- actions
    def add_here():
        st = api.player.state()
        if not st.get("path"):
            api.ui.osd("Open a file first")
            return
        t = round(float(st.get("position", 0)), 1)
        items = marks()
        items.append({"t": t, "name": f"Bookmark at {fmt(t)}", "note": ""})
        save(items)
        api.ui.osd(f"Bookmark added at {fmt(t)}")

    def jump(index):
        items = marks()
        if not 0 <= index < len(items):
            return
        b = items[index]
        api.player.seek(max(0.0, b["t"] - float(api.settings.get("preroll", 2))))
        if api.storage.get("pause_after", False):
            api.player.pause()
        else:
            api.player.play()
        if api.settings.get("osd", True):
            api.ui.osd(f"{b['name']} ({fmt(b['t'])})")

    def edit(index):
        items = marks()
        if not 0 <= index < len(items):
            return
        b = items[index]
        # A form waits for the user and returns {id: value}, or None if cancelled.
        values = api.ui.form("Edit bookmark", [
            {"type": "input", "id": "name", "label": "Name", "value": b["name"]},
            {"type": "input", "id": "note", "label": "Note", "value": b.get("note", ""),
             "multiline": True, "placeholder": "Anything you want to remember"},
            {"type": "number", "id": "t", "label": "Time (seconds)", "value": b["t"],
             "min": 0, "max": 10 ** 6, "decimals": 1, "step": 0.5},
        ], ok="Save")
        if values is None:
            return
        b.update(name=values["name"].strip() or b["name"], note=values["note"],
                 t=float(values["t"]))
        save(items)

    def copy_all():
        items = marks()
        if not items:
            api.ui.osd("No bookmarks to copy")
            return
        name = api.player.state().get("title") or os.path.basename(current_path())
        lines = [name] + [f"{fmt(b['t'])}  {b['name']}" for b in items]
        api.ui.copy("\n".join(lines))
        api.ui.osd(f"Copied {len(items)} bookmark(s)")

    # ---------------------------------------------------------------- control bar
    # A file in the plugin folder as the icon (built-in icon ids work too, e.g. "info").
    api.controls.add("add", "Add a bookmark here (Ctrl+Shift+B)", add_here,
                     icon="icons/bookmark.svg")

    def on_jump_menu(entry_id):            # a menu button's callback gets the entry id
        if entry_id == "panel":
            panel.show()
        else:
            jump(int(entry_id))

    api.controls.add("jump", "Jump to a bookmark", on_jump_menu, icon="icons/list.svg",
                     menu=[{"id": "panel", "label": "Show all bookmarks"}])

    # ---------------------------------------------------------------- menus + shortcut
    api.menu.add("add", "Add Bookmark Here", add_here, menu="playback")
    # menu="context": only in the right-click menu; radial=True: also a slice of the
    # circular menu (Settings > General > circular right-click menu).
    api.menu.add("add-context", "Add bookmark", add_here, menu="context",
                 icon="icons/bookmark.svg", radial=True)
    api.menu.add("show", "Show Bookmarks", lambda: panel.show(), menu="view")
    api.shortcuts.add("add", "Ctrl+Shift+B", add_here, label="Add bookmark")

    # ---------------------------------------------------------------- the panel
    def on_panel(event):
        wid, action = event.get("id"), event.get("action")
        if wid == "list" and action == "select":
            view["selected"] = event.get("item")
        elif wid == "list" and action == "activate":      # double-click a row
            jump(int(event["item"]))
        elif wid == "list" and action == "button":        # the row's "Go" button
            jump(int(event["item"]))
        elif wid == "add" and action == "click":
            add_here()
        elif wid in ("edit", "delete") and action == "click":
            if view["selected"] is None:
                api.ui.osd("Pick a bookmark in the list first")
                return
            index = int(view["selected"])
            if wid == "edit":
                edit(index)
            else:
                items = marks()
                if 0 <= index < len(items) and api.ui.ask(
                        "Bookmarks", f"Delete \"{items[index]['name']}\"?",
                        ["Delete", "Cancel"]) == "Delete":
                    items.pop(index)
                    view["selected"] = None
                    save(items)
        elif wid == "copy" and action == "click":
            copy_all()
        elif wid == "pause_after" and action == "change":
            api.storage.set("pause_after", bool(event["value"]))
        elif wid == "preroll" and action == "change":
            api.settings.set("preroll", event["value"])    # same value as the settings page

    panel = api.ui.panel("bookmarks", "Bookmarks", on_panel)

    def refresh():
        st = api.player.state()
        items = marks()
        title = st.get("title") or os.path.basename(st.get("path") or "") or "Nothing open"
        duration = float(st.get("duration") or 0)
        rows = [{"id": str(i), "text": f"{fmt(b['t'])}   {b['name']}", "button": "Go"}
                for i, b in enumerate(items)]
        if view["selected"] is not None and int(view["selected"]) >= len(items):
            view["selected"] = None
        panel.set([
            {"type": "heading", "text": "Bookmarks"},
            {"type": "text", "id": "file", "text": title, "muted": True},
            {"type": "progress", "id": "where", "value": float(st.get("position") or 0),
             "max": duration or 1, "text": f"{fmt(st.get('position'))} / {fmt(duration)}",
             "tooltip": "Where you are in the file", "visible": duration > 0},
            {"type": "list", "id": "list", "items": rows, "height": 180,
             "selected": view["selected"],
             "tooltip": "Double-click (or Go) to jump there", "visible": bool(rows)},
            {"type": "text", "text": "No bookmarks in this file yet. Press Ctrl+Shift+B "
                                     "or the bookmark button while it plays.",
             "visible": not rows and bool(st.get("path"))},
            {"type": "row", "items": [
                {"type": "button", "id": "add", "label": "Add", "primary": True,
                 "icon": "icons/bookmark.svg", "enabled": bool(st.get("path"))},
                {"type": "button", "id": "edit", "label": "Edit...", "enabled": bool(rows)},
                {"type": "button", "id": "delete", "label": "Delete", "enabled": bool(rows)},
            ]},
            {"type": "separator"},
            {"type": "slider", "id": "preroll", "label": "Start before the bookmark",
             "min": 0, "max": 10, "value": api.settings.get("preroll", 2), "suffix": " s"},
            {"type": "checkbox", "id": "pause_after", "label": "Pause after jumping",
             "value": bool(api.storage.get("pause_after", False))},
            {"type": "button", "id": "copy", "label": "Copy list", "enabled": bool(rows)},
        ])
        # The menu button lists this file's bookmarks.
        entries = [{"id": str(i), "label": f"{fmt(b['t'])}  {b['name']}"}
                   for i, b in enumerate(items)][:30]
        api.controls.update("jump", menu=entries + ["-", {"id": "panel",
                                                          "label": "Show all bookmarks"}])

    def on_position(data):
        # Cheap, frequent: change one widget instead of rebuilding the panel.
        duration = float(data.get("duration") or 0)
        if duration > 0:
            panel.update("where", value=float(data.get("position") or 0), max=duration,
                         text=f"{fmt(data.get('position'))} / {fmt(duration)}", visible=True)

    api.on("file_loaded", lambda _d: refresh())
    api.on("stopped", lambda _d: refresh())
    api.on("settings_changed", lambda _v: refresh())
    api.on("position", on_position)
    refresh()
