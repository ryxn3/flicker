"""Reel's project model: media, tracks, clips, titles and transitions.

Timeline positions (``Clip.start``, ``Clip.length``, marks, playhead) are whole frames at
the project frame rate, so cuts always land on frames. Source positions
(``Clip.src_in``) are seconds into the media file, because sources have their own frame
rates. A clip shows ``length / fps * speed`` seconds of its source.

Video tracks are listed bottom to top (``video_tracks[0]`` is V1, drawn first, so higher
tracks cover lower ones). A media file with picture and sound becomes two *linked* clips:
a video clip on a video track and an audio clip on an audio track (same ``link`` id), as
in other editors. A clip's in-transition (``Clip.transition``) blends it with the clip
that ends exactly where it starts on the same track.

Projects are saved as JSON (``.reel``).
"""
from __future__ import annotations

import copy
import json
import math
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from flicker.tools.edit import Color

FORMAT_VERSION = 1
PROJECT_EXT = ".reel"
STILL_SECONDS = 5.0          # default length of a photo or title on the timeline
TRANSITIONS = {               # key: label
    "dissolve": "Cross dissolve",
    "dip": "Dip to black",
    "wipe_left": "Wipe (left to right)",
    "wipe_right": "Wipe (right to left)",
    "slide_left": "Slide in from the right",
    "slide_right": "Slide in from the left",
}
FPS_CHOICES = (23.976, 24.0, 25.0, 29.97, 30.0, 50.0, 59.94, 60.0)


def fps_rational(fps: float) -> str:
    """FFmpeg rate text: NTSC rates as exact fractions."""
    for ntsc, text in ((23.976, "24000/1001"), (29.97, "30000/1001"), (59.94, "60000/1001")):
        if abs(fps - ntsc) < 0.01:
            return text
    return f"{fps:.6g}"


def snap_fps(fps: float) -> float:
    """A media frame rate turned into the nearest usual project rate."""
    if fps <= 0:
        return 30.0
    return min(FPS_CHOICES, key=lambda f: abs(f - fps))


def _load(cls, d: dict | None):
    """Dataclass from a dict, ignoring unknown keys (newer files keep loading)."""
    if d is None:
        return None
    names = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in d.items() if k in names})


# --------------------------------------------------------------------------- pieces
@dataclass
class Media:
    id: str
    path: str
    name: str = ""
    duration: float = 0.0          # seconds (0 for stills)
    width: int = 0
    height: int = 0
    fps: float = 0.0
    has_video: bool = False
    has_audio: bool = False
    still: bool = False            # photo: any length on the timeline

    def __post_init__(self) -> None:
        if not self.name:
            self.name = Path(self.path).name

    def frames(self, fps: float) -> int:
        """Usable length in project frames (stills: the default still length)."""
        if self.still:
            return round(STILL_SECONDS * fps)
        return max(1, math.floor(self.duration * fps + 1e-6))

    @property
    def kind(self) -> str:
        return "image" if self.still else "video" if self.has_video else "audio"


@dataclass
class Transform:
    zoom: float = 1.0              # 1 = fit the frame
    x: float = 0.0                 # offset from the centre, in project pixels
    y: float = 0.0
    rotation: float = 0.0          # degrees, clockwise
    flip_h: bool = False
    flip_v: bool = False
    crop_left: int = 0             # source pixels
    crop_right: int = 0
    crop_top: int = 0
    crop_bottom: int = 0

    def is_default(self) -> bool:
        return self == Transform()


@dataclass
class Title:
    text: str = "Title"
    font: str = "Arial"
    size: int = 96                 # pixels at the project height
    color: str = "#ffffff"
    bold: bool = False
    x: float = 0.5                 # 0 = left edge, 1 = right edge
    y: float = 0.5
    outline: int = 0               # pixels
    outline_color: str = "#000000"
    box: bool = False
    box_color: str = "#000000"
    box_opacity: float = 0.6
    background: str = ""           # "" = transparent, else a solid colour behind the text


@dataclass
class Transition:
    kind: str = "dissolve"
    frames: int = 15


