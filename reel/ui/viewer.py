"""The two viewers: Source (a media file, with In/Out marks) and Timeline (the program).

Both embed libmpv through :mod:`flicker.engine`. J/K/L shuttle: L plays forward (again
for 2x, 4x, 8x), K stops, J plays backwards (by stepping, since decoders only run
forwards).
"""
from __future__ import annotations

import logging
import os

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QSizePolicy, QToolButton, QVBoxLayout,
                               QWidget)

log = logging.getLogger(__name__)


def players_enabled() -> bool:
    """No libmpv in headless test runs."""
    return os.environ.get("QT_QPA_PLATFORM") != "offscreen" and not os.environ.get("REEL_NO_PLAYER")


def tc(seconds: float, fps: float) -> str:
    fr = max(0, round(seconds * fps))
    f = round(fps) or 30
    s, ff = divmod(fr, f)
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}:{ff:02d}"


class ScrubBar(QWidget):
    """Position bar with In/Out marks for the source viewer."""
    seek_requested = Signal(float)

    def __init__(self) -> None:
        super().__init__()
        self.duration = 0.0
        self.position = 0.0
        self.mark_in: float | None = None
        self.mark_out: float | None = None
        self.setFixedHeight(18)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._drag = False

    def _x(self, t: float) -> float:
        return 0 if self.duration <= 0 else t / self.duration * (self.width() - 1)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        pal = self.palette()
        r = QRectF(0, 5, self.width(), 8)
        p.fillRect(r, pal.base())
        if self.duration > 0:
            a = self.mark_in if self.mark_in is not None else 0.0
            b = self.mark_out if self.mark_out is not None else self.duration
            if self.mark_in is not None or self.mark_out is not None:
                p.fillRect(QRectF(self._x(a), 5, self._x(b) - self._x(a), 8),
                           QColor(90, 150, 230, 150))
            x = self._x(self.position)
            p.setPen(QPen(pal.highlight().color(), 2))
            p.drawLine(QPointF(x, 1), QPointF(x, 17))

    def mousePressEvent(self, e) -> None:
        self._drag = True
        self._emit(e.position().x())

    def mouseMoveEvent(self, e) -> None:
        if self._drag:
            self._emit(e.position().x())

    def mouseReleaseEvent(self, _e) -> None:
        self._drag = False

    def _emit(self, x: float) -> None:
        if self.duration > 0:
            self.seek_requested.emit(max(0.0, min(self.duration, x / max(1, self.width() - 1)
                                                  * self.duration)))


