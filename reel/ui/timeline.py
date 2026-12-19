"""The multi-track timeline: ruler, track headers and clips, all painted by hand.

Tools: Select (move clips, trim edges, rubber-band select), Blade (click to cut) and Trim
(edges ripple-trim, the body slips the source). Snapping pulls edges to other clip
edges, the playhead and the In/Out marks. Media dragged from the pool (or Explorer)
lands where it is dropped (Ctrl while dropping = insert instead of overwrite).

The view never edits the project directly: it calls the window (``self.win``), which
runs the operation from :mod:`reel.ops` and records it for undo.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QHBoxLayout, QInputDialog, QMenu, QScrollBar, QSizePolicy,
                               QVBoxLayout, QWidget)

from reel import ops
from reel.model import Clip, Track, TRANSITIONS

MEDIA_MIME = "application/x-reel-media"
HEADER_W = 150
RULER_H = 28
VIDEO_H = 62
AUDIO_H = 50
GAP_H = 8
EDGE_PX = 7
SNAP_PX = 9

COLORS = {"video": QColor(62, 104, 170), "audio": QColor(52, 132, 96),
          "title": QColor(132, 86, 178)}


class TimelineView(QWidget):
    seek_requested = Signal(int)         # frame
    view_changed = Signal()              # zoom/scroll changed (scrollbars follow)

    def __init__(self, win) -> None:
        super().__init__()
        self.win = win
        self.ppf = 4.0                   # pixels per frame
        self.x0 = 0.0                    # first visible frame (fractional)
        self.y0 = 0                      # vertical scroll in pixels
        self.drag: dict | None = None
        self.drop: dict | None = None
        self.snap_line: int | None = None
        self.hover_edge = False
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(180)
        self.setAccessibleName("Timeline")

    @property
    def p(self):
        return self.win.project

    # ------------------------------------------------------------------ geometry
    def rows(self) -> list[tuple[Track, int, int]]:
        """(track, top y, height) in widget coordinates; video tracks top-down V_n..V1."""
        out = []
        y = RULER_H - self.y0
        for t in reversed(self.p.video_tracks):
            out.append((t, y, VIDEO_H))
            y += VIDEO_H
        y += GAP_H
        for t in self.p.audio_tracks:
            out.append((t, y, AUDIO_H))
            y += AUDIO_H
        return out

    def content_height(self) -> int:
        return (len(self.p.video_tracks) * VIDEO_H + len(self.p.audio_tracks) * AUDIO_H
                + GAP_H + RULER_H)

    def lane_w(self) -> int:
        return max(1, self.width() - HEADER_W)

    def x_of(self, frame: float) -> float:
        return HEADER_W + (frame - self.x0) * self.ppf

    def frame_at(self, x: float) -> int:
        return max(0, round((x - HEADER_W) / self.ppf + self.x0))

    def frame_at_f(self, x: float) -> float:
        return (x - HEADER_W) / self.ppf + self.x0

    def row_at(self, y: float) -> tuple[Track, int, int] | None:
        return next((r for r in self.rows() if r[1] <= y < r[1] + r[2]), None)

    def clip_rect(self, clip: Clip, top: int, h: int) -> QRectF:
        x1, x2 = self.x_of(clip.start), self.x_of(clip.end)
        return QRectF(x1, top + 1, max(1.0, x2 - x1), h - 2)

    def hit(self, pos: QPointF):
        """(track, clip, edge) under ``pos``; edge is "start"/"end"/None."""
        row = self.row_at(pos.y())
        if row is None or pos.x() < HEADER_W:
            return None, None, None
        t, top, h = row
        f = self.frame_at_f(pos.x())
        best = None
        for c in t.clips:
            r = self.clip_rect(c, top, h)
            if r.left() - EDGE_PX <= pos.x() <= r.right() + EDGE_PX:
                if abs(pos.x() - r.left()) <= EDGE_PX and r.width() > EDGE_PX * 2 or \
                        abs(pos.x() - r.left()) <= 3:
                    best = (t, c, "start") if best is None or c.start <= f else best
                elif abs(pos.x() - r.right()) <= EDGE_PX and r.width() > EDGE_PX * 2 or \
                        abs(pos.x() - r.right()) <= 3:
                    if best is None:
                        best = (t, c, "end")
                elif r.left() <= pos.x() <= r.right():
                    return t, c, None
        return best if best else (t, None, None)

    def transition_at(self, pos: QPointF) -> Clip | None:
        row = self.row_at(pos.y())
        if row is None:
            return None
        t, top, h = row
        for c in t.clips:
            if c.transition is None or t.previous(c) is None:
                continue
            r = self.transition_rect(t, c, top, h)
            if r.contains(pos):
                return c
        return None

    def transition_rect(self, t: Track, c: Clip, top: int, h: int) -> QRectF:
        tr = c.transition
        a = c.start - (tr.frames // 2 if tr.kind != "dip" else tr.frames // 2)
        b = a + tr.frames
        x1, x2 = self.x_of(a), self.x_of(b)
        w = max(10.0, x2 - x1)
        return QRectF((x1 + x2) / 2 - w / 2, top + h * 0.45, w, h * 0.45)

    # ------------------------------------------------------------------ zoom / scroll
    def set_zoom(self, ppf: float, around_x: float | None = None) -> None:
        ppf = max(0.02, min(40.0, ppf))
        if around_x is None:
            around_x = self.x_of(self.p.playhead)
            if not HEADER_W <= around_x <= self.width():
                around_x = HEADER_W
        f = self.frame_at_f(around_x)
        self.ppf = ppf
        self.x0 = max(0.0, f - (around_x - HEADER_W) / ppf)
        self.update()
        self.view_changed.emit()

    def zoom_fit(self) -> None:
        dur = max(self.p.duration(), round(self.p.fps * 10))
        self.ppf = max(0.02, min(40.0, self.lane_w() * 0.95 / dur))
        self.x0 = 0
        self.update()
        self.view_changed.emit()

    def ensure_visible(self, frame: int) -> None:
        x = self.x_of(frame)
        if x > self.width() - 20 or x < HEADER_W:
            self.x0 = max(0.0, frame - self.lane_w() * 0.1 / self.ppf)
            self.view_changed.emit()

    # ------------------------------------------------------------------ painting
    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        pal = self.palette()
        w, h = self.width(), self.height()
        base = pal.base().color()
        win_c = pal.window().color()
        dark = base.lightness() < 128
        lane_bg = base.darker(115) if dark else base.darker(104)
        p.fillRect(self.rect(), win_c)
        font = QFont(self.font())
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1))
        p.setFont(font)
        targets = {self.win.target_video, self.win.target_audio}

        rows = self.rows()
        # lanes
        p.save()
        p.setClipRect(QRectF(HEADER_W, RULER_H, w - HEADER_W, h - RULER_H))
        for t, top, rh in rows:
            p.fillRect(QRectF(HEADER_W, top, w - HEADER_W, rh - 1), lane_bg)
            if t.lock:
                p.fillRect(QRectF(HEADER_W, top, w - HEADER_W, rh - 1),
                           QBrush(QColor(128, 128, 128, 60), Qt.BrushStyle.BDiagPattern))
        mi, mo = self.p.mark_in, self.p.mark_out
        if mi is not None or mo is not None:
            a = mi if mi is not None else 0
            b = (mo + 1) if mo is not None else max(self.p.duration(), a + 1)
            p.fillRect(QRectF(self.x_of(a), RULER_H, self.x_of(b) - self.x_of(a), h),
                       QColor(90, 150, 230, 28))
        for t, top, rh in rows:
            for c in t.clips:
                r = self.clip_rect(c, top, rh)
                if r.right() < HEADER_W or r.left() > w:
                    continue
                self.paint_clip(p, t, c, r)
            for c in t.clips:
                if c.transition is not None and t.previous(c) is not None:
                    self.paint_transition(p, t, c, top, rh)
        self.paint_ghosts(p, rows)
        p.restore()

        # ruler
        self.paint_ruler(p, pal)
        # headers
        p.fillRect(QRectF(0, RULER_H, HEADER_W, h), win_c)
        p.save()
        p.setClipRect(QRectF(0, RULER_H, HEADER_W, h - RULER_H))
        for t, top, rh in rows:
            self.paint_header(p, pal, t, top, rh, t.id in targets)
        p.restore()
        p.setPen(pal.mid().color())
        p.drawLine(HEADER_W - 1, 0, HEADER_W - 1, h)
        # snap + playhead
        if self.snap_line is not None:
            x = self.x_of(self.snap_line)
            p.setPen(QPen(QColor(255, 220, 80), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(x, RULER_H), QPointF(x, h))
        x = self.x_of(self.p.playhead)
        if x >= HEADER_W:
            p.setPen(QPen(QColor(240, 72, 64), 1.5))
            p.drawLine(QPointF(x, 6), QPointF(x, h))
            p.setBrush(QColor(240, 72, 64))
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.drawPolygon([QPointF(x - 6, 4), QPointF(x + 6, 4), QPointF(x + 6, 12),
                           QPointF(x, 18), QPointF(x - 6, 12)])
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        if self.drag and self.drag.get("kind") == "band":
            r = QRectF(self.drag["origin"], self.drag["now"]).normalized()
            p.setPen(QPen(pal.highlight().color(), 1))
            hl = QColor(pal.highlight().color())
            hl.setAlpha(40)
            p.setBrush(hl)
            p.drawRect(r)

    def paint_ruler(self, p: QPainter, pal) -> None:
        w = self.width()
        p.fillRect(QRectF(0, 0, w, RULER_H), pal.window().color().darker(108))
        fps = self.p.fps
        p.setPen(pal.text().color())
        p.drawText(QRectF(8, 0, HEADER_W - 12, RULER_H), Qt.AlignmentFlag.AlignVCenter,
                   self.p.timecode(self.p.playhead))
        p.save()
        p.setClipRect(QRectF(HEADER_W, 0, w - HEADER_W, RULER_H))
        # pick a tick step (in frames) giving labels ~110 px apart
        steps = [1, 2, 5, 10, round(fps / 2) or 1] + [round(fps * s) for s in
                                                      (1, 2, 5, 10, 15, 30, 60, 120, 300, 600,
                                                       1200, 1800, 3600)]
        step = next((s for s in steps if s * self.ppf >= 110), steps[-1])
        minor = max(1, step // 5)
        f0 = int(self.x0 // minor * minor)
        f1 = int(self.x0 + self.lane_w() / self.ppf) + minor
        mi, mo = self.p.mark_in, self.p.mark_out
        if mi is not None or mo is not None:
            a = mi if mi is not None else 0
            b = (mo + 1) if mo is not None else max(self.p.duration(), a + 1)
            p.fillRect(QRectF(self.x_of(a), RULER_H - 7, self.x_of(b) - self.x_of(a), 7),
                       QColor(90, 150, 230, 170))
        tick = pal.text().color()
        tick.setAlpha(140)
        for f in range(f0, f1, minor):
            x = self.x_of(f)
            major = f % step == 0
            p.setPen(tick if not major else pal.text().color())
            p.drawLine(QPointF(x, RULER_H - (10 if major else 4)), QPointF(x, RULER_H))
            if major:
                p.drawText(QPointF(x + 3, RULER_H - 13), self.p.timecode(f))
        p.restore()
        p.setPen(pal.mid().color())
        p.drawLine(0, RULER_H - 1, w, RULER_H - 1)

    def header_buttons(self, t: Track, top: int, rh: int) -> list[tuple[str, QRectF, bool, str]]:
        """(key, rect, on, tooltip) for the toggle buttons of a track header."""
        y = top + 6
        x = HEADER_W - 26
        out = []
        keys = (["lock", "solo", "mute"] if t.kind == "audio" else ["lock", "mute"])
        tips = {"lock": "Lock track", "solo": "Solo (only soloed tracks play)",
                "mute": "Mute track" if t.kind == "audio" else "Show / hide track"}
        for k in keys:
            out.append((k, QRectF(x, y, 21, 19), bool(getattr(t, k)), tips[k]))
            x -= 24
        return out

    def paint_header(self, p: QPainter, pal, t: Track, top: int, rh: int, target: bool) -> None:
        r = QRectF(0, top, HEADER_W - 1, rh - 1)
        bg = pal.button().color()
        p.fillRect(r, bg)
        if target:
            p.fillRect(QRectF(0, top, 4, rh - 1), pal.highlight().color())
        p.setPen(pal.buttonText().color())
        name_font = QFont(p.font())
        name_font.setBold(True)
        p.save()
        p.setFont(name_font)
        p.drawText(QRectF(10, top + 4, 40, 20), Qt.AlignmentFlag.AlignLeft, self.p.track_name(t))
        p.restore()
        n = len(t.clips)
        p.setPen(pal.placeholderText().color())
        p.drawText(QRectF(10, top + rh - 20, HEADER_W - 20, 16), Qt.AlignmentFlag.AlignLeft,
                   f"{n} clip{'s' if n != 1 else ''}")
        for key, br, on, _tip in self.header_buttons(t, top, rh):
            col = {"mute": QColor(214, 80, 70) if t.kind == "audio" else QColor(120, 120, 120),
                   "solo": QColor(226, 180, 50), "lock": QColor(120, 140, 170)}[key]
            p.setPen(pal.mid().color())
            p.setBrush(col if on else pal.base().color())
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.drawRoundedRect(br, 3, 3)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            p.setPen(QColor(255, 255, 255) if on else pal.text().color())
            label = {"lock": "L", "solo": "S", "mute": "M" if t.kind == "audio" else "◉"}[key]
            if key == "mute" and t.kind == "video" and on:
                label = "–"
            p.drawText(br, Qt.AlignmentFlag.AlignCenter, label)
        p.setPen(pal.mid().color())
        p.drawLine(QPointF(0, top + rh - 1), QPointF(HEADER_W, top + rh - 1))

    def paint_clip(self, p: QPainter, t: Track, c: Clip, r: QRectF) -> None:
        sel = c.id in self.win.selected
        base = QColor(COLORS[c.kind])
        media = self.p.media_for(c)
        offline = c.kind != "title" and (media is None or self.win.is_offline(media))
        if offline:
            base = QColor(170, 60, 60)
        if not c.enabled or not self.p.audible(t):
            base = QColor(110, 110, 110)
        body = base.lighter(118) if sel else base
        p.fillRect(r, body.darker(160))
        name_h = 15 if r.height() > 30 else 0
        inner = QRectF(r.left(), r.top() + name_h, r.width(), r.height() - name_h)
        # contents
        if c.kind == "video" and media is not None:
            self.paint_thumbs(p, c, media, inner)
        elif c.kind == "audio" and media is not None:
            self.paint_wave(p, c, media, inner, base.lighter(150))
        elif c.kind == "title":
            p.fillRect(inner, base.darker(130))
            p.setPen(QColor(235, 225, 250))
            f = QFont(p.font())
            f.setItalic(True)
            p.save()
            p.setFont(f)
            p.drawText(inner.adjusted(6, 0, -4, 0), Qt.AlignmentFlag.AlignVCenter,
                       "T  " + (c.title.text.splitlines() or [""])[0] if c.title else "T")
            p.restore()
        # fades
        if c.fade_in > 0 or c.fade_out > 0:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setPen(QPen(QColor(255, 255, 255, 200), 1))
            if c.fade_in > 0:
                fx = self.x_of(c.start + self.p.frames(c.fade_in))
                p.drawLine(QPointF(r.left(), inner.bottom()), QPointF(fx, inner.top()))
            if c.fade_out > 0:
                fx = self.x_of(c.end - self.p.frames(c.fade_out))
                p.drawLine(QPointF(fx, inner.top()), QPointF(r.right(), inner.bottom()))
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        # name bar
        if name_h:
            p.fillRect(QRectF(r.left(), r.top(), r.width(), name_h), body)
            p.setPen(QColor(255, 255, 255))
            label = c.name or (media.name if media else c.kind)
            if c.speed != 1:
                label += f"  ({c.speed * 100:g}%)"
            if c.link:
                label = "⛓ " + label
            if offline:
                label = "OFFLINE  " + label
            p.drawText(QRectF(r.left() + 4, r.top(), max(0.0, r.width() - 6), name_h),
                       Qt.AlignmentFlag.AlignVCenter, label)
        p.setPen(QPen(QColor(255, 255, 255) if sel else base.darker(200), 2 if sel else 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(r.adjusted(0.5, 0.5, -0.5, -0.5))

    def paint_thumbs(self, p: QPainter, c: Clip, media, r: QRectF) -> None:
        img = self.win.thumbs.get(media.id)
        if img is None:
            self.win.request_thumbs(media)
            p.fillRect(r, QColor(40, 52, 72))
            return
        if r.height() < 6:
            return
        if media.still:
            tw = img.width() * r.height() / max(1, img.height())
            x = r.left()
            p.save()
            p.setClipRect(r)
            while x < r.right():
                p.drawImage(QRectF(x, r.top(), tw, r.height()), img)
                x += tw
            p.restore()
            return
        count = max(1, self._strip_count(media))
        fw = img.width() / count
        tw = fw * r.height() / max(1, img.height())
        p.save()
        p.setClipRect(r.intersected(QRectF(HEADER_W, r.top(), self.width(), r.height())))
        x = max(r.left(), HEADER_W - tw)
        x = r.left() + math.floor((x - r.left()) / tw) * tw
        while x < min(r.right(), self.width()):
            frame = self.frame_at_f(x + tw / 2)
            t = c.src_in + (frame - c.start) / self.p.fps * c.speed
            i = max(0, min(count - 1, int(t / max(0.001, media.duration) * count)))
            p.drawImage(QRectF(x, r.top(), tw, r.height()), img,
                        QRectF(i * fw, 0, fw, img.height()))
            x += tw
        p.restore()

    @staticmethod
    def _strip_count(media) -> int:
        from reel.media import thumb_count
        return thumb_count(media.duration)

    def paint_wave(self, p: QPainter, c: Clip, media, r: QRectF, color: QColor) -> None:
        peaks = self.win.waves.get(media.id)
        if peaks is None:
            self.win.request_wave(media)
            return
        if not peaks:
            return
        from reel.media import PEAKS_PER_SECOND
        gain = 10 ** (c.volume_db / 20)
        mid = r.center().y()
        half = r.height() / 2 - 2
        x_start = max(r.left(), HEADER_W)
        x_end = min(r.right(), self.width())
        p.setPen(QPen(color, 1))
        x = x_start
        fps = self.p.fps
        n = len(peaks)
        while x < x_end:
            f1 = self.frame_at_f(x)
            f2 = self.frame_at_f(x + 2)
            t1 = c.src_in + (f1 - c.start) / fps * c.speed
            t2 = c.src_in + (f2 - c.start) / fps * c.speed
            i1 = max(0, int(t1 * PEAKS_PER_SECOND))
            i2 = min(n, max(i1 + 1, int(t2 * PEAKS_PER_SECOND)))
            if i1 < n:
                v = max(peaks[i1:i2]) / 255 * gain
                hh = min(half, v * half)
                p.drawLine(QPointF(x, mid - hh), QPointF(x, mid + hh))
            x += 2

    def paint_transition(self, p: QPainter, t: Track, c: Clip, top: int, rh: int) -> None:
        r = self.transition_rect(t, c, top, rh)
        sel = self.win.selected_transition == c.id
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(QPen(QColor(255, 255, 255), 2 if sel else 1))
        p.setBrush(QColor(230, 160, 60, 230) if sel else QColor(200, 140, 60, 200))
        p.drawRoundedRect(r, 3, 3)
        path = QPainterPath()
        path.moveTo(r.left() + 3, r.bottom() - 3)
        path.lineTo(r.right() - 3, r.top() + 3)
        p.drawPath(path)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)

    def paint_ghosts(self, p: QPainter, rows) -> None:
        d = self.drag
        ghosts: list[tuple[int, int, int]] = []          # (track id, start, end)
        if d and d.get("kind") == "move" and d.get("moved"):
            for c in d["clips"]:
                tid = self._moved_track(c, d["dtrack"])
                if tid is not None:
                    ghosts.append((tid, c.start + d["delta"], c.end + d["delta"]))
        elif d and d.get("kind") in ("trim", "ripple") and d.get("moved"):
            for c in d["clips"]:
                tr = self.p.track_of(c)
                if d["edge"] == "start":
                    ghosts.append((tr.id, c.start + d["delta"], c.end) if d["kind"] == "trim"
                                  else (tr.id, c.start, c.end - d["delta"]))
                else:
                    ghosts.append((tr.id, c.start, c.end + d["delta"]))
        elif self.drop:
            for tid, s, e in self.drop.get("ghosts", []):
                ghosts.append((tid, s, e))
        if not ghosts:
            return
        by_id = {t.id: (top, rh) for t, top, rh in rows}
        p.setPen(QPen(QColor(255, 255, 255), 2, Qt.PenStyle.DashLine))
        p.setBrush(QColor(255, 255, 255, 40))
        for tid, s, e in ghosts:
            if tid in by_id:
                top, rh = by_id[tid]
                p.drawRect(QRectF(self.x_of(s), top + 2, self.x_of(e) - self.x_of(s), rh - 4))

    def _moved_track(self, c: Clip, dtrack: int) -> int | None:
        tr = self.p.track_of(c)
        lst = self.p.track_list(tr.kind)
        i = lst.index(tr) + dtrack
        return lst[i].id if 0 <= i < len(lst) else None

    # ------------------------------------------------------------------ mouse
    def snap_threshold(self) -> int:
        return max(1, round(SNAP_PX / self.ppf))

    def snapped(self, frame: int, exclude=()) -> int:
        self.snap_line = None
        if not self.win.snapping:
            return frame
        s = ops.snap(self.p, frame, self.snap_threshold(), exclude)
        if s is not None:
            self.snap_line = s
            return s
        return frame

    def mousePressEvent(self, e) -> None:
        pos = e.position()
        self.win.activate_program()
        if pos.y() < RULER_H and pos.x() >= HEADER_W:
            if e.button() == Qt.MouseButton.LeftButton:
                self.drag = {"kind": "scrub"}
                self.seek_requested.emit(self.frame_at(pos.x()))
            return
        if pos.x() < HEADER_W:
            self.header_press(e)
            return
        if e.button() == Qt.MouseButton.RightButton:
            self.context_menu(e)
            return
        if e.button() != Qt.MouseButton.LeftButton:
            return
        tool = self.win.tool
        tr_clip = self.transition_at(pos) if tool == "select" else None
        if tr_clip is not None:
            self.win.select([], transition=tr_clip.id)
            return
        track, clip, edge = self.hit(pos)
        frame = self.frame_at(pos.x())
        ctrl = bool(e.modifiers() & (Qt.KeyboardModifier.ControlModifier
                                     | Qt.KeyboardModifier.ShiftModifier))
        if track is not None and not track.lock:
            self.win.set_target(track)
        if tool == "blade":
            if clip is not None and not track.lock:
                f = frame
                if self.win.snapping and abs(f - self.p.playhead) <= self.snap_threshold():
                    f = self.p.playhead
                self.win.blade(clip, f)
            return
        if clip is None:
            if not ctrl:
                self.win.select([])
            self.drag = {"kind": "band", "origin": pos, "now": pos, "add": ctrl}
            return
        group = self.win.expand_linked([clip])
        if ctrl:
            sel = set(self.win.selected)
            ids = {c.id for c in group}
            sel = sel - ids if clip.id in sel else sel | ids
            self.win.select(sel)
        elif clip.id not in self.win.selected or edge:
            self.win.select({c.id for c in group})
        if track.lock:
            return
        if edge:
            clips = [c for c in group if (c.start == clip.start if edge == "start"
                                          else c.end == clip.end)]
            self.drag = {"kind": "ripple" if tool == "trim" else "trim", "edge": edge,
                         "clips": clips, "x": pos.x(), "delta": 0, "moved": False,
                         "anchor": clip.start if edge == "start" else clip.end}
        elif tool == "trim":
            self.drag = {"kind": "slip", "clips": group, "x": pos.x(), "delta": 0,
                         "moved": False, "orig": [(c.id, c.src_in) for c in group]}
        else:
            clips = [self.p.clip(i) for i in self.win.selected]
            clips = [c for c in clips if c is not None]
            self.drag = {"kind": "move", "clips": clips, "x": pos.x(), "y": pos.y(),
                         "delta": 0, "dtrack": 0, "moved": False, "lead": clip,
                         "lead_track": track}

    def mouseMoveEvent(self, e) -> None:
        pos = e.position()
        d = self.drag
        if d is None:
            track, clip, edge = self.hit(pos)
            cur = Qt.CursorShape.ArrowCursor
            if self.win.tool == "blade" and clip is not None:
                cur = Qt.CursorShape.CrossCursor
            elif edge:
                cur = Qt.CursorShape.SizeHorCursor
            elif self.win.tool == "trim" and clip is not None:
                cur = Qt.CursorShape.SplitHCursor
            self.setCursor(cur)
            tr = self.transition_at(pos)
            if tr is not None:
                self.setToolTip(f"{TRANSITIONS[tr.transition.kind]} "
                                f"({tr.transition.frames / self.p.fps:.2f} s)")
            elif clip is not None:
                m = self.p.media_for(clip)
                self.setToolTip(f"{clip.name or (m.name if m else '')}\n"
                                f"{self.p.timecode(clip.start)} - {self.p.timecode(clip.end)}"
                                f"  ({clip.length / self.p.fps:.2f} s)")
            else:
                self.setToolTip("")
            return
        kind = d["kind"]
        if kind == "scrub":
            self.seek_requested.emit(self.frame_at(pos.x()))
            return
        if kind == "band":
            d["now"] = pos
            self.update()
            return
        dx_frames = round((pos.x() - d["x"]) / self.ppf)
        if abs(pos.x() - d["x"]) > 3:
            d["moved"] = True
        if kind == "move":
            delta = dx_frames
            if self.win.snapping:
                best = None
                th = self.snap_threshold()
                for c in d["clips"]:
                    for edge_f in (c.start + delta, c.end + delta):
                        s = ops.snap(self.p, edge_f, th, exclude=d["clips"])
                        if s is not None and (best is None or abs(s - edge_f) < abs(best[0] - best[1])):
                            best = (s, edge_f)
                if best:
                    delta += best[0] - best[1]
                    self.snap_line = best[0]
                else:
                    self.snap_line = None
            delta = max(delta, -min(c.start for c in d["clips"]))
            d["delta"] = delta
            row = self.row_at(pos.y())
            if row is not None and row[0].kind == d["lead_track"].kind:
                lst = self.p.track_list(row[0].kind)
                d["dtrack"] = lst.index(row[0]) - lst.index(d["lead_track"])
        elif kind in ("trim", "ripple"):
            target = self.snapped(d["anchor"] + dx_frames, exclude=d["clips"])
            delta = target - d["anchor"]
            lo, hi = -10 ** 9, 10 ** 9
            for c in d["clips"]:
                a, b = ops.trim_limits(self.p, c, d["edge"], ripple=kind == "ripple")
                lo, hi = max(lo, a), min(hi, b)
            d["delta"] = max(lo, min(hi, delta))
        elif kind == "slip":
            for cid, src in d["orig"]:
                self.p.clip(cid).src_in = src
            d["delta"] = ops.slip(self.p, d["clips"], -dx_frames)
            self.win.status(f"Slip {d['delta']:+d} frames")
        self.update()

    def mouseReleaseEvent(self, e) -> None:
        d, self.drag = self.drag, None
        self.snap_line = None
        if d is None:
            return
        kind = d["kind"]
        if kind == "band":
            r = QRectF(d["origin"], e.position()).normalized()
            ids = set(self.win.selected) if d["add"] else set()
            for t, top, rh in self.rows():
                for c in t.clips:
                    if self.clip_rect(c, top, rh).intersects(r):
                        ids.add(c.id)
            if r.width() > 3 or r.height() > 3:
                self.win.select(ids)
        elif kind == "move" and d["moved"] and (d["delta"] or d["dtrack"]):
            self.win.move_clips(d["clips"], d["delta"], d["dtrack"], d["lead_track"].kind)
        elif kind in ("trim", "ripple") and d["moved"] and d["delta"]:
            self.win.trim_clips(d["clips"], d["edge"], d["delta"], ripple=kind == "ripple")
        elif kind == "slip" and d["moved"]:
            self.win.commit("Slip")
        self.update()

    def mouseDoubleClickEvent(self, e) -> None:
        if e.position().x() < HEADER_W or e.position().y() < RULER_H:
            return
        _t, clip, _edge = self.hit(e.position())
        if clip is not None:
            self.win.open_clip_in_source(clip)

    def leaveEvent(self, _e) -> None:
        self.setCursor(Qt.CursorShape.ArrowCursor)

    def wheelEvent(self, e) -> None:
        dy = e.angleDelta().y() or e.angleDelta().x()
        mods = e.modifiers()
        if mods & Qt.KeyboardModifier.ControlModifier:
            self.set_zoom(self.ppf * (1.25 if dy > 0 else 0.8), e.position().x())
        elif mods & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.AltModifier):
            self.y0 = max(0, min(max(0, self.content_height() - self.height()),
                                 self.y0 - dy // 3))
            self.update()
            self.view_changed.emit()
        else:
            self.x0 = max(0.0, self.x0 - dy / 120 * 60 / self.ppf)
            self.update()
            self.view_changed.emit()

    # ------------------------------------------------------------------ headers
    def header_press(self, e) -> None:
        pos = e.position()
        row = self.row_at(pos.y())
        if row is None:
            return
        t, top, rh = row
        if e.button() == Qt.MouseButton.RightButton:
            m = QMenu(self)
            m.addAction("Add video track", lambda: self.win.add_track("video"))
            m.addAction("Add audio track", lambda: self.win.add_track("audio"))
            m.addSeparator()
            m.addAction("Rename track...", lambda: self._rename(t))
            rm = m.addAction(f"Delete track {self.p.track_name(t)}",
                             lambda: self.win.remove_track(t))
            rm.setEnabled(len(self.p.track_list(t.kind)) > 1)
            m.exec(e.globalPosition().toPoint())
            return
        for key, br, on, _tip in self.header_buttons(t, top, rh):
            if br.contains(pos):
                self.win.toggle_track(t, key)
                return
        self.win.set_target(t)

    def _rename(self, t: Track) -> None:
        name, ok = QInputDialog.getText(self, "Rename track", "Name (empty = automatic):",
                                        text=t.name)
        if ok:
            t.name = name.strip()
            self.win.commit("Rename track")

    # ------------------------------------------------------------------ context menu
    def context_menu(self, e) -> None:
        pos = e.position()
        tr = self.transition_at(pos)
        m = QMenu(self)
        if tr is not None:
            self.win.select([], transition=tr.id)
            for key, label in TRANSITIONS.items():
                a = m.addAction(label, lambda k=key: self.win.set_transition_kind(tr, k))
                a.setCheckable(True)
                a.setChecked(tr.transition.kind == key)
            m.addSeparator()
            m.addAction("Remove transition", lambda: self.win.remove_transition(tr))
            m.exec(e.globalPosition().toPoint())
            return
        track, clip, _edge = self.hit(pos)
        frame = self.frame_at(pos.x())
        if clip is None:
            if track is not None and ops.gap_at(track, frame):
                m.addAction("Close gap (ripple delete)", lambda: self.win.close_gap(track, frame))
                m.addSeparator()
            m.addAction("Add title here", lambda: self.win.add_title(frame))
            m.addAction("Add video track", lambda: self.win.add_track("video"))
            m.addAction("Add audio track", lambda: self.win.add_track("audio"))
            m.exec(e.globalPosition().toPoint())
            return
        if clip.id not in self.win.selected:
            self.win.select({c.id for c in self.win.expand_linked([clip])})
        m.addAction("Split here", lambda: self.win.blade(clip, frame))
        m.addAction("Delete (leave gap)\tBackspace", self.win.lift_selected)
        m.addAction("Ripple delete\tDelete", self.win.ripple_delete_selected)
        m.addSeparator()
        if track.previous(clip) is not None:
            if clip.transition is None:
                m.addAction("Add cross dissolve from previous clip",
                            lambda: self.win.add_transition(clip))
            else:
                m.addAction("Remove transition", lambda: self.win.remove_transition(clip))
        m.addAction("Fade in / out (½ s)", lambda: self.win.quick_fades(clip))
        m.addSeparator()
        a = m.addAction("Enabled", lambda: self.win.toggle_enabled())
        a.setCheckable(True)
        a.setChecked(clip.enabled)
        if clip.link:
            m.addAction("Unlink", self.win.unlink_selected)
        else:
            m.addAction("Link selected clips", self.win.link_selected)
        if clip.kind != "title":
            m.addAction("Open in source viewer", lambda: self.win.open_clip_in_source(clip))
            m.addAction("Show in media pool", lambda: self.win.pool.reveal(clip.media))
        m.exec(e.globalPosition().toPoint())

    # ------------------------------------------------------------------ drag & drop
    def _drop_media(self, e) -> list:
        md = e.mimeData()
        if md.hasFormat(MEDIA_MIME):
            ids = bytes(md.data(MEDIA_MIME)).decode("utf-8").split("\n")
            return [m for m in (self.p.media_by_id(i) for i in ids) if m is not None]
        return []

    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasFormat(MEDIA_MIME) or e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e) -> None:
        media = self._drop_media(e)
        pos = e.position()
        row = self.row_at(pos.y())
        frame = self.frame_at(pos.x())
        ghosts = []
        if media:
            f = self.snapped(frame)
            vt, at = self.win.drop_tracks(row[0] if row else None, media[0])
            for m in media:
                n = m.frames(self.p.fps)
                if (m.has_video or m.still) and vt is not None:
                    ghosts.append((vt.id, f, f + n))
                if m.has_audio and not m.still and at is not None:
                    ghosts.append((at.id, f, f + n))
                f += n
        self.drop = {"ghosts": ghosts}
        e.acceptProposedAction()
        self.update()

    def dragLeaveEvent(self, _e) -> None:
        self.drop = None
        self.snap_line = None
        self.update()

    def dropEvent(self, e) -> None:
        self.drop = None
        self.snap_line = None
        pos = e.position()
        row = self.row_at(pos.y())
        frame = self.frame_at(pos.x())
        if self.win.snapping:
            s = ops.snap(self.p, frame, self.snap_threshold())
            frame = s if s is not None else frame
        insert = bool(e.modifiers() & Qt.KeyboardModifier.ControlModifier)
        media = self._drop_media(e)
        if media:
            self.win.drop_media(media, row[0] if row else None, frame, insert)
        elif e.mimeData().hasUrls():
            paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
            self.win.import_files(paths, place_at=(row[0] if row else None, frame, insert))
        e.acceptProposedAction()
        self.update()


class TimelinePanel(QWidget):
    """The timeline with its scroll bars."""

    def __init__(self, win, toolbar: QWidget) -> None:
        super().__init__()
        self.view = TimelineView(win)
        self.hbar = QScrollBar(Qt.Orientation.Horizontal)
        self.vbar = QScrollBar(Qt.Orientation.Vertical)
        self.hbar.valueChanged.connect(self._h)
        self.vbar.valueChanged.connect(self._v)
        self.view.view_changed.connect(self.sync)
        mid = QHBoxLayout()
        mid.setContentsMargins(0, 0, 0, 0)
        mid.setSpacing(0)
        mid.addWidget(self.view, 1)
        mid.addWidget(self.vbar)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(toolbar)
        lay.addLayout(mid, 1)
        lay.addWidget(self.hbar)
        self._syncing = False

    def sync(self) -> None:
        v = self.view
        self._syncing = True
        total = max(v.p.duration() + round(v.p.fps * 30), int(v.x0 + v.lane_w() / v.ppf))
        self.hbar.setRange(0, max(0, int(total - v.lane_w() / v.ppf)))
        self.hbar.setPageStep(max(1, int(v.lane_w() / v.ppf)))
        self.hbar.setSingleStep(max(1, int(30 / v.ppf)))
        self.hbar.setValue(int(v.x0))
        extra = max(0, v.content_height() - v.height())
        self.vbar.setRange(0, extra)
        self.vbar.setPageStep(max(1, v.height()))
        self.vbar.setValue(v.y0)
        self.vbar.setVisible(extra > 0)
        self._syncing = False

    def _h(self, val: int) -> None:
        if not self._syncing:
            self.view.x0 = float(val)
            self.view.update()

    def _v(self, val: int) -> None:
        if not self._syncing:
            self.view.y0 = val
            self.view.update()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self.sync()
