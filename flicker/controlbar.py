"""The control bar: every item you can put on it, presets, and layout clean-up.

A layout is a list of rows (top to bottom, at most ``MAX_ROWS``); each row lists item ids
from left to right. The seek bar is an item too, so it can sit on its own row (the
default), share a row with buttons, or be left out.

Where the layout comes from: the user's own (``ui.controls`` in settings, made in
View -> Customize Controls) if set, otherwise the theme's ``[controls]``.

No Qt here, so themes and tests can use it.
"""
from __future__ import annotations

from dataclasses import dataclass

MAX_ROWS = 3


@dataclass(frozen=True)
class Item:
    id: str
    label: str
    group: str
    icon: str = ""          # theme icon id; "" for non-icon items (labels, sliders, layout)
    action: str = ""        # main-window action the button triggers
    repeat: bool = False    # may appear more than once (layout helpers)
    kind: str = "button"    # button | menu | widget | layout


ITEMS: tuple[Item, ...] = (
    # Playback
    Item("play", "Play / Pause", "Playback", "play", "play-pause"),
    Item("stop", "Stop", "Playback", "stop", "stop"),
    Item("prev", "Previous", "Playback", "prev", "previous"),
    Item("next", "Next", "Playback", "next", "next"),
    Item("seek-back", "Jump back", "Playback", "seek_back", "seek-back"),
    Item("seek-fwd", "Jump forward", "Playback", "seek_fwd", "seek-fwd"),
    Item("frame-prev", "Previous frame", "Playback", "frame_prev", "frame-prev"),
    Item("frame-next", "Next frame", "Playback", "frame_next", "frame-next"),
    Item("restart", "Restart from beginning", "Playback", "restart", "restart"),
    Item("chapter-prev", "Previous chapter", "Playback", "chapter_prev", "chapter-prev"),
    Item("chapter-next", "Next chapter", "Playback", "chapter_next", "chapter-next"),
    Item("loop", "Loop (off / file / playlist)", "Playback", "loop", "loop-cycle"),
    Item("shuffle", "Shuffle", "Playback", "shuffle", "shuffle"),
    Item("ab-loop", "A-B loop", "Playback", "ab_loop", "ab-loop"),
    Item("slower", "Slower", "Playback", "slower", "speed-down"),
    Item("faster", "Faster", "Playback", "faster", "speed-up"),
    Item("speed-menu", "Speed (button with menu)", "Playback", kind="menu"),
    Item("speed", "Speed (shown when not 1x)", "Playback", kind="widget"),
    # Time
    Item("seekbar", "Seek bar", "Time", kind="widget"),
    Item("time", "Time (elapsed / total)", "Time", kind="widget"),
    Item("elapsed", "Elapsed time", "Time", kind="widget"),
    Item("remaining", "Remaining time", "Time", kind="widget"),
    # Audio and subtitles
    Item("mute", "Mute", "Audio and subtitles", "volume", "mute"),
    Item("volume", "Volume slider", "Audio and subtitles", kind="widget"),
    Item("audio-track", "Audio track (menu)", "Audio and subtitles", "audio_track", kind="menu"),
    Item("subtitles", "Subtitles (menu)", "Audio and subtitles", "subtitles", kind="menu"),
    # View
    Item("fullscreen", "Fullscreen", "View", "fullscreen", "fullscreen"),
    Item("mini", "Mini player", "View", "mini", "mini-player"),
    Item("on-top", "Always on top", "View", "on_top", "always-on-top"),
    Item("playlist", "Playlist", "View", "playlist", "playlist"),
    Item("effects", "Effects and adjustments", "View", "effects", "effects"),
    Item("screenshot", "Screenshot", "View", "screenshot", "screenshot"),
    Item("rotate", "Rotate 90°", "View", "rotate", "rotate"),
    Item("aspect", "Cycle aspect ratio", "View", "aspect", "aspect-cycle"),
    # Other
    Item("open", "Open file", "Other", "open", "open-file"),
    Item("media-info", "Media information", "Other", "info", "media-info"),
    Item("settings", "Settings", "Other", "settings", "settings"),
    Item("plugins", "Plugin buttons (shown when plugins add some)", "Other", kind="widget"),
    # Layout helpers
    Item("spacer", "Flexible space", "Layout", repeat=True, kind="layout"),
    Item("gap", "Small gap", "Layout", repeat=True, kind="layout"),
    Item("separator", "Separator line", "Layout", repeat=True, kind="layout"),
)

