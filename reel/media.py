"""Media analysis for the editor: probing, audio waveforms and thumbnail strips.

Everything here runs off the UI thread. Waveforms are cached on disk (they take a
full decode of the audio), keyed by path, size and modification time.
"""
from __future__ import annotations

import array
import hashlib
import json
import os
import subprocess
import uuid
from pathlib import Path

from flicker.tools import ffbin
from flicker.tools.errors import ToolError
from flicker.tools.formats import IMAGE_EXTS
from reel.model import Media

PEAKS_PER_SECOND = 50
_WAVE_RATE = 4000                 # Hz mono; enough for a picture of the loudness


def is_image(path: str) -> bool:
    return Path(path).suffix.lower() in IMAGE_EXTS


def probe_media(path: str) -> Media:
    """A :class:`Media` for ``path`` (raises ToolError for files that aren't media)."""
    from flicker.tools.probe import probe
    path = str(Path(path).resolve())
    mid = uuid.uuid4().hex[:12]
    if is_image(path):
        w = h = 0
        try:
            from PIL import Image
            with Image.open(path) as im:
                w, h = im.size
        except Exception:                      # Pillow can't read it: try ffprobe
            info = probe(path)
            if info.video:
                w, h = info.video[0].width, info.video[0].height
        if not w:
            raise ToolError("This picture couldn't be read.")
        return Media(id=mid, path=path, width=w, height=h, has_video=True, still=True)
    info = probe(path)
    if not info.video and not info.audio:
        raise ToolError(f"{Path(path).name} has no video or audio.")
    m = Media(id=mid, path=path, duration=float(info.duration or 0.0),
              has_audio=bool(info.audio), has_video=bool(info.video))
    if info.video:
        v = info.video[0]
        rot = abs(int(v.rotation or 0)) % 180
        m.width, m.height = (v.height, v.width) if rot == 90 else (v.width, v.height)
        m.fps = float(v.fps or 0.0)
    if m.duration <= 0:
        raise ToolError(f"{Path(path).name} has no length (it may be damaged).")
    return m


def cache_dir() -> Path:
    from reel.settings import config_dir
    d = config_dir() / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _key(path: str, kind: str) -> str:
    st = os.stat(path)
    raw = f"{os.path.normcase(path)}|{st.st_size}|{st.st_mtime_ns}|{kind}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def peaks_from_pcm(data: bytes, per_bucket: int) -> bytes:
    """Peak level (0-255) per bucket of 16-bit mono samples."""
    a = array.array("h")
    a.frombytes(data[: len(data) // 2 * 2])
    out = bytearray()
    for i in range(0, len(a), per_bucket):
        chunk = a[i:i + per_bucket]
        if not chunk:
            break
        peak = max(max(chunk), -min(chunk))
        out.append(min(255, peak * 255 // 32767))
    return bytes(out)


def waveform(path: str) -> bytes:
    """Peaks at :data:`PEAKS_PER_SECOND` per second (cached)."""
    cache = cache_dir() / f"{_key(path, 'wave')}.peaks"
    if cache.is_file():
        return cache.read_bytes()
    cmd = [ffbin.ffmpeg(), "-v", "error", "-nostdin", "-i", path, "-vn", "-ac", "1",
           "-ar", str(_WAVE_RATE), "-f", "s16le", "-acodec", "pcm_s16le", "-"]
    r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=600,
                       creationflags=ffbin.NO_WINDOW)
    if r.returncode != 0 and not r.stdout:
        return b""
    peaks = peaks_from_pcm(r.stdout, _WAVE_RATE // PEAKS_PER_SECOND)
    try:
        cache.write_bytes(peaks)
    except OSError:
        pass
    return peaks


def thumb_count(duration: float) -> int:
    return max(8, min(160, int(duration / 2) + 8))


def thumbnails(media: Media, height: int = 54):
    """A QImage strip of thumbnails across the whole file (or the photo itself)."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    if media.still:
        img = QImage(media.path)
        return None if img.isNull() else img.scaledToHeight(
            height, Qt.TransformationMode.SmoothTransformation)
    cache = cache_dir() / f"{_key(media.path, f'thumbs{height}')}.jpg"
    if cache.is_file():
        img = QImage(str(cache))
        if not img.isNull():
            return img
    from flicker.toolsui.timeline import make_strip
    img = make_strip(media.path, media.duration, thumb_count(media.duration), height)
    if img is not None:
        img.save(str(cache), "JPG", 85)
    return img


def poster(media: Media, size: int = 120):
    """A small picture for the media pool."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    if media.still:
        img = QImage(media.path)
        return None if img.isNull() else img.scaled(
            size, size * 9 // 16, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation)
    if not media.has_video:
        return None
    cache = cache_dir() / f"{_key(media.path, f'poster{size}')}.jpg"
    if not cache.is_file():
        t = min(media.duration * 0.2, 5.0)
        cmd = [ffbin.ffmpeg(), "-v", "error", "-nostdin", "-y", "-ss", f"{t:.2f}", "-i",
               media.path, "-frames:v", "1", "-vf", f"scale={size}:-2", str(cache)]
        subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
                       creationflags=ffbin.NO_WINDOW)
    img = QImage(str(cache))
    return None if img.isNull() else img


def media_json(m: Media) -> str:
    return json.dumps({"id": m.id, "path": m.path})
