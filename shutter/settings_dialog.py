"""Shutter's settings window: viewing, slideshow, files & editing, right-click menu."""
from __future__ import annotations

import copy
import sys

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget)

from shutter.branding import app_icon
from shutter.settings import BACKGROUNDS, DEFAULTS, FIT_MODES, SORT_ORDERS, settings


class SettingsDialog(QDialog):
    applied = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Shutter settings"))
        self.setWindowIcon(app_icon())
        self.resize(520, 440)
        self.cfg = settings()
        self.draft = copy.deepcopy(self.cfg.data)
        tabs = QTabWidget()
        tabs.addTab(self._viewing(), self.tr("Viewing"))
        tabs.addTab(self._slideshow(), self.tr("Slideshow"))
        tabs.addTab(self._files(), self.tr("Files && editing"))
        if sys.platform == "win32":
            tabs.addTab(self._integration(), self.tr("Right-click menu"))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel
                                   | QDialogButtonBox.StandardButton.Apply
                                   | QDialogButtonBox.StandardButton.RestoreDefaults)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self.apply)
        buttons.button(QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(
            self._defaults)
        lay = QVBoxLayout(self)
        lay.addWidget(tabs, 1)
        lay.addWidget(buttons)

    # ------------------------------------------------------------------ helpers
    def _get(self, key: str):
        node = self.draft
        for part in key.split("."):
            node = node.get(part, {}) if isinstance(node, dict) else {}
        return node

    def _set(self, key: str, value) -> None:
        *parents, last = key.split(".")
        node = self.draft
        for part in parents:
            node = node.setdefault(part, {})
        node[last] = value

    def _combo(self, key: str, choices: dict[str, str]) -> QComboBox:
        box = QComboBox()
        for value, label in choices.items():
            box.addItem(self.tr(label), value)
        box.setCurrentIndex(max(0, box.findData(self._get(key))))
        box.currentIndexChanged.connect(lambda: self._set(key, box.currentData()))
        return box

    def _check(self, key: str, label: str) -> QCheckBox:
        box = QCheckBox(self.tr(label))
        box.setChecked(bool(self._get(key)))
        box.toggled.connect(lambda on: self._set(key, on))
        return box

    def _spin(self, key: str, lo, hi, suffix: str = "", double: bool = False):
        box = QDoubleSpinBox() if double else QSpinBox()
        box.setRange(lo, hi)
        if double:
            box.setSingleStep(0.5)
            box.setDecimals(1)
        box.setValue(self._get(key))
        box.setSuffix(suffix)
        box.valueChanged.connect(lambda v: self._set(key, v))
        return box

    @staticmethod
    def _form(*rows) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        for row in rows:
            if isinstance(row, tuple):
                f.addRow(*row)
            else:
                f.addRow(row)
        return w

    # ------------------------------------------------------------------ pages
    def _viewing(self) -> QWidget:
        return self._form(
            (self.tr("Background"), self._combo("view.background", BACKGROUNDS)),
            (self.tr("Open photos at"), self._combo("view.fit", FIT_MODES)),
            (self.tr("Mouse wheel"), self._combo("view.wheel", {
                "navigate": "Next / previous photo (Ctrl+wheel zooms)",
                "zoom": "Zoom (Ctrl+wheel changes photo)"})),
            (self.tr("Zoom step"), self._spin("view.zoom_step", 5, 100, " %")),
            (self.tr("Sort photos by"), self._combo("view.sort", SORT_ORDERS)),
            self._check("view.sort_reverse", "Reverse order (newest / largest first)"),
            self._check("view.wrap", "After the last photo, go back to the first"),
            self._check("view.smooth", "Smooth scaling (sharper when zoomed out)"),
            self._check("view.show_filmstrip", "Show the filmstrip"),
            self._check("view.show_info", "Show the info panel"),
        )

    def _slideshow(self) -> QWidget:
        return self._form(
            (self.tr("Show each photo for"), self._spin("slideshow.seconds", 1, 60, " s",
                                                        double=True)),
            self._check("slideshow.loop", "Loop (start again after the last photo)"),
            self._check("slideshow.shuffle", "Shuffle"),
            self._check("slideshow.fullscreen", "Play in full screen"),
        )

    def _files(self) -> QWidget:
        from shutter.photo import SAVE_FORMATS
        fmts = {"": "Same as the original"} | {k: k.upper() for k in SAVE_FORMATS}
        return self._form(
            self._check("files.auto_rotate", "Rotate photos using their camera orientation"),
            self._check("files.confirm_delete", "Ask before moving a photo to the Recycle Bin"),
            self._check("files.show_hidden", "Show hidden files"),
            QLabel(self.tr("<b>Photo editor</b>")),
            (self.tr("Save edits as"), self._combo("editor.format", fmts)),
            (self.tr("Quality (JPG, WebP, AVIF)"), self._spin("editor.quality", 50, 100)),
            self._check("editor.keep_metadata", "Keep camera info (EXIF) when saving"),
            self._check("ui.follow_flicker_theme", "Use Flicker's theme (restart to apply)"),
        )

    def _integration(self) -> QWidget:
        from shutter import menu
        w = QWidget()
        lay = QVBoxLayout(w)
        intro = QLabel(self.tr(
            "<b>Right-click menu for photos</b><br>Adds a \"Shutter\" submenu to photos in "
            "File Explorer: open, edit, convert, resize, rotate, upscale, edit info, remove "
            "location and more. For your account only; no admin rights needed."))
        intro.setWordWrap(True)
        self.menu_status = QLabel()
        install = QPushButton(self.tr("Install / repair"))
        remove = QPushButton(self.tr("Remove"))

        def do(how: str) -> None:
            try:
                (menu.install if how == "install" else menu.uninstall)()
            except OSError as e:
                QMessageBox.warning(self, self.windowTitle(), str(e))
            self._menu_status()
        install.clicked.connect(lambda: do("install"))
        remove.clicked.connect(lambda: do("remove"))
        row = QHBoxLayout()
        row.addWidget(install)
        row.addWidget(remove)
        row.addStretch()
        note = QLabel(self.tr(
            "In Windows 11, \"Shutter\" also appears on the first page of the menu once "
            "Flicker's Windows 11 menu is added (Flicker &gt; Settings &gt; Integration). "
            "Flicker no longer shows its menu on photos."))
        note.setWordWrap(True)
        lay.addWidget(intro)
        lay.addWidget(self.menu_status)
        lay.addLayout(row)
        lay.addSpacing(12)
        lay.addWidget(note)
        lay.addStretch()
        self._menu_status()
        return w

    def _menu_status(self) -> None:
        from shutter import menu
        self.menu_status.setText(self.tr("Status: installed.") if menu.is_installed()
                                 else self.tr("Status: not installed."))

    # ------------------------------------------------------------------ apply
    def _defaults(self) -> None:
        if QMessageBox.question(self, self.windowTitle(),
                                self.tr("Put every Shutter setting back to its default?")) == \
                QMessageBox.StandardButton.Yes:
            window = self.draft.get("ui", {}).get("window")
            self.draft = copy.deepcopy(DEFAULTS)
            self.draft["ui"]["window"] = window
            self.apply()
            self.accept()

    def apply(self) -> None:
        self.cfg.data = copy.deepcopy(self.draft)
        self.cfg.save()
        self.applied.emit()

    def accept(self) -> None:
        self.apply()
        super().accept()