@dataclass
class Clip:
    id: int
    kind: str                      # "video" | "audio" | "title"
    media: str = ""                # Media.id ("" for titles)
    start: int = 0                 # timeline frame
    length: int = 1                # frames
    src_in: float = 0.0            # seconds into the media
    speed: float = 1.0
    link: int = 0                  # clips with the same non-zero link move together
    enabled: bool = True
    name: str = ""
    # picture
    transform: Transform = field(default_factory=Transform)
    opacity: float = 1.0
    color: Color = field(default_factory=Color)
    fade_in: float = 0.0           # seconds (video: from/to transparent, audio: silence)
    fade_out: float = 0.0
    # sound
    volume_db: float = 0.0
    # titles
    title: Title | None = None
    # blend from the previous clip on the same track
    transition: Transition | None = None

    @property
    def end(self) -> int:
        return self.start + self.length

    def src_seconds(self, fps: float) -> float:
        """Seconds of source used."""
        return self.length / fps * self.speed

    def src_out(self, fps: float) -> float:
        return self.src_in + self.src_seconds(fps)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Clip":
        d = dict(d)
        d["transform"] = _load(Transform, d.get("transform")) or Transform()
        d["color"] = _load(Color, d.get("color")) or Color()
        d["title"] = _load(Title, d.get("title"))
        d["transition"] = _load(Transition, d.get("transition"))
        return _load(cls, d)


@dataclass
class Track:
    id: int
    kind: str                      # "video" | "audio"
    name: str = ""                 # "" = automatic (V1, A2, ...)
    mute: bool = False             # video: hidden
    solo: bool = False             # audio only
    lock: bool = False
    clips: list[Clip] = field(default_factory=list)

    def sort(self) -> None:
        self.clips.sort(key=lambda c: (c.start, c.id))

    def clip_at(self, frame: int) -> Clip | None:
        return next((c for c in self.clips if c.start <= frame < c.end), None)

    def previous(self, clip: Clip) -> Clip | None:
        """The clip that ends exactly where ``clip`` starts."""
        return next((c for c in self.clips if c is not clip and c.end == clip.start), None)

    def following(self, clip: Clip) -> Clip | None:
        return next((c for c in self.clips if c is not clip and c.start == clip.end), None)

    def to_dict(self) -> dict:
        d = {f.name: getattr(self, f.name) for f in fields(self) if f.name != "clips"}
        d["clips"] = [c.to_dict() for c in sorted(self.clips, key=lambda c: c.start)]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Track":
        t = _load(cls, {k: v for k, v in d.items() if k != "clips"})
        t.clips = [Clip.from_dict(c) for c in d.get("clips", [])]
        t.sort()
        return t


