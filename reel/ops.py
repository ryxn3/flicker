"""Edit operations on a :class:`~reel.model.Project` (UI-free, so they are unit tested).

Every function mutates the project in place and keeps the invariants the renderer relies
on: clips on a track never overlap, are sorted, and a clip only keeps its in-transition
while a clip still ends exactly where it starts. Locked tracks are never changed.

:class:`History` gives undo/redo by snapshotting the project after each edit (projects are
small JSON documents, so snapshots are cheap and can't drift out of sync).
"""
from __future__ import annotations

import copy
import math
from typing import Iterable

from reel.model import Clip, Media, Project, Title, Track, Transition, TRANSITIONS

MIN_LEN = 1


# --------------------------------------------------------------------------- helpers
def tidy(project: Project, tracks: Iterable[Track] | None = None) -> None:
    """Sort clips and drop transitions that no longer sit on a cut."""
    for t in tracks if tracks is not None else project.tracks():
        t.sort()
        for c in t.clips:
            if c.transition is None:
                continue
            prev = t.previous(c)
            if prev is None:
                c.transition = None
                continue
            limit = min(prev.length, c.length)
            c.transition.frames = max(1, min(c.transition.frames, limit))


def max_src_seconds(project: Project, clip: Clip) -> float:
    """How much source the clip could show at most (inf for stills and titles)."""
    m = project.media_for(clip)
    if clip.kind == "title" or m is None or m.still:
        return math.inf
    return m.duration


def split_clip(project: Project, clip: Clip, frame: int) -> Clip | None:
    """Cut ``clip`` at ``frame``; returns the new right-hand clip (None if not inside)."""
    if not clip.start < frame < clip.end:
        return None
    track = project.track_of(clip)
    right = copy.deepcopy(clip)
    right.id = project.new_id()
    cut = frame - clip.start
    right.start = frame
    right.length = clip.length - cut
    right.src_in = clip.src_in + cut / project.fps * clip.speed
    right.transition = None
    right.fade_in = 0.0
    clip.fade_out = 0.0
    clip.length = cut
    track.clips.append(right)
    track.sort()
    return right


def split_linked(project: Project, clips: list[Clip], frame: int) -> list[Clip]:
    """Split several clips at one frame; right halves of linked clips stay linked."""
    out = []
    new_links: dict[int, int] = {}
    for c in clips:
        r = split_clip(project, c, frame)
        if r is None:
            continue
        if c.link:
            r.link = new_links.setdefault(c.link, project.new_id())
        out.append(r)
    tidy(project)
    return out


def split_at(project: Project, frame: int, track_ids: Iterable[int] | None = None) -> list[Clip]:
    """Blade every (unlocked) track, or just ``track_ids``, at ``frame``."""
    tracks = [t for t in project.tracks() if not t.lock
              and (track_ids is None or t.id in set(track_ids))]
    hits = [c for t in tracks for c in t.clips if c.start < frame < c.end]
    return split_linked(project, hits, frame)


def clear_range(project: Project, track: Track, a: int, b: int,
                keep: Iterable[Clip] = ()) -> None:
    """Make [a, b) empty on ``track`` (trims, splits or removes what's there)."""
    if b <= a:
        return
    keep_ids = {c.id for c in keep}
    for c in list(track.clips):
        if c.id in keep_ids or c.end <= a or c.start >= b:
            continue
        if c.start < a and c.end > b:            # covers the range: split around it
            right = split_clip(project, c, b)
            c.length = a - c.start
            if c.link and right is not None:
                right.link = 0
        elif c.start < a:                        # sticks in from the left
            c.length = a - c.start
            c.fade_out = 0.0
        elif c.end > b:                          # sticks in from the right
            cut = b - c.start
            c.src_in += cut / project.fps * c.speed
            c.start = b
            c.length -= cut
            c.transition = None
            c.fade_in = 0.0
        else:
            track.clips.remove(c)
    tidy(project, [track])


def shift_after(track: Track, frame: int, delta: int, exclude: Iterable[Clip] = ()) -> None:
    ex = {c.id for c in exclude}
    for c in track.clips:
        if c.start >= frame and c.id not in ex:
            c.start += delta


def insert_space(project: Project, frame: int, length: int,
                 tracks: Iterable[Track] | None = None) -> None:
    """Open a gap of ``length`` frames at ``frame`` (splitting clips that cross it)."""
    tracks = [t for t in (tracks if tracks is not None else project.tracks()) if not t.lock]
    for t in tracks:
        for c in [c for c in t.clips if c.start < frame < c.end]:
            split_clip(project, c, frame)
        shift_after(t, frame, length)
    tidy(project)


