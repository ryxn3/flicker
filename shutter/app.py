"""Shutter's Qt application: one process per user that owns the viewer windows, the job
window and every photo tool. Later launches (Explorer starts one per selected file)
hand their request over a named pipe and exit, so a 50-photo selection is one batch."""
from __future__ import annotations

import logging
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication, QMessageBox

from flicker.tools.errors import ToolError
from flicker.tools.formats import IMAGE, detect_kind
from flicker.toolsui.jobwindow import JobWindow
from flicker.util import natural_key
from shutter import tasks
from shutter.branding import APP_ID, app_icon
from shutter.settings import settings

log = logging.getLogger(__name__)
BATCH_MS = 400  # Explorer starts one process per file; wait this long to collect them all
CHANNEL = "shutter"


class _Inbox(QObject):
    request = Signal(dict)


class ShutterApp:
    def __init__(self, first: dict, server=None, lock=None) -> None:
        from flicker.branding import set_app_id
        set_app_id(APP_ID)
        self.qt = QApplication.instance() or QApplication(sys.argv[:1])
        self.qt.setApplicationName("Shutter")
        self.qt.setWindowIcon(app_icon())
        self.qt.setQuitOnLastWindowClosed(False)   # jobs may still be running in the tray
        if settings().get("ui.follow_flicker_theme", True):
            from flicker.themes.manager import apply_from_settings
            apply_from_settings()
        self.server, self.lock = server, lock
        self.jobs = JobWindow("Shutter", app_icon(), app_icon())
        self.jobs.all_done.connect(self._maybe_quit)
        self.viewers: list = []
        self.windows: list = []          # editors and other modeless windows
        self._dialogs = 0
        self._pending: dict[tuple[str, str], list[str]] = {}
        self._timer = QTimer(singleShot=True, interval=BATCH_MS, timeout=self._flush)
        self._inbox = _Inbox()
        self._inbox.request.connect(self._receive)
        self._quitting = False
        if server is not None:
            server.start(lambda req: None if self._quitting else self._inbox.request.emit(req))
        self._receive(first)

    def run(self) -> int:
        try:
            return self.qt.exec()
        finally:
            self._quitting = True
            if self.server is not None:
                self.server.stop()
            if self.lock is not None:
                self.lock.release()
            self.jobs.tray.hide()
            for w in self.qt.topLevelWidgets():
                w.deleteLater()
            self.qt.sendPostedEvents(None, 0)

    # ------------------------------------------------------------------ requests
    def _receive(self, req: dict) -> None:
        key = (req.get("action", "view"), req.get("param", ""))
        files = self._pending.setdefault(key, [])
        files += [f for f in req.get("files", []) if f not in files]
        self._timer.start()

    def _flush(self) -> None:
        pending, self._pending = self._pending, {}
        for (action, param), files in pending.items():
            self.run_action(action, param, files)
        self._maybe_quit()

    def run_action(self, action: str, param: str, files: list[str]) -> None:
        try:
            self._dispatch(action, param, files)
        except (ToolError, ValueError) as e:
            QMessageBox.warning(None, "Shutter", str(e))
        except Exception:
            log.exception("action %s failed", action)
            QMessageBox.critical(None, "Shutter", "Something went wrong. See the log for details.")

    # ------------------------------------------------------------------ windows
    def viewer(self, files: list[str] | None = None, new: bool = False):
        from shutter.viewer import Viewer
        v = None if new else next((w for w in reversed(self.viewers) if w.isVisible()), None)
        if v is None:
            v = Viewer(self.run_action, self.open_settings)
            v.destroyed.connect(lambda *_: None)
            self.viewers.append(v)
            v.installEventFilter(self._closer())
        if files:
            v.open_paths(files)
        v.show()
        v.raise_()
        v.activateWindow()
        return v

    def _closer(self):
        if getattr(self, "_closer_obj", None) is None:
            from PySide6.QtCore import QEvent

            class Closer(QObject):
                def eventFilter(_, obj, ev):
                    if ev.type() == QEvent.Type.Hide:
                        self._maybe_quit()
                    return False
            self._closer_obj = Closer()
        return self._closer_obj

    def _show_modeless(self, w) -> None:
        self.windows.append(w)
        w.installEventFilter(self._closer())
        w.show()
        w.raise_()
        w.activateWindow()

    def open_settings(self) -> None:
        from shutter.settings_dialog import SettingsDialog
        dlg = SettingsDialog(self.viewers[-1] if self.viewers else None)
        dlg.applied.connect(lambda: [v.apply_settings() for v in self.viewers if v.isVisible()])
        self._exec(dlg)

    def _submit(self, jobs: list) -> None:
        """Queue jobs; when they finish, refresh viewers so new files show up."""
        self.jobs.add_jobs(jobs)

    # ------------------------------------------------------------------ actions
    def _dispatch(self, action: str, param: str, files: list[str]) -> None:
        log.info("action %s %s on %d file(s)", action, param, len(files))
        photos = [f for f in files if detect_kind(f) == IMAGE]
        if action == "view":
            self.viewer(files)
            return
        if action == "settings":
            self.open_settings()
            return
        if action == "jobs":
            self.jobs.show()
            self.jobs.raise_()
            return
        if not photos:
            raise ToolError("Shutter works on photos (JPG, PNG, HEIC, WebP, ...). "
                            "Use Flicker for videos and music.")
        if action == "edit":
            from shutter.editor import PhotoEditor
            for f in photos[:4]:             # one editor window per photo (a few at most)
                ed = PhotoEditor(f, self._submit, defaults=settings().get("editor", {}))
                self._show_modeless(ed)
        elif action == "edit-info":
            from shutter.infoeditor import PhotoInfoEditor
            self._show_modeless(PhotoInfoEditor(photos))
        elif action == "convert":
            self._submit(tasks.convert(photos, param))
        elif action == "convert-dialog":
            from flicker.toolsui.dialogs import ConvertDialog
            dlg = ConvertDialog(photos)
            dlg.setWindowIcon(app_icon())
            if self._exec(dlg):
                self._submit(tasks.convert(photos, dlg.target(), dlg.options()))
        elif action == "resize":
            from shutter.dialogs import ResizeDialog
            dlg = ResizeDialog(photos)
            if self._exec(dlg):
                self._submit(tasks.resize(photos, **dlg.values()))
        elif action == "rotate":
            self._submit(tasks.rotate(photos, param))
        elif action == "upscale":
            from flicker.toolsui.aidialogs import UpscaleDialog
            dlg = UpscaleDialog(photos)
            dlg.setWindowIcon(app_icon())
            if self._exec(dlg):
                self._submit(tasks.upscale(dlg.files, **dlg.values()))
        elif action == "remove-background":
            self._submit(tasks.remove_background(photos))
        elif action == "restore":
            box = QMessageBox(QMessageBox.Icon.Question, "Shutter",
                              self.tr("Restore old or blurry photo"))
            box.setInformativeText(self.tr(
                "Faces are rebuilt with AI (GFPGAN). Also sharpen the whole photo with an "
                "AI 2x upscale? (The first time, the AI models download: about 330 MB.)"))
            yes = box.addButton(self.tr("Faces + sharpen 2x"), QMessageBox.ButtonRole.AcceptRole)
            faces = box.addButton(self.tr("Faces only"), QMessageBox.ButtonRole.AcceptRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            self._dialogs += 1
            try:
                box.exec()
            finally:
                self._dialogs -= 1
            if box.clickedButton() in (yes, faces):
                self._submit(tasks.restore(photos, sharpen=box.clickedButton() is yes))
        elif action == "duplicates":
            from shutter.duplicates_ui import DuplicatesWindow
            folder = str(Path(photos[0]).parent)
            self._show_modeless(DuplicatesWindow(folder))
        elif action in ("remove-location", "privacy-clean"):
            self._submit(tasks.remove_location(photos, camera=action == "privacy-clean"))
        elif action == "strip":
            self._submit(tasks.strip_metadata(photos))
        elif action == "info":
            from flicker.toolsui.dialogs import MediaInfoDialog
            for f in photos[:5]:
                self._show_modeless(MediaInfoDialog(f))
        elif action == "slideshow":
            from flicker.toolsui.dialogs import ask_number
            ordered = sorted(photos, key=lambda f: natural_key(Path(f).name))
            secs = self._ask(lambda: ask_number(None, "Make slideshow video",
                                                "Seconds per photo:",
                                                float(settings().get("slideshow.seconds", 3)),
                                                0.5, 60))
            if secs:
                self._submit(tasks.slideshow(ordered, secs))
        else:
            raise ToolError(f"Unknown action: {action}")

    def _exec(self, dlg) -> bool:
        self._dialogs += 1
        try:
            dlg.raise_()
            dlg.activateWindow()
            return bool(dlg.exec())
        finally:
            self._dialogs -= 1

    def _ask(self, fn):
        self._dialogs += 1
        try:
            return fn()
        finally:
            self._dialogs -= 1

    def _maybe_quit(self) -> None:
        """Exit when no window is open, no dialog is up and no job is running."""
        def check() -> None:
            visible = any(w.isVisible() for w in self.viewers + self.windows)
            if (not visible and not self.jobs.active() and self._dialogs == 0
                    and not self._pending and not self.jobs.isVisible()):
                self._quitting = True
                self.qt.quit()
        QTimer.singleShot(200, check)