# --------------------------------------------------------------------------- project
@dataclass
class Project:
    name: str = "Untitled"
    width: int = 1920
    height: int = 1080
    fps: float = 30.0
    media: list[Media] = field(default_factory=list)
    video_tracks: list[Track] = field(default_factory=list)
    audio_tracks: list[Track] = field(default_factory=list)
    mark_in: int | None = None
    mark_out: int | None = None
    playhead: int = 0
    next_id: int = 1
    path: str = ""                 # where it was saved (not stored in the file)

    @classmethod
    def new(cls, **kw) -> "Project":
        p = cls(**kw)
        if not p.video_tracks:
            p.add_track("video")
            p.add_track("video")
        if not p.audio_tracks:
            p.add_track("audio")
            p.add_track("audio")
        return p

    # ------------------------------------------------------------------ ids
    def new_id(self) -> int:
        i = self.next_id
        self.next_id += 1
        return i

    # ------------------------------------------------------------------ lookup
    def tracks(self) -> list[Track]:
        return [*self.video_tracks, *self.audio_tracks]

    def track(self, track_id: int) -> Track | None:
        return next((t for t in self.tracks() if t.id == track_id), None)

    def track_list(self, kind: str) -> list[Track]:
        return self.video_tracks if kind == "video" else self.audio_tracks

    def track_name(self, t: Track) -> str:
        if t.name:
            return t.name
        lst = self.track_list(t.kind)
        return ("V" if t.kind == "video" else "A") + str(lst.index(t) + 1)

    def clips(self) -> list[Clip]:
        return [c for t in self.tracks() for c in t.clips]

    def clip(self, clip_id: int) -> Clip | None:
        return next((c for c in self.clips() if c.id == clip_id), None)

    def track_of(self, clip: Clip | int) -> Track | None:
        cid = clip if isinstance(clip, int) else clip.id
        return next((t for t in self.tracks() if any(c.id == cid for c in t.clips)), None)

    def linked(self, clip: Clip) -> list[Clip]:
        """The clip and its linked partners."""
        if not clip.link:
            return [clip]
        return [c for c in self.clips() if c.link == clip.link]

    def media_by_id(self, media_id: str) -> Media | None:
        return next((m for m in self.media if m.id == media_id), None)

    def media_for(self, clip: Clip) -> Media | None:
        return self.media_by_id(clip.media) if clip.media else None

    def duration(self) -> int:
        """Timeline length in frames (end of the last clip)."""
        return max((c.end for c in self.clips()), default=0)

    def seconds(self, frames: int | float) -> float:
        return frames / self.fps

    def frames(self, seconds: float) -> int:
        return round(seconds * self.fps)

    def timecode(self, frame: int) -> str:
        """HH:MM:SS:FF."""
        fps = round(self.fps)
        frame = max(0, int(frame))
        s, f = divmod(frame, fps)
        h, rem = divmod(s, 3600)
        m, s = divmod(rem, 60)
        return f"{h:02d}:{m:02d}:{s:02d}:{f:02d}"

    # ------------------------------------------------------------------ tracks
    def add_track(self, kind: str) -> Track:
        t = Track(id=self.new_id(), kind=kind)
        self.track_list(kind).append(t)
        return t

    def remove_track(self, track_id: int) -> bool:
        t = self.track(track_id)
        if t is None or len(self.track_list(t.kind)) <= 1:
            return False
        self.track_list(t.kind).remove(t)
        return True

    def soloing(self) -> bool:
        return any(t.solo for t in self.audio_tracks)

    def audible(self, t: Track) -> bool:
        if t.kind == "video":
            return not t.mute
        return not t.mute and (t.solo or not self.soloing())

    # ------------------------------------------------------------------ media
    def add_media(self, m: Media) -> Media:
        same = next((x for x in self.media if os.path.normcase(x.path) == os.path.normcase(m.path)),
                    None)
        if same:
            return same
        self.media.append(m)
        return m

    def remove_media(self, media_id: str) -> None:
        self.media = [m for m in self.media if m.id != media_id]
        for t in self.tracks():
            t.clips = [c for c in t.clips if c.media != media_id]

    # ------------------------------------------------------------------ persistence
    def to_dict(self) -> dict:
        return {
            "format": "reel-project", "version": FORMAT_VERSION,
            "name": self.name, "width": self.width, "height": self.height, "fps": self.fps,
            "media": [asdict(m) for m in self.media],
            "video_tracks": [t.to_dict() for t in self.video_tracks],
            "audio_tracks": [t.to_dict() for t in self.audio_tracks],
            "mark_in": self.mark_in, "mark_out": self.mark_out, "playhead": self.playhead,
            "next_id": self.next_id,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Project":
        if d.get("format") not in (None, "reel-project"):
            raise ValueError("This is not a Reel project.")
        p = cls(name=d.get("name", "Untitled"), width=int(d.get("width", 1920)),
                height=int(d.get("height", 1080)), fps=float(d.get("fps", 30.0)),
                mark_in=d.get("mark_in"), mark_out=d.get("mark_out"),
                playhead=int(d.get("playhead", 0)), next_id=int(d.get("next_id", 1)))
        p.media = [_load(Media, m) for m in d.get("media", [])]
        p.video_tracks = [Track.from_dict(t) for t in d.get("video_tracks", [])]
        p.audio_tracks = [Track.from_dict(t) for t in d.get("audio_tracks", [])]
        if not p.video_tracks:
            p.add_track("video")
        if not p.audio_tracks:
            p.add_track("audio")
        top = max([p.next_id - 1, *(c.id for c in p.clips()), *(t.id for t in p.tracks()),
                   *(c.link for c in p.clips())], default=0)
        p.next_id = top + 1
        return p

    def copy(self) -> "Project":
        c = copy.deepcopy(self)
        return c

    def save(self, path: str | Path) -> None:
        """Atomic save; media paths are stored absolute and relative to the project."""
        path = Path(path)
        d = self.to_dict()
        for m in d["media"]:
            try:
                m["relative"] = os.path.relpath(m["path"], path.parent)
            except ValueError:             # other drive
                m.pop("relative", None)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(d, indent=1), "utf-8")
        os.replace(tmp, path)
        self.path = str(path)

    @classmethod
    def load(cls, path: str | Path) -> "Project":
        path = Path(path)
        try:
            d = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError) as e:
            raise ValueError(f"The project couldn't be read: {e}") from e
        # Media moved together with the project (another drive, another PC): use the
        # relative path when the absolute one is gone.
        for m in d.get("media", []):
            rel = m.pop("relative", None)
            if rel and not Path(m.get("path", "")).exists():
                cand = (path.parent / rel).resolve()
                if cand.exists():
                    m["path"] = str(cand)
        p = cls.from_dict(d)
        p.path = str(path)
        return p

    def missing_media(self) -> list[Media]:
        return [m for m in self.media if not Path(m.path).exists()]
