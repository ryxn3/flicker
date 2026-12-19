"""Encoder selection: hardware encoders when they actually work, software otherwise.

"Listed by ffmpeg -encoders" only means the build supports an encoder, not that this
machine has the GPU/driver for it, so each candidate is test-encoded once (a few
frames of black, in parallel) and the result is cached in the config folder.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from flicker.paths import config_dir
from flicker.tools import ffbin

log = logging.getLogger(__name__)

# Preference order per codec: NVIDIA > Intel > AMD (> Apple on macOS).
_HW = {
    "h264": ["h264_nvenc", "h264_qsv", "h264_amf"],
    "hevc": ["hevc_nvenc", "hevc_qsv", "hevc_amf"],
    "av1": ["av1_nvenc", "av1_qsv", "av1_amf"],
}
if sys.platform == "darwin":
    _HW = {"h264": ["h264_videotoolbox"], "hevc": ["hevc_videotoolbox"], "av1": []}

SOFTWARE_VIDEO = {"h264": "libx264", "hevc": "libx265", "av1": "libsvtav1",
                  "vp9": "libvpx-vp9", "vp8": "libvpx", "mpeg4": "mpeg4", "wmv2": "wmv2",
                  "prores": "prores_ks", "mjpeg": "mjpeg"}
AUDIO = {"aac": "aac", "mp3": "libmp3lame", "opus": "libopus", "vorbis": "libvorbis",
         "flac": "flac", "alac": "alac", "wmav2": "wmav2", "ac3": "ac3",
         "pcm_s16le": "pcm_s16le", "pcm_s24le": "pcm_s24le",
         "pcm_s16be": "pcm_s16be", "pcm_s24be": "pcm_s24be"}


@dataclass
class EncoderCaps:
    hw: dict[str, str] = field(default_factory=dict)   # codec -> working hw encoder

    def video_encoder(self, codec: str, allow_hw: bool = True) -> str:
        if allow_hw and codec in self.hw:
            return self.hw[codec]
        return SOFTWARE_VIDEO[codec]


def _works(encoder: str) -> bool:
    pix = "nv12" if encoder.endswith("_qsv") else "yuv420p"
    cmd = [ffbin.ffmpeg(), "-hide_banner", "-v", "error", "-f", "lavfi",
           "-i", "color=black:s=320x240:r=30", "-frames:v", "5", "-pix_fmt", pix,
           "-c:v", encoder, "-f", "null", "-"]
    try:
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=20, creationflags=ffbin.NO_WINDOW)
        return r.returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False


def _cache_key() -> str:
    exe = ffbin.ffmpeg()
    return f"{exe}|{os.path.getmtime(exe)}"


def detect(force: bool = False) -> EncoderCaps:
    """Return working hardware encoders (cached; pass ``force`` to re-test)."""
    cache = config_dir() / "encoders.json"
    key = _cache_key()
    if not force and cache.exists():
        try:
            data = json.loads(cache.read_text("utf-8"))
            if data.get("key") == key:
                return EncoderCaps(hw=data["hw"])
        except (ValueError, KeyError):
            pass

    candidates = [e for names in _HW.values() for e in names]
    with ThreadPoolExecutor(max_workers=len(candidates) or 1) as pool:
        ok = dict(zip(candidates, pool.map(_works, candidates)))
    hw = {codec: next(e for e in names if ok[e])
          for codec, names in _HW.items() if any(ok[e] for e in names)}
    log.info("hardware encoders: %s", hw or "none")
    try:
        cache.write_text(json.dumps({"key": key, "hw": hw}), "utf-8")
    except OSError:
        pass
    return EncoderCaps(hw=hw)
