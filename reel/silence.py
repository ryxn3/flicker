"""Reel -> Remove silence: find the quiet parts of clips' sound and cut them out.

ffmpeg's ``silencedetect`` finds quiet stretches in each media file once (cached per
file and setting). The quiet parts inside the chosen clips become timeline ranges; each
range is cut out of every unlocked track and everything after it moves left, so picture,
sound and titles stay in sync.
"""
from __future__ import annotations

import math
import re
import subprocess
from functools import lru_cache

from reel import ops
from reel.model import Clip, Project

_START = re.compile(r"silence_start:\s*(-?[\d.]+)")
_END = re.compile(r"silence_end:\s*(-?[\d.]+)")


@lru_cache(maxsize=64)
def detect(path: str, threshold_db: float = -35.0, min_seconds: float = 0.6,
           mtime: float = 0.0) -> tuple[tuple[float, float], ...]:
    """Quiet stretches of ``path`` as (start, end) seconds in the file."""
    from flicker.tools.ffbin import ffmpeg
    cmd = [ffmpeg(), "-hide_banner", "-nostats", "-i", path, "-vn", "-sn", "-dn",
           "-af", f"silencedetect=noise={threshold_db}dB:d={min_seconds}", "-f", "null", "-"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    r = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.PIPE, text=True, errors="replace", creationflags=flags)
    out: list[tuple[float, float]] = []
    start = None
    for line in r.stderr.splitlines():
        if m := _START.search(line):
            start = max(0.0, float(m.group(1)))
        elif (m := _END.search(line)) and start is not None:
            out.append((start, float(m.group(1))))
            start = None
    if start is not None:                       # quiet until the end of the file
        out.append((start, float("inf")))
    return tuple(out)


def _merge(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for a, b in sorted(ranges):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def _subtract(ranges: list[tuple[int, int]], holes: list[tuple[int, int]]):
    out = []
    for a, b in ranges:
        for h0, h1 in holes:
            if h1 <= a or h0 >= b:
                continue
            if h0 > a:
                out.append((a, h0))
            a = max(a, h1)
            if a >= b:
                break
        if a < b:
            out.append((a, b))
    return out


def timeline_ranges(project: Project, clips: list[Clip], silences: dict[str, tuple],
                    keep_seconds: float = 0.15) -> list[tuple[int, int]]:
    """Frame ranges [a, b) to cut, merged and sorted: where the chosen clips are quiet and
    none of them has sound. ``keep_seconds`` of each quiet part is left at both ends so
    words don't get clipped."""
    fps = project.fps
    quiet: list[tuple[int, int]] = []
    loud: list[tuple[int, int]] = []
    for c in clips:
        if c.kind == "video" and not _has_audio(project, c) or c.kind == "title":
            continue
        cq = []
        for s, e in silences.get(c.media, ()):
            s, e = s + keep_seconds, e - keep_seconds
            lo, hi = max(s, c.src_in), min(e, c.src_out(fps))
            if hi <= lo:
                continue
            a = c.start + math.ceil((lo - c.src_in) / c.speed * fps - 1e-6)
            b = min(c.end, c.start + math.floor((hi - c.src_in) / c.speed * fps + 1e-6))
            if b - a >= 2:
                cq.append((a, b))
        quiet += cq
        loud += _subtract([(c.start, c.end)], _merge(cq))
    return [r for r in _subtract(_merge(quiet), _merge(loud)) if r[1] - r[0] >= 2]


def _has_audio(project: Project, clip: Clip) -> bool:
    m = project.media_by_id(clip.media)
    return bool(m and m.has_audio)


def cut_ranges(project: Project, ranges: list[tuple[int, int]]) -> int:
    """Cut each range out of every unlocked track (right to left, so earlier ranges keep
    their positions). Returns the frames removed."""
    tracks = [t for t in project.tracks() if not t.lock]
    ids = [t.id for t in tracks]
    removed = 0
    for a, b in sorted(ranges, reverse=True):
        # Blade at both ends (split pieces of linked clips stay linked), drop what's
        # between, then close the gap.
        ops.split_at(project, a, ids)
        ops.split_at(project, b, ids)
        for t in tracks:
            t.clips = [c for c in t.clips if not (c.start >= a and c.end <= b)]
            ops.shift_after(t, b, -(b - a))
        removed += b - a
    ops.tidy(project)
    return removed


def sound_clips(project: Project, clips: list[Clip]) -> list[Clip]:
    """The clips whose sound decides what's quiet: the audio clips among ``clips`` (and
    those linked to them); a video clip with no linked audio clip counts itself."""
    by_link = {}
    for c in project.clips():
        if c.link:
            by_link.setdefault(c.link, []).append(c)
    out: dict[int, Clip] = {}
    for c in clips:
        group = by_link.get(c.link, [c]) if c.link else [c]
        audio = [g for g in group if g.kind == "audio"]
        for g in audio or [g for g in group if g.kind == "video"]:
            out[g.id] = g
    return list(out.values())

