"""Reel's own settings (%APPDATA%/Reel/settings.json): recent projects, window layout and
the last export choices. Missing keys fall back to DEFAULTS; a damaged file is set aside."""
from __future__ import annotations

import copy
import json
import logging
import os
import sys
import threading
from pathlib import Path
from typing import Any

from reel import APP_NAME

log = logging.getLogger(__name__)

DEFAULTS: dict[str, Any] = {
    "recent": [],
    "export": {"format": "mp4", "codec": "h264", "quality": "balanced", "hw": True,
               "height": 0, "folder": ""},
    "project": {"width": 1920, "height": 1080, "fps": 30.0},
    "preview": {"height": 360},
    "timeline": {"snapping": True, "linked_selection": True},
    "ui": {"geometry": None, "state": None},
}


def config_dir() -> Path:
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

    def add_recent(self, path: str) -> None:
        rec = [p for p in self.data.get("recent", []) if os.path.normcase(p) != os.path.normcase(path)]
        self.data["recent"] = [path, *rec][:10]

    def save(self) -> None:
        with self._lock:
            try:
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(self.data, indent=2), "utf-8")
                tmp.replace(self.path)
            except OSError:
                log.warning("couldn't save settings", exc_info=True)


_settings: Settings | None = None


def settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings
