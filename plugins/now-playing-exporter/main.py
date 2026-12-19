"""Now Playing Exporter - an example Flicker plugin.

Keeps a text file updated with what's playing, e.g. "Artist - Song". Streaming software
like OBS can show that file as a text source.

It shows how to:
  * use a permission: it writes a file you choose, anywhere, so its plugin.json asks
    for "files" (Flicker asks you before turning it on)
  * use settings (a "file" field with a Browse button, text, a toggle) and react when
    they change ("settings_changed"); change a setting from code (api.settings.set)
  * let the user pick a file with a dialog (api.ui.choose_file) and open the settings
    page from a menu item (api.settings.open)
  * copy text to the clipboard (api.ui.copy)
  * format player state (api.player.state())
"""
import os
from pathlib import Path

DEFAULT_FILE = str(Path.home() / "Documents" / "Flicker" / "now-playing.txt")


def activate(api):
    api.settings.page([
        {"key": "file", "label": "Text file", "type": "file", "default": DEFAULT_FILE,
         "filter": "Text files (*.txt);;All files (*)",
         "help": "Point your streaming software's text source at this file."},
        {"key": "format", "label": "Format", "type": "text",
         "default": "{artist} - {title}",
         "help": "Fields: {title} {artist} {album} {file} {duration}. When a field is "
                 "empty, the separator next to it is dropped too."},
        {"key": "paused_suffix", "label": "Add when paused", "type": "text",
         "default": " (paused)"},
        {"key": "clear_on_stop", "label": "Empty the file when playback stops",
         "type": "toggle", "default": True},
    ])

    last = {"text": None}

    def render(state):
        fields = {
            "title": state.get("title") or "",
            "artist": state.get("artist") or "",
            "album": state.get("album") or "",
            "file": os.path.basename(state.get("path") or ""),
            "duration": _fmt(state.get("duration") or 0) if state.get("duration") else "",
        }
        text = api.settings.get("format", "{artist} - {title}")
        for name, value in fields.items():
            text = text.replace("{" + name + "}", value)
        # Tidy separators left behind by empty fields ("" - Title -> "Title").
        for sep in (" - ", " – ", " | ", " / ", ", "):
            text = text.replace(sep + sep, sep)
            while text.startswith(sep):
                text = text[len(sep):]
            while text.endswith(sep):
                text = text[:-len(sep)]
        if state.get("paused") and text:
            text += api.settings.get("paused_suffix", "")
        return text.strip()

    def write(text):
        if text == last["text"]:
            return
        target = Path(api.settings.get("file") or DEFAULT_FILE).expanduser()
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(target.suffix + ".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, target)       # readers never see a half-written file
            last["text"] = text
        except OSError as e:
            api.ui.osd(f"Now Playing Exporter can't write {target}: {e.strerror or e}", 4000)

    def update(_data=None):
        st = api.player.state()
        if st.get("path"):
            write(render(st))

    def stopped(_data=None):
        if api.settings.get("clear_on_stop", True):
            write("")

    for event in ("file_loaded", "playback_started", "paused", "resumed"):
        api.on(event, update)
    api.on("stopped", stopped)
    api.on("app_close", stopped)
    api.on("settings_changed", lambda _v: (last.update(text=None), update()))
    api.menu.add("write", "Update the file now", lambda: (last.update(text=None), update()))

    def choose():
        # A save dialog; the chosen path is also writable by plugins without "files".
        path = api.ui.choose_file("Write the title to", "Text files (*.txt)", save=True,
                                  start=api.settings.get("file", DEFAULT_FILE))
        if path:
            api.settings.set("file", path)
            last.update(text=None)
            update()
            api.ui.osd(f"Now writing to {path}")

    def copy():
        st = api.player.state()
        text = render(st) if st.get("path") else ""
        if text:
            api.ui.copy(text)
            api.ui.osd(f"Copied: {text}")
        else:
            api.ui.osd("Nothing is playing")

    api.menu.add("choose", "Choose the text file...", choose)
    api.menu.add("copy", "Copy what's playing", copy)
    api.menu.add("settings", "Settings...", api.settings.open)


def _fmt(seconds):
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
