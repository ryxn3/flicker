"""Shutter's small dialogs: resize photos (moved from Flicker) and slideshow video."""
from __future__ import annotations

from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDialog, QDialogButtonBox,
                               QGridLayout, QLabel, QRadioButton, QSpinBox, QVBoxLayout)

from flicker.tools.images import RESIZE_PRESETS
from shutter.branding import app_icon


class ResizeDialog(QDialog):
    def __init__(self, files: list[str], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Resize {0} image(s)").format(len(files)))
        self.setWindowIcon(app_icon())
        self.r_preset = QRadioButton(self.tr("Longest side at most:"))
        self.preset = QComboBox()
        for label, px in RESIZE_PRESETS.items():
            self.preset.addItem(label, px)
        self.r_percent = QRadioButton(self.tr("Percent:"))
        self.percent = QSpinBox()
        self.percent.setRange(1, 99)
        self.percent.setValue(50)
        self.percent.setSuffix(" %")
        self.r_custom = QRadioButton(self.tr("Fit inside:"))
        self.w, self.h = QSpinBox(), QSpinBox()
        for s in (self.w, self.h):
            s.setRange(1, 20000)
            s.setSuffix(" px")
        self.w.setValue(1920)
        self.h.setValue(1080)
        group = QButtonGroup(self)
        for b in (self.r_preset, self.r_percent, self.r_custom):
            group.addButton(b)
        self.preset.activated.connect(lambda: self.r_preset.setChecked(True))
        self.percent.valueChanged.connect(lambda: self.r_percent.setChecked(True))
        self.w.valueChanged.connect(lambda: self.r_custom.setChecked(True))
        self.h.valueChanged.connect(lambda: self.r_custom.setChecked(True))
        self.r_preset.setChecked(True)
        grid = QGridLayout()
        grid.addWidget(self.r_preset, 0, 0)
        grid.addWidget(self.preset, 0, 1, 1, 3)
        grid.addWidget(self.r_percent, 1, 0)
        grid.addWidget(self.percent, 1, 1)
        grid.addWidget(self.r_custom, 2, 0)
        grid.addWidget(self.w, 2, 1)
        grid.addWidget(QLabel("x"), 2, 2)
        grid.addWidget(self.h, 2, 3)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.addButton(self.tr("Resize"), QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(self.tr("Images are never enlarged. Saved as name (resized).ext")))
        lay.addLayout(grid)
        lay.addWidget(buttons)

    def values(self) -> dict:
        if self.r_percent.isChecked():
            return {"percent": float(self.percent.value())}
        if self.r_custom.isChecked():
            return {"max_w": self.w.value(), "max_h": self.h.value()}
        px = self.preset.currentData()
        return {"max_w": px, "max_h": px}
