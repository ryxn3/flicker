"""The helper's Qt application: receives requests (from its own command line and from
later helper processes), merges them, and shows dialogs / queues jobs."""
from __future__ import annotations

import dataclasses
import logging
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication, QMessageBox

from flicker import APP_NAME
from flicker.shell.menu import user_presets
from flicker.tools import tasks
from flicker.tools.errors import ToolError
from flicker.tools.formats import IMAGE, detect_kind
from flicker.tools.plan import ConvertOptions
from flicker.toolsui.common import app_icon
from flicker.toolsui.jobwindow import JobWindow

log = logging.getLogger(__name__)
BATCH_MS = 400  # Explorer starts one process per file; wait this long to collect them all


class _Inbox(QObject):
    request = Signal(dict)


def player_command() -> list[str]:
    exe = Path(sys.executable)
    for name in ("Flicker.exe", "flicker-player.exe"):
        if (exe.parent / name).is_file():
            return [str(exe.parent / name)]
    pyw = exe.with_name("pythonw.exe")
    return [str(pyw if pyw.is_file() else exe), "-m", "flicker"]


class ToolsApp:
    def __init__(self, first: dict, server, lock) -> None:
        from flicker.branding import set_app_id
        set_app_id("Flicker.Tools")
        self.qt = QApplication.instance() or QApplication(sys.argv[:1])
        self.qt.setApplicationName("Flicker Tools")
        self.qt.setWindowIcon(app_icon())
        self.qt.setQuitOnLastWindowClosed(False)  # the job window may live in the tray
        from flicker.themes.manager import apply_from_settings
        apply_from_settings()                     # same theme as the player
        self.server, self.lock = server, lock
        self.window = JobWindow()
        self.window.all_done.connect(self._maybe_quit)
        self._dialogs = 0
        self._pending: dict[tuple[str, str], list[str]] = {}
        self._timer = QTimer(singleShot=True, interval=BATCH_MS, timeout=self._flush)
        self._inbox = _Inbox()
        self._inbox.request.connect(self._receive)
        self._quitting = False
        self._late: list[dict] = []
        server.start(self._from_ipc)
        self._receive(first)

    def _from_ipc(self, req: dict) -> None:
        """IPC thread. Requests that arrive while we shut down are handed to a new helper."""
        if self._quitting:
            self._late.append(req)
        else:
            self._inbox.request.emit(req)   # queued onto the UI thread

    def run(self) -> int:
        try:
            return self.qt.exec()
        finally:
            self._quitting = True
            self.server.stop()
            self.lock.release()
            # Destroy widgets while Qt is alive (Python's exit-time GC can crash otherwise).
            self.window.tray.hide()
            for w in self.qt.topLevelWidgets():
                w.deleteLater()
            self.qt.sendPostedEvents(None, 0)
            from flicker.shell.menu import helper_command
            for req in self._late:
                args = [req["action"]] + ([req["param"]] if req.get("param") else [])
                subprocess.Popen(helper_command() + args + req.get("files", []))

    # ------------------------------------------------------------------ requests
    def _receive(self, req: dict) -> None:
        key = (req.get("action", ""), req.get("param", ""))
        files = self._pending.setdefault(key, [])
        files += [f for f in req.get("files", []) if f not in files]
        self._timer.start()  # restart: keep collecting while launches keep arriving

    def _flush(self) -> None:
        pending, self._pending = self._pending, {}
        for (action, param), files in pending.items():
            self.run_action(action, param, files)
        self._maybe_quit()

    def run_action(self, action: str, param: str, files: list[str]) -> None:
        try:
            self._dispatch(action, param, files)
        except (ToolError, ValueError) as e:
            QMessageBox.warning(None, "Flicker Tools", str(e))
        except Exception:
            log.exception("action %s failed", action)
            QMessageBox.critical(None, "Flicker Tools",
                                 "Something went wrong. See the log for details.")

    def _show_modeless(self, dlg) -> None:
        self._dialogs += 1
        dlg.finished.connect(self._dialog_closed)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _hub(self, files: list[str]):
        if getattr(self, "hub", None) is None:
            from flicker.toolsui.moretools import ToolsHub
            self.hub = ToolsHub(self.run_action, self.window.show)
            self.hub.installEventFilter(self._hub_closer())
        self.hub.add_files(files)
        self.hub.show()
        self.hub.raise_()
        self.hub.activateWindow()

    def _hub_closer(self):
        from PySide6.QtCore import QEvent, QObject

        class Closer(QObject):  # re-check "can we quit?" when the hub closes
            def eventFilter(_, obj, ev):
                if ev.type() == QEvent.Type.Hide:
                    self._maybe_quit()
                return False
        self._closer = Closer()
        return self._closer

    def _dispatch(self, action: str, param: str, files: list[str]) -> None:
        log.info("action %s %s on %d file(s)", action, param, len(files))
        files = self._hand_photos_to_shutter(action, param, files)
        if not files and action not in ("jobs", "hub"):
            return
        if action == "play":
            subprocess.Popen(player_command() + files)
        elif action == "convert":
            self.window.add_jobs(tasks.convert(files, param))
        elif action == "preset":
            p = user_presets()[int(param)]
            fields = {f.name for f in dataclasses.fields(ConvertOptions)}
            opts = ConvertOptions(**{k: v for k, v in p["options"].items() if k in fields})
            self.window.add_jobs(tasks.convert(files, p["to"], opts))
        elif action == "convert-dialog":
            from flicker.toolsui.dialogs import ConvertDialog
            dlg = ConvertDialog(files)
            if self._exec(dlg):
                self.window.add_jobs(tasks.convert(files, dlg.target(), dlg.options()))
        elif action == "compress-dialog":
            from flicker.toolsui.dialogs import CompressDialog
            dlg = CompressDialog(files)
            if self._exec(dlg):
                self.window.add_jobs(tasks.compress(files, dlg.target_bytes(),
                                                    dlg.output.out_dir()))
        elif action == "strip":
            self.window.add_jobs(tasks.strip_metadata(files))
        elif action == "info":
            from flicker.toolsui.dialogs import MediaInfoDialog
            for f in files[:5]:  # guard against accidentally opening hundreds of windows
                dlg = MediaInfoDialog(f)
                dlg.finished.connect(self._dialog_closed)
                self._dialogs += 1
                dlg.show()
        elif action == "frames":
            from flicker.toolsui.dialogs import ask_number
            every = self._ask(lambda: ask_number(None, "Extract frames",
                                                 "Save one frame every (seconds):",
                                                 10.0, 0.1, 3600))
            if every:
                self.window.add_jobs(tasks.extract_frames(files, every, "jpg"))
        elif action == "jobs":
            self.window.show()
        elif action == "plugin-preset":
            from flicker.shell.menu import plugin_preset
            p = plugin_preset(param)
            if not p:
                raise ToolError("That preset is no longer available. Is its plugin turned on?")
            fields = {f.name for f in dataclasses.fields(ConvertOptions)}
            opts = ConvertOptions(**{k: v for k, v in (p.get("options") or {}).items()
                                     if k in fields})
            self.window.add_jobs(tasks.convert(files, p["to"], opts))
        elif action == "plugin":
            from flicker.toolsui.plugin_actions import run_plugin_action
            self._dialogs += 1                      # keep the helper alive meanwhile
            self._plugin_runs = getattr(self, "_plugin_runs", [])

            def done() -> None:
                self._dialogs -= 1
                self._maybe_quit()
            self._plugin_runs.append(run_plugin_action(param, files, self.window.tray, done))
        elif action == "hub":
            self._hub(files)
        elif action == "trim":
            from flicker.toolsui.trim import TrimDialog
            media = [f for f in files if detect_kind(f) in ("video", "audio")]
            for f in media[:3]:     # one trim window per file (a few at most)
                dlg = TrimDialog(f)
                if self._exec(dlg):
                    start, end = dlg.times()
                    self.window.add_jobs(tasks.trim([f], start, end, dlg.precise.isChecked()))
        elif action == "edit":
            from flicker.toolsui.videoeditor import VideoEditor
            editable = [f for f in files if detect_kind(f) == "video"]
            if not editable:
                raise ToolError("The editor opens videos (photos open in Shutter).")
            for f in editable[:4]:          # one editor window per file (a few at most)
                self._show_modeless(VideoEditor(f, self.window.add_jobs))
        elif action == "upscale":
            from flicker.toolsui.aidialogs import UpscaleDialog
            dlg = UpscaleDialog(files)
            if not dlg.files:
                raise ToolError("Upscaling works on images and videos.")
            if self._exec(dlg):
                self.window.add_jobs(tasks.upscale(dlg.files, **dlg.values()))
        elif action == "motion-blur":
            from flicker.toolsui.aidialogs import MotionBlurDialog
            dlg = MotionBlurDialog(files)
            if not dlg.files:
                raise ToolError("Motion blur works on videos.")
            if self._exec(dlg):
                self.window.add_jobs(tasks.motion_blur(dlg.files, **dlg.values()))
        elif action == "edit-info":
            from flicker.toolsui.tageditor import open_editors
            for dlg in open_editors(files):
                self._show_modeless(dlg)
        elif action == "normalize":
            self.window.add_jobs(tasks.normalize(files))
        elif action == "merge":
            from flicker.toolsui.moretools import MergeDialog
            dlg = MergeDialog(files)
            if self._exec(dlg):
                self.window.add_jobs(tasks.merge(dlg.files()))
        elif action == "thumbs":
            self.window.add_jobs(tasks.contact_sheet(files))
        elif action == "rotate":
            self.window.add_jobs(tasks.rotate(files, param))
        elif action == "rename":
            from flicker.tools import rename
            from flicker.toolsui.moretools import RenameDialog
            dlg = RenameDialog(files)
            if self._exec(dlg):
                errors = rename.apply([it for it in dlg.items if it.changes])
                if errors:
                    QMessageBox.warning(None, "Flicker Tools", "\n".join(errors))

    # Photo-only tools moved to Shutter; Flicker hands photos over instead of handling them.
    SHUTTER_ONLY = {"resize", "remove-location", "privacy-clean", "slideshow"}
    SHUTTER_TOO = {"edit", "upscale", "edit-info", "convert", "convert-dialog", "rotate",
                   "strip", "info", "preset", "plugin-preset"}

    def _hand_photos_to_shutter(self, action: str, param: str, files: list[str]) -> list[str]:
        """Send the photos in ``files`` to Shutter for photo tools; return the rest."""
        if action in self.SHUTTER_ONLY:
            photos, rest = list(files), []
        elif action in self.SHUTTER_TOO:
            photos = [f for f in files if detect_kind(f) == IMAGE]
            rest = [f for f in files if f not in photos]
        else:
            return files
        if photos and action not in ("preset", "plugin-preset"):
            from shutter.menu import shutter_command
            shutter_action = {"convert": "convert", "rotate": "rotate"}.get(action, action)
            args = [shutter_action] + ([param] if action in ("convert", "rotate") else [])
            subprocess.Popen(shutter_command() + args + photos)
        elif photos:
            rest = files            # presets are generic conversions: keep them here
        return rest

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

    def _dialog_closed(self) -> None:
        self._dialogs -= 1
        self._maybe_quit()

    def _maybe_quit(self) -> None:
        """Exit when nothing is running, no dialog is open and the window is closed."""
        def check() -> None:
            hub_open = getattr(self, "hub", None) is not None and self.hub.isVisible()
            if (not self.window.active() and self._dialogs == 0 and not self._pending
                    and not self.window.isVisible() and not hub_open):
                self._quitting = True
                self.qt.quit()
        QTimer.singleShot(200, check)
