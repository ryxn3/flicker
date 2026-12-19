"""Small pure helpers (kept Qt-free so they are trivially unit-testable)."""
from __future__ import annotations


def natural_key(text: str) -> list:
    """Sort key so 'ep2' < 'ep10' (natural order), case-insensitive."""
    import re
    return [int(p) if p.isdigit() else p.casefold() for p in re.split(r"(\d+)", text)]


def parse_time(text: str) -> float:
    """'83.5', '1:23.5' or '0:01:23' -> seconds."""
    parts = text.strip().split(":")
    if not 1 <= len(parts) <= 3:
        raise ValueError(f"Can't understand time '{text}'. Use e.g. 1:23 or 83.5.")
    try:
        total = 0.0
        for p in parts:
            total = total * 60 + float(p)
    except ValueError:
        raise ValueError(f"Can't understand time '{text}'. Use e.g. 1:23 or 83.5.") from None
    if total < 0:
        raise ValueError("Times can't be negative.")
    return total


def format_time(seconds: float | None) -> str:
    """Format seconds as M:SS, or H:MM:SS for an hour or more. Negative/None -> 0:00."""
    if not seconds or seconds < 0:
        seconds = 0
    s = int(seconds)
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
