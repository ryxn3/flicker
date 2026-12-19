"""Export, project settings and keyboard shortcut dialogs."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QSpinBox, QTextBrowser, QVBoxLayout)

from flicker.tools import edit as E
from reel.model import FPS_CHOICES, Project
from reel.render import ExportOptions, render_range
from reel.settings import settings

QUALITY = (("smallest", "Smaller file"), ("balanced", "Balanced"), ("best", "Best quality"))
HEIGHTS = ((0, "Project size"), (2160, "2160p (4K)"), (1440, "1440p"), (1080, "1080p"),
           (720, "720p"), (480, "480p"))


class ExportDialog(QDialog):
    def __init__(self, project: Project, parent=None) -> None:
        super().__init__(parent)
        self.project = project
        self.setWindowTitle("Export")
        self.setMinimumWidth(520)
        s = settings()
        self.format = QComboBox()
        for key, (label, _ext, _a) in E.FORMATS.items():
            self.format.addItem(label, key)
        self.codec = QComboBox()
        for key, label in E.CODECS.items():
            self.codec.addItem(label, key)
        self.quality = QComboBox()
        for key, label in QUALITY:
            self.quality.addItem(label, key)
        self.height = QComboBox()
        for h, label in HEIGHTS:
            self.height.addItem(label if h else f"{label} ({project.width}x{project.height})", h)
        self.range = QComboBox()
        self.range.addItem("Whole timeline", False)
        self.range.addItem("In to Out", True)
        has_marks = project.mark_in is not None or project.mark_out is not None
        self.range.setEnabled(has_marks)
        if has_marks:
            self.range.setCurrentIndex(1)
        self.hw = QCheckBox("Use the graphics card's encoder when available (much faster)")
        self.path = QLineEdit()
        browse = QPushButton("Browse...")
        browse.clicked.connect(self._browse)
        path_row = QHBoxLayout()
        path_row.addWidget(self.path, 1)
        path_row.addWidget(browse)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.error = QLabel()
        self.error.setStyleSheet("color: #e5534b;")
        form = QFormLayout()
        form.addRow("Format", self.format)
        form.addRow("Video codec", self.codec)
        form.addRow("Quality", self.quality)
        form.addRow("Resolution", self.height)
        form.addRow("Range", self.range)
        form.addRow("", self.hw)
        form.addRow("Save as", path_row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        self.ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok.setText("Export")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.info)
        lay.addWidget(self.error)
        lay.addWidget(buttons)

        def pick(combo, value):
            i = combo.findData(value)
            if i >= 0:
                combo.setCurrentIndex(i)
        pick(self.format, s.get("export.format", "mp4"))
        pick(self.codec, s.get("export.codec", "h264"))
        pick(self.quality, s.get("export.quality", "balanced"))
        pick(self.height, s.get("export.height", 0))
        self.hw.setChecked(bool(s.get("export.hw", True)))
        folder = s.get("export.folder") or (str(Path(project.path).parent) if project.path
                                           else str(Path.home() / "Videos"))
        self.path.setText(str(Path(folder) / f"{project.name or 'Untitled'}.mp4"))
        for w in (self.format, self.codec, self.quality, self.height, self.range):
            w.currentIndexChanged.connect(self._update)
        self.format.currentIndexChanged.connect(self._fix_ext)
        self._fix_ext()
        self._update()

    def options(self) -> ExportOptions:
        return ExportOptions(format=self.format.currentData(), codec=self.codec.currentData(),
                             quality=self.quality.currentData(), hw=self.hw.isChecked(),
                             height=self.height.currentData(),
                             use_marks=bool(self.range.currentData()))

    def out_path(self) -> str:
        return self.path.text().strip()

    def _fix_ext(self) -> None:
        fmt = self.format.currentData()
        if fmt == "webm" and self.codec.currentData() not in ("vp9", "av1"):
            self.codec.setCurrentIndex(self.codec.findData("vp9"))
        if fmt in ("mp4", "mov") and self.codec.currentData() == "vp9":
            self.codec.setCurrentIndex(self.codec.findData("h264"))
        p = self.path.text().strip()
        if p:
            self.path.setText(str(Path(p).with_suffix("." + E.FORMATS[fmt][1])))

    def _update(self) -> None:
        o = self.options()
        try:
            o.validate()
            a, b = render_range(self.project, o.use_marks)
            w, h = o.size(self.project)
            self.info.setText(f"{w} x {h}, {self.project.fps:g} fps, "
                              f"{(b - a) / self.project.fps:.1f} seconds "
                              f"({self.project.timecode(a)} to {self.project.timecode(b)})")
            self.error.setText("")
            self.ok.setEnabled(True)
        except Exception as e:
            self.error.setText(str(e))
            self.ok.setEnabled(False)

    def _browse(self) -> None:
        fmt = self.format.currentData()
        ext = E.FORMATS[fmt][1]
        path, _ = QFileDialog.getSaveFileName(self, "Export to", self.path.text(),
                                              f"{E.FORMATS[fmt][0]} (*.{ext})")
        if path:
            self.path.setText(str(Path(path).with_suffix("." + ext)))

    def accept(self) -> None:
        if not self.out_path():
            self.error.setText("Choose where to save the video.")
            return
        s = settings()
        o = self.options()
        s.set("export.format", o.format)
        s.set("export.codec", o.codec)
        s.set("export.quality", o.quality)
        s.set("export.hw", o.hw)
        s.set("export.height", o.height)
        s.set("export.folder", str(Path(self.out_path()).parent))
        s.save()
        super().accept()


class ProjectDialog(QDialog):
    def __init__(self, project: Project, parent=None, title: str = "Project settings") -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.name = QLineEdit(project.name)
        self.width = QSpinBox()
        self.width.setRange(16, 8192)
        self.width.setSingleStep(2)
        self.width.setValue(project.width)
        self.height = QSpinBox()
        self.height.setRange(16, 8192)
        self.height.setSingleStep(2)
        self.height.setValue(project.height)
        self.preset = QComboBox()
        self.preset.addItem("Custom", None)
        for label, wh in (("1080p (1920x1080)", (1920, 1080)), ("4K UHD (3840x2160)", (3840, 2160)),
                          ("720p (1280x720)", (1280, 720)), ("Vertical 1080x1920", (1080, 1920)),
                          ("Square 1080x1080", (1080, 1080))):
            self.preset.addItem(label, wh)
        self.preset.activated.connect(self._preset)
        self.fps = QComboBox()
        for f in FPS_CHOICES:
            self.fps.addItem(f"{f:g} fps", f)
        i = self.fps.findData(project.fps)
        if i < 0:
            self.fps.addItem(f"{project.fps:g} fps", project.fps)
            i = self.fps.count() - 1
        self.fps.setCurrentIndex(i)
        size = QHBoxLayout()
        size.addWidget(self.width)
        size.addWidget(QLabel("x"))
        size.addWidget(self.height)
        form = QFormLayout()
        form.addRow("Name", self.name)
        form.addRow("Preset", self.preset)
        form.addRow("Resolution", size)
        form.addRow("Frame rate", self.fps)
        note = QLabel("Changing the frame rate keeps clips at the same times (rounded to "
                      "the new frames).")
        note.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(note)
        lay.addWidget(buttons)

    def _preset(self, i: int) -> None:
        wh = self.preset.itemData(i)
        if wh:
            self.width.setValue(wh[0])
            self.height.setValue(wh[1])

    def values(self) -> dict:
        return {"name": self.name.text().strip() or "Untitled",
                "width": self.width.value() // 2 * 2, "height": self.height.value() // 2 * 2,
                "fps": float(self.fps.currentData())}


SHORTCUTS = """
<h3>Playback</h3>
<table>
<tr><td><b>Space</b></td><td>Play / pause the active viewer</td></tr>
<tr><td><b>J / K / L</b></td><td>Play backwards / stop / play forwards (press again: faster)</td></tr>
<tr><td><b>Left / Right</b></td><td>One frame back / forward (Shift: one second)</td></tr>
<tr><td><b>Up / Down</b></td><td>Previous / next edit point</td></tr>
<tr><td><b>Home / End</b></td><td>Start / end of the timeline</td></tr>
<tr><td><b>I / O</b></td><td>Mark In / Out (source viewer or timeline)</td></tr>
<tr><td><b>Alt+X</b></td><td>Clear In and Out</td></tr>
</table>
<h3>Editing</h3>
<table>
<tr><td><b>F9 / F10</b></td><td>Insert / overwrite the source clip at the playhead</td></tr>
<tr><td><b>F12</b></td><td>Append the source clip to the end of the timeline</td></tr>
<tr><td><b>A / B / T</b></td><td>Select tool / blade tool / trim tool</td></tr>
<tr><td><b>Ctrl+B</b></td><td>Split at the playhead</td></tr>
<tr><td><b>Delete</b></td><td>Ripple delete (close the gap)</td></tr>
<tr><td><b>Backspace</b></td><td>Delete, leaving a gap</td></tr>
<tr><td><b>Ctrl+T</b></td><td>Add a cross dissolve at the nearest cut</td></tr>
<tr><td><b>Ctrl+Shift+T</b></td><td>Add a title at the playhead</td></tr>
<tr><td><b>Ctrl+Alt+L</b></td><td>Link / unlink the selected clips</td></tr>
<tr><td><b>Ctrl+Shift+L</b></td><td>Linked selection on / off</td></tr>
<tr><td><b>N</b></td><td>Snapping on / off</td></tr>
<tr><td><b>D</b></td><td>Enable / disable the selected clips</td></tr>
<tr><td><b>Ctrl+Z / Ctrl+Shift+Z</b></td><td>Undo / redo</td></tr>
<tr><td><b>Ctrl+A</b></td><td>Select all clips</td></tr>
</table>
<h3>Timeline view</h3>
<table>
<tr><td><b>Ctrl+wheel, + / -</b></td><td>Zoom in / out</td></tr>
<tr><td><b>Shift+Z</b></td><td>Zoom to fit</td></tr>
<tr><td><b>Wheel / Shift+wheel</b></td><td>Scroll sideways / up and down</td></tr>
<tr><td><b>Ctrl while dropping</b></td><td>Insert instead of overwrite</td></tr>
</table>
"""


class ShortcutsDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Keyboard shortcuts")
        self.resize(560, 640)
        t = QTextBrowser()
        t.setHtml(SHORTCUTS)
        lay = QVBoxLayout(self)
        lay.addWidget(t)
        b = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        b.rejected.connect(self.reject)
        lay.addWidget(b)
