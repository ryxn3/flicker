"""Auto-skip Intro - an example Flicker plugin.

Series episodes usually live in one folder and share the same intro length. Mark where
the intro ends once (Ctrl+Shift+I while watching) and every file in that folder starts
right after the intro from then on.

It shows how to:
  * react to events (api.on("file_loaded", ...))
  * control playback (api.player.seek) and read state (api.player.state())
  * keep data between sessions (api.storage)
  * add a sidebar panel (api.ui.panel) with a list, buttons and a checkbox that is
    kept in sync with the settings page (api.settings.set)
  * add an item to the right-click menu and the circular menu (menu="context",
    radial=True)

No permissions needed: the skip times are kept in the plugin's own data folder.
"""
import os


def fmt(seconds):
    seconds = int(round(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def parse(text):
    """'90', '1:30' or '1m30' -> seconds (float)."""
    text = text.strip().lower().replace("m", ":").replace("s", "")
    parts = [p for p in text.split(":") if p != ""]
    if not parts or len(parts) > 3:
        raise ValueError(text)
    total = 0.0
    for p in parts:
        total = total * 60 + float(p)
    return total


def activate(api):
    api.settings.page([
        {"key": "enabled", "label": "Skip intros automatically", "type": "toggle",
         "default": True},
        {"key": "notify", "label": "Show a message when an intro is skipped",
         "type": "toggle", "default": True},
    ])

    # {normalized folder path: {"path": shown path, "seconds": intro length}}
    def skips():
        return api.storage.get("folders", {})

    def save(data):
        api.storage.set("folders", data)
        refresh_panel()

    def folder_of(path):
        if not path or "://" in path:        # streams have no folder
            return None
        return os.path.dirname(os.path.abspath(path))

    def key(folder):
        return os.path.normcase(folder)

    # ---------------------------------------------------------------- the actual skipping
    def on_file_loaded(data):
        if not api.settings.get("enabled", True):
            return
        folder = folder_of(data.get("path", ""))
        entry = skips().get(key(folder)) if folder else None
        if not entry:
            return
        seconds = float(entry["seconds"])
        # Don't skip when resuming past the intro, or when the file is shorter.
        if data.get("position", 0) >= seconds - 1:
            return
        if data.get("duration") and data["duration"] <= seconds + 5:
            return
        api.player.seek(seconds)
        if api.settings.get("notify", True):
            api.ui.osd(f"Skipped intro (to {fmt(seconds)})", 2500)

    api.on("file_loaded", on_file_loaded)

    # ---------------------------------------------------------------- marking intros
    def mark_here():
        st = api.player.state()
        folder = folder_of(st.get("path", ""))
        if not folder:
            api.ui.osd("Open a local file first")
            return
        pos = float(st.get("position", 0))
        if pos < 1:
            api.ui.osd("Play to where the intro ends, then mark it")
            return
        data = skips()
        data[key(folder)] = {"path": folder, "seconds": round(pos, 1)}
        save(data)
        api.ui.osd(f"Intro set to {fmt(pos)} for \"{os.path.basename(folder)}\"", 3000)

    def set_length():
        st = api.player.state()
        folder = folder_of(st.get("path", ""))
        if not folder:
            api.ui.osd("Open a local file first")
            return
        current = skips().get(key(folder), {}).get("seconds")
        text = api.ui.input("Auto-skip intro",
                            f"Intro length for \"{os.path.basename(folder)}\" (e.g. 1:30):",
                            fmt(current) if current else "")
        if text is None:
            return
        try:
            seconds = parse(text)
        except ValueError:
            api.ui.osd("Use a time like 90 or 1:30")
            return
        data = skips()
        data[key(folder)] = {"path": folder, "seconds": round(seconds, 1)}
        save(data)
        api.ui.osd(f"Intro set to {fmt(seconds)}")

    def forget_here():
        folder = folder_of(api.player.state().get("path", ""))
        data = skips()
        if folder and data.pop(key(folder), None):
            save(data)
            api.ui.osd("This folder's intro skip was removed")
        else:
            api.ui.osd("No intro skip is set for this folder")

    api.menu.add("mark", "Intro ends here (this folder)", mark_here)
    api.menu.add("set", "Set intro length for this folder...", set_length)
    api.menu.add("forget", "Stop skipping in this folder", forget_here)
    api.shortcuts.add("mark", "Ctrl+Shift+I", mark_here, label="Mark end of intro")
    api.menu.add("mark-context", "Intro ends here", mark_here, menu="context", radial=True,
                 icon="seek_fwd")

    # ---------------------------------------------------------------- sidebar panel
    def on_panel(event):
        wid, action = event.get("id"), event.get("action")
        if wid == "folders" and action == "button":     # "Remove" next to a folder
            data = skips()
            data.pop(event.get("item"), None)
            save(data)
        elif wid == "mark" and action == "click":
            mark_here()
        elif wid == "set" and action == "click":
            set_length()
        elif wid == "enabled" and action == "change":
            # Same value as the settings page: saving it there keeps both in sync.
            api.settings.set("enabled", bool(event["value"]))

    panel = api.ui.panel("skips", "Intros", on_panel)

    def refresh_panel():
        items = [{"type": "heading", "text": "Intro skips"},
                 {"type": "text", "text": "Mark where an intro ends with Ctrl+Shift+I; every "
                                          "file in that folder will skip to that point."}]
        data = skips()
        if data:
            items.append({"type": "list", "id": "folders", "items": [
                {"id": k, "text": f"{os.path.basename(v['path']) or v['path']}  -  "
                                  f"{fmt(v['seconds'])}", "button": "Remove"}
                for k, v in sorted(data.items(), key=lambda kv: kv[1]["path"].lower())]})
        else:
            items.append({"type": "text", "text": "No folders yet.", "muted": True})
        items += [
            {"type": "row", "items": [
                {"type": "button", "id": "mark", "label": "Intro ends here",
                 "tooltip": "Ctrl+Shift+I"},
                {"type": "button", "id": "set", "label": "Set length..."}]},
            {"type": "checkbox", "id": "enabled", "label": "Skip intros automatically",
             "value": bool(api.settings.get("enabled", True))},
        ]
        panel.set(items)

    api.on("settings_changed", lambda _values: refresh_panel())
    refresh_panel()
