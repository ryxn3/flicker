"""Floating control bar for fullscreen: appears on mouse movement, fades after a pause.

The video is a native window owned by mpv, so Qt widgets can't be layered on top of it
inside the same window. Instead the controls move into this small frameless window,
which floats over the fullscreen video.
"""
from __future__ import annotations

from PySide6.QtCore import QPropertyAnimation, Qt, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QVBoxLayout, QWidget

HIDE_AFTER_MS = 2000


class FullscreenBar(QWidget):
    def __init__(self, owner: QWidget) -> None:
        super().__init__(owner, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.owner = owner
        self.setObjectName("FullscreenBar")          # coloured by the theme
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(12, 6, 12, 8)
        self._timer = QTimer(self, singleShot=True, interval=HIDE_AFTER_MS,
                             timeout=self._maybe_hide)
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(180)
        self._fade.finished.connect(self._fade_done)
        self.content: QWidget | None = None

    def take(self, controls: QWidget) -> None:
        self.content = controls
        self.lay.addWidget(controls)
        controls.show()

    def release(self) -> QWidget | None:
        c, self.content = self.content, None
        if c:
            self.lay.removeWidget(c)
        self.hide()
        return c

    def place(self) -> None:
        screen = self.owner.screen().geometry()
        h = self.sizeHint().height()
        width = min(screen.width(), max(640, int(screen.width() * 0.7)))
        self.setGeometry(screen.x() + (screen.width() - width) // 2,
                         screen.bottom() - h - 24, width, h)

    def poke(self) -> None:
        """Mouse moved: show (if hidden) and restart the hide timer."""
        if not self.content:
            return
        if not self.isVisible() or self.windowOpacity() < 1:
            self.place()
            self._fade.stop()
            self.setWindowOpacity(1.0)
            self.show()
        self._timer.start()

    def _maybe_hide(self) -> None:
        if self.geometry().contains(QCursor.pos()):   # keep it while the user is on it
            self._timer.start()
            return
        self._fade.stop()
        self._fade.setStartValue(1.0)
        self._fade.setEndValue(0.0)
        self._fade.start()

    def _fade_done(self) -> None:
        if self.windowOpacity() == 0.0:
            self.hide()

    def enterEvent(self, event) -> None:
        self._timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._timer.start()
        super().leaveEvent(event)
