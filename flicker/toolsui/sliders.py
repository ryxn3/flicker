"""Labelled slider rows for the editors: name, slider, value; double-click resets."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSlider, QWidget


class _Slider(QSlider):
    reset_requested = Signal()

    def mouseDoubleClickEvent(self, e) -> None:
        self.reset_requested.emit()


class SliderRow(QWidget):
    """``value_changed`` fires while dragging (for live previews); ``committed`` fires
    once per change (release, keyboard, reset) for undo history."""
    value_changed = Signal(float)
    committed = Signal()

    def __init__(self, label: str, lo: float, hi: float, default: float = 0.0,
                 step: float = 1.0, fmt: Callable[[float], str] | None = None,
                 tooltip: str = "") -> None:
        super().__init__()
        self.step = step
        self.default = default
        self.fmt = fmt or (lambda v: f"{v:+g}" if lo < 0 else f"{v:g}")
        self.name = QLabel(label)
        self.name.setMinimumWidth(92)
        self.slider = _Slider(Qt.Orientation.Horizontal)
        self.slider.setRange(round(lo / step), round(hi / step))
        self.slider.setValue(round(default / step))
        self.slider.setAccessibleName(label)
        self.slider.setToolTip((tooltip + "\n" if tooltip else "") + "Double-click to reset")
        self.value_label = QLabel()
        self.value_label.setMinimumWidth(52)
        self.value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 1, 0, 1)
        lay.addWidget(self.name)
        lay.addWidget(self.slider, 1)
        lay.addWidget(self.value_label)
        self.slider.valueChanged.connect(self._changed)
        self.slider.sliderReleased.connect(self.committed)
        self.slider.reset_requested.connect(self.reset)
        self._changed(self.slider.value())

    def _changed(self, raw: int) -> None:
        v = raw * self.step
        self.value_label.setText(self.fmt(v))
        f = self.name.font()
        f.setBold(abs(v - self.default) > 1e-9)       # edited values stand out
        self.name.setFont(f)
        self.value_changed.emit(v)
        if not self.slider.isSliderDown():
            self.committed.emit()

    def value(self) -> float:
        return self.slider.value() * self.step

    def set_value(self, v: float, quiet: bool = True) -> None:
        self.slider.blockSignals(quiet)
        self.slider.setValue(round(v / self.step))
        self.slider.blockSignals(False)
        if quiet:
            v2 = self.slider.value() * self.step
            self.value_label.setText(self.fmt(v2))
            f = self.name.font()
            f.setBold(abs(v2 - self.default) > 1e-9)
            self.name.setFont(f)

    def reset(self) -> None:
        self.slider.setValue(round(self.default / self.step))
