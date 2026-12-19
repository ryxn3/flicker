"""Tools -> Make GIF / WebP Clip: a short looping clip from the A-B loop (or a few
seconds around the playhead)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QLabel)

from flicker.app.subtitle_tools import run_task
from flicker.tools import clip


class ClipDialog(QDialog):
    def __init__(self, start: float, end: float, duration: float, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Make GIF / WebP Clip"))
        top = duration if duration > 0 else 24 * 3600

        def spin(v: float) -> QDoubleSpinBox:
            s = QDoubleSpinBox()
            s.setRange(0, top)
            s.setDecimals(2)
            s.setSuffix(" s")
            s.setValue(v)
            return s
        self.start, self.end = spin(start), spin(end)
        self.fmt = QComboBox()
        self.fmt.addItem(self.tr("WebP (full colour, smaller)"), "webp")
        self.fmt.addItem(self.tr("GIF (works everywhere)"), "gif")
        self.width = QComboBox()
        for w in (320, 480, 640, 720, 960):
            self.width.addItem(f"{w} px", w)
        self.width.addItem(self.tr("Original size"), 0)
        self.width.setCurrentIndex(1)
        self.fps = QComboBox()
        for f in (10, 15, 20, 24, 30):
            self.fps.addItem(f"{f} fps", f)
        self.fps.setCurrentIndex(1)
        tip = QLabel(self.tr("Tip: set an A-B loop (the A-B button or the L key) first, and "
                             "the clip starts with exactly that part."))
        tip.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save |
                                   QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        f = QFormLayout(self)
        f.addRow(self.tr("Start"), self.start)
        f.addRow(self.tr("End"), self.end)
        f.addRow(self.tr("Format"), self.fmt)
        f.addRow(self.tr("Width"), self.width)
        f.addRow(self.tr("Frame rate"), self.fps)
        f.addRow(tip)
        f.addRow(buttons)


def make_clip(window, video: str, ab, position: float, duration: float, player) -> None:
    a, b = ab
    if a is not None and b is not None and b > a:
        start, end = a, b
    else:
        start = max(0.0, position)
        end = min(duration, start + 4.0) if duration > 0 else start + 4.0
    d = ClipDialog(start, end, duration, window)
    if d.exec() != QDialog.DialogCode.Accepted:
        return
    fmt = d.fmt.currentData()
    src = Path(video)
    suggested = src.with_name(f"{src.stem} clip{clip.FORMATS[fmt]}")
    out, _ = QFileDialog.getSaveFileName(window, window.tr("Save clip"), str(suggested),
                                         f"{fmt.upper()} (*{clip.FORMATS[fmt]})")
    if not out:
        return
    s, e, w, fps = d.start.value(), d.end.value(), d.width.currentData(), d.fps.currentData()

    def done(path: Path) -> None:
        player.show_osd(window.tr("Clip saved: {0} ({1} KB)").format(
            path.name, path.stat().st_size // 1024), 3000)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def work(progress, cancelled):
        try:
            return clip.make_clip(video, s, e, out, fmt, w, fps, progress, cancelled)
        except clip.ClipError as ex:
            from flicker.tools.subtitles import SubtitleError
            raise SubtitleError(str(ex)) from ex
    run_task(window, window.tr("Making the clip..."), work, done)
