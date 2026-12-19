"""Locate the ffmpeg / ffprobe executables (bundled first, then PATH)."""
from __future__ import annotations

import shutil
import subprocess
import sys
from functools import cache

from flicker.paths import ffmpeg_bin_dir

# Don't flash a console window when the GUI or the shell helper runs ffmpeg.
NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


@cache
def _find(name: str) -> str:
    exe = name + (".exe" if sys.platform == "win32" else "")
    bundled = ffmpeg_bin_dir() / exe
    if bundled.is_file():
        return str(bundled)
    found = shutil.which(name)
    if found:
        return found
    raise FileNotFoundError(
        f"{name} was not found. Run 'python scripts/setup_deps.py' or install FFmpeg.")


def ffmpeg() -> str:
    return _find("ffmpeg")


def ffprobe() -> str:
    return _find("ffprobe")
