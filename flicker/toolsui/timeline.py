"""Video editor timeline: a thumbnail strip cut into parts you keep or remove.

Click to move the playhead (and select the part under it), drag to scrub, Ctrl+wheel
(or the zoom buttons) zooms around the mouse, wheel scrolls when zoomed in. Removed
parts are shown dimmed and striped; they're left out of the export.
"""
from __future__ import annotations

import bisect
import subprocess
import tempfile
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from flicker.util import format_time


class Cuts:
    """Cut points split [0, duration] into parts; each part is kept or removed."""

    def __init__(self, duration: float) -> None:
        self.duration = max(0.0, duration)
        self.points: list[float] = []         # sorted, strictly inside (0, duration)
        self.removed: set[int] = set()         # indexes of removed parts

    def parts(self) -> list[tuple[float, float]]:
        edges = [0.0, *self.points, self.duration]
        return list(zip(edges, edges[1:]))

    def part_at(self, t: float) -> int:
        return bisect.bisect_right(self.points, t)

    def split(self, t: float) -> bool:
        if not 0.05 < t < self.duration - 0.05 or any(abs(p - t) < 0.04 for p in self.points):
            return False
        i = self.part_at(t)
        bisect.insort(self.points, t)
        # parts after i shift by one; a removed part that was split stays removed (both halves)
        self.removed = {j + 1 if j > i else j for j in self.removed} | \
                       ({i + 1} if i in self.removed else set())
        return True

    def toggle(self, i: int) -> None:
        self.removed ^= {i}

    def keep(self) -> list[tuple[float, float]]:
        """Kept ranges, neighbours merged."""
        out: list[list[float]] = []
        for i, (a, b) in enumerate(self.parts()):
            if i in self.removed:
                continue
            if out and abs(out[-1][1] - a) < 1e-6:
                out[-1][1] = b
            else:
                out.append([a, b])
        return [(a, b) for a, b in out]

    def remove_before(self, t: float) -> None:
        self.split(t)
        self.removed |= {i for i, (a, b) in enumerate(self.parts()) if b <= t + 1e-6}

    def remove_after(self, t: float) -> None:
        self.split(t)
        self.removed |= {i for i, (a, b) in enumerate(self.parts()) if a >= t - 1e-6}

    def kept_length(self) -> float:
        return sum(b - a for a, b in self.keep())

    def state(self) -> dict:
        return {"points": list(self.points), "removed": sorted(self.removed)}

    def restore(self, state: dict) -> None:
        self.points = list(state["points"])
        self.removed = set(state["removed"])

    def from_keep(self, keep: list[tuple[float, float]]) -> None:
        """Rebuild from kept ranges (the inverse of :meth:`keep`)."""
        self.points, self.removed = [], set()
        for a, b in keep:
            for t in (a, b):
                if 0.05 < t < self.duration - 0.05:
                    self.split(t)
        if keep:
            for i, (a, b) in enumerate(self.parts()):
                mid = (a + b) / 2
                if not any(x <= mid <= y for x, y in keep):
                    self.removed.add(i)


