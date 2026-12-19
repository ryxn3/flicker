"""The update prompt and download window (see flicker.updates)."""
from __future__ import annotations

import subprocess
import threading
import time

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMessageBox, QProgressDialog, QWidget

from flicker import APP_NAME, __version__, updates
from flicker.settings import Settings


class _Relay(QObject):
    found = Signal(object)          # Release | None
    progress = Signal(int, int)
    finished = Signal(object, str)  # Path | None, error text


class Updater(QObject):
    """Owns the background check; ``maybe_check()`` at start-up, ``check_now()`` from a menu."""

    def __init__(self, cfg: Settings, window: QWidget, quit_app) -> None:
        super().__init__(window)
        self.cfg, self.window, self.quit_app = cfg, window, quit_app
        self.relay = _Relay()
        self.relay.found.connect(self._found)
        self._manual = False

    def maybe_check(self) -> None:
        if not self.cfg.get("extras.auto_update"):
            return
        if time.time() - float(self.cfg.get("extras.update_checked") or 0) < updates.CHECK_EVERY:
            return
        self._start(manual=False)

    def check_now(self) -> None:
        self._start(manual=True)

    def _start(self, manual: bool) -> None:
        self._manual = manual
        skip = "" if manual else str(self.cfg.get("extras.update_skip") or "")

        def work() -> None:
            self.relay.found.emit(updates.check(__version__, skip))
        threading.Thread(target=work, name="update-check", daemon=True).start()

    def _found(self, rel) -> None:
        self.cfg.set("extras.update_checked", int(time.time()))
        self.cfg.save()
        if rel is None:
            if self._manual:
                QMessageBox.information(self.window, APP_NAME, self.tr(
                    "Flicker {0} is the newest version (or GitHub couldn't be reached).")
                    .format(__version__))
            return
        box = QMessageBox(QMessageBox.Icon.Information, APP_NAME,
                          self.tr("Flicker {0} is available").format(rel.version),
                          parent=self.window)
        box.setInformativeText(self.tr("You have {0}.").format(__version__))
        if rel.notes:
            box.setDetailedText(rel.notes)
        install = box.addButton(self.tr("Update now") if updates.can_install() and
                                rel.installer_url else self.tr("Open download page"),
                                QMessageBox.ButtonRole.AcceptRole)
        skip = box.addButton(self.tr("Skip this version"), QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(self.tr("Later"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is skip:
            self.cfg.set("extras.update_skip", rel.version)
            self.cfg.save()
        elif box.clickedButton() is install:
            if updates.can_install() and rel.installer_url:
                self._download(rel)
            else:
                QDesktopServices.openUrl(QUrl(rel.page))

    def _download(self, rel) -> None:
        dlg = QProgressDialog(self.tr("Downloading Flicker {0}...").format(rel.version),
                              self.tr("Cancel"), 0, 100, self.window)
        dlg.setWindowTitle(APP_NAME)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)
        stop = threading.Event()
        dlg.canceled.connect(stop.set)
        relay = _Relay(self)
        relay.progress.connect(lambda d, t: dlg.setValue(int(d * 100 / t) if t else 0))

        def finished(path, error: str) -> None:
            dlg.reset()
            if stop.is_set():
                return
            if path is None:
                QMessageBox.warning(self.window, APP_NAME, self.tr(
                    "The update couldn't be downloaded.\n\n{0}").format(error))
                return
            # The installer closes Flicker's other windows itself; we quit so files unlock.
            flags = getattr(subprocess, "DETACHED_PROCESS", 0)
            subprocess.Popen([str(path)], close_fds=True, creationflags=flags)
            self.quit_app()
        relay.finished.connect(finished)

        def work() -> None:
            try:
                path = updates.download(rel, lambda d, t: relay.progress.emit(d, t),
                                        stop.is_set)
                relay.finished.emit(path, "")
            except OSError as e:
                relay.finished.emit(None, str(e))
        threading.Thread(target=work, name="update-download", daemon=True).start()
        dlg.show()
