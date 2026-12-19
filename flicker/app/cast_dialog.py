"""Tools -> Cast to TV: pick a TV / Chromecast on the network, then a small remote."""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QVBoxLayout)

from flicker import APP_NAME, cast
from flicker.util import format_time


class _Relay(QObject):
    found = Signal(object)
    started = Signal(object, str)      # session | None, error


class CastDialog(QDialog):
    def __init__(self, path: str, position: float, player, parent=None) -> None:
        super().__init__(parent)
        self.path, self.start_at, self.player = path, position, player
        self.session: cast.CastSession | None = None
        self.setWindowTitle(self.tr("Cast to TV"))
        self.resize(420, 320)
        self.status = QLabel(self.tr("Looking for TVs and Chromecasts on your network..."))
        self.status.setWordWrap(True)
        self.devices = QListWidget()
        self.devices.itemDoubleClicked.connect(lambda _i: self._cast())
        self.rescan = QPushButton(self.tr("Search again"))
        self.rescan.clicked.connect(self._scan)
        self.go = QPushButton(self.tr("Cast"))
        self.go.setDefault(True)
        self.go.clicked.connect(self._cast)
        self.playpause = QPushButton(self.tr("Pause"))
        self.playpause.clicked.connect(self._toggle)
        self.stopbtn = QPushButton(self.tr("Stop casting"))
        self.stopbtn.clicked.connect(self._stop)
        self.pos = QLabel("")
        for w in (self.playpause, self.stopbtn):
            w.setVisible(False)
        note = QLabel(self.tr("The TV plays the file straight from this PC over your home "
                              "network. If Windows asks, allow Flicker on private networks. "
                              "MP4 (H.264) plays on almost every TV."))
        note.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(self.rescan)
        row.addStretch(1)
        row.addWidget(self.pos)
        row.addWidget(self.playpause)
        row.addWidget(self.stopbtn)
        row.addWidget(self.go)
        lay = QVBoxLayout(self)
        lay.addWidget(self.status)
        lay.addWidget(self.devices, 1)
        lay.addWidget(note)
        lay.addLayout(row)
        self.relay = _Relay(self)
        self.relay.found.connect(self._found)
        self.relay.started.connect(self._started)
        self._paused = False
        self.timer = QTimer(self, interval=2000, timeout=self._tick)
        self._scan()

    def _scan(self) -> None:
        self.devices.clear()
        self.rescan.setEnabled(False)
        self.go.setEnabled(False)
        self.status.setText(self.tr("Looking for TVs and Chromecasts on your network..."))
        threading.Thread(target=lambda: self.relay.found.emit(cast.discover(4.0)),
                         daemon=True).start()

    def _found(self, devices) -> None:
        self.rescan.setEnabled(True)
        for d in devices:
            it = QListWidgetItem(d.label)
            it.setData(256, d)
            self.devices.addItem(it)
        if devices:
            self.devices.setCurrentRow(0)
            self.go.setEnabled(True)
            self.status.setText(self.tr("Pick where to play it:"))
        else:
            self.status.setText(self.tr(
                "No TV found. Check that the TV is on, on the same Wi-Fi/network as this PC, "
                "and that \"screen sharing\" / DLNA / Chromecast is enabled on it."))

    def _cast(self) -> None:
        it = self.devices.currentItem()
        if it is None or self.session is not None:
            return
        device = it.data(256)
        self.go.setEnabled(False)
        self.status.setText(self.tr("Starting on {0}...").format(device.name))

        def work() -> None:
            try:
                s = cast.CastSession(device, self.path)
                try:
                    s.start(self.start_at)
                except Exception:
                    s.server.stop()
                    raise
                self.relay.started.emit(s, "")
            except Exception as e:                       # noqa: BLE001 - shown to the user
                self.relay.started.emit(None, str(e))
        threading.Thread(target=work, daemon=True).start()

    def _started(self, session, error: str) -> None:
        if session is None:
            self.go.setEnabled(True)
            self.status.setText(self.tr("The TV didn't start playing: {0}").format(error))
            return
        self.session = session
        if self.player and not self.player.is_paused():
            self.player.pause()                         # one copy playing at a time
        self.status.setText(self.tr("Playing on {0}.").format(session.device.name))
        self.go.setVisible(False)
        self.rescan.setVisible(False)
        for w in (self.playpause, self.stopbtn):
            w.setVisible(True)
        self.timer.start()

    def _toggle(self) -> None:
        if not self.session:
            return
        try:
            (self.session.play if self._paused else self.session.pause)()
            self._paused = not self._paused
            self.playpause.setText(self.tr("Play") if self._paused else self.tr("Pause"))
        except Exception as e:                           # noqa: BLE001
            QMessageBox.warning(self, APP_NAME, str(e))

    def _tick(self) -> None:
        s = self.session
        if s:
            threading.Thread(target=lambda: setattr(self, "_pos", s.position()),
                             daemon=True).start()
            self.pos.setText(format_time(getattr(self, "_pos", 0.0)))

    def _stop(self) -> None:
        self.timer.stop()
        s, self.session = self.session, None
        if s:
            threading.Thread(target=s.stop, daemon=True).start()
        self.accept()

    def closeEvent(self, e) -> None:
        if self.session:
            self._stop()
        super().closeEvent(e)

    def reject(self) -> None:
        if self.session:
            self._stop()
        super().reject()


def show(window, path: str, position: float, player) -> None:
    CastDialog(path, position, player, window).exec()
