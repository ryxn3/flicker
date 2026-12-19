"""Rename files from their metadata, e.g. "{artist} - {title}" -> "Queen - Bohemian Rhapsody.mp3".

Always planned first (so the UI/CLI can show a preview), then applied.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from flicker.tools.errors import ToolError
from flicker.tools.formats import IMAGE, detect_kind

TOKEN = re.compile(r"\{(\w+)(?::(\d+))?\}")
TOKENS = ("title", "artist", "album", "albumartist", "year", "genre", "track", "disc",
          "composer", "date", "author", "name")
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
             *(f"LPT{i}" for i in range(1, 10))}


@dataclass
class RenameItem:
    src: str
    dst: str = ""          # empty when skipped
    reason: str = ""       # why it was skipped

    @property
    def changes(self) -> bool:
        return bool(self.dst) and os.path.normcase(self.dst) != os.path.normcase(self.src)


def _values(path: str) -> dict[str, str]:
    if detect_kind(path) == IMAGE:
        from flicker.tools import exif
        f = exif.read(path)["fields"]
        date = f.get("date_taken", "")
        # "2024:05:01 10:00:00" -> "2024-05-01 10.00.00" (colons aren't allowed in names)
        date = date.replace(":", "-", 2).replace(":", ".")
        vals = {"title": f.get("title", ""), "author": f.get("author", ""), "date": date,
                "year": date[:4]}
    else:
        from flicker.tools import tags
        vals = dict(tags.read(path).fields)
        vals["date"] = vals.get("year", "")
        vals["year"] = vals.get("year", "")[:4]
    vals["name"] = Path(path).stem
    return vals


def clean_name(name: str) -> str:
    name = _BAD.sub("_", name).strip().rstrip(". ")
    if name.upper().split(".")[0] in _RESERVED:
        name = "_" + name
    return name[:200]


def format_name(pattern: str, values: dict[str, str]) -> tuple[str, str]:
    """Returns (name, missing_field). ``{track:02}`` zero-pads numbers ("3/12" -> "03")."""
    missing = ""

    def sub(m: re.Match) -> str:
        nonlocal missing
        key, width = m.group(1), m.group(2)
        if key not in TOKENS:
            raise ToolError(f"Unknown field {{{key}}}. Use: " + ", ".join(
                "{" + t + "}" for t in TOKENS))
        v = (values.get(key) or "").strip()
        if key in ("track", "disc"):
            v = v.split("/")[0]
        if not v:
            missing = missing or key
            return ""
        if width and v.isdigit():
            v = v.zfill(int(width))
        return v
    return TOKEN.sub(sub, pattern), missing


def read_values(files: list[str]) -> dict[str, dict[str, str] | ToolError]:
    """Metadata for every file (slow part; the UI does this once, then previews fast)."""
    out: dict[str, dict[str, str] | ToolError] = {}
    for f in files:
        try:
            out[f] = _values(f)
        except ToolError as e:
            out[f] = e
    return out


def plan(files: list[str], pattern: str,
         values: dict[str, dict[str, str] | ToolError] | None = None) -> list[RenameItem]:
    if not TOKEN.search(pattern):
        raise ToolError("The pattern needs at least one field, e.g. {artist} - {title}.")
    format_name(pattern, {})   # rejects unknown {fields} before reading any file
    values = values if values is not None else read_values(files)
    items: list[RenameItem] = []
    taken: set[str] = set()
    for f in files:
        try:
            v = values[f]
            if isinstance(v, ToolError):
                raise v
            name, missing = format_name(pattern, v)
        except ToolError as e:
            if "Unknown field" in str(e):
                raise
            items.append(RenameItem(f, reason=str(e)))
            continue
        if missing:
            items.append(RenameItem(f, reason=f"No {missing} in the file's metadata."))
            continue
        name = clean_name(name)
        if not name:
            items.append(RenameItem(f, reason="The new name would be empty."))
            continue
        src = Path(f)
        dst = src.with_name(name + src.suffix)
        n = 2
        # Avoid existing files and names already planned in this batch.
        while (os.path.normcase(str(dst)) in taken or
               (dst.exists() and os.path.normcase(str(dst)) != os.path.normcase(f))):
            dst = src.with_name(f"{name} ({n}){src.suffix}")
            n += 1
        taken.add(os.path.normcase(str(dst)))
        items.append(RenameItem(f, str(dst)))
    return items


def apply(items: list[RenameItem]) -> list[str]:
    """Rename; returns error messages (empty on success)."""
    errors = []
    for it in items:
        if not it.changes:
            continue
        try:
            if Path(it.dst).exists() and os.path.normcase(it.dst) != os.path.normcase(it.src):
                raise FileExistsError
            os.rename(it.src, it.dst)
        except FileExistsError:
            errors.append(f"{Path(it.src).name}: a file named {Path(it.dst).name} exists.")
        except OSError as e:
            errors.append(f"{Path(it.src).name}: {e.strerror or e}")
    return errors
