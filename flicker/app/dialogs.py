"""Player dialogs: Effects (video adjustments, equalizer, sync) and subtitle style."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QDoubleSpinBox,
                               QFontComboBox, QFormLayout, QGridLayout, QHBoxLayout,
                               QInputDialog, QLabel, QPushButton, QSlider, QTabWidget,
                               QVBoxLayout, QWidget)

from flicker.engine.base import EQ_BANDS

# 10-band presets (dB) for 31 Hz ... 16 kHz.
EQ_PRESETS: dict[str, list[float]] = {
    "Flat": [0] * 10,
    "Bass boost": [7, 6, 5, 3, 1, 0, 0, 0, 0, 0],
    "Treble boost": [0, 0, 0, 0, 0, 1, 3, 5, 6, 7],
    "Vocal": [-2, -2, -1, 1, 4, 4, 3, 1, 0, -1],
    "Rock": [5, 4, 2, -1, -2, -1, 2, 3, 4, 5],
    "Pop": [-1, 1, 3, 4, 3, 0, -1, -1, 1, 2],
    "Classical": [4, 3, 2, 1, 0, 0, 0, 1, 2, 3],
    "Dance": [6, 5, 2, 0, 0, -2, -2, 0, 4, 4],
    "Headphones": [3, 5, 3, -2, -1, 1, 3, 5, 6, 7],
    "Loudness (quiet listening)": [6, 4, 0, 0, -2, 0, -1, -4, 4, 2],
}
VIDEO_EQ = ("brightness", "contrast", "saturation", "gamma", "hue")


def _slider(lo: int, hi: int, value: int = 0, vertical: bool = False) -> QSlider:
    s = QSlider(Qt.Orientation.Vertical if vertical else Qt.Orientation.Horizontal)
    s.setRange(lo, hi)
    s.setValue(value)
    s.setPageStep(1 if vertical else 10)
    return s


class EffectsDialog(QDialog):
    video_eq_changed = Signal(dict)            # name -> -100..100
    eq_changed = Signal(list)                  # 10 gains (dB)
    normalize_changed = Signal(bool)
    audio_delay_changed = Signal(float)
    sub_delay_changed = Signal(float)

    def __init__(self, video_eq: dict, gains: list[float], preset: str,
                 custom_presets: dict[str, list[float]], normalize: bool,
                 audio_delay: float, sub_delay: float, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Effects and adjustments"))
        self.custom = dict(custom_presets)
        tabs = QTabWidget()

        # ---- video
        vpage = QWidget()
        vform = QFormLayout(vpage)
        self.v_sliders: dict[str, QSlider] = {}
        for name in VIDEO_EQ:
            s = _slider(-100, 100, int(video_eq.get(name, 0)))
            s.setAccessibleName(name.title())
            s.valueChanged.connect(self._emit_video)
            self.v_sliders[name] = s
            vform.addRow(self.tr(name.title()), s)
        reset_v = QPushButton(self.tr("Reset"))
        reset_v.clicked.connect(lambda: [s.setValue(0) for s in self.v_sliders.values()])
        vform.addRow("", reset_v)
        tabs.addTab(vpage, self.tr("Video"))

        # ---- equalizer
        apage = QWidget()
        al = QVBoxLayout(apage)
        top = QHBoxLayout()
        self.preset = QComboBox()
        self._fill_presets(preset)
        self.preset.activated.connect(self._apply_preset)
        save = QPushButton(self.tr("Save preset..."))
        save.clicked.connect(self._save_preset)
        top.addWidget(QLabel(self.tr("Preset")))
        top.addWidget(self.preset, 1)
        top.addWidget(save)
        al.addLayout(top)
        grid = QGridLayout()
        self.bands: list[QSlider] = []
        for i, f in enumerate(EQ_BANDS):
            s = _slider(-12, 12, int(round(gains[i] if i < len(gains) else 0)), vertical=True)
            s.setMinimumHeight(140)
            s.setAccessibleName(f"{f} Hz")
            s.valueChanged.connect(self._emit_eq)
            grid.addWidget(s, 0, i, Qt.AlignmentFlag.AlignHCenter)
            grid.addWidget(QLabel(f"{f // 1000}k" if f >= 1000 else str(f)), 1, i,
                           Qt.AlignmentFlag.AlignHCenter)
            self.bands.append(s)
        al.addLayout(grid)
        al.addWidget(QLabel(self.tr("+12 dB at the top, -12 dB at the bottom")))
        self.normalize = QCheckBox(self.tr("Normalize volume (evens out loud and quiet parts)"))
        self.normalize.setChecked(normalize)
        self.normalize.toggled.connect(self.normalize_changed)
        al.addWidget(self.normalize)
        tabs.addTab(apage, self.tr("Equalizer"))

        # ---- sync
        spage = QWidget()
        sform = QFormLayout(spage)
        self.a_delay = self._delay_box(audio_delay)
        self.s_delay = self._delay_box(sub_delay)
        self.a_delay.valueChanged.connect(self.audio_delay_changed)
        self.s_delay.valueChanged.connect(self.sub_delay_changed)
        sform.addRow(self.tr("Audio delay"), self.a_delay)
        sform.addRow(self.tr("Subtitle delay"), self.s_delay)
        sform.addRow("", QLabel(self.tr("Positive values make audio/subtitles appear later.")))
        tabs.addTab(spage, self.tr("Sync"))

        lay = QVBoxLayout(self)
        lay.addWidget(tabs)
        close = QPushButton(self.tr("Close"))
        close.clicked.connect(self.close)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(close)
        lay.addLayout(row)

    @staticmethod
    def _delay_box(value: float) -> QDoubleSpinBox:
        b = QDoubleSpinBox()
        b.setRange(-60, 60)
        b.setDecimals(2)
        b.setSingleStep(0.05)
        b.setSuffix(" s")
        b.setValue(value)
        return b

    def _fill_presets(self, current: str) -> None:
        self.preset.clear()
        for name in [*EQ_PRESETS, *self.custom]:
            self.preset.addItem(name)
        self.preset.addItem(self.tr("Custom"))
        i = self.preset.findText(current)
        self.preset.setCurrentIndex(i if i >= 0 else self.preset.count() - 1)

    def preset_name(self) -> str:
        return self.preset.currentText()

    def gains(self) -> list[float]:
        return [float(s.value()) for s in self.bands]

    def _apply_preset(self) -> None:
        name = self.preset.currentText()
        gains = EQ_PRESETS.get(name) or self.custom.get(name)
        if gains is None:
            return
        for s, g in zip(self.bands, gains):
            s.blockSignals(True)
            s.setValue(int(round(g)))
            s.blockSignals(False)
        self.eq_changed.emit(self.gains())

    def _emit_eq(self) -> None:
        name = self.preset.currentText()
        if (EQ_PRESETS.get(name) or self.custom.get(name)) != self.gains():
            self.preset.setCurrentIndex(self.preset.count() - 1)   # now "Custom"
        self.eq_changed.emit(self.gains())

    def _save_preset(self) -> None:
        name, ok = QInputDialog.getText(self, self.tr("Save preset"), self.tr("Preset name:"))
        if ok and name.strip() and name.strip() not in EQ_PRESETS:
            self.custom[name.strip()] = self.gains()
            self._fill_presets(name.strip())
            self.eq_changed.emit(self.gains())

    def _emit_video(self) -> None:
        self.video_eq_changed.emit({k: s.value() for k, s in self.v_sliders.items()})


class _ColorButton(QPushButton):
    changed = Signal(str)

    def __init__(self, color: str) -> None:
        super().__init__()
        self.color = color
        self.clicked.connect(self._pick)
        self._paint()

    def _pick(self) -> None:
        c = QColorDialog.getColor(QColor(self.color), self)
        if c.isValid():
            self.color = c.name().upper()
            self._paint()
            self.changed.emit(self.color)

    def _paint(self) -> None:
        self.setText(self.color)
        self.setStyleSheet(f"background: {self.color}; color: "
                           f"{'#000' if QColor(self.color).lightness() > 128 else '#fff'};")


class SubtitleStyleDialog(QDialog):
    style_changed = Signal(dict)   # font, size, color, outline_color, outline, position

    def __init__(self, style: dict, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Subtitle style"))
        self.font = QFontComboBox()
        if style.get("font"):
            self.font.setCurrentText(style["font"])
        self.use_default_font = QCheckBox(self.tr("Use the default font"))
        self.use_default_font.setChecked(not style.get("font"))
        self.size = QDoubleSpinBox()
        self.size.setRange(0.3, 4.0)
        self.size.setSingleStep(0.1)
        self.size.setValue(float(style.get("size", 1.0)))
        self.size.setSuffix(" x")
        self.color = _ColorButton(style.get("color", "#FFFFFF"))
        self.outline_color = _ColorButton(style.get("outline_color", "#000000"))
        self.outline = QDoubleSpinBox()
        self.outline.setRange(0, 10)
        self.outline.setValue(float(style.get("outline", 3.0)))
        self.position = _slider(0, 150, int(style.get("position", 100)))
        form = QFormLayout(self)
        form.addRow(self.tr("Font"), self.font)
        form.addRow("", self.use_default_font)
        form.addRow(self.tr("Size"), self.size)
        form.addRow(self.tr("Color"), self.color)
        form.addRow(self.tr("Outline color"), self.outline_color)
        form.addRow(self.tr("Outline width"), self.outline)
        form.addRow(self.tr("Position (100 = bottom)"), self.position)
        close = QPushButton(self.tr("Close"))
        close.clicked.connect(self.close)
        form.addRow("", close)
        for sig in (self.font.currentFontChanged, self.use_default_font.toggled,
                    self.size.valueChanged, self.color.changed, self.outline_color.changed,
                    self.outline.valueChanged, self.position.valueChanged):
            sig.connect(self._emit)

    def style(self) -> dict:
        return {"font": "" if self.use_default_font.isChecked() else self.font.currentText(),
                "size": self.size.value(), "color": self.color.color,
                "outline_color": self.outline_color.color, "outline": self.outline.value(),
                "position": self.position.value()}

    def _emit(self, *_) -> None:
        self.style_changed.emit(self.style())
