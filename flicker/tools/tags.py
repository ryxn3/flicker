"""Read and write media tags, cover art and chapters - always without re-encoding.

Backends, chosen by extension:
  * mutagen (in-place, fastest): MP3 / WAV / AIFF (ID3), MP4 / M4A / M4V / MOV (atoms),
    FLAC / OGG / Opus (Vorbis comments), WMA (ASF)
  * FFmpeg stream copy into a temp file that then replaces the original: everything else
    (MKV, WebM, AVI, ...), and chapter edits for any format.

Every write first records the previous state in an undo journal (one level per file):
see :func:`undo`.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from flicker.paths import config_dir
from flicker.tools import ffbin
from flicker.tools.errors import ToolError, friendly_error

FIELDS = ("title", "artist", "album", "albumartist", "year", "genre", "track", "disc",
          "composer", "comment", "lyrics", "description")
LABELS = {"title": "Title", "artist": "Artist", "album": "Album", "albumartist": "Album artist",
          "year": "Year", "genre": "Genre", "track": "Track", "disc": "Disc",
          "composer": "Composer", "comment": "Comment", "lyrics": "Lyrics",
          "description": "Description"}
AUDIO_FIELDS = FIELDS[:11]
VIDEO_FIELDS = ("title", "description", "artist", "year", "genre", "comment")

_ID3_EXTS = {".mp3", ".wav", ".aif", ".aiff"}
_MP4_EXTS = {".m4a", ".m4b", ".mp4", ".m4v", ".mov", ".alac"}
_VORBIS_EXTS = {".flac", ".ogg", ".oga", ".opus"}
_ASF_EXTS = {".wma", ".asf", ".wmv"}


@dataclass
class Chapter:
    start: float
    end: float
    title: str


@dataclass
class TagSet:
    path: str
    fields: dict[str, str] = field(default_factory=dict)
    cover: bytes | None = None
    cover_mime: str = ""
    chapters: list[Chapter] = field(default_factory=list)
    backend: str = ""
    supports_cover: bool = True


def backend_for(path: str) -> str:
    ext = Path(path).suffix.lower()
    if ext in _ID3_EXTS:
        return "id3"
    if ext in _MP4_EXTS:
        return "mp4"
    if ext in _VORBIS_EXTS:
        return "vorbis"
    if ext in _ASF_EXTS:
        return "asf"
    return "ffmpeg"


def _mime(data: bytes) -> str:
    return "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"


def _open_mutagen(path: str):
    import mutagen
    try:
        f = mutagen.File(path)
    except mutagen.MutagenError as e:
        raise ToolError("This file's tags couldn't be read. It may be damaged.", str(e)) from None
    if f is None:
        raise ToolError("Flicker can't read tags from this kind of file.")
    if f.tags is None:
        f.add_tags()
    return f


# =========================================================================== reading
def read(path: str) -> TagSet:
    if not Path(path).is_file():
        raise ToolError("The file doesn't exist (it may have been moved or deleted).")
    backend = backend_for(path)
    ts = TagSet(path=path, backend=backend)
    if backend == "ffmpeg":
        _read_ffmpeg(ts)
    else:
        f = _open_mutagen(path)
        {"id3": _read_id3, "mp4": _read_mp4, "vorbis": _read_vorbis, "asf": _read_asf}[backend](
            f, ts)
        ts.chapters = _read_chapters(path)
    return ts


def _first(values) -> str:
    if not values:
        return ""
    v = values[0] if isinstance(values, list) else values
    return str(v)


_ID3 = {"title": "TIT2", "artist": "TPE1", "album": "TALB", "albumartist": "TPE2",
        "year": "TDRC", "genre": "TCON", "track": "TRCK", "disc": "TPOS", "composer": "TCOM"}


def _read_id3(f, ts: TagSet) -> None:
    t = f.tags
    for key, frame in _ID3.items():
        if frame in t:
            ts.fields[key] = str(t[frame].text[0]) if t[frame].text else ""
    for kind, key in (("COMM", "comment"), ("USLT", "lyrics")):
        frames = sorted(t.getall(kind), key=lambda fr: fr.desc != "")  # plain ones first
        if frames:
            text = frames[0].text
            ts.fields[key] = text if isinstance(text, str) else "\n".join(text)
    pics = t.getall("APIC")
    if pics:
        pic = next((p for p in pics if p.type == 3), pics[0])  # 3 = front cover
        ts.cover, ts.cover_mime = pic.data, pic.mime


_MP4 = {"title": "\xa9nam", "artist": "\xa9ART", "album": "\xa9alb", "albumartist": "aART",
        "year": "\xa9day", "genre": "\xa9gen", "composer": "\xa9wrt", "comment": "\xa9cmt",
        "lyrics": "\xa9lyr", "description": "desc"}


def _read_mp4(f, ts: TagSet) -> None:
    t = f.tags
    for key, atom in _MP4.items():
        if atom in t:
            ts.fields[key] = _first(t[atom])
    for key, atom in (("track", "trkn"), ("disc", "disk")):
        if atom in t and t[atom]:
            n, total = t[atom][0]
            ts.fields[key] = f"{n}/{total}" if total else str(n)
    if t.get("covr"):
        c = t["covr"][0]
        ts.cover = bytes(c)
        ts.cover_mime = "image/png" if c.imageformat == c.FORMAT_PNG else "image/jpeg"


_VORBIS = {"title": "title", "artist": "artist", "album": "album", "albumartist": "albumartist",
           "year": "date", "genre": "genre", "track": "tracknumber", "disc": "discnumber",
           "composer": "composer", "comment": "comment", "lyrics": "lyrics",
           "description": "description"}


def _read_vorbis(f, ts: TagSet) -> None:
    t = f.tags
    for key, name in _VORBIS.items():
        if name in t:
            ts.fields[key] = _first(t[name])
    for key, total in (("track", "tracktotal"), ("disc", "disctotal")):
        if key in ts.fields and total in t and "/" not in ts.fields[key]:
            ts.fields[key] += "/" + _first(t[total])
    from mutagen.flac import Picture
    pics = list(getattr(f, "pictures", []) or [])
    if not pics and "metadata_block_picture" in t:   # Ogg stores pictures as base64
        try:
            pics = [Picture(base64.b64decode(_first(t["metadata_block_picture"])))]
        except (ValueError, TypeError):
            pics = []
    if pics:
        pic = next((p for p in pics if p.type == 3), pics[0])
        ts.cover, ts.cover_mime = pic.data, pic.mime


_ASF = {"title": "Title", "artist": "Author", "album": "WM/AlbumTitle",
        "albumartist": "WM/AlbumArtist", "year": "WM/Year", "genre": "WM/Genre",
        "track": "WM/TrackNumber", "disc": "WM/PartOfSet", "composer": "WM/Composer",
        "comment": "Description", "lyrics": "WM/Lyrics"}


def _read_asf(f, ts: TagSet) -> None:
    ts.supports_cover = False  # WM/Picture is a binary struct; not supported yet
    for key, name in _ASF.items():
        if name in f.tags:
            ts.fields[key] = _first(f.tags[name])


_FF = {"title": "title", "artist": "artist", "album": "album", "albumartist": "album_artist",
       "year": "date", "genre": "genre", "track": "track", "disc": "disc",
       "composer": "composer", "comment": "comment", "lyrics": "lyrics",
       "description": "description"}


def _read_ffmpeg(ts: TagSet) -> None:
    from flicker.tools.probe import probe
    info = probe(ts.path)
    for key, name in _FF.items():
        if name in info.tags:
            ts.fields[key] = info.tags[name]
        elif name == "date" and "year" in info.tags:
            ts.fields[key] = info.tags["year"]
    ts.chapters = [Chapter(s, e, t) for s, e, t in info.chapter_list]
    ext = Path(ts.path).suffix.lower()
    ts.supports_cover = ext in (".mkv", ".mka")
    # FFmpeg exposes Matroska image attachments as "attached picture" video streams.
    cover = next((s for s in info.streams if _is_cover_stream(s)), None)
    if cover:
        ts.cover = _extract_stream(ts.path, cover.index)
        ts.cover_mime = cover.mimetype or ("image/png" if cover.codec == "png" else "image/jpeg")


def _is_cover_stream(s) -> bool:
    return s.is_cover or (s.type == "attachment" and s.mimetype.startswith("image/"))


def _read_chapters(path: str) -> list[Chapter]:
    try:
        from flicker.tools.probe import probe
        return [Chapter(s, e, t) for s, e, t in probe(path).chapter_list]
    except (ToolError, FileNotFoundError):
        return []


def _extract_stream(path: str, index: int) -> bytes | None:
    """Raw bytes of a picture stream (copied, not re-encoded)."""
    r = subprocess.run([ffbin.ffmpeg(), "-v", "error", "-i", path, "-map", f"0:{index}",
                        "-c", "copy", "-frames:v", "1", "-f", "image2", "pipe:1"],
                       stdin=subprocess.DEVNULL,
                       capture_output=True, creationflags=ffbin.NO_WINDOW)
    return r.stdout or None


# =========================================================================== writing
_KEEP = object()


def write(path: str, changes: dict[str, str] | None = None, cover: bytes | None | object = _KEEP,
          chapters: list[Chapter] | None = None, backup: bool = False) -> None:
    """Apply ``changes`` (field -> value; "" deletes the field), optionally replace the
    cover (bytes) or remove it (None), and/or replace all chapters. Lossless."""
    changes = {k: v.strip() for k, v in (changes or {}).items() if k in FIELDS}
    before = read(path)
    if (not changes and cover is _KEEP and chapters is None):
        return
    _journal(before, changes, cover, chapters)
    if backup:
        dest = config_dir() / "backups" / f"{time.strftime('%Y%m%d-%H%M%S')} {Path(path).name}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
    if cover is not _KEEP and not before.supports_cover:
        raise ToolError("This file type can't store cover art.")

    if before.backend == "ffmpeg":
        _write_ffmpeg(path, before, changes, cover, chapters)
        return
    if chapters is not None:
        _rewrite_chapters(path, chapters)   # remux first; tags go on top afterwards
    f = _open_mutagen(path)
    {"id3": _write_id3, "mp4": _write_mp4, "vorbis": _write_vorbis, "asf": _write_asf}[
        before.backend](f, changes, cover)
    try:
        f.save()
    except Exception as e:  # mutagen raises various errors; report them uniformly
        raise ToolError("The tags couldn't be saved. Is the file open in another program?",
                        str(e)) from None


def _write_id3(f, changes: dict, cover) -> None:
    from mutagen import id3
    t = f.tags
    for key, value in changes.items():
        if key in _ID3:
            t.delall(_ID3[key])
            if value:
                t.add(getattr(id3, _ID3[key])(encoding=3, text=[value]))
        elif key == "comment":
            t.delall("COMM")
            if value:
                t.add(id3.COMM(encoding=3, lang="eng", desc="", text=[value]))
        elif key == "lyrics":
            t.delall("USLT")
            if value:
                t.add(id3.USLT(encoding=3, lang="eng", desc="", text=value))
        elif key == "description":
            t.delall("TXXX:DESCRIPTION")
            if value:
                t.add(id3.TXXX(encoding=3, desc="DESCRIPTION", text=[value]))
    if cover is not _KEEP:
        t.delall("APIC")
        if cover:
            t.add(id3.APIC(encoding=3, mime=_mime(cover), type=3, desc="Cover", data=cover))


def _num_pair(value: str) -> tuple[int, int]:
    n, _, total = value.partition("/")
    try:
        return int(n or 0), int(total or 0)
    except ValueError:
        raise ToolError(f"'{value}' isn't a valid number (use e.g. 3 or 3/12).") from None


def _write_mp4(f, changes: dict, cover) -> None:
    from mutagen.mp4 import MP4Cover
    t = f.tags
    for key, value in changes.items():
        atom = _MP4.get(key) or {"track": "trkn", "disc": "disk"}.get(key)
        if not atom:
            continue
        if not value:
            t.pop(atom, None)
        elif atom in ("trkn", "disk"):
            t[atom] = [_num_pair(value)]
        else:
            t[atom] = [value]
    if cover is not _KEEP:
        t.pop("covr", None)
        if cover:
            fmt = MP4Cover.FORMAT_PNG if _mime(cover) == "image/png" else MP4Cover.FORMAT_JPEG
            t["covr"] = [MP4Cover(cover, imageformat=fmt)]


def _write_vorbis(f, changes: dict, cover) -> None:
    t = f.tags
    for key, value in changes.items():
        name = _VORBIS[key]
        for k in (name, {"track": "tracktotal", "disc": "disctotal"}.get(key)):
            if k and k in t:
                del t[k]
        if value:
            if key in ("track", "disc") and "/" in value:
                n, total = _num_pair(value)
                t[name] = [str(n)]
                t[{"track": "tracktotal", "disc": "disctotal"}[key]] = [str(total)]
            else:
                t[name] = [value]
    if cover is not _KEEP:
        from mutagen.flac import Picture
        pic = None
        if cover:
            from PIL import Image
            import io
            img = Image.open(io.BytesIO(cover))
            pic = Picture()
            pic.type, pic.mime, pic.desc, pic.data = 3, _mime(cover), "Cover", cover
            pic.width, pic.height, pic.depth = img.width, img.height, 24
        if hasattr(f, "clear_pictures"):        # FLAC: native picture blocks
            f.clear_pictures()
            if pic:
                f.add_picture(pic)
        else:                                   # Ogg Vorbis/Opus: base64 comment
            if "metadata_block_picture" in t:
                del t["metadata_block_picture"]
            if pic:
                t["metadata_block_picture"] = [base64.b64encode(pic.write()).decode("ascii")]


def _write_asf(f, changes: dict, cover) -> None:
    for key, value in changes.items():
        name = _ASF.get(key)
        if not name:
            continue
        if name in f.tags:
            del f.tags[name]
        if value:
            f.tags[name] = [value]


def _ffmeta_escape(s: str) -> str:
    for ch in ("\\", "=", ";", "#", "\n"):
        s = s.replace(ch, "\\" + ch)
    return s


def _ffmetadata(chapters: list[Chapter]) -> str:
    lines = [";FFMETADATA1"]
    for c in sorted(chapters, key=lambda c: c.start):
        lines += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={int(c.start * 1000)}",
                  f"END={int(c.end * 1000)}", f"title={_ffmeta_escape(c.title)}"]
    return "\n".join(lines) + "\n"


def _remux(path: str, extra_inputs: list[str], args: list[str]) -> None:
    """Stream-copy ``path`` with extra arguments into a temp file, then replace it."""
    src = Path(path)
    temp = src.with_name(f".{src.stem}.flicker-part{src.suffix}")
    cmd = [ffbin.ffmpeg(), "-hide_banner", "-nostdin", "-v", "error", "-y", "-i", path,
           *extra_inputs, *args, str(temp)]
    r = subprocess.run(cmd, stdin=subprocess.DEVNULL,
                       capture_output=True, creationflags=ffbin.NO_WINDOW)
    if r.returncode != 0:
        temp.unlink(missing_ok=True)
        err = r.stderr.decode("utf-8", "replace")
        raise ToolError(friendly_error(err), err)
    shutil.copystat(path, temp)
    os.replace(temp, path)


def _rewrite_chapters(path: str, chapters: list[Chapter]) -> None:
    with tempfile.TemporaryDirectory() as d:
        meta = Path(d) / "chapters.txt"
        meta.write_text(_ffmetadata(chapters), "utf-8")
        _remux(path, ["-f", "ffmetadata", "-i", str(meta)],
               ["-map", "0", "-c", "copy", "-map_metadata", "0", "-map_chapters", "1"])


def _write_ffmpeg(path: str, before: TagSet, changes: dict, cover, chapters) -> None:
    from flicker.tools.probe import probe
    info = probe(path)
    with tempfile.TemporaryDirectory() as d:
        inputs: list[str] = []
        args: list[str] = []
        # Map every stream except image attachments when the cover is being replaced.
        attachments = 0
        for s in info.streams:
            if cover is not _KEEP and _is_cover_stream(s):
                continue
            if s.type == "data":
                continue
            args += ["-map", f"0:{s.index}"]
            attachments += s.type == "attachment" or (s.is_cover and bool(s.filename))
        args += ["-c", "copy", "-map_metadata", "0"]
        if chapters is not None:
            meta = Path(d) / "chapters.txt"
            meta.write_text(_ffmetadata(chapters), "utf-8")
            inputs += ["-f", "ffmetadata", "-i", str(meta)]
            args += ["-map_chapters", "1"]
        for key, value in changes.items():
            args += ["-metadata", f"{_FF[key]}={value}"]
        if cover not in (_KEEP, None):
            ext = ".png" if _mime(cover) == "image/png" else ".jpg"
            img = Path(d) / f"cover{ext}"
            img.write_bytes(cover)
            # The new attachment comes after the kept ones: t:<attachments>.
            args += ["-attach", str(img), f"-metadata:s:t:{attachments}",
                     "mimetype=" + _mime(cover), f"-metadata:s:t:{attachments}",
                     "filename=" + img.name]
        _remux(path, inputs, args)


# =========================================================================== undo
def _journal_path(path: str) -> Path:
    key = hashlib.sha1(os.path.abspath(path).lower().encode("utf-8")).hexdigest()[:16]
    d = config_dir() / "undo"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{key}.json"


def _journal(before: TagSet, changes: dict, cover, chapters) -> None:
    entry: dict = {"path": before.path, "time": time.time(),
                   "fields": {k: before.fields.get(k, "") for k in changes}}
    if cover is not _KEEP:
        entry["cover"] = base64.b64encode(before.cover).decode() if before.cover else None
    if chapters is not None:
        entry["chapters"] = [[c.start, c.end, c.title] for c in before.chapters]
    _journal_path(before.path).write_text(json.dumps(entry), "utf-8")


def can_undo(path: str) -> bool:
    return _journal_path(path).exists()


def undo(path: str) -> None:
    """Restore the tags/cover/chapters from before the last edit of ``path``."""
    j = _journal_path(path)
    if not j.exists():
        raise ToolError("There's no edit to undo for this file.")
    entry = json.loads(j.read_text("utf-8"))
    cover = _KEEP
    if "cover" in entry:
        cover = base64.b64decode(entry["cover"]) if entry["cover"] else None
    chapters = None
    if "chapters" in entry:
        chapters = [Chapter(*c) for c in entry["chapters"]]
    j.unlink()
    write(path, entry["fields"], cover, chapters)
    _journal_path(path).unlink(missing_ok=True)  # undoing isn't itself undoable
