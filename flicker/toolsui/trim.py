"""Trim / Cut window: preview with mpv, start/end markers, lossless or precise cut."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QRadioButton, QVBoxLayout)

from flicker.app.main_window import VideoSurface
from flicker.app.seekbar import SeekBar
from flicker.toolsui.common import app_icon
from flicker.util import format_time, parse_time


def _fmt(s: float) -> str:
    return f"{format_time(s)}.{int(round((s - int(s)) * 10)) % 10}"


class TrimDialog(QDialog):
    def __init__(self, path: str, parent=None) -> None:
        super().__init__(parent)
        self.path = path
        self.setWindowTitle(self.tr("Trim: {0}").format(Path(path).name))
        self.setWindowIcon(app_icon())
        self.resize(820, 600)
        self.duration = 0.0
        self.position = 0.0
        self.player = None

        self.video = VideoSurface()
        self.seek = SeekBar()
        self.time = QLabel("0:00.0")
        self.btn_play = QPushButton(self.tr("Play / Pause"))
        self.btn_in = QPushButton(self.tr("Set start  [ I ]"))
        self.btn_out = QPushButton(self.tr("Set end  [ O ]"))
        self.start = QLineEdit("0:00")
        self.end = QLineEdit()
        for w, name in ((self.start, "Start"), (self.end, "End")):
            w.setFixedWidth(90)
            w.setAccessibleName(name)
        self.lossless = QRadioButton(self.tr("Lossless (fast, no quality loss; the start "
                                             "snaps to the nearest keyframe)"))
        self.precise = QRadioButton(self.tr("Precise (frame-accurate; re-encodes)"))
        self.lossless.setChecked(True)
        self.length = QLabel()

        row = QHBoxLayout()
        row.addWidget(self.btn_play)
        row.addWidget(self.time)
        row.addStretch()
        row.addWidget(self.btn_in)
        row.addWidget(QLabel(self.tr("Start")))
        row.addWidget(self.start)
        row.addWidget(self.btn_out)
        row.addWidget(QLabel(self.tr("End")))
        row.addWidget(self.end)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.addButton(self.tr("Trim"), QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addWidget(self.video, 1)
        lay.addWidget(self.seek)
        lay.addLayout(row)
        lay.addWidget(self.length)
        lay.addWidget(self.lossless)
        lay.addWidget(self.precise)
        lay.addWidget(buttons)

        self.btn_in.clicked.connect(lambda: self._mark(self.start))
        self.btn_out.clicked.connect(lambda: self._mark(self.end))
        self.start.editingFinished.connect(self._update_length)
        self.end.editingFinished.connect(self._update_length)
        QShortcut(QKeySequence("I"), self, lambda: self._mark(self.start))
        QShortcut(QKeySequence("O"), self, lambda: self._mark(self.end))
        QShortcut(QKeySequence("Space"), self, self._toggle)
        QShortcut(QKeySequence("Left"), self, lambda: self._step(-1))
        QShortcut(QKeySequence("Right"), self, lambda: self._step(1))
        QShortcut(QKeySequence(","), self, lambda: self._frame(False))
        QShortcut(QKeySequence("."), self, lambda: self._frame(True))
        QTimer.singleShot(0, self._start_player)

    def _start_player(self) -> None:
        from flicker.engine import create_backend
        try:
            self.player = create_backend()
            self.player.attach(int(self.video.winId()))
        except OSError as e:
            QMessageBox.warning(self, self.windowTitle(), self.tr(
                "The preview isn't available ({0}). You can still type the times.").format(e))
            self.player = None
            return
        p = self.player
        p.duration_changed.connect(self._on_duration)
        p.position_changed.connect(self._on_position)
        p.error.connect(lambda m: QMessageBox.warning(self, self.windowTitle(), m))
        self.seek.seek_requested.connect(p.seek)
        self.btn_play.clicked.connect(self._toggle)
        p.load(self.path)
        QTimer.singleShot(300, p.pause)   # show the first frame without playing

    def _on_duration(self, d: float) -> None:
        self.duration = d
        self.seek.set_duration(d)
        if not self.end.text():
            self.end.setText(_fmt(d))
            self._update_length()

    def _on_position(self, s: float) -> None:
        self.position = s
        self.seek.set_position(s)
        self.time.setText(_fmt(s))

    def _toggle(self) -> None:
        if self.player:
            self.player.toggle_pause()

    def _step(self, seconds: float) -> None:
        if self.player:
            self.player.seek(seconds, absolute=False)

    def _frame(self, forward: bool) -> None:
        if self.player:
            self.player.frame_step(forward)

    def _mark(self, field: QLineEdit) -> None:
        field.setText(_fmt(self.position))
        self._update_length()

    def times(self) -> tuple[float, float]:
        return parse_time(self.start.text()), parse_time(self.end.text())

    def _update_length(self) -> None:
        try:
            s, e = self.times()
            self.length.setText(self.tr("Length: {0}").format(_fmt(max(0.0, e - s))))
        except ValueError as err:
            self.length.setText(str(err))

    def accept(self) -> None:
        try:
            s, e = self.times()
        except ValueError as err:
            QMessageBox.warning(self, self.windowTitle(), str(err))
            return
        if e - s < 0.05:
            QMessageBox.warning(self, self.windowTitle(), self.tr("The end must be after the start."))
            return
        super().accept()

    def done(self, r: int) -> None:
        if self.player:
            self.player.shutdown()
            self.player = None
        super().done(r)
