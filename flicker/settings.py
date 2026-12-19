"""Settings in a human-readable JSON file (%APPDATA%/Flicker/settings.json).

Missing keys fall back to DEFAULTS, so old config files keep working after upgrades,
and a damaged file is set aside instead of crashing the app.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

from flicker.paths import config_dir

log = logging.getLogger(__name__)


def _pictures() -> str:
    return str(Path.home() / "Pictures" / "Flicker")


DEFAULTS: dict[str, Any] = {
    "general": {"single_instance": True, "enqueue": False, "remember_window": True,
                "recent_count": 15, "media_keys": True, "language": "en"},
    "playback": {"volume": 100, "muted": False, "speed_step": 0.1, "seek_short": 5,
                 "seek_long": 60, "resume": True, "loop": "off", "shuffle": False,
                 "autoplay_next": True},
    "video": {"hwdec": True, "deinterlace": "auto", "hdr": "tonemap",
              "screenshot_dir": "", "screenshot_format": "png"},
    "audio": {"device": "auto", "normalize": False, "eq_preset": "Flat",
              "eq_custom": {}, "visualizer": True, "languages": ""},
    "subtitles": {"auto_load": True, "font": "", "size": 1.0, "color": "#FFFFFF",
                  "outline_color": "#000000", "outline": 3.0, "position": 100,
                  "languages": ""},
    "ui": {"playlist_visible": False, "always_on_top": False, "window": None,
           "radial_menu": False,          # circular right-click menu on the video
           "theme": "flicker-dark", "theme_follow_system": False,
           "theme_light": "flicker-light", "theme_dark": "flicker-dark"},
    "advanced": {"mpv_options": "", "debug_log": False},
    # Optional features, all off until turned on in Settings -> Extras.
    "extras": {"live_upscale": False,      # Anime4K shaders while playing
               "ai_subtitles": False,      # Whisper speech-to-text (model downloaded on use)
               "whisper_model": "turbo",   # "base" (fast, 148 MB) or "turbo" (accurate)
               "auto_update": False,       # check GitHub releases at start-up
               "update_skip": "",          # a version the user chose to skip
               "update_checked": 0,        # last check (unix time; once a day)
               "smooth_motion": False,     # display-resample + interpolation
               "resume_prompt": False},    # ask "Continue from 23:41?" instead of jumping
    "plugins": {"enabled": {}, "approved": {}, "settings": {}, "shortcuts": {}},
    "shortcuts": {},          # action id -> ["Ctrl+X", ...] overrides
}


class Settings:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (config_dir() / "settings.json")
        self._lock = threading.Lock()
        self.data = copy.deepcopy(DEFAULTS)
        self._load()

    def _load(self) -> None:
        try:
            stored = json.loads(self.path.read_text("utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            bad = self.path.with_suffix(".broken.json")
            log.warning("settings file unreadable; moved to %s", bad)
            try:
                os.replace(self.path, bad)
            except OSError:
                pass
            return
        _merge(self.data, stored)

    def get(self, key: str, default: Any = None) -> Any:
        """``get("video.hwdec")``"""
        node: Any = self.data
        for part in key.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set(self, key: str, value: Any) -> None:
        parts = key.split(".")
        with self._lock:
            node = self.data
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            node[parts[-1]] = value

    def save(self) -> None:
        with self._lock:
            text = json.dumps(self.data, indent=2, ensure_ascii=False)
        tmp = self.path.with_suffix(".tmp")
        try:
            tmp.write_text(text, "utf-8")
            os.replace(tmp, self.path)       # atomic: never a half-written settings file
        except OSError:
            log.exception("couldn't save settings")


def _merge(into: dict, src: dict) -> None:
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(into.get(k), dict) and k != "shortcuts":
            _merge(into[k], v)
        else:
            into[k] = v


_instance: Settings | None = None


def settings() -> Settings:
    global _instance
    if _instance is None:
        _instance = Settings()
    return _instance