# --------------------------------------------------------------------------- placing
def make_clips(project: Project, media: Media, start: int, src_in: float = 0.0,
               length: int | None = None) -> list[Clip]:
    """New (unplaced) clips for ``media``: video and/or audio, linked when both."""
    if length is None:
        avail = media.frames(project.fps) if media.still else \
            max(1, math.floor((media.duration - src_in) * project.fps + 1e-6))
        length = avail
    out = []
    if media.has_video or media.still:
        out.append(Clip(id=project.new_id(), kind="video", media=media.id, start=start,
                        length=length, src_in=src_in, name=media.name))
    if media.has_audio and not media.still:
        out.append(Clip(id=project.new_id(), kind="audio", media=media.id, start=start,
                        length=length, src_in=src_in, name=media.name))
    if len(out) == 2:
        link = project.new_id()
        for c in out:
            c.link = link
    return out


def target_track(project: Project, kind: str, preferred: Track | None) -> Track | None:
    """``preferred`` if it fits ``kind`` and isn't locked, else the first unlocked one
    (a track is added when every one is locked)."""
    if preferred is not None and preferred.kind == kind and not preferred.lock:
        return preferred
    t = next((t for t in project.track_list(kind) if not t.lock), None)
    return t or project.add_track(kind)


def place(project: Project, clips: list[Clip], tracks: dict[str, Track],
          mode: str = "overwrite") -> list[Clip]:
    """Put new clips on the timeline. ``tracks`` maps clip kind ("video"/"audio"/"title";
    titles use the video track) to the target track. ``mode``: overwrite | insert."""
    if not clips:
        return []
    start = min(c.start for c in clips)
    length = max(c.end for c in clips) - start
    targets = {c.id: tracks["audio" if c.kind == "audio" else "video"] for c in clips}
    if mode == "insert":
        insert_space(project, start, length)
    for c in clips:
        t = targets[c.id]
        clear_range(project, t, c.start, c.end)
        t.clips.append(c)
    tidy(project)
    return clips


def add_title(project: Project, track: Track, start: int, seconds: float = 5.0,
              text: str = "Title") -> Clip:
    c = Clip(id=project.new_id(), kind="title", start=start, length=project.frames(seconds),
             title=Title(text=text), name=text)
    clear_range(project, track, c.start, c.end)
    track.clips.append(c)
    tidy(project, [track])
    return c


# --------------------------------------------------------------------------- moving
def move_clips(project: Project, clips: list[Clip], delta: int,
               track_delta: int | dict[str, int] = 0) -> bool:
    """Move clips by ``delta`` frames and ``track_delta`` tracks (within their kind; video
    up = higher number; a dict gives a delta per kind, e.g. {"video": 1, "audio": 0}).
    Whatever they land on is overwritten. Returns False if the move isn't possible
    (before 0, no such track, locked track)."""
    if not clips:
        return False
    plan = []
    for c in clips:
        src = project.track_of(c)
        if src is None or src.lock:
            return False
        lst = project.track_list(src.kind)
        td = track_delta.get(src.kind, 0) if isinstance(track_delta, dict) else track_delta
        i = lst.index(src) + td
        if not 0 <= i < len(lst) or lst[i].lock or c.start + delta < 0:
            return False
        plan.append((c, src, lst[i]))
    for c, src, _dst in plan:
        src.clips.remove(c)
    for c, _src, dst in plan:
        c.start += delta
        clear_range(project, dst, c.start, c.end)
    for c, _src, dst in plan:
        dst.clips.append(c)
    tidy(project)
    return True


# --------------------------------------------------------------------------- trimming
def trim_limits(project: Project, clip: Clip, edge: str, ripple: bool = False) -> tuple[int, int]:
    """Allowed (min, max) delta in frames for trimming ``edge`` ("start"/"end")."""
    track = project.track_of(clip)
    fps = project.fps
    max_src = max_src_seconds(project, clip)
    if edge == "start":
        # earlier start needs source before src_in; later start keeps >= 1 frame
        lo = -math.floor(clip.src_in / clip.speed * fps + 1e-6)
        if not ripple:
            prev_end = max((c.end for c in track.clips if c is not clip and c.end <= clip.start),
                           default=0)
            lo = max(lo, prev_end - clip.start)
        lo = max(lo, -clip.start) if not ripple else lo
        hi = clip.length - MIN_LEN
    else:
        lo = MIN_LEN - clip.length
        if max_src == math.inf:
            hi = 10 ** 9
        else:
            hi = math.floor((max_src - clip.src_out(fps)) / clip.speed * fps + 1e-6)
        if not ripple:
            nxt = min((c.start for c in track.clips if c is not clip and c.start >= clip.end),
                      default=10 ** 9)
            hi = min(hi, nxt - clip.end)
    return lo, max(lo, hi)


