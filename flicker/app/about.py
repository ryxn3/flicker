"""Help > About Flicker: logo, version, credits, license and "Copy debug info"."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from flicker import APP_NAME, __version__
from flicker.branding import logo_pixmap


class AboutDialog(QDialog):
    def __init__(self, parent=None, gather=None) -> None:
        """``gather()`` returns keyword arguments for debuginfo.collect (player details)."""
        super().__init__(parent)
        self._gather = gather or (lambda: {})
        self.setWindowTitle(self.tr("About {0}").format(APP_NAME))
        self.setMinimumWidth(460)
        logo = QLabel()
        logo.setPixmap(logo_pixmap(96, self.devicePixelRatioF()))
        logo.setAccessibleName(self.tr("Flicker logo"))
        name = QLabel(f"<span style='font-size:20pt; font-weight:600'>{APP_NAME}</span>"
                      f"<br><span>{self.tr('Version')} {__version__}</span>")
        name.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        top = QHBoxLayout()
        top.addWidget(logo)
        top.addSpacing(12)
        top.addWidget(name, 1)

        text = QLabel(self.tr(
            "A fast, simple media player and media toolbox.<br><br>"
            "Built with <b>libmpv</b> and <b>FFmpeg</b> (playback and conversion), "
            "<b>Qt 6 / PySide6</b> (interface), <b>mutagen</b> (tags) and "
            "<b>Pillow</b> (images).<br><br>"
            "Flicker is free software, released under the "
            "<a href='https://www.gnu.org/licenses/gpl-3.0.html'>GNU GPL version 3</a>. "
            "Everything runs on your computer; nothing is uploaded."))
        text.setWordWrap(True)
        text.setOpenExternalLinks(True)
        text.setTextFormat(Qt.TextFormat.RichText)

        self.copy = QPushButton(self.tr("Copy debug info"))
        self.copy.setToolTip(self.tr("Versions and system details for a bug report "
                                     "(your user folder is replaced by ~)"))
        self.copy.clicked.connect(self._copy)
        logs = QPushButton(self.tr("Open log folder"))
        logs.clicked.connect(self._open_logs)
        close = QPushButton(self.tr("Close"))
        close.setDefault(True)
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addWidget(self.copy)
        row.addWidget(logs)
        row.addStretch()
        row.addWidget(close)

        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addSpacing(8)
        lay.addWidget(text)
        lay.addSpacing(8)
        lay.addLayout(row)

    def _copy(self) -> None:
        from flicker import debuginfo
        from flicker.toolsui.common import run_in_thread
        self.copy.setEnabled(False)
        self.copy.setText(self.tr("Collecting..."))
        kwargs = self._gather()                       # UI-thread data first
        run_in_thread(lambda: debuginfo.collect(**kwargs), self._copied)   # ffmpeg is slow

    def _copied(self, report) -> None:
        if isinstance(report, Exception):
            report = f"Couldn't collect debug info: {report}"
        QGuiApplication.clipboard().setText(str(report))
        self.last_report = str(report)
        self.copy.setText(self.tr("Copied to clipboard"))
        QTimer.singleShot(2500, lambda: (self.copy.setText(self.tr("Copy debug info")),
                                         self.copy.setEnabled(True)))

    def _open_logs(self) -> None:
        from flicker.paths import config_dir
        from flicker.toolsui.common import show_in_explorer
        show_in_explorer(str(config_dir() / "flicker.log"))
