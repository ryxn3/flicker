"""Output file naming. Never overwrites anything that already exists."""
from __future__ import annotations

import os
import threading
from pathlib import Path

# Names handed out in this process. Jobs run in parallel and only create their output
# at the end, so "doesn't exist yet" alone would let two jobs pick the same name.
_reserved: set[str] = set()
_lock = threading.Lock()


def output_path(src: str | Path, ext: str, out_dir: str | Path | None = None,
                suffix: str = "converted") -> Path:
    """``video.mp4`` -> ``video (converted).mov``; adds `` 2``, `` 3``... on collision.

    ``suffix=""`` gives ``video.mov`` (used when the original will be replaced).
    The returned name is reserved, so parallel callers always get different names.
    """
    src = Path(src)
    folder = Path(out_dir) if out_dir else src.parent
    stem = f"{src.stem} ({suffix})" if suffix else src.stem
    candidate = folder / f"{stem}{ext}"
    n = 2
    with _lock:
        while candidate.exists() or os.path.normcase(str(candidate)) in _reserved:
            tag = f"{suffix} {n}" if suffix else str(n)
            candidate = folder / (f"{src.stem} ({tag}){ext}")
            n += 1
        _reserved.add(os.path.normcase(str(candidate)))
    return candidate


def parse_size(text: str) -> int:
    """'25MB' / '8 mb' / '1.5GB' / '700k' / '1048576' -> bytes. Uses 1 MB = 1,000,000 bytes,
    matching how Discord/email limits are usually quoted."""
    t = text.strip().upper().replace(" ", "").removesuffix("B")
    mult = 1
    for unit, m in (("K", 10**3), ("M", 10**6), ("G", 10**9)):
        if t.endswith(unit):
            t, mult = t[:-1], m
            break
    try:
        value = float(t)
    except ValueError:
        raise ValueError(f"Can't understand size '{text}'. Try e.g. 25MB.") from None
    if value <= 0:
        raise ValueError("Size must be greater than zero.")
    return int(value * mult)


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.1f} GB"
