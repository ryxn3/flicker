"""Keyboard shortcut defaults (VLC-like) and conversion to mpv key names.

Pure data/functions so they can be unit tested; the main window turns them into
QActions. Every shortcut is also registered with mpv, because when the native video
window has keyboard focus, Qt never sees the key press.
"""
from __future__ import annotations

# action id -> default key sequences (Qt "portable text" format)
DEFAULTS: dict[str, list[str]] = {
    "open-file": ["Ctrl+O"], "open-folder": ["Ctrl+F"], "open-url": ["Ctrl+N"],
    "open-subtitle": ["Ctrl+Shift+U"], "save-playlist": ["Ctrl+Y"], "quit": ["Ctrl+Q"],
    "play-pause": ["Space", "Media Play", "Toggle Media Play/Pause", "Media Pause"],
    "stop": ["S", "Media Stop"], "next": ["N", "Media Next"],
    "previous": ["P", "Media Previous"],
    "seek-fwd": ["Right"], "seek-back": ["Left"],
    "seek-fwd-short": ["Shift+Right"], "seek-back-short": ["Shift+Left"],
    "seek-fwd-long": ["Ctrl+Right"], "seek-back-long": ["Ctrl+Left"],
    "frame-next": ["E", "."], "frame-prev": ["Shift+E", ","],
    "jump-to": ["Ctrl+T"], "chapter-next": ["Shift+N"], "chapter-prev": ["Shift+P"],
    "speed-up": ["]"], "speed-down": ["["], "speed-reset": ["="],
    "loop-cycle": ["L"], "ab-loop": ["Shift+L"], "shuffle": ["R"],
    # (The keyboard's hardware volume keys are left to Windows' own volume.)
    "volume-up": ["Up", "Ctrl+Up"], "volume-down": ["Down", "Ctrl+Down"],
    "mute": ["M"],
    "audio-next": ["B"], "audio-delay-up": ["K"], "audio-delay-down": ["J"],
    "sub-next": ["V"], "sub-toggle": ["Shift+V"], "sub-delay-up": ["H"],
    "sub-delay-down": ["G"], "sub-bigger": ["Ctrl+Shift+Up"],
    "sub-smaller": ["Ctrl+Shift+Down"],
    "fullscreen": ["F", "F11"], "exit-fullscreen": ["Escape"],
    "always-on-top": ["Ctrl+Shift+T"], "mini-player": ["Ctrl+M"], "compact": ["Ctrl+H"],
    "playlist": ["Ctrl+L"], "media-info": ["Ctrl+I"], "effects": ["Ctrl+E"],
    "show-time": ["T"],
    "screenshot": ["Shift+S"], "screenshot-clean": ["Ctrl+Shift+S"],
    "zoom-in": ["Alt+="], "zoom-out": ["Alt+-"], "zoom-reset": ["Alt+0", "Alt+Backspace"],
    "pan-left": ["Alt+Left"], "pan-right": ["Alt+Right"], "pan-up": ["Alt+Up"],
    "pan-down": ["Alt+Down"], "rotate": ["Ctrl+R"], "aspect-cycle": ["A"],
    "deinterlace": ["D"], "settings": ["Ctrl+P"], "restart": ["Home"],
    "customize-controls": [],
}

_MPV_NAMES = {
    "Space": "SPACE", "Left": "LEFT", "Right": "RIGHT", "Up": "UP", "Down": "DOWN",
    "Escape": "ESC", "Esc": "ESC", "Return": "ENTER", "Enter": "KP_ENTER",
    "Backspace": "BS", "Tab": "TAB", "Del": "DEL", "Delete": "DEL", "Ins": "INS",
    "Home": "HOME", "End": "END", "PgUp": "PGUP", "PgDown": "PGDWN",
    "Media Play": "PLAY", "Media Pause": "PAUSE", "Toggle Media Play/Pause": "PLAYPAUSE",
    "Media Stop": "STOP", "Media Next": "NEXT", "Media Previous": "PREV",
    "Volume Up": "VOLUME_UP", "Volume Down": "VOLUME_DOWN", "Volume Mute": "MUTE",
    "#": "SHARP",
}


def mpv_key(seq: str) -> str | None:
    """'Ctrl+Shift+S' -> 'Ctrl+S'; 'F' -> 'f'; 'Shift+E' -> 'E'; 'Alt+=' -> 'Alt+='.

    mpv writes shifted letters as capitals instead of using Shift+. Returns None for
    sequences mpv can't express (e.g. multi-key chords)."""
    if not seq or ", " in seq:       # Qt writes multi-key chords as "Ctrl+K, Ctrl+C"
        return None
    parts = seq.split("+")
    if parts[-1] == "" and len(parts) > 1:      # the key itself is "+"
        parts = parts[:-2] + ["+"]
    *mods, key = parts
    mods = [m for m in mods if m]
    if key in _MPV_NAMES:
        name = _MPV_NAMES[key]
    elif len(key) == 1 and key.isalpha():
        if "Shift" in mods:
            mods.remove("Shift")
            name = key.upper()
        else:
            name = key.lower()
    elif key.startswith("F") and key[1:].isdigit():
        name = key
    elif len(key) == 1:
        name = key
    else:
        return None
    order = [m for m in ("Ctrl", "Alt", "Shift", "Meta") if m in mods]
    return "+".join(order + [name])


def effective(overrides: dict[str, list[str]]) -> dict[str, list[str]]:
    """Defaults with user overrides applied (an override replaces all keys of an action)."""
    out = {k: list(v) for k, v in DEFAULTS.items()}
    for k, v in (overrides or {}).items():
        if k in out and isinstance(v, list):
            out[k] = [s for s in v if isinstance(s, str)]
    return out


def conflicts(mapping: dict[str, list[str]]) -> dict[str, list[str]]:
    """Key sequence -> actions using it, for sequences used more than once."""
    seen: dict[str, list[str]] = {}
    for action, seqs in mapping.items():
        for s in seqs:
            seen.setdefault(s.lower(), []).append(action)
    return {k: v for k, v in seen.items() if len(v) > 1}