def make_strip(path: str, duration: float, count: int = 40, height: int = 54) -> QImage | None:
    """One image with ``count`` thumbnails side by side (a single FFmpeg run)."""
    from flicker.tools import ffbin
    if duration <= 0:
        return None
    out = Path(tempfile.mkdtemp(prefix="flicker-strip-")) / "strip.jpg"
    rate = count / duration
    # Long videos: decode keyframes only (fast). Short clips may have just one keyframe.
    fast = ["-skip_frame", "nokey"] if duration > 120 else []
    cmd = [ffbin.ffmpeg(), "-v", "error", "-y", *fast, "-i", path,
           "-vf", f"fps={rate:.6f},scale=-2:{height},tile={count}x1",
           "-frames:v", "1", "-q:v", "4", str(out)]
    try:
        subprocess.run(cmd, stdin=subprocess.DEVNULL,
                       capture_output=True, timeout=60, creationflags=ffbin.NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None
    img = QImage(str(out))
    try:
        out.unlink()
        out.parent.rmdir()
    except OSError:
        pass
    return None if img.isNull() else img


class Timeline(QWidget):
    seek_requested = Signal(float)
    changed = Signal()                 # cuts changed (for undo history + preview)

    def __init__(self) -> None:
        super().__init__()
        self.cuts = Cuts(0.0)
        self.position = 0.0
        self.selected = -1
        self.strip: QImage | None = None
        self.strip_count = 40
        self.view = (0.0, 0.0)        # visible time range
        self._dragging = False
        self.setMinimumHeight(96)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Timeline")
        self._hover: float | None = None

    # ------------------------------------------------------------------ model
    def set_duration(self, d: float) -> None:
        self.cuts = Cuts(d)
        self.view = (0.0, d)
        self.update()

    def set_position(self, t: float) -> None:
        self.position = t
        # Keep the playhead visible when zoomed in.
        a, b = self.view
        if b > a and not a <= t <= b:
            span = b - a
            a = max(0.0, min(self.cuts.duration - span, t - span * 0.1))
            self.view = (a, a + span)
        self.update()

    def set_strip(self, img: QImage | None, count: int) -> None:
        self.strip, self.strip_count = img, count
        self.update()

    def split_at_playhead(self) -> bool:
        ok = self.cuts.split(self.position)
        if ok:
            self.selected = self.cuts.part_at(self.position)
            self.changed.emit()
            self.update()
        return ok

    def toggle_selected(self) -> None:
        if self.selected < 0:
            self.selected = self.cuts.part_at(self.position)
        if len(self.cuts.parts()) == 1 and self.selected not in self.cuts.removed:
            return          # removing the only part would leave nothing
        self.cuts.toggle(self.selected)
        self.changed.emit()
        self.update()

    def set_start(self) -> None:
        self.cuts.remove_before(self.position)
        self.changed.emit()
        self.update()

    def set_end(self) -> None:
        self.cuts.remove_after(self.position)
        self.changed.emit()
        self.update()

    def zoom(self, factor: float, around: float | None = None) -> None:
        a, b = self.view
        d = self.cuts.duration
        if d <= 0:
            return
        t = self.position if around is None else around
        span = max(min(d, 0.5), min(d, (b - a) / factor))
        frac = (t - a) / (b - a) if b > a else 0.5
        a = max(0.0, min(d - span, t - span * frac))
        self.view = (a, a + span)
        self.update()

    # ------------------------------------------------------------------ geometry
    def _x(self, t: float) -> float:
        a, b = self.view
        return 0 if b <= a else (t - a) / (b - a) * self.width()

    def _t(self, x: float) -> float:
        a, b = self.view
        return max(0.0, min(self.cuts.duration, a + x / max(1, self.width()) * (b - a)))

    # ------------------------------------------------------------------ painting
    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        pal = self.palette()
        w, h = self.width(), self.height()
        ruler = 18
        track = QRectF(0, ruler, w, h - ruler - 4)
        p.fillRect(self.rect(), pal.window())
        p.fillRect(track, QColor(20, 20, 22))
        d = self.cuts.duration
        if d <= 0:
            p.setPen(pal.text().color())
            p.drawText(track, Qt.AlignmentFlag.AlignCenter, self.tr("Loading..."))
            return
        a, b = self.view
        # thumbnails: crop the visible part of the strip
        if self.strip is not None:
            sw = self.strip.width()
            src = QRectF(a / d * sw, 0, (b - a) / d * sw, self.strip.height())
            p.drawImage(track, self.strip, src)
        accent = pal.highlight().color()
        # parts
        for i, (s, e) in enumerate(self.cuts.parts()):
            if e < a or s > b:
                continue
            r = QRectF(self._x(s), track.top(), self._x(e) - self._x(s), track.height())
            if i in self.cuts.removed:
                p.fillRect(r, QColor(0, 0, 0, 170))
                p.fillRect(r, QBrush(QColor(229, 83, 75, 140), Qt.BrushStyle.BDiagPattern))
            if i == self.selected:
                p.setPen(QPen(accent, 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(r.adjusted(1, 1, -1, -1))
        # cut lines
        p.setPen(QPen(QColor(255, 255, 255), 2))
        for t in self.cuts.points:
            if a <= t <= b:
                x = self._x(t)
                p.drawLine(QPointF(x, track.top()), QPointF(x, track.bottom()))
        # ruler
        p.setPen(pal.text().color())
        span = b - a
        step = next((s for s in (0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800)
                     if span / s <= max(2, w / 90)), 3600)
        t = (a // step) * step
        f = p.font()
        f.setPointSizeF(max(7.0, f.pointSizeF() - 1.5))
        p.setFont(f)
        while t <= b:
            x = self._x(t)
            p.drawLine(QPointF(x, ruler - 5), QPointF(x, ruler))
            label = format_time(t) if step >= 1 else f"{format_time(t)}.{int(round(t * 10)) % 10}"
            p.drawText(QPointF(x + 3, ruler - 6), label)
            t += step
        # hover + playhead
        if self._hover is not None:
            p.setPen(QPen(QColor(255, 255, 255, 90), 1))
            x = self._x(self._hover)
            p.drawLine(QPointF(x, track.top()), QPointF(x, track.bottom()))
        x = self._x(self.position)
        p.setPen(QPen(accent, 2))
        p.drawLine(QPointF(x, 2), QPointF(x, h - 2))
        p.setBrush(accent)
        p.drawPolygon([QPointF(x - 6, 2), QPointF(x + 6, 2), QPointF(x, 10)])

    # ------------------------------------------------------------------ mouse
    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self.cuts.duration > 0:
            t = self._t(e.position().x())
            self.selected = self.cuts.part_at(t)
            self._dragging = True
            self.position = t
            self.seek_requested.emit(t)
            self.update()

    def mouseMoveEvent(self, e) -> None:
        self._hover = self._t(e.position().x()) if self.cuts.duration > 0 else None
        if self._dragging:
            t = self._hover
            self.position = t
            self.seek_requested.emit(t)
        self.setToolTip(format_time(self._hover) if self._hover is not None else "")
        self.update()

    def mouseReleaseEvent(self, _e) -> None:
        self._dragging = False

    def mouseDoubleClickEvent(self, e) -> None:
        self.selected = self.cuts.part_at(self._t(e.position().x()))
        self.toggle_selected()

    def leaveEvent(self, _e) -> None:
        self._hover = None
        self.update()

    def wheelEvent(self, e) -> None:
        dy = e.angleDelta().y() or e.angleDelta().x()
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom(1.25 if dy > 0 else 0.8, self._t(e.position().x()))
        else:
            a, b = self.view
            span = b - a
            shift = -span * 0.1 * (1 if dy > 0 else -1)
            a = max(0.0, min(self.cuts.duration - span, a + shift))
            self.view = (a, a + span)
            self.update()
