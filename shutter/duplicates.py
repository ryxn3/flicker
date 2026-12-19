"""Find duplicate and look-alike photos.

Every photo gets a 64-bit difference hash (dHash) of a tiny greyscale copy: it survives
resizing, re-saving, format changes and small edits. Photos whose hashes differ in at most
``max_distance`` bits are grouped. Candidates are found through 8 "bands" of 8 bits
(two hashes within 7 bits must share a band exactly), so large folders stay fast.
"""
from __future__ import annotations

import os
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from flicker.tools.formats import IMAGE_EXTS

STRICTNESS = {"exact": 0, "very": 3, "similar": 10}  # max differing bits (of 64)


@dataclass
class Photo:
    path: str
    size: int                 # bytes
    width: int
    height: int
    mtime: float
    hash: int
    color: tuple = ()         # average RGB of 4 quarters (catches recoloured look-alikes)
    digest: str = ""          # file content hash, for "exact copies only"

    @property
    def pixels(self) -> int:
        return self.width * self.height


@dataclass
class Group:
    photos: list[Photo] = field(default_factory=list)

    @property
    def keep(self) -> Photo:
        """The copy worth keeping: most pixels, then biggest file, then the oldest."""
        return max(self.photos, key=lambda p: (p.pixels, p.size, -p.mtime))

    @property
    def extra_bytes(self) -> int:
        k = self.keep
        return sum(p.size for p in self.photos if p is not k)


def colors(img) -> tuple:
    from PIL import Image
    return tuple(img.convert("RGB").resize((2, 2), Image.Resampling.BOX).tobytes())


def file_digest(path: str) -> str:
    import hashlib
    h = hashlib.blake2b(digest_size=16)
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def dhash(img) -> int:
    from PIL import Image
    g = img.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    px = g.tobytes()
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (px[row * 9 + col] > px[row * 9 + col + 1])
    return bits


def photo_files(folder: str, recursive: bool = True) -> list[str]:
    out = []
    if recursive:
        for root, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            out += [os.path.join(root, f) for f in files
                    if Path(f).suffix.lower() in IMAGE_EXTS]
    else:
        out = [str(p) for p in Path(folder).iterdir()
               if p.is_file() and p.suffix.lower() in IMAGE_EXTS]
    return sorted(out)


def fingerprint(path: str) -> Photo | None:
    from PIL import Image, ImageOps
    try:
        with Image.open(path) as im:
            w, h = im.size                    # real size, before the draft below
            im.draft("RGB", (64, 64))        # JPEG: decode at 1/8 size, much faster
            img = ImageOps.exif_transpose(im)
            st = os.stat(path)
            return Photo(path, st.st_size, w, h, st.st_mtime, dhash(img), colors(img))
    except Exception:                         # noqa: BLE001 - unreadable files are skipped
        return None


def scan(paths: Iterable[str], progress: Callable[[int, int], None] | None = None,
         cancelled: Callable[[], bool] = lambda: False) -> list[Photo]:
    from concurrent.futures import ThreadPoolExecutor
    paths = list(paths)
    out: list[Photo] = []
    with ThreadPoolExecutor(max_workers=min(8, (os.cpu_count() or 4))) as pool:
        for i, ph in enumerate(pool.map(fingerprint, paths)):
            if cancelled():
                pool.shutdown(cancel_futures=True)
                break
            if ph:
                out.append(ph)
            if progress and (i % 20 == 0 or i == len(paths) - 1):
                progress(i + 1, len(paths))
    return out


def _color_close(a: tuple, b: tuple, limit: int = 40) -> bool:
    return not a or not b or max(abs(x - y) for x, y in zip(a, b)) <= limit


def group(photos: list[Photo], max_distance: int = 3) -> list[Group]:
    """Groups of 2+ photos. ``max_distance`` 0 means byte-identical files only."""
    if not photos:
        return []
    if max_distance == 0:
        by_size: dict[int, list[Photo]] = defaultdict(list)
        for p in photos:
            by_size[p.size].append(p)
        same: dict[str, list[Photo]] = defaultdict(list)
        for ps in by_size.values():
            if len(ps) > 1:                   # only same-size files can be identical
                for p in ps:
                    p.digest = p.digest or file_digest(p.path)
                    same[p.digest].append(p)
        return _finish([Group(ps) for ps in same.values() if len(ps) > 1])

    import numpy as np
    parent = list(range(len(photos)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    hashes = np.array([p.hash for p in photos], dtype=np.uint64)
    buckets: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i, p in enumerate(photos):
        for band in range(8):
            buckets[(band, (p.hash >> (band * 8)) & 0xFF)].append(i)
    for members in buckets.values():
        if len(members) < 2:
            continue
        idx = np.array(members)
        h = hashes[idx]
        dist = np.bitwise_count(h[:, None] ^ h[None, :])          # all pairs at once
        xs, ys = np.nonzero(np.triu(dist <= max_distance, k=1))
        for x, y in zip(xs.tolist(), ys.tolist()):
            a, b = members[x], members[y]
            if find(a) != find(b) and _color_close(photos[a].color, photos[b].color):
                parent[find(a)] = find(b)
    groups: dict[int, Group] = defaultdict(Group)
    for i, p in enumerate(photos):
        groups[find(i)].photos.append(p)
    return _finish([g for g in groups.values() if len(g.photos) > 1])


def _finish(result: list[Group]) -> list[Group]:
    for g in result:
        best = g.keep                       # (a list is empty while it's being sorted)
        g.photos.sort(key=lambda p: (p is not best, p.path))
    return sorted(result, key=lambda g: -g.extra_bytes)
