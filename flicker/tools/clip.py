"""Short looping clips (animated GIF or WebP) from part of a video."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Callable

from flicker.tools.ffbin import NO_WINDOW, ffmpeg

FORMATS = {"gif": ".gif", "webp": ".webp"}


class ClipError(Exception):
    pass


def clip_args(src: str, start: float, end: float, out: str, fmt: str = "gif",
              width: int = 480, fps: int = 15) -> list[str]:
    if end <= start:
        raise ClipError("The end has to be after the start.")
    if fmt not in FORMATS:
        raise ClipError(f"Unknown clip format {fmt!r}.")
    scale = f"scale='min({width},iw)':-2:flags=lanczos" if width else "scale=iw:-2"
    head = ["-hide_banner", "-y", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}",
            "-i", src, "-an", "-sn"]
    if fmt == "gif":
        # GIF has 256 colours: build the best palette for this clip, then dither to it.
        vf = (f"fps={fps},{scale},split[a][b];[a]palettegen=stats_mode=diff[p];"
              "[b][p]paletteuse=dither=bayer:bayer_scale=5")
        return [ffmpeg(), *head, "-filter_complex", vf, "-loop", "0", "-f", "gif", out]
    # Animated WebP: full colour and usually several times smaller than the GIF.
    return [ffmpeg(), *head, "-vf", f"fps={fps},{scale}", "-c:v", "libwebp_anim",
            "-lossless", "0", "-quality", "80", "-compression_level", "5", "-loop", "0",
            "-f", "webp", out]


def make_clip(src: str, start: float, end: float, out: str, fmt: str = "gif",
              width: int = 480, fps: int = 15,
              progress: Callable[[float, str], None] | None = None,
              cancelled: Callable[[], bool] = lambda: False) -> Path:
    cmd = clip_args(src, start, end, out, fmt, width, fps)
    total = end - start
    p = subprocess.Popen(cmd + ["-progress", "pipe:1", "-nostats"], stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         creationflags=NO_WINDOW)
    assert p.stdout is not None
    for line in p.stdout:
        if cancelled():
            p.kill()
            p.wait()
            Path(out).unlink(missing_ok=True)
            raise ClipError("Cancelled.")
        m = re.match(r"out_time_us=(\d+)", line)
        if m and progress and total > 0:
            progress(min(1.0, int(m.group(1)) / 1e6 / total), "Making the clip")
    err = p.stderr.read() if p.stderr else ""
    if p.wait() != 0 or not Path(out).is_file():
        raise ClipError("FFmpeg couldn't make the clip:\n" + err.strip()[-400:])
    return Path(out)