def trim(project: Project, clips: list[Clip], edge: str, delta: int,
         ripple: bool = False) -> int:
    """Trim the ``edge`` of each clip by ``delta`` frames (clamped so every clip stays
    valid). ``ripple`` keeps the clip's start and shifts later clips on the same tracks
    instead of leaving/closing a gap. Returns the delta applied."""
    clips = [c for c in clips if not project.track_of(c).lock]
    if not clips or not delta:
        return 0
    lo, hi = -10 ** 9, 10 ** 9
    for c in clips:
        a, b = trim_limits(project, c, edge, ripple)
        lo, hi = max(lo, a), min(hi, b)
    if lo > hi:
        return 0
    delta = max(lo, min(hi, delta))
    if not delta:
        return 0
    fps = project.fps
    for c in clips:
        track = project.track_of(c)
        if edge == "start":
            old_end = c.end
            c.src_in += delta / fps * c.speed
            c.length -= delta
            if ripple:
                shift_after(track, old_end, -delta, exclude=[c])
            else:
                c.start += delta
        else:
            old_end = c.end
            if ripple:
                shift_after(track, old_end, delta, exclude=[c])
            c.length += delta
        c.src_in = max(0.0, c.src_in)
    tidy(project)
    return delta


def slip(project: Project, clips: list[Clip], delta: int) -> int:
    """Show a different part of the source without moving the clip (frames of source)."""
    fps = project.fps
    lo, hi = -10 ** 9, 10 ** 9
    for c in clips:
        lo = max(lo, -math.floor(c.src_in / c.speed * fps + 1e-6))
        m = max_src_seconds(project, c)
        if m != math.inf:
            hi = min(hi, math.floor((m - c.src_out(fps)) / c.speed * fps + 1e-6))
    delta = max(lo, min(hi, delta))
    for c in clips:
        c.src_in = max(0.0, c.src_in + delta / fps * c.speed)
    return delta


def set_speed(project: Project, clip: Clip, speed: float) -> None:
    """Change speed keeping the same source range (the clip gets longer/shorter);
    later clips on the track are pushed rather than overwritten."""
    speed = max(0.1, min(16.0, speed))
    src = clip.src_seconds(project.fps)
    new_len = max(1, round(src / speed * project.fps))
    targets = [c for c in project.linked(clip)]
    for c in targets:
        track = project.track_of(c)
        old_end = c.end
        c.speed = speed
        diff = new_len - c.length
        c.length = new_len
        if diff:
            shift_after(track, old_end, diff, exclude=[c])
    tidy(project)


# --------------------------------------------------------------------------- deleting
def lift(project: Project, clips: list[Clip]) -> None:
    """Delete clips, leaving gaps."""
    for c in clips:
        t = project.track_of(c)
        if t is not None and not t.lock:
            t.clips.remove(c)
    tidy(project)


def ripple_delete(project: Project, clips: list[Clip]) -> None:
    """Delete clips and close the gaps they leave on their tracks."""
    by_track: dict[int, list[Clip]] = {}
    for c in clips:
        t = project.track_of(c)
        if t is not None and not t.lock:
            by_track.setdefault(t.id, []).append(c)
    for tid, cs in by_track.items():
        t = project.track(tid)
        for c in sorted(cs, key=lambda c: -c.start):
            t.clips.remove(c)
            shift_after(t, c.end, -c.length)
    tidy(project)


def gap_at(track: Track, frame: int) -> tuple[int, int] | None:
    """The empty range [a, b) around ``frame`` with a clip after it, if any."""
    if track.clip_at(frame) is not None:
        return None
    a = max((c.end for c in track.clips if c.end <= frame), default=0)
    b = min((c.start for c in track.clips if c.start > frame), default=None)
    return None if b is None else (a, b)


