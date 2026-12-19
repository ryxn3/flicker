"""Circular ("pie") right-click menu for the video area.

Opens centred on the cursor: a round button in the middle (play / pause) with the
other actions as slices around it. Point at a slice and click, or hold the right
button, move onto a slice and let go. Esc, or a click outside the ring, closes it.
"More..." opens the classic menu. Turned on in Settings > General (off by default).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QIcon, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QWidget

OUTER = 162          # ring outer radius (px)
INNER = 52           # centre button radius
LABEL_GAP = 6        # gap between slices (degrees, total)
SIZE = OUTER * 2 + 24


@dataclass
class RadialItem:
    label: str
    icon: QIcon | None
    trigger: Callable[[], None]
    checked: bool = False
    enabled: bool = True


def slice_at(dx: float, dy: float, count: int, inner: float = INNER,
             outer: float = OUTER) -> int:
    """Which slice a point (relative to the centre, y down) is on: 0.. count-1, -1 for
    the centre button, -2 for outside. Slice 0 is centred straight up, then clockwise."""
    r = math.hypot(dx, dy)
    if r <= inner:
        return -1
    if r > outer or count <= 0:
        return -2
    angle = math.degrees(math.atan2(dx, -dy)) % 360       # 0 = up, clockwise
    span = 360 / count
    return int(((angle + span / 2) % 360) // span)


class RadialMenu(QWidget):
    closed = Signal()

    def __init__(self, center: RadialItem, items: list[RadialItem], colors: dict[str, str],
                 parent=None) -> None:
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setMouseTracking(True)
        self.setFixedSize(SIZE, SIZE)
        self.setAccessibleName(self.tr("Quick menu"))
        self.center_item = center
        self.items = items
        self.colors = colors
        self.hover = -2
        self.key_index = -2           # keyboard selection
        self._moved = False

    # ------------------------------------------------------------------ show
    def popup(self, global_pos=None) -> None:
        pos = global_pos or QCursor.pos()
        screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
        area = screen.availableGeometry()
        x = min(max(pos.x() - SIZE // 2, area.left()), area.right() - SIZE)
        y = min(max(pos.y() - SIZE // 2, area.top()), area.bottom() - SIZE)
        self.move(x, y)
        self.show()
        self.activateWindow()
        self.setFocus()
        self._update_hover(self.mapFromGlobal(pos).toPointF())

    def _index_at(self, p: QPointF) -> int:
        c = QPointF(self.width() / 2, self.height() / 2)
        return slice_at(p.x() - c.x(), p.y() - c.y(), len(self.items))

    def _update_hover(self, p: QPointF) -> None:
        i = self._index_at(p)
        if i != self.hover:
            self.hover = i
            self.key_index = -2
            self.update()

    # ------------------------------------------------------------------ painting
    def _c(self, key: str, alpha: int = 255) -> QColor:
        c = QColor(self.colors.get(key, "#888888"))
        c.setAlpha(alpha)
        return c

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QPointF(self.width() / 2, self.height() / 2)
        n = len(self.items)
        span = 360 / n if n else 360
        active = self.key_index if self.key_index != -2 else self.hover
        ring = QRectF(c.x() - OUTER, c.y() - OUTER, OUTER * 2, OUTER * 2)

        # soft shadow
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 70))
        p.drawEllipse(ring.adjusted(-6, -2, 6, 10))

        for i, item in enumerate(self.items):
            # Qt angles: 0 = 3 o'clock, counter-clockwise. Ours: 0 = up, clockwise.
            start = 90 - (i * span) + span / 2 - LABEL_GAP / 2
            sweep = -(span - LABEL_GAP)
            path = QPainterPath()
            path.arcMoveTo(ring, start)
            path.arcTo(ring, start, sweep)
            inner = QRectF(c.x() - INNER - 4, c.y() - INNER - 4, (INNER + 4) * 2, (INNER + 4) * 2)
            path.arcTo(inner, start + sweep, -sweep)
            path.closeSubpath()
            hot = i == active and item.enabled
            p.setBrush(self._c("accent") if hot else self._c("surface", 238))
            p.setPen(QPen(self._c("border"), 1))
            p.drawPath(path)

        # Labels after every slice, so a long label isn't painted over by its neighbour.
        for i, item in enumerate(self.items):
            hot = i == active and item.enabled
            mid = math.radians(i * span)
            r = (OUTER + INNER) / 2 + 4
            pos = QPointF(c.x() + r * math.sin(mid), c.y() - r * math.cos(mid))
            fg = self._c("accent_text") if hot else self._c("text" if item.enabled else "text_muted")
            if item.icon and not item.icon.isNull():
                pm = item.icon.pixmap(22, 22)
                if hot:                                     # recolour for the accent slice
                    tinted = pm.copy()
                    tp = QPainter(tinted)
                    tp.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
                    tp.fillRect(tinted.rect(), fg)
                    tp.end()
                    pm = tinted
                p.drawPixmap(QPointF(pos.x() - 11, pos.y() - 20), pm)
            font = QFont(self.font())
            font.setPointSizeF(max(7.5, font.pointSizeF() * 0.85))
            font.setBold(item.checked)
            p.setFont(font)
            p.setPen(fg)
            p.drawText(QRectF(pos.x() - 60, pos.y() + 3, 120, 18),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                       ("● " if item.checked else "") + item.label)

        # centre button
        hot = active == -1
        p.setPen(QPen(self._c("border"), 1))
        p.setBrush(self._c("accent") if hot else self._c("surface_alt", 245))
        p.drawEllipse(c, INNER, INNER)
        ic = self.center_item.icon
        fg = self._c("accent_text") if hot else self._c("text")
        if ic and not ic.isNull():
            pm = ic.pixmap(30, 30)
            if hot:
                tp = QPainter(pm)
                tp.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
                tp.fillRect(pm.rect(), fg)
                tp.end()
            p.drawPixmap(QPointF(c.x() - 15, c.y() - 22), pm)
        p.setPen(fg)
        p.drawText(QRectF(c.x() - INNER, c.y() + 10, INNER * 2, 18), Qt.AlignmentFlag.AlignCenter,
                   self.center_item.label)
        p.end()

    # ------------------------------------------------------------------ input
    def _activate(self, index: int) -> None:
        item = self.center_item if index == -1 else (
            self.items[index] if 0 <= index < len(self.items) else None)
        self.close()
        if item is not None and item.enabled:
            item.trigger()

    def mouseMoveEvent(self, e) -> None:
        self._moved = True
        self._update_hover(e.position())

    def mousePressEvent(self, e) -> None:
        i = self._index_at(e.position())
        if i == -2:
            self.close()                  # click outside the ring
        elif e.button() == Qt.MouseButton.LeftButton:
            self._activate(i)

    def mouseReleaseEvent(self, e) -> None:
        # Hold right-click, move onto a slice, let go: picks it (a plain right-click
        # without moving just leaves the menu open).
        if e.button() == Qt.MouseButton.RightButton and self._moved:
            i = self._index_at(e.position())
            if i >= 0:
                self._activate(i)

    def keyPressEvent(self, e) -> None:
        n = len(self.items)
        k = e.key()
        if k == Qt.Key.Key_Escape:
            self.close()
        elif k in (Qt.Key.Key_Right, Qt.Key.Key_Down, Qt.Key.Key_Tab) and n:
            self.key_index = 0 if self.key_index < 0 else (self.key_index + 1) % n
            self.update()
        elif k in (Qt.Key.Key_Left, Qt.Key.Key_Up, Qt.Key.Key_Backtab) and n:
            self.key_index = n - 1 if self.key_index < 0 else (self.key_index - 1) % n
            self.update()
        elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self._activate(self.key_index if self.key_index != -2 else -1)
        else:
            super().keyPressEvent(e)

    def closeEvent(self, e) -> None:
        self.closed.emit()
        super().closeEvent(e)