class Viewer(QWidget):
    position_changed = Signal(float)     # seconds (while playing or after a seek)
    activated = Signal()                 # clicked / used: becomes the active viewer
    play_state = Signal(bool)            # True = playing

    def __init__(self, title: str, show_scrub: bool) -> None:
        super().__init__()
        from flicker.app.main_window import VideoSurface
        self.setObjectName("ReelViewer")
        self.player = None
        self.fps = 30.0
        self.duration = 0.0
        self._pos = 0.0
        self._path = ""
        self._pending_seek: float | None = None
        self._shuttle = 0               # <0 reverse speed, >0 forward speed, 0 stopped
        self._active = False
        self.title = QLabel(title)
        self.title.setObjectName("ViewerTitle")
        f = self.title.font()
        f.setBold(True)
        self.title.setFont(f)
        self.status = QLabel()
        self.status.setStyleSheet("color: palette(placeholder-text);")
        self.video = VideoSurface()
        self.video.setMinimumSize(200, 112)
        self.scrub = ScrubBar()
        self.scrub.setVisible(show_scrub)
        self.scrub.seek_requested.connect(self.seek)
        self.time = QLabel("00:00:00:00")
        mono = self.time.font()
        mono.setFamily("Consolas")
        mono.setPointSizeF(mono.pointSizeF() + 1)
        self.time.setFont(mono)

        def btn(text: str, tip: str, fn) -> QToolButton:
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.setAutoRaise(True)
            b.clicked.connect(lambda: (self.activated.emit(), fn()))
            return b
        self.play_btn = btn("▶", "Play / pause (Space)", self.toggle)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(btn("⏮", "Go to start (Home)", lambda: self.seek(0)))
        row.addWidget(btn("◀◀", "Play backwards (J)", self.shuttle_back))
        row.addWidget(btn("◀|", "Previous frame (Left)", lambda: self.step(-1)))
        row.addWidget(self.play_btn)
        row.addWidget(btn("|▶", "Next frame (Right)", lambda: self.step(1)))
        row.addWidget(btn("▶▶", "Play faster (L)", self.shuttle_forward))
        self.extra = QHBoxLayout()
        row.addLayout(self.extra)
        row.addStretch(1)
        row.addWidget(self.status)
        row.addWidget(self.time)
        top = QHBoxLayout()
        top.addWidget(self.title)
        top.addStretch(1)
        self.top_extra = QHBoxLayout()
        top.addLayout(self.top_extra)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.setSpacing(2)
        lay.addLayout(top)
        lay.addWidget(self.video, 1)
        lay.addWidget(self.scrub)
        lay.addLayout(row)
        self._poll = QTimer(self, interval=33, timeout=self._tick)
        self._reverse = QTimer(self, interval=80, timeout=self._reverse_tick)

    # ------------------------------------------------------------------ player
    def start_player(self) -> bool:
        if self.player is not None:
            return True
        if not players_enabled():
            return False
        from flicker.engine import create_backend
        try:
            self.player = create_backend()
            self.player.attach(int(self.video.winId()))
        except Exception as e:  # missing libmpv etc.: the editor still works
            log.warning("viewer player unavailable: %s", e)
            self.player = None
            self.status.setText("Playback unavailable")
            return False
        p = self.player
        p.set_raw("keep-open", "always")
        p.set_raw("hr-seek", "yes")
        p.pause_changed.connect(self._paused)
        p.file_loaded.connect(self._loaded)
        p.position_changed.connect(lambda t: None if self.playing() else self._set_pos(t))
        return True

    def shutdown(self) -> None:
        self._poll.stop()
        self._reverse.stop()
        if self.player is not None:
            self.player.shutdown()
            self.player = None

    def bind_keys(self, keymap: dict) -> None:
        """Keys typed while the (native) video window has focus reach mpv, not Qt."""
        if self.player is None:
            return
        for key, fn in keymap.items():
            self.player.bind_key(key, lambda fn=fn: (self.activated.emit(), fn()))

    def load(self, path: str, start: float = 0.0, paused: bool = True) -> None:
        self._path = path
        self._pending_seek = None
        if not self.start_player():
            self._set_pos(start)
            return
        self.player.load(path, start=start)
        if paused:
            self.player.pause()
        self._pos = start

    def unload(self) -> None:
        self._path = ""
        if self.player is not None:
            self.player.stop()

    def loaded(self) -> str:
        return self._path

    def _loaded(self, _path: str) -> None:
        if self._pending_seek is not None:
            self.player.seek(self._pending_seek)
            self._pending_seek = None

    # ------------------------------------------------------------------ transport
    def playing(self) -> bool:
        return self._shuttle != 0

    def _paused(self, paused: bool) -> None:
        if paused and self._shuttle > 0:
            self._shuttle = 0
            self._poll.stop()
        elif not paused and self._shuttle <= 0:
            self._shuttle = 1
            self._poll.start()
        self.play_btn.setText("▶" if not self.playing() else "❚❚")
        self.play_state.emit(self.playing())

    def play(self, speed: float = 1.0) -> None:
        self._reverse.stop()
        if self.player is None or not self._path:
            return
        if self._pos >= self.duration - 1 / self.fps and self.duration > 0:
            self.seek(0)
        self.player.set_speed(speed)
        self.player.play()
        self._shuttle = speed
        self._poll.start()
        self.play_btn.setText("❚❚")
        self.play_state.emit(True)

    def stop(self) -> None:
        self._reverse.stop()
        was = self._shuttle
        self._shuttle = 0
        self._poll.stop()
        if self.player is not None:
            self.player.pause()
            self.player.set_speed(1.0)
            self._set_pos(self.player.position() if was > 0 else self._pos)
        self.play_btn.setText("▶")
        self.play_state.emit(False)

    def toggle(self) -> None:
        if self.playing():
            self.stop()
        else:
            self.play()

    def shuttle_forward(self) -> None:
        if self._shuttle > 0:
            self.play(min(8.0, self._shuttle * 2))
        else:
            self.play()

    def shuttle_back(self) -> None:
        if self.player is None:
            return
        if self._shuttle >= 0:
            self.stop()
            self._shuttle = -1
        else:
            self._shuttle = max(-8, self._shuttle * 2)
        self._reverse.start()
        self.play_btn.setText("❚❚")
        self.play_state.emit(True)

    def _reverse_tick(self) -> None:
        t = self._pos + self._shuttle * self._reverse.interval() / 1000
        if t <= 0:
            t = 0.0
            self.stop()
        self.seek(t)

    def step(self, frames: int) -> None:
        if self.playing():
            self.stop()
        self.seek(self._pos + frames / self.fps)

    def seek(self, t: float) -> None:
        t = max(0.0, min(t, self.duration)) if self.duration > 0 else max(0.0, t)
        self._set_pos(t)
        if self.player is not None and self._path:
            self.player.seek(t)

    def position(self) -> float:
        return self._pos

    def _tick(self) -> None:
        if self.player is None:
            return
        t = self.player.position()
        if abs(t - self._pos) > 1e-4:
            self._set_pos(t)

    def _set_pos(self, t: float) -> None:
        self._pos = t
        self.scrub.position = t
        self.scrub.update()
        self.time.setText(tc(t, self.fps))
        self.position_changed.emit(t)

    def set_active(self, on: bool) -> None:
        self._active = on
        self.title.setStyleSheet("color: palette(highlight);" if on else "")

    def mousePressEvent(self, e) -> None:
        self.activated.emit()
        super().mousePressEvent(e)
