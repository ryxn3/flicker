"""Dialogs for the extra tools (rename, merge) and the Flicker Tools hub window,
which lists every tool and accepts files by drag and drop."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QListWidget, QMenu, QPushButton, QTableWidget,
                               QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)

from flicker.tools import rename
from flicker.tools.errors import ToolError
from flicker.tools.exif import OP_LABELS
from flicker.toolsui.common import app_icon, run_in_thread
from flicker.toolsui.dialogs import load_state, save_state
from flicker.util import natural_key


class RenameDialog(QDialog):
    PRESETS = ["{artist} - {title}", "{track:02} {title}", "{track:02} {artist} - {title}",
               "{album} - {track:02} - {title}", "{date} {name}", "{year} {title}"]

    def __init__(self, files: list[str], parent=None) -> None:
        super().__init__(parent)
        self.files = files
        self.items: list[rename.RenameItem] = []
        self.values = None
        self.setWindowTitle(self.tr("Rename {0} file(s) by metadata").format(len(files)))
        self.setWindowIcon(app_icon())
        self.resize(760, 480)
        self.pattern = QComboBox()
        self.pattern.setEditable(True)
        self.pattern.addItems(self.PRESETS)
        self.pattern.setCurrentText(load_state().get("rename_pattern", self.PRESETS[0]))
        self.pattern.editTextChanged.connect(self._preview)
        hint = QLabel(self.tr("Fields: ") + " ".join("{" + t + "}" for t in rename.TOKENS) +
                      self.tr("   ({track:02} pads to two digits)"))
        hint.setWordWrap(True)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels([self.tr("Current name"), self.tr("New name")])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.summary = QLabel(self.tr("Reading metadata..."))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.ok = buttons.addButton(self.tr("Rename"), QDialogButtonBox.ButtonRole.AcceptRole)
        self.ok.setEnabled(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel(self.tr("Pattern")))
        row.addWidget(self.pattern, 1)
        lay.addLayout(row)
        lay.addWidget(hint)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.summary)
        lay.addWidget(buttons)
        run_in_thread(lambda: rename.read_values(files), self._got_values)

    def _got_values(self, values) -> None:
        if isinstance(values, Exception):
            self.summary.setText(str(values))
            return
        self.values = values
        self._preview()

    def _preview(self) -> None:
        if self.values is None:
            return
        try:
            self.items = rename.plan(self.files, self.pattern.currentText(), self.values)
        except ToolError as e:
            self.items = []
            self.summary.setText(str(e))
            self.ok.setEnabled(False)
            return
        self.table.setRowCount(len(self.items))
        for r, it in enumerate(self.items):
            self.table.setItem(r, 0, QTableWidgetItem(Path(it.src).name))
            new = QTableWidgetItem(Path(it.dst).name if it.dst else self.tr("(skipped) ") +
                                   it.reason)
            if not it.dst:
                new.setForeground(Qt.GlobalColor.gray)
            self.table.setItem(r, 1, new)
        n = sum(it.changes for it in self.items)
        self.summary.setText(self.tr("{0} of {1} file(s) will be renamed.")
                             .format(n, len(self.items)))
        self.ok.setEnabled(n > 0)

    def accept(self) -> None:
        save_state("rename_pattern", self.pattern.currentText())
        super().accept()


class MergeDialog(QDialog):
    """Order the files (drag to reorder) before merging."""

    def __init__(self, files: list[str], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Merge {0} files").format(len(files)))
        self.setWindowIcon(app_icon())
        self.resize(520, 380)
        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        for f in sorted(files, key=lambda f: natural_key(Path(f).name)):
            self.list.addItem(f)
        up, down = QPushButton(self.tr("Move up")), QPushButton(self.tr("Move down"))
        up.clicked.connect(lambda: self._move(-1))
        down.clicked.connect(lambda: self._move(1))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.addButton(self.tr("Merge"), QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(self.tr("Files are joined in this order (drag to reorder). "
                                     "Matching files are joined without re-encoding.")))
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        row.addWidget(up)
        row.addWidget(down)
        row.addStretch()
        lay.addLayout(row)
        lay.addWidget(buttons)

    def _move(self, delta: int) -> None:
        r = self.list.currentRow()
        if r < 0 or not 0 <= r + delta < self.list.count():
            return
        item = self.list.takeItem(r)
        self.list.insertItem(r + delta, item)
        self.list.setCurrentRow(r + delta)

    def files(self) -> list[str]:
        return [self.list.item(i).text() for i in range(self.list.count())]


# =========================================================================== hub
# Photo tools (edit photo, resize, remove location, slideshow...) live in Shutter.
TOOLS: list[tuple[str, str, str]] = [   # (label, action, param)
    ("Edit video...", "edit", ""), ("Upscale video (AI)...", "upscale", ""),
    ("Motion blur...", "motion-blur", ""),
    ("Convert...", "convert-dialog", ""), ("Compress...", "compress-dialog", ""),
    ("Trim / Cut...", "trim", ""), ("Edit info...", "edit-info", ""),
    ("Remove metadata", "strip", ""), ("Media info", "info", ""),
    ("Normalize volume", "normalize", ""), ("Merge...", "merge", ""),
    ("Extract frames...", "frames", ""), ("Thumbnail sheet", "thumbs", ""),
    ("Rename by metadata...", "rename", ""),
]


class ToolsHub(QWidget):
    """All tools in one window; drop files onto it (or use Add files)."""

    def __init__(self, dispatch: Callable[[str, str, list[str]], None],
                 show_jobs: Callable[[], None]) -> None:
        super().__init__()
        self.dispatch = dispatch
        self.setWindowTitle(self.tr("Flicker Tools"))
        self.setWindowIcon(app_icon())
        self.setAcceptDrops(True)
        self.resize(720, 460)
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setAccessibleName(self.tr("Files"))
        self.drop_hint = QLabel(self.tr("Drop files here, or click Add files. "
                                        "Everything runs on this PC; nothing is uploaded."))
        self.drop_hint.setWordWrap(True)
        add = QPushButton(self.tr("Add files..."))
        remove = QPushButton(self.tr("Remove"))
        clear = QPushButton(self.tr("Clear"))
        jobs = QPushButton(self.tr("Show jobs"))
        add.clicked.connect(self._add_dialog)
        remove.clicked.connect(lambda: [self.list.takeItem(self.list.row(i))
                                        for i in self.list.selectedItems()])
        clear.clicked.connect(self.list.clear)
        jobs.clicked.connect(show_jobs)
        files_row = QHBoxLayout()
        for b in (add, remove, clear):
            files_row.addWidget(b)
        files_row.addStretch()
        files_row.addWidget(jobs)

        grid = QGridLayout()
        for i, (label, action, param) in enumerate(TOOLS):
            b = QPushButton(self.tr(label))
            b.clicked.connect(lambda _=False, a=action, p=param: self._run(a, p))
            grid.addWidget(b, i // 3, i % 3)
        rot = QToolButton()
        rot.setText(self.tr("Rotate / flip video"))
        rot.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        rot.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        m = QMenu(rot)
        for op, label in OP_LABELS.items():
            m.addAction(self.tr(label), lambda o=op: self._run("rotate", o))
        rot.setMenu(m)
        rot.setSizePolicy(grid.itemAt(0).widget().sizePolicy())
        n = len(TOOLS)
        grid.addWidget(rot, n // 3, n % 3)
        # Tools contributed by enabled plugins.
        from flicker.shell.menu import plugin_contributions
        for pid, c in plugin_contributions().items():
            for a in c.get("actions", []):
                n += 1
                b = QPushButton(str(a.get("label", a["id"])))
                b.setToolTip(self.tr("From the {0} plugin").format(pid))
                b.clicked.connect(lambda _=False, ref=f"{pid}:{a['id']}": self._run("plugin", ref))
                grid.addWidget(b, n // 3, n % 3)

        shutter = QPushButton(self.tr("Photos? Open Shutter..."))
        shutter.setToolTip(self.tr("Photo viewing and photo tools are in Shutter"))
        shutter.clicked.connect(self._open_shutter)
        files_row.insertWidget(files_row.count() - 1, shutter)
        lay = QVBoxLayout(self)
        lay.addWidget(self.drop_hint)
        lay.addWidget(self.list, 1)
        lay.addLayout(files_row)
        lay.addLayout(grid)

    def add_files(self, files: list[str]) -> None:
        existing = {self.list.item(i).text() for i in range(self.list.count())}
        for f in files:
            if f not in existing and Path(f).is_file():
                self.list.addItem(f)

    def _files(self) -> list[str]:
        sel = [i.text() for i in self.list.selectedItems()]
        return sel or [self.list.item(i).text() for i in range(self.list.count())]

    def _run(self, action: str, param: str) -> None:
        files = self._files()
        if not files:
            self.drop_hint.setText(self.tr("Add some files first (drop them here)."))
            return
        self.dispatch(action, param, files)

    def _open_shutter(self) -> None:
        import subprocess
        from flicker.tools.formats import IMAGE, detect_kind
        from shutter.menu import shutter_command
        photos = [f for f in self._files() if detect_kind(f) == IMAGE]
        subprocess.Popen(shutter_command() + photos)

    def _add_dialog(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, self.tr("Add files"))
        self.add_files(files)

    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e) -> None:
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        files: list[str] = []
        for p in paths:
            pp = Path(p)
            if pp.is_dir():   # dropping a folder adds its files
                files += sorted((str(x) for x in pp.iterdir() if x.is_file()),
                                key=lambda s: natural_key(Path(s).name))
            else:
                files.append(p)
        self.add_files(files)
