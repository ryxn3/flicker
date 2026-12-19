"""Seek bar: jumps to the clicked position, shows a hover time + thumbnail preview, and
draws chapter and A-B loop markers."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QLabel, QSlider, QStyle, QStyleOptionSlider, QVBoxLayout, QWidget

from flicker.util import format_time


class _Preview(QWidget):
    """Floating tooltip-like popup: thumbnail (if any) above the hover time."""

    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)   # colours from the theme
        self.setObjectName("SeekPreview")
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.text = QLabel()
        self.text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)
        lay.addWidget(self.image)
        lay.addWidget(self.text)

    def show_at(self, global_pos: QPoint, text: str, img: QImage | None) -> None:
        self.text.setText(text)
        if img is not None and not img.isNull():
            self.image.setPixmap(QPixmap.fromImage(img))
            self.image.show()
        else:
            self.image.hide()
        self.adjustSize()
        self.move(global_pos.x() - self.width() // 2, global_pos.y() - self.height() - 8)
        self.show()


class SeekBar(QSlider):
    seek_requested = Signal(float)  # seconds

    def __init__(self, parent=None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setObjectName("SeekBar")       # themes style it via QSlider#SeekBar
        self.setRange(0, 0)
        self.setAccessibleName(self.tr("Seek"))
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # arrow keys belong to the player
        self.setMouseTracking(True)
        self.sliderMoved.connect(lambda v: self.seek_requested.emit(v / 1000))
        self.chapters: list[float] = []
        self.ab: tuple[float | None, float | None] = (None, None)
        self.thumbs = None                 # ThumbnailProvider, set by the window
        self.media_path = ""
        self._preview: _Preview | None = None
        self._hover_x: float | None = None

    # ------------------------------------------------------------------ state
    def set_duration(self, seconds: float) -> None:
        self.setRange(0, int(seconds * 1000))
        self.update()

    def set_position(self, seconds: float) -> None:
        if not self.isSliderDown():  # don't fight the user while they drag
            self.setValue(int(seconds * 1000))

    def set_chapters(self, times: list[float]) -> None:
        self.chapters = times
        self.update()

    def set_ab(self, a: float | None, b: float | None) -> None:
        self.ab = (a, b)
        self.update()

    def duration(self) -> float:
        return self.maximum() / 1000

    # ------------------------------------------------------------------ geometry
    def _groove(self) -> tuple[QRect, int]:
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        groove = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderGroove, self)
        handle = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderHandle, self)
        return groove, handle.width()

    def _value_at(self, x: float) -> int:
        groove, hw = self._groove()
        span = groove.width() - hw
        pos = int(x - groove.x() - hw / 2)
        return QStyle.sliderValueFromPosition(self.minimum(), self.maximum(), pos, max(span, 1))

    def _x_for(self, seconds: float) -> int:
        groove, hw = self._groove()
        span = groove.width() - hw
        return groove.x() + hw // 2 + QStyle.sliderPositionFromValue(
            self.minimum(), self.maximum(), int(seconds * 1000), max(span, 1))

    # ------------------------------------------------------------------ events
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.maximum() > 0:
            value = self._value_at(event.position().x())
            self.setValue(value)
            self.seek_requested.emit(value / 1000)
        super().mousePressEvent(event)  # still allows dragging the handle afterwards

    def mouseMoveEvent(self, event) -> None:
        super().mouseMoveEvent(event)
        if self.maximum() <= 0:
            return
        self._hover_x = event.position().x()
        self._show_preview()

    def _show_preview(self) -> None:
        if self._hover_x is None:
            return
        t = self._value_at(self._hover_x) / 1000
        text = format_time(t)
        chapter = sum(1 for c in self.chapters if c <= t)
        if chapter and self.chapters:
            text += f"  ·  {self.tr('Chapter')} {chapter}"
        img = self.thumbs.get(self.media_path, t, self.duration()) if self.thumbs else None
        if self._preview is None:
            self._preview = _Preview()
        groove, _ = self._groove()
        self._preview.show_at(self.mapToGlobal(QPoint(int(self._hover_x), groove.top())),
                              text, img)

    def thumbnail_ready(self, path: str, _bucket: int, _img) -> None:
        if path == self.media_path and self._preview and self._preview.isVisible():
            self._show_preview()   # the hovered bucket may now be cached

    def leaveEvent(self, event) -> None:
        self._hover_x = None
        if self._preview:
            self._preview.hide()
        super().leaveEvent(event)

    def hideEvent(self, event) -> None:
        if self._preview:
            self._preview.hide()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self.maximum() <= 0 or not (self.chapters or any(x is not None for x in self.ab)):
            return
        p = QPainter(self)
        groove, _ = self._groove()
        mid = groove.center().y()
        tick = QColor(self.palette().text().color())      # theme colours via the palette
        tick.setAlpha(170)
        accent = QColor(self.palette().highlight().color())
        p.setPen(tick)
        for c in self.chapters:
            if c > 0:
                x = self._x_for(c)
                p.drawLine(x, mid - 5, x, mid + 5)
        a, b = self.ab
        p.setPen(accent)
        for t in (a, b):
            if t is not None:
                x = self._x_for(t)
                p.drawLine(x, mid - 7, x, mid + 7)
        if a is not None and b is not None:
            band = QColor(accent)
            band.setAlpha(140)
            p.fillRect(QRect(self._x_for(a), mid - 1, self._x_for(b) - self._x_for(a), 3), band)
        p.end()