BY_ID = {i.id: i for i in ITEMS}
ITEM_IDS = tuple(BY_ID)
GROUPS = tuple(dict.fromkeys(i.group for i in ITEMS))

# What stays in the mini player (small window): the essentials only.
MINI_KEEP = {"play", "prev", "next", "seekbar", "time", "elapsed", "remaining", "spacer",
             "gap", "separator", "mute", "fullscreen", "mini"}

# The theme default (flicker-dark etc.). Themes may override with [controls].
DEFAULT_LAYOUT = ["play", "stop", "prev", "next", "time", "spacer", "speed", "playlist",
                  "mute", "volume", "fullscreen", "settings"]

PRESETS: dict[str, list[list[str]]] = {
    "Classic two rows": [
        ["elapsed", "seekbar", "remaining"],
        ["play", "separator", "prev", "stop", "next", "separator", "fullscreen", "effects",
         "separator", "playlist", "loop", "shuffle", "spacer", "mute", "volume"]],
    "Power user": [
        ["elapsed", "seekbar", "remaining"],
        ["play", "stop", "prev", "next", "separator", "seek-back", "seek-fwd", "frame-prev",
         "frame-next", "separator", "loop", "shuffle", "ab-loop", "speed-menu", "spacer",
         "subtitles", "audio-track", "screenshot", "playlist", "mute", "volume", "fullscreen",
         "settings"]],
    "Single row": [
        ["play", "prev", "next", "elapsed", "seekbar", "remaining", "mute", "volume",
         "fullscreen"]],
    "Minimal": [["seekbar"], ["play", "time", "spacer", "mute", "volume", "fullscreen"]],
}


def clean(rows, warnings: list[str] | None = None) -> list[list[str]]:
    """Valid rows: known ids only, single-use items once, at most MAX_ROWS non-empty rows.

    Accepts anything (settings files can be hand-edited); never raises.
    """
    out: list[list[str]] = []
    used: set[str] = set()
    bad: list[str] = []
    if not isinstance(rows, list):
        rows = []
    for row in rows:
        if not isinstance(row, list):
            continue
        clean_row = []
        for cid in row:
            item = BY_ID.get(cid) if isinstance(cid, str) else None
            if item is None:
                bad.append(str(cid))
                continue
            if not item.repeat:
                if cid in used:
                    continue
                used.add(cid)
            clean_row.append(cid)
        if clean_row:
            out.append(clean_row)
    if len(out) > MAX_ROWS:
        out = out[:MAX_ROWS - 1] + [sum(out[MAX_ROWS - 1:], [])]
    if bad and warnings is not None:
        warnings.append(f"unknown controls ignored: {', '.join(bad)}")
    return out


def theme_rows(controls: dict) -> list[list[str]]:
    """Rows a theme asks for: ``rows = [[...], [...]]``, or the classic single ``layout``
    (buttons) with the seek bar on its own row above it."""
    rows = controls.get("rows")
    if rows:
        return clean(rows)
    layout = list(controls.get("layout") or DEFAULT_LAYOUT)
    return clean([layout] if "seekbar" in layout else [["seekbar"], layout])


def effective_rows(controls: dict, user) -> list[list[str]]:
    """The user's layout if they made one (and it isn't empty), else the theme's."""
    if user:
        rows = clean(user)
        if rows:
            return rows
    return theme_rows(controls)


def with_plugin_buttons(rows: list[list[str]]) -> list[list[str]]:
    """Make sure plugin buttons have a place: where the layout puts "plugins", else just
    before Settings, else at the end of the last row. (Layouts made before plugins could
    add buttons don't mention it.)"""
    if not rows or any("plugins" in r for r in rows):
        return rows
    rows = [list(r) for r in rows]
    for r in rows:
        if "settings" in r:
            r.insert(r.index("settings"), "plugins")
            return rows
    target = next((r for r in reversed(rows) if r != ["seekbar"]), rows[-1])
    target.append("plugins")
    return rows


def mini_rows(rows: list[list[str]]) -> list[list[str]]:
    return [r for r in ([c for c in row if c in MINI_KEEP] for row in rows) if r]
