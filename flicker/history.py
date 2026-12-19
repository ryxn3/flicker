"""Recent files and per-file resume positions (%APPDATA%/Flicker/history.json)."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path

from flicker.paths import config_dir

log = logging.getLogger(__name__)

MAX_ENTRIES = 500          # resume positions kept (oldest dropped)
MIN_RESUME = 10.0          # don't bother resuming in the first 10 s ...
END_MARGIN = 0.95          # ... or after 95 % (it was basically finished)


class History:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (config_dir() / "history.json")
        self._lock = threading.Lock()
        self.entries: dict[str, dict] = {}   # key -> {"path", "pos", "dur", "time"}
        try:
            data = json.loads(self.path.read_text("utf-8"))
            self.entries = {k: v for k, v in data.get("entries", {}).items()
                            if isinstance(v, dict) and "path" in v}
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            log.warning("history file unreadable; starting fresh")

    @staticmethod
    def key(path: str) -> str:
        return os.path.normcase(os.path.abspath(path)) if "://" not in path else path

    @staticmethod
    def _full(path: str) -> str:
        return path if "://" in path else os.path.abspath(path)

    def touch(self, path: str, title: str = "") -> None:
        """Record that ``path`` was opened (moves it to the top of Recent)."""
        path = self._full(path)
        with self._lock:
            e = self.entries.setdefault(self.key(path), {"path": path, "pos": 0.0, "dur": 0.0})
            e["time"] = time.time()
            if title:
                e["title"] = title
            self._trim()

    def update(self, path: str, position: float, duration: float) -> None:
        path = self._full(path)
        with self._lock:
            e = self.entries.setdefault(self.key(path), {"path": path, "time": time.time()})
            e["pos"], e["dur"] = round(position, 1), round(duration, 1)

    def finished(self, path: str) -> None:
        with self._lock:
            e = self.entries.get(self.key(path))
            if e:
                e["pos"] = 0.0

    def resume_position(self, path: str) -> float:
        e = self.entries.get(self.key(path))
        if not e:
            return 0.0
        pos, dur = float(e.get("pos", 0)), float(e.get("dur", 0))
        if pos < MIN_RESUME or (dur > 0 and pos > dur * END_MARGIN):
            return 0.0
        return pos

    def recent(self, n: int = 15) -> list[dict]:
        items = sorted(self.entries.values(), key=lambda e: e.get("time", 0), reverse=True)
        return items[:n]

    def clear_recent(self) -> None:
        with self._lock:
            self.entries.clear()

    def remove(self, path: str) -> None:
        with self._lock:
            self.entries.pop(self.key(path), None)

    def _trim(self) -> None:
        if len(self.entries) > MAX_ENTRIES:
            oldest = sorted(self.entries, key=lambda k: self.entries[k].get("time", 0))
            for k in oldest[:len(self.entries) - MAX_ENTRIES]:
                del self.entries[k]

    def save(self) -> None:
        with self._lock:
            text = json.dumps({"version": 1, "entries": self.entries}, ensure_ascii=False)
        tmp = self.path.with_suffix(".tmp")
        try:
            tmp.write_text(text, "utf-8")
            os.replace(tmp, self.path)
        except OSError:
            log.exception("couldn't save history")
