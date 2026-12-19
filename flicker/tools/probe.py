"""Read media information with ffprobe."""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from flicker.tools import ffbin
from flicker.tools.errors import ToolError


@dataclass
class Stream:
    index: int
    type: str                     # video | audio | subtitle | attachment | data
    codec: str
    width: int = 0
    height: int = 0
    fps: float = 0.0
    pix_fmt: str = ""
    bit_rate: int = 0
    channels: int = 0
    sample_rate: int = 0
    sample_fmt: str = ""
    is_cover: bool = False        # attached picture (album art / thumbnail)
    language: str = ""
    title: str = ""
    rotation: int = 0             # display rotation in degrees (counter-clockwise, ffmpeg)
    filename: str = ""            # attachments (e.g. MKV cover art / fonts)
    mimetype: str = ""
    color_space: str = ""         # e.g. bt709, smpte170m ("" when the file doesn't say)
    color_range: str = ""         # tv | pc


@dataclass
class MediaInfo:
    path: str
    format_name: str = ""
    duration: float = 0.0
    size: int = 0
    bit_rate: int = 0
    streams: list[Stream] = field(default_factory=list)
    tags: dict[str, str] = field(default_factory=dict)
    chapters: int = 0
    chapter_list: list[tuple[float, float, str]] = field(default_factory=list)  # start,end,title

    @property
    def video(self) -> list[Stream]:
        """Real video streams (cover art excluded)."""
        return [s for s in self.streams if s.type == "video" and not s.is_cover]

    @property
    def audio(self) -> list[Stream]:
        return [s for s in self.streams if s.type == "audio"]

    @property
    def covers(self) -> list[Stream]:
        return [s for s in self.streams if s.is_cover]

    @property
    def kind(self) -> str:
        if self.video:
            # A single-frame "video" (e.g. a PNG read via ffprobe) has no duration.
            return "video"
        return "audio" if self.audio else "unknown"


def _fps(rate: str | None) -> float:
    if not rate or rate == "0/0":
        return 0.0
    num, _, den = rate.partition("/")
    try:
        return float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        return 0.0


def _int(v) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def parse_probe(path: str, data: dict) -> MediaInfo:
    """Turn ffprobe's JSON into :class:`MediaInfo` (separate from I/O for testing)."""
    fmt = data.get("format", {})
    info = MediaInfo(
        path=path,
        format_name=fmt.get("format_name", ""),
        duration=float(fmt.get("duration") or 0),
        size=_int(fmt.get("size")),
        bit_rate=_int(fmt.get("bit_rate")),
        tags={k.lower(): v for k, v in (fmt.get("tags") or {}).items()},
        chapters=len(data.get("chapters") or []),
        chapter_list=[(float(c.get("start_time") or 0), float(c.get("end_time") or 0),
                       (c.get("tags") or {}).get("title", ""))
                      for c in data.get("chapters") or []],
    )
    for s in data.get("streams", []):
        tags = s.get("tags") or {}
        info.streams.append(Stream(
            index=s.get("index", 0),
            type=s.get("codec_type", "data"),
            codec=s.get("codec_name", "unknown"),
            width=_int(s.get("width")),
            height=_int(s.get("height")),
            fps=_fps(s.get("avg_frame_rate")) or _fps(s.get("r_frame_rate")),
            pix_fmt=s.get("pix_fmt", ""),
            color_space="" if s.get("color_space") in (None, "unknown") else s["color_space"],
            color_range="" if s.get("color_range") in (None, "unknown") else s["color_range"],
            bit_rate=_int(s.get("bit_rate")),
            channels=_int(s.get("channels")),
            sample_rate=_int(s.get("sample_rate")),
            sample_fmt=s.get("sample_fmt", ""),
            is_cover=bool((s.get("disposition") or {}).get("attached_pic")),
            language=tags.get("language", ""),
            title=tags.get("title", ""),
            rotation=next((int(float(sd.get("rotation", 0))) for sd in s.get("side_data_list", [])
                           if "rotation" in sd), 0),
            filename=tags.get("filename", ""),
            mimetype=tags.get("mimetype", ""),
        ))
    if not info.duration:  # some containers only report per-stream durations
        info.duration = max((float(s.get("duration") or 0) for s in data.get("streams", [])),
                            default=0.0)
    return info


def probe(path: str | Path) -> MediaInfo:
    path = str(path)
    if not Path(path).exists():
        raise ToolError("The file doesn't exist (it may have been moved or deleted).")
    cmd = [ffbin.ffprobe(), "-v", "error", "-print_format", "json",
           "-show_format", "-show_streams", "-show_chapters", path]
    r = subprocess.run(cmd, stdin=subprocess.DEVNULL,
                       capture_output=True, creationflags=ffbin.NO_WINDOW)
    if r.returncode != 0:
        raise ToolError("This file couldn't be read. It may be damaged or not a media file.",
                        r.stderr.decode("utf-8", "replace"))
    return parse_probe(path, json.loads(r.stdout.decode("utf-8", "replace")))
