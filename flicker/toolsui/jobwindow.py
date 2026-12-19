"""Job queue window: per-file progress, speed, time left, pause/cancel, details."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QHBoxLayout, QHeaderView, QMenu, QMessageBox, QProgressBar,
                               QPushButton, QSystemTrayIcon, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget, QPlainTextEdit, QDialog)

from flicker.tools.jobs import Job, JobQueue, State
from flicker.toolsui.common import app_icon, show_in_explorer, tray_icon
from flicker.util import format_time

COLS = ("File", "Status", "Progress", "Speed", "Time left")
STATUS_TEXT = {State.QUEUED: "Waiting", State.RUNNING: "Working", State.PAUSED: "Paused",
               State.CANCELLED: "Cancelled"}


class _Relay(QObject):
    changed = Signal(object)  # Job; emitted from worker threads, delivered on the UI thread


class JobWindow(QWidget):
    all_done = Signal()

    def __init__(self, app_name: str = "Flicker Tools", icon=None, tray=None) -> None:
        super().__init__()
        self.app_name = app_name
        self.setWindowTitle(app_name)
        self.setWindowIcon(icon or app_icon())
        self.resize(760, 360)
        self._relay = _Relay()
        self._relay.changed.connect(self._on_change)
        self.queue = JobQueue(on_change=self._relay.changed.emit)
        self._items: dict[int, QTreeWidgetItem] = {}
        self._bars: dict[int, QProgressBar] = {}
        self._batch: list[Job] = []        # jobs since the last "all done"

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([self.tr(c) for c in COLS])
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        self.tree.setAccessibleName(self.tr("Jobs"))
        h = self.tree.header()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c, w in ((1, 230), (2, 130), (3, 60), (4, 70)):
            self.tree.setColumnWidth(c, w)
        self.tree.itemDoubleClicked.connect(lambda it: self._open(self._job(it)))
        self.tree.itemSelectionChanged.connect(self._update_buttons)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)

        self.btn_pause = QPushButton(self.tr("Pause"))
        self.btn_cancel = QPushButton(self.tr("Cancel"))
        self.btn_show = QPushButton(self.tr("Show in Explorer"))
        self.btn_details = QPushButton(self.tr("Details"))
        self.btn_clear = QPushButton(self.tr("Clear finished"))
        self.btn_pause.clicked.connect(self._toggle_pause)
        self.btn_cancel.clicked.connect(lambda: [j.cancel() for j in self._selected()])
        self.btn_show.clicked.connect(lambda: [self._open(j) for j in self._selected()[:1]])
        self.btn_details.clicked.connect(lambda: [self._details(j) for j in self._selected()[:1]])
        self.btn_clear.clicked.connect(self._clear_finished)
        row = QHBoxLayout()
        for b in (self.btn_pause, self.btn_cancel, self.btn_show, self.btn_details):
            row.addWidget(b)
        row.addStretch()
        row.addWidget(self.btn_clear)
        lay = QVBoxLayout(self)
        lay.addWidget(self.tree)
        lay.addLayout(row)

        self.tray = QSystemTrayIcon(tray or tray_icon(), self)   # monochrome, matches the taskbar
        self.tray.setToolTip(app_name)
        tray_menu = QMenu()
        tray_menu.addAction(self.tr("Show"), self._raise)
        tray_menu.addAction(self.tr("Cancel all"), self.queue.cancel_all)
        self.tray.setContextMenu(tray_menu)
        self.tray.activated.connect(lambda reason: reason == QSystemTrayIcon.ActivationReason
                                    .Trigger and self._raise())
        self.tray.messageClicked.connect(self._open_last_output)
        self.tray.show()
        self._update_buttons()

    # ------------------------------------------------------------------ queue
    def add_jobs(self, jobs: list[Job]) -> None:
        for job in jobs:
            item = QTreeWidgetItem([job.title, "", "", "", ""])
            item.setData(0, Qt.ItemDataRole.UserRole, job.id)
            item.setToolTip(0, job.source)
            self.tree.addTopLevelItem(item)
            bar = QProgressBar()
            bar.setRange(0, 1000)
            bar.setTextVisible(True)
            bar.setAccessibleName(self.tr("Progress"))
            self.tree.setItemWidget(item, 2, bar)
            self._items[job.id], self._bars[job.id] = item, bar
            self._batch.append(job)
            if job.state.finished:          # rejected up front (wrong file type, missing)
                self.queue.jobs.append(job)
                self._on_change(job)
            else:
                self.queue.add(job)
        self._raise()

    def active(self) -> bool:
        return any(not j.state.finished for j in self.queue.jobs)

    def _job(self, item: QTreeWidgetItem) -> Job | None:
        jid = item.data(0, Qt.ItemDataRole.UserRole)
        return next((j for j in self.queue.jobs if j.id == jid), None)

    def _selected(self) -> list[Job]:
        return [j for j in (self._job(i) for i in self.tree.selectedItems()) if j]

    def _on_change(self, job: Job) -> None:
        item = self._items.get(job.id)
        if item is None:
            return
        if job.state in STATUS_TEXT:
            status = self.tr(STATUS_TEXT[job.state])
        else:
            status = job.message
            if job.notes:
                item.setToolTip(1, "\n".join(job.notes))
        item.setText(1, status)
        item.setText(3, job.speed if job.state == State.RUNNING else "")
        item.setText(4, format_time(job.eta) if job.state == State.RUNNING and job.eta else "")
        bar = self._bars[job.id]
        bar.setValue(int(job.progress * 1000))
        bar.setFormat(f"{job.progress * 100:.0f}%")
        if job.state == State.FAILED:
            bar.setFormat(self.tr("Failed"))
            item.setForeground(1, Qt.GlobalColor.red)
        self._update_buttons()
        if job.state.finished and self._batch and all(j.state.finished for j in self._batch):
            self._notify_done()

    def _notify_done(self) -> None:
        batch, self._batch = self._batch, []
        ok = [j for j in batch if j.state in (State.DONE, State.SKIPPED)]
        failed = [j for j in batch if j.state == State.FAILED]
        self._last_output = next((j.output for j in reversed(ok) if j.output), "")
        if failed:
            msg = self.tr("{0} of {1} files finished, {2} failed.").format(
                len(ok), len(batch), len(failed))
        else:
            msg = self.tr("{0} file(s) finished. Click to show in Explorer.").format(len(ok))
        if len(ok) + len(failed) > 0:
            icon = QSystemTrayIcon.MessageIcon.Warning if failed else \
                QSystemTrayIcon.MessageIcon.Information
            self.tray.showMessage(self.app_name, msg, icon, 6000)
        self.all_done.emit()

    def _open_last_output(self) -> None:
        if getattr(self, "_last_output", ""):
            show_in_explorer(self._last_output)

    # ------------------------------------------------------------------ actions
    def _update_buttons(self) -> None:
        sel = self._selected()
        running = [j for j in sel if j.state in (State.RUNNING, State.PAUSED)]
        self.btn_pause.setEnabled(bool(running))
        paused = running and all(j.state == State.PAUSED for j in running)
        self.btn_pause.setText(self.tr("Resume") if paused else self.tr("Pause"))
        self.btn_cancel.setEnabled(any(not j.state.finished for j in sel))
        self.btn_show.setEnabled(any(j.output for j in sel))
        self.btn_details.setEnabled(bool(sel))

    def _toggle_pause(self) -> None:
        for j in self._selected():
            j.resume() if j.state == State.PAUSED else j.pause()

    def _open(self, job: Job | None) -> None:
        if job and job.output:
            show_in_explorer(job.output)
        elif job and job.state == State.FAILED:
            self._details(job)

    def _details(self, job: Job) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle(self.tr("Details: {0}").format(Path(job.source).name))
        dlg.resize(720, 420)
        text = QPlainTextEdit()
        text.setReadOnly(True)
        body = [f"File: {job.source}", f"Result: {job.message}"]
        if job.output:
            body.append(f"Output: {job.output}")
        body += [f"Note: {n}" for n in job.notes]
        if job.details:
            body += ["", "FFmpeg output:", job.details]
        text.setPlainText("\n".join(body))
        QVBoxLayout(dlg).addWidget(text)
        dlg.show()

    def _clear_finished(self) -> None:
        for j in [j for j in self.queue.jobs if j.state.finished]:
            item = self._items.pop(j.id, None)
            self._bars.pop(j.id, None)
            if item:
                self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(item))
            self.queue.jobs.remove(j)

    def _context_menu(self, pos) -> None:
        job = self._job(self.tree.itemAt(pos)) if self.tree.itemAt(pos) else None
        if not job:
            return
        m = QMenu(self)
        if job.output:
            m.addAction(self.tr("Show in Explorer"), lambda: show_in_explorer(job.output))
        if not job.state.finished:
            m.addAction(self.tr("Resume") if job.state == State.PAUSED else self.tr("Pause"),
                        lambda: job.resume() if job.state == State.PAUSED else job.pause())
            m.addAction(self.tr("Cancel"), job.cancel)
        m.addAction(self.tr("Details"), lambda: self._details(job))
        m.exec(self.tree.viewport().mapToGlobal(pos))

    def _raise(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event) -> None:
        # Closing while jobs run keeps them going in the tray (like a download manager).
        if self.active():
            self.tray.showMessage(self.app_name, self.tr(
                "Still working. {0} is in the notification area.").format(self.app_name),
                QSystemTrayIcon.MessageIcon.Information, 3000)
        event.accept()
        self.hide()
        self.all_done.emit()  # lets the app decide whether to quit

    def confirm_quit(self) -> bool:
        if not self.active():
            return True
        return QMessageBox.question(self, self.app_name, self.tr(
            "Conversions are still running. Cancel them and quit?")) == \
            QMessageBox.StandardButton.Yes
