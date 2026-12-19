"""Seek bar hover thumbnails: generated lazily by a background ffmpeg, then cached.

Requests are coalesced (only the newest pending one runs) and quantized into ~1% buckets
of the duration, so sweeping the mouse across the bar costs a handful of decodes.
Fast input seeking (-ss before -i) makes each one take a few tens of milliseconds.
"""
from __future__ import annotations

import collections
import subprocess
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from flicker.playlist import is_url

BUCKETS = 120
CACHE_SIZE = 300
WIDTH = 192


class ThumbnailProvider(QObject):
    ready = Signal(str, int, QImage)     # path, bucket, image

    def __init__(self) -> None:
        super().__init__()
        self._cache: collections.OrderedDict[tuple[str, int], QImage] = collections.OrderedDict()
        self._want: tuple[str, int, float] | None = None
        self._cond = threading.Condition()
        self._lock = threading.Lock()       # guards _cache (UI thread + worker thread)
        self._failed: set[str] = set()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="thumbs")
        self._thread.start()

    @staticmethod
    def bucket(t: float, duration: float) -> int:
        return max(0, min(BUCKETS - 1, int(t / duration * BUCKETS))) if duration > 0 else 0

    def get(self, path: str, t: float, duration: float) -> QImage | None:
        """Cached image for this time, or None (and a request is queued)."""
        if not path or is_url(path) or path in self._failed or duration <= 0:
            return None
        b = self.bucket(t, duration)
        with self._lock:
            img = self._cache.get((path, b))
            if img is not None:
                self._cache.move_to_end((path, b))
                return img
        with self._cond:
            # Ask for the middle of the bucket so every hover in it shows the same frame.
            self._want = (path, b, (b + 0.5) * duration / BUCKETS)
            self._cond.notify()
        return None

    def _loop(self) -> None:
        from flicker.tools import ffbin
        while True:
            with self._cond:
                while self._want is None:
                    self._cond.wait()
                path, b, t = self._want
                self._want = None
            with self._lock:
                cached = (path, b) in self._cache
            if cached or not Path(path).is_file():
                continue
            try:
                r = subprocess.run(
                    [ffbin.ffmpeg(), "-v", "error", "-ss", f"{t:.2f}", "-i", path,
                     "-map", "0:v:0", "-frames:v", "1", "-vf", f"scale={WIDTH}:-2",
                     "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "5", "pipe:1"],
                    stdin=subprocess.DEVNULL, capture_output=True, timeout=8,
                    creationflags=ffbin.NO_WINDOW)
            except (OSError, subprocess.TimeoutExpired, FileNotFoundError):
                self._failed.add(path)
                continue
            img = QImage.fromData(r.stdout, "JPG") if r.returncode == 0 else QImage()
            if img.isNull():
                self._failed.add(path)    # audio-only or unreadable: stop trying
                continue
            with self._lock:
                self._cache[(path, b)] = img
                while len(self._cache) > CACHE_SIZE:
                    self._cache.popitem(last=False)
            self.ready.emit(path, b, img)
