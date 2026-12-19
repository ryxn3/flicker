"""Playlist model (pure Python, no Qt): order, current item, shuffle and loop logic,
plus loading/saving M3U/M3U8, PLS and XSPF."""
from __future__ import annotations

import os
import random
import re
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from flicker.tools.formats import AUDIO_EXTS, VIDEO_EXTS
from flicker.util import natural_key

MEDIA_EXTS = VIDEO_EXTS | AUDIO_EXTS
PLAYLIST_EXTS = {".m3u", ".m3u8", ".pls", ".xspf"}
SUBTITLE_EXTS = {".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx", ".sup", ".smi", ".txt"}


class Loop(str, Enum):
    OFF = "off"
    FILE = "file"
    PLAYLIST = "playlist"


@dataclass
class Item:
    path: str                  # local path or URL
    title: str = ""            # from metadata, else file name
    duration: float = 0.0      # 0 = unknown

    @property
    def display(self) -> str:
        if self.title:
            return self.title
        if is_url(self.path):
            return self.path
        return Path(self.path).name


def is_url(s: str) -> bool:
    return bool(re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", s)) and not re.match(r"^[a-zA-Z]:", s)


def expand_paths(paths: list[str]) -> list[str]:
    """Files stay, folders become their media files (natural order, recursive),
    playlists are read. Unknown file types are kept (mpv can play many more)."""
    out: list[str] = []
    for p in paths:
        if is_url(p):
            out.append(p)
            continue
        pp = Path(p)
        if pp.is_dir():
            found = [f for f in pp.rglob("*") if f.is_file() and f.suffix.lower() in MEDIA_EXTS]
            found.sort(key=lambda f: [natural_key(part) for part in f.relative_to(pp).parts])
            out += [str(f) for f in found]
        elif pp.suffix.lower() in PLAYLIST_EXTS:
            out += [i.path for i in load(str(pp))]
        else:
            # Absolute, so recent files and resume work wherever Flicker is started from.
            out.append(os.path.abspath(str(pp)))
    return out


@dataclass
class Playlist:
    items: list[Item] = field(default_factory=list)
    current: int = -1
    loop: Loop = Loop.OFF
    shuffle: bool = False
    _order: list[int] = field(default_factory=list, repr=False)   # play order when shuffled

    # ------------------------------------------------------------------ editing
    def add(self, paths: list[str], at: int | None = None) -> int:
        """Insert paths (already expanded); returns the index of the first new item."""
        new = [Item(p) for p in paths]
        at = len(self.items) if at is None else max(0, min(at, len(self.items)))
        self.items[at:at] = new
        if self.current >= at:
            self.current += len(new)
        self._reshuffle()
        return at

    def remove(self, indexes: list[int]) -> None:
        for i in sorted(set(indexes), reverse=True):
            if 0 <= i < len(self.items):
                del self.items[i]
                if i < self.current:
                    self.current -= 1
                elif i == self.current:
                    self.current = -1     # the playing item was removed
        self._reshuffle()

    def move(self, indexes: list[int], to: int) -> list[int]:
        """Move items (keeping their relative order) so they start at ``to`` in the
        resulting list. Returns their new indexes."""
        idx = sorted(set(i for i in indexes if 0 <= i < len(self.items)))
        if not idx:
            return []
        playing = self.items[self.current] if 0 <= self.current < len(self.items) else None
        moving = [self.items[i] for i in idx]
        rest = [it for i, it in enumerate(self.items) if i not in set(idx)]
        to = max(0, min(to - sum(1 for i in idx if i < to), len(rest)))
        self.items = rest[:to] + moving + rest[to:]
        if playing is not None:
            self.current = next(i for i, it in enumerate(self.items) if it is playing)
        self._reshuffle()
        return list(range(to, to + len(moving)))

    def clear(self) -> None:
        self.items.clear()
        self.current = -1
        self._order.clear()

    def sort(self) -> None:
        playing = self.items[self.current] if 0 <= self.current < len(self.items) else None
        self.items.sort(key=lambda it: natural_key(it.display))
        if playing is not None:
            self.current = self.items.index(playing)

    def filter(self, text: str) -> list[int]:
        """Indexes whose title or path contains ``text`` (case-insensitive)."""
        t = text.casefold().strip()
        return [i for i, it in enumerate(self.items)
                if not t or t in it.display.casefold() or t in it.path.casefold()]

    # ------------------------------------------------------------------ navigation
    def set_shuffle(self, on: bool) -> None:
        self.shuffle = on
        self._reshuffle()

    def _reshuffle(self) -> None:
        n = len(self.items)
        if not self.shuffle:
            self._order = list(range(n))
            return
        rest = [i for i in range(n) if i != self.current]
        random.shuffle(rest)
        # The current item stays first so "next" never repeats it immediately.
        self._order = ([self.current] if 0 <= self.current < n else []) + rest

    def _pos(self) -> int:
        if len(self._order) != len(self.items):
            self._reshuffle()
        try:
            return self._order.index(self.current)
        except ValueError:
            return -1

    def next_index(self, manual: bool = False) -> int | None:
        """What to play after the current item. ``manual`` = the user pressed Next
        (loop-file is ignored then). None = stop."""
        if not self.items:
            return None
        if self.loop == Loop.FILE and not manual and self.current >= 0:
            return self.current
        pos = self._pos()
        if pos + 1 < len(self._order):
            return self._order[pos + 1]
        if self.loop == Loop.PLAYLIST or (manual and self.loop != Loop.OFF):
            if self.shuffle:
                self._reshuffle_new_round()
            return self._order[0]
        return None

    def _reshuffle_new_round(self) -> None:
        order = list(range(len(self.items)))
        random.shuffle(order)
        if len(order) > 1 and order[0] == self.current:   # avoid an immediate repeat
            order[0], order[1] = order[1], order[0]
        self._order = order

    def prev_index(self) -> int | None:
        if not self.items:
            return None
        pos = self._pos()
        if pos > 0:
            return self._order[pos - 1]
        if self.loop != Loop.OFF:
            return self._order[-1]
        return self._order[0] if self._order else None


# =========================================================================== file formats
def _resolve(entry: str, base: Path) -> str:
    entry = entry.strip()
    if entry.lower().startswith("file://"):
        p = urllib.parse.unquote(urllib.parse.urlparse(entry).path)
        if re.match(r"^/[A-Za-z]:", p):          # file:///C:/x -> C:/x
            p = p[1:]
        return str(Path(p))
    if is_url(entry):
        return entry
    p = Path(entry)
    return str(p if p.is_absolute() else (base / p).resolve())


def load(path: str) -> list[Item]:
    p = Path(path)
    ext = p.suffix.lower()
    raw = p.read_bytes()
    # M3U8 is UTF-8 by definition; plain .m3u is often the ANSI code page.
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", "replace")
    base = p.parent
    if ext in (".m3u", ".m3u8"):
        return _load_m3u(text, base)
    if ext == ".pls":
        return _load_pls(text, base)
    if ext == ".xspf":
        return _load_xspf(text, base)
    raise ValueError(f"Unsupported playlist type: {ext}")


def _load_m3u(text: str, base: Path) -> list[Item]:
    items, title, dur = [], "", 0.0
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXTINF:"):
            meta = line[8:]
            d, _, title = meta.partition(",")
            try:
                dur = max(0.0, float(d.split()[0]))
            except (ValueError, IndexError):
                dur = 0.0
        elif line and not line.startswith("#"):
            items.append(Item(_resolve(line, base), title.strip(), dur))
            title, dur = "", 0.0
    return items


def _load_pls(text: str, base: Path) -> list[Item]:
    entries: dict[int, dict[str, str]] = {}
    for line in text.splitlines():
        m = re.match(r"^\s*(File|Title|Length)(\d+)\s*=\s*(.*)$", line, re.I)
        if m:
            entries.setdefault(int(m.group(2)), {})[m.group(1).lower()] = m.group(3).strip()
    items = []
    for n in sorted(entries):
        e = entries[n]
        if "file" not in e:
            continue
        try:
            dur = max(0.0, float(e.get("length", "0")))
        except ValueError:
            dur = 0.0
        items.append(Item(_resolve(e["file"], base), e.get("title", ""), dur))
    return items


_XSPF_NS = {"x": "http://xspf.org/ns/0/"}


def _load_xspf(text: str, base: Path) -> list[Item]:
    root = ET.fromstring(text)
    items = []
    for track in root.iterfind(".//x:trackList/x:track", _XSPF_NS):
        loc = track.findtext("x:location", default="", namespaces=_XSPF_NS)
        if not loc:
            continue
        title = track.findtext("x:title", default="", namespaces=_XSPF_NS)
        ms = track.findtext("x:duration", default="0", namespaces=_XSPF_NS)
        try:
            dur = int(ms) / 1000
        except ValueError:
            dur = 0.0
        items.append(Item(_resolve(loc, base), title, dur))
    return items


def save(path: str, items: list[Item]) -> None:
    p = Path(path)
    ext = p.suffix.lower()
    if ext in (".m3u", ".m3u8"):
        lines = ["#EXTM3U"]
        for it in items:
            lines.append(f"#EXTINF:{int(it.duration) if it.duration else -1},{it.display}")
            lines.append(it.path)
        p.write_text("\n".join(lines) + "\n", "utf-8")
    elif ext == ".pls":
        lines = ["[playlist]"]
        for n, it in enumerate(items, 1):
            lines += [f"File{n}={it.path}", f"Title{n}={it.display}",
                      f"Length{n}={int(it.duration) if it.duration else -1}"]
        lines += [f"NumberOfEntries={len(items)}", "Version=2"]
        p.write_text("\n".join(lines) + "\n", "utf-8")
    elif ext == ".xspf":
        ET.register_namespace("", _XSPF_NS["x"])
        root = ET.Element(f"{{{_XSPF_NS['x']}}}playlist", version="1")
        tl = ET.SubElement(root, f"{{{_XSPF_NS['x']}}}trackList")
        for it in items:
            t = ET.SubElement(tl, f"{{{_XSPF_NS['x']}}}track")
            loc = it.path if is_url(it.path) else Path(it.path).resolve().as_uri()
            ET.SubElement(t, f"{{{_XSPF_NS['x']}}}location").text = loc
            ET.SubElement(t, f"{{{_XSPF_NS['x']}}}title").text = it.display
            if it.duration:
                ET.SubElement(t, f"{{{_XSPF_NS['x']}}}duration").text = str(int(it.duration * 1000))
        ET.ElementTree(root).write(p, encoding="utf-8", xml_declaration=True)
    else:
        raise ValueError(f"Unsupported playlist type: {ext}")