def close_gap(project: Project, track: Track, frame: int) -> bool:
    if track.lock:
        return False
    g = gap_at(track, frame)
    if g is None:
        return False
    a, b = g
    shift_after(track, b, a - b)
    tidy(project, [track])
    return True


# --------------------------------------------------------------------------- links
def link(project: Project, clips: list[Clip]) -> None:
    if len(clips) < 2:
        return
    lid = project.new_id()
    for c in clips:
        c.link = lid


def unlink(project: Project, clips: list[Clip]) -> None:
    for c in clips:
        c.link = 0


# --------------------------------------------------------------------------- transitions
def add_transition(project: Project, clip: Clip, kind: str = "dissolve",
                   frames: int | None = None) -> bool:
    """Blend into ``clip`` from the clip that ends where it starts."""
    if kind not in TRANSITIONS:
        raise ValueError(kind)
    track = project.track_of(clip)
    if track is None or track.lock or track.previous(clip) is None:
        return False
    if track.kind == "audio" and kind != "dissolve":
        kind = "dissolve"                     # sound only crossfades
    clip.transition = Transition(kind=kind, frames=frames or round(project.fps / 2))
    tidy(project, [track])
    return True


def cut_near(project: Project, track: Track, frame: int) -> Clip | None:
    """The clip whose start is the cut (between two touching clips) nearest ``frame``."""
    cuts = [c for c in track.clips if track.previous(c) is not None]
    return min(cuts, key=lambda c: abs(c.start - frame), default=None)


# --------------------------------------------------------------------------- project
def change_fps(project: Project, fps: float) -> None:
    """New frame rate; clips keep their times (rounded to the new frames)."""
    k = fps / project.fps
    if abs(k - 1) < 1e-9:
        return
    for c in project.clips():
        end = round(c.end * k)
        c.start = round(c.start * k)
        c.length = max(1, end - c.start)
        if c.transition is not None:
            c.transition.frames = max(1, round(c.transition.frames * k))
    for attr in ("mark_in", "mark_out"):
        v = getattr(project, attr)
        if v is not None:
            setattr(project, attr, round(v * k))
    project.playhead = round(project.playhead * k)
    project.fps = fps
    tidy(project)


# --------------------------------------------------------------------------- navigation
def edit_points(project: Project) -> list[int]:
    pts = {0}
    for c in project.clips():
        pts.add(c.start)
        pts.add(c.end)
    return sorted(pts)


def snap(project: Project, frame: int, threshold: int, exclude: Iterable[Clip] = (),
         extra: Iterable[int] = ()) -> int | None:
    """Nearest snap point (clip edges, playhead, marks, 0) within ``threshold`` frames."""
    ex = {c.id for c in exclude}
    pts = {0, project.playhead, *extra}
    for m in (project.mark_in, project.mark_out):
        if m is not None:
            pts.add(m)
    for c in project.clips():
        if c.id not in ex:
            pts.add(c.start)
            pts.add(c.end)
    best = min(pts, key=lambda p: abs(p - frame))
    return best if abs(best - frame) <= threshold else None


# --------------------------------------------------------------------------- history
class History:
    """Undo/redo by whole-project snapshots."""

    def __init__(self, project: Project, limit: int = 200) -> None:
        self.limit = limit
        self.states: list[tuple[str, dict]] = [("", project.to_dict())]
        self.index = 0
        self.saved_index = 0

    def commit(self, project: Project, label: str) -> None:
        state = project.to_dict()
        if state == self.states[self.index][1]:
            return                                 # nothing changed
        del self.states[self.index + 1:]
        self.states.append((label, state))
        if len(self.states) > self.limit:
            self.states.pop(0)
            self.saved_index -= 1
        self.index = len(self.states) - 1

    def can_undo(self) -> bool:
        return self.index > 0

    def can_redo(self) -> bool:
        return self.index < len(self.states) - 1

    def undo_label(self) -> str:
        return self.states[self.index][0] if self.can_undo() else ""

    def redo_label(self) -> str:
        return self.states[self.index + 1][0] if self.can_redo() else ""

    def undo(self) -> Project | None:
        if not self.can_undo():
            return None
        self.index -= 1
        return Project.from_dict(copy.deepcopy(self.states[self.index][1]))

    def redo(self) -> Project | None:
        if not self.can_redo():
            return None
        self.index += 1
        return Project.from_dict(copy.deepcopy(self.states[self.index][1]))

    def mark_saved(self) -> None:
        self.saved_index = self.index

    def dirty(self) -> bool:
        return self.index != self.saved_index
