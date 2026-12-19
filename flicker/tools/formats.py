"""Format catalogue: which file types exist, what codecs each container can hold, and
what Flicker encodes to by default. Pure data + lookups (unit tested)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

VIDEO, AUDIO, IMAGE = "video", "audio", "image"

VIDEO_EXTS = {".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".flv", ".wmv", ".ts", ".m2ts",
              ".mts", ".mpg", ".mpeg", ".3gp", ".ogv", ".vob", ".asf", ".divx", ".f4v"}
AUDIO_EXTS = {".mp3", ".flac", ".wav", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wma",
              ".aif", ".aiff", ".alac", ".ape", ".wv", ".mka", ".ac3", ".dts", ".amr"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".avif", ".heic", ".heif", ".bmp", ".tif",
              ".tiff", ".gif", ".ico", ".jfif"}


def detect_kind(path: str | Path) -> str | None:
    """Guess the media kind from the extension (fast; used to build menus).

    Ambiguous containers (e.g. .mp4 that holds only audio) are refined later via
    :func:`flicker.tools.probe.probe`.
    """
    ext = Path(path).suffix.lower()
    if ext in VIDEO_EXTS:
        return VIDEO
    if ext in AUDIO_EXTS:
        return AUDIO
    if ext in IMAGE_EXTS:
        return IMAGE
    return None


@dataclass(frozen=True)
class Target:
    """An output format the user can pick."""
    key: str                      # what the user types: "mp4", "mp3", "alac", ...
    label: str                    # menu text
    kind: str                     # VIDEO / AUDIO / IMAGE / "gif"
    ext: str                      # output extension
    muxer: str = ""               # ffmpeg -f value
    video_copy: frozenset = field(default_factory=frozenset)   # codecs that can be copied
    audio_copy: frozenset = field(default_factory=frozenset)
    video_codec: str = ""         # canonical codec when re-encoding ("h264", "vp9", ...)
    audio_codec: str = ""
    subtitles: str = "none"       # "copy" (any) | "mov_text" | "webvtt" | "none"
    cover_art: bool = False       # can hold an attached picture
    chapters: bool = False


_MP4_AUDIO = frozenset({"aac", "mp3", "ac3", "eac3", "opus", "flac", "alac"})
_PCM = frozenset({"pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le", "pcm_u8"})

TARGETS: dict[str, Target] = {t.key: t for t in [
    # ---- video containers
    Target("mp4", "MP4", VIDEO, ".mp4", "mp4", frozenset({"h264", "hevc", "av1", "mpeg4", "vp9"}),
           _MP4_AUDIO, "h264", "aac", "mov_text", True, True),
    Target("mov", "MOV", VIDEO, ".mov", "mov",
           frozenset({"h264", "hevc", "prores", "mpeg4", "mjpeg", "av1"}),
           _MP4_AUDIO | _PCM | {"pcm_s16be", "pcm_s24be"}, "h264", "aac", "mov_text", True, True),
    Target("m4v", "M4V", VIDEO, ".m4v", "mp4", frozenset({"h264", "hevc"}),
           frozenset({"aac", "ac3", "eac3", "alac"}), "h264", "aac", "mov_text", True, True),
    Target("mkv", "MKV", VIDEO, ".mkv", "matroska", frozenset({"*"}), frozenset({"*"}),
           "h264", "aac", "copy", True, True),
    Target("webm", "WebM", VIDEO, ".webm", "webm", frozenset({"vp8", "vp9", "av1"}),
           frozenset({"opus", "vorbis"}), "vp9", "opus", "webvtt", False, True),
    Target("avi", "AVI", VIDEO, ".avi", "avi", frozenset({"mpeg4", "h264", "mjpeg", "msmpeg4v3"}),
           frozenset({"mp3", "ac3", "pcm_s16le"}), "mpeg4", "mp3"),
    Target("flv", "FLV", VIDEO, ".flv", "flv", frozenset({"h264"}), frozenset({"aac", "mp3"}),
           "h264", "aac"),
    Target("wmv", "WMV", VIDEO, ".wmv", "asf", frozenset({"wmv2", "wmv1", "msmpeg4v3"}),
           frozenset({"wmav2", "wmav1"}), "wmv2", "wmav2"),
    Target("gif", "GIF (animated)", "gif", ".gif", "gif"),
    # ---- audio formats (also used for "Extract audio" from videos)
    Target("mp3", "MP3", AUDIO, ".mp3", "mp3", audio_copy=frozenset({"mp3"}), audio_codec="mp3",
           cover_art=True),
    Target("flac", "FLAC", AUDIO, ".flac", "flac", audio_copy=frozenset({"flac"}),
           audio_codec="flac", cover_art=True),
    Target("wav", "WAV", AUDIO, ".wav", "wav", audio_copy=_PCM, audio_codec="pcm_s16le"),
    Target("m4a", "M4A (AAC)", AUDIO, ".m4a", "ipod", audio_copy=frozenset({"aac"}),
           audio_codec="aac", cover_art=True, chapters=True),
    Target("ogg", "OGG (Vorbis)", AUDIO, ".ogg", "ogg", audio_copy=frozenset({"vorbis"}),
           audio_codec="vorbis"),
    Target("opus", "Opus", AUDIO, ".opus", "opus", audio_copy=frozenset({"opus"}),
           audio_codec="opus"),
    Target("alac", "ALAC (Apple Lossless)", AUDIO, ".m4a", "ipod", audio_copy=frozenset({"alac"}),
           audio_codec="alac", cover_art=True, chapters=True),
    Target("aiff", "AIFF", AUDIO, ".aiff", "aiff", audio_copy=frozenset({"pcm_s16be", "pcm_s24be"}),
           audio_codec="pcm_s16be"),
    Target("wma", "WMA", AUDIO, ".wma", "asf", audio_copy=frozenset({"wmav2"}), audio_codec="wmav2"),
    # ---- images (handled by Pillow, see images.py)
    Target("png", "PNG", IMAGE, ".png"),
    Target("jpg", "JPG", IMAGE, ".jpg"),
    Target("webp", "WebP", IMAGE, ".webp"),
    Target("avif", "AVIF", IMAGE, ".avif"),
    Target("heic", "HEIC", IMAGE, ".heic"),
    Target("bmp", "BMP", IMAGE, ".bmp"),
    Target("tiff", "TIFF", IMAGE, ".tiff"),
    Target("ico", "ICO (multi-size icon)", IMAGE, ".ico"),
]}
# "gif" doubles as an image target when the source is an image.
IMAGE_GIF = Target("gif", "GIF", IMAGE, ".gif")

ALIASES = {"jpeg": "jpg", "aac": "m4a", "tif": "tiff", "aif": "aiff", "heif": "heic",
           "matroska": "mkv", "vorbis": "ogg"}


def get_target(key: str, source_kind: str | None = None) -> Target:
    key = key.lower().lstrip(".")
    key = ALIASES.get(key, key)
    if key == "gif" and source_kind == IMAGE:
        return IMAGE_GIF
    try:
        return TARGETS[key]
    except KeyError:
        raise ValueError(f"Unknown format '{key}'. Run 'flicker formats' to list them.") from None


def targets_for(kind: str) -> list[Target]:
    """Targets that make sense for a source of the given kind (drives the right-click menu)."""
    if kind == VIDEO:
        return [t for t in TARGETS.values() if t.kind in (VIDEO, "gif", AUDIO)]
    if kind == AUDIO:
        return [t for t in TARGETS.values() if t.kind == AUDIO]
    if kind == IMAGE:
        return [t for t in TARGETS.values() if t.kind == IMAGE] + [IMAGE_GIF]
    return []


def can_copy(allowed: frozenset, codec: str) -> bool:
    return "*" in allowed or codec in allowed
