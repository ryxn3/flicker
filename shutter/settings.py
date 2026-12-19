"""Shutter's own settings (%APPDATA%/Shutter/settings.json), kept apart from Flicker's.

Missing keys fall back to DEFAULTS, so old files keep working after upgrades, and a
damaged file is set aside instead of crashing the app.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import sys
import threading
from pathlib import Path
from typing import Any

from shutter import APP_NAME

log = logging.getLogger(__name__)

BACKGROUNDS = {"theme": "Follow theme", "black": "Black", "dark": "Dark grey",
               "light": "Light grey", "white": "White", "checker": "Checkerboard"}
FIT_MODES = {"fit": "Fit to window (never enlarge)", "fit-enlarge": "Fit to window",
             "actual": "Actual size (100 %)", "fill": "Fill the window"}
SORT_ORDERS = {"name": "Name", "date": "Date modified", "taken": "Date taken",
               "size": "File size", "type": "Type"}

DEFAULTS: dict[str, Any] = {
    "view": {"background": "theme", "fit": "fit", "smooth": True, "sort": "name",
             "sort_reverse": False, "wrap": True, "show_info": False, "show_filmstrip": True,
             "zoom_step": 25, "wheel": "navigate"},          # wheel: navigate | zoom
    "slideshow": {"seconds": 4.0, "loop": True, "shuffle": False, "fullscreen": True},
    "files": {"confirm_delete": True, "auto_rotate": True, "show_hidden": False},
    "editor": {"format": "", "quality": 92, "keep_metadata": True},
    "ui": {"window": None, "follow_flicker_theme": True},
}


def config_dir() -> Path:
    """%APPDATA%/Shutter, ~/Library/Application Support/Shutter or ~/.config/shutter."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        path = base / APP_NAME
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
        path = base / APP_NAME.lower()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _merge(base: dict, extra: dict) -> None:
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v


class Settings:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (config_dir() / "settings.json")
        self._lock = threading.Lock()
        self.data = copy.deepcopy(DEFAULTS)
        try:
            stored = json.loads(self.path.read_text("utf-8"))
            if isinstance(stored, dict):
                _merge(self.data, stored)
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            log.warning("settings file unreadable; using defaults")
            try:
                self.path.replace(self.path.with_suffix(".broken.json"))
            except OSError:
                pass

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set(self, dotted: str, value: Any) -> None:
        parts = dotted.split(".")
        node = self.data
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value

    def save(self) -> None:
        with self._lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2), "utf-8")
            tmp.replace(self.path)


_settings: Settings | None = None


def settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings
