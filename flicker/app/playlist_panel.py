"""Side panel playlist: search, drag to reorder, multi-select, remove, save/load.

Durations and titles of items that haven't played yet are filled in by a background
ffprobe, one file at a time, so opening a big folder stays instant.
"""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import (QAbstractItemModel, QMimeData, QModelIndex, QObject, Qt, QTimer,
                            Signal)
from PySide6.QtGui import QAction, QFont, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QHeaderView,
                               QLineEdit, QMenu, QMessageBox, QToolButton, QTreeView,
                               QVBoxLayout, QWidget)

from flicker import playlist as pl
from flicker.util import format_time

MIME = "application/x-flicker-rows"


class PlaylistModel(QAbstractItemModel):
    def __init__(self, playlist: pl.Playlist) -> None:
        super().__init__()
        self.pl = playlist
        self.files_dropped = None   # callback(paths, row)
        self.rows_moved = None      # callback(new_rows)

    # Flat two-column list: title | duration
    def index(self, row, column, parent=QModelIndex()):
        if parent.isValid() or not (0 <= row < len(self.pl.items)):
            return QModelIndex()
        return self.createIndex(row, column)

    def parent(self, _index=QModelIndex()):
        return QModelIndex()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.pl.items)

    def columnCount(self, parent=QModelIndex()):
        return 2

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return (self.tr("Title"), self.tr("Length"))[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        item = self.pl.items[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            if index.column() == 0:
                return item.display
            return format_time(item.duration) if item.duration else ""
        if role == Qt.ItemDataRole.ToolTipRole:
            return item.path
        if role == Qt.ItemDataRole.FontRole and index.row() == self.pl.current:
            f = QFont()
            f.setBold(True)
            return f
        if role == Qt.ItemDataRole.TextAlignmentRole and index.column() == 1:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    def flags(self, index):
        base = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsDropEnabled
        if index.isValid():
            return base | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsDragEnabled
        return base

    def refresh(self) -> None:
        self.beginResetModel()
        self.endResetModel()

    def row_changed(self, row: int) -> None:
        if 0 <= row < len(self.pl.items):
            self.dataChanged.emit(self.index(row, 0), self.index(row, 1))

    # ---- drag and drop (reorder inside, files from Explorer)
    def supportedDropActions(self):
        return Qt.DropAction.MoveAction | Qt.DropAction.CopyAction

    def mimeTypes(self):
        return [MIME, "text/uri-list"]

    def mimeData(self, indexes):
        rows = sorted({i.row() for i in indexes})
        md = QMimeData()
        md.setData(MIME, ",".join(map(str, rows)).encode())
        return md

    def dropMimeData(self, data, action, row, column, parent):
        if row < 0:
            row = parent.row() if parent.isValid() else len(self.pl.items)
        if data.hasFormat(MIME):
            rows = [int(r) for r in bytes(data.data(MIME)).decode().split(",") if r]
            new = self.pl.move(rows, row)
            self.refresh()
            if self.rows_moved:
                self.rows_moved(new)
            return False   # we moved the rows ourselves; stop the view removing them
        if data.hasUrls() and self.files_dropped:
            paths = [u.toLocalFile() if u.isLocalFile() else u.toString() for u in data.urls()]
            self.files_dropped(paths, row)
            return True
        return False


class _Prober(QObject):
    """Fills in duration/title for items in a background thread."""
    updated = Signal(str, float, str)   # path, duration, title

    def __init__(self) -> None:
        super().__init__()
        self._queue: list[str] = []
        self._lock = threading.Lock()
        self._event = threading.Event()
        threading.Thread(target=self._loop, daemon=True, name="playlist-probe").start()

    def enqueue(self, paths: list[str]) -> None:
        with self._lock:
            self._queue += [p for p in paths if not pl.is_url(p)][:2000]
        self._event.set()

    def _loop(self) -> None:
        from flicker.tools.errors import ToolError
        from flicker.tools.probe import probe
        while True:
            self._event.wait()
            with self._lock:
                if not self._queue:
                    self._event.clear()
                    continue
                path = self._queue.pop(0)
            try:
                info = probe(path)
            except (ToolError, FileNotFoundError, OSError, ValueError):
                continue
            title = info.tags.get("title", "")
            artist = info.tags.get("artist", "")
            if title and artist and not info.video:
                title = f"{artist} - {title}"
            self.updated.emit(path, info.duration, title)


class PlaylistPanel(QWidget):
    play_requested = Signal(int)
    files_added = Signal(list, int)      # paths, insert row (-1 = end)
    changed = Signal()                   # order/contents changed (save state etc.)
    info_requested = Signal(str)

    def __init__(self, playlist: pl.Playlist, parent=None) -> None:
        super().__init__(parent)
        self.pl = playlist
        self.model = PlaylistModel(playlist)
        self.model.files_dropped = lambda paths, row: self.files_added.emit(paths, row)
        self.model.rows_moved = self._reselect
        self.search = QLineEdit()
        self.search.setPlaceholderText(self.tr("Search playlist"))
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName(self.tr("Search playlist"))
        self.search.textChanged.connect(self._apply_filter)

        self.view = QTreeView()
        self.view.setModel(self.model)
        self.view.setRootIsDecorated(False)
        self.view.setUniformRowHeights(True)
        self.view.setAlternatingRowColors(True)
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.view.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.view.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.view.setDropIndicatorShown(True)
        self.view.setAccessibleName(self.tr("Playlist"))
        self.view.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.view.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.view.header().setStretchLastSection(False)
        self.view.doubleClicked.connect(lambda i: self.play_requested.emit(i.row()))
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._context_menu)

        delete = QAction(self.view)
        delete.setShortcut(QKeySequence.StandardKey.Delete)
        delete.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        delete.triggered.connect(self.remove_selected)
        self.view.addAction(delete)
        enter = QAction(self.view)
        enter.setShortcuts([QKeySequence("Return"), QKeySequence("Enter")])
        enter.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        enter.triggered.connect(lambda: self.view.currentIndex().isValid() and
                                self.play_requested.emit(self.view.currentIndex().row()))
        self.view.addAction(enter)

        def tool(text, tip, slot):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.setAccessibleName(tip)
            b.setAutoRaise(True)
            b.clicked.connect(slot)
            return b
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(tool("+", self.tr("Add files"), self._add_dialog))
        row.addWidget(tool("−", self.tr("Remove selected"), self.remove_selected))
        row.addWidget(tool(self.tr("Clear"), self.tr("Clear playlist"), self.clear))
        row.addWidget(tool(self.tr("Sort"), self.tr("Sort by name"), self._sort))
        row.addStretch()
        row.addWidget(tool(self.tr("Load"), self.tr("Load playlist"), self.load_dialog))
        row.addWidget(tool(self.tr("Save"), self.tr("Save playlist"), self.save_dialog))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addWidget(self.search)
        lay.addWidget(self.view, 1)
        lay.addLayout(row)

        self._prober = _Prober()
        self._prober.updated.connect(self._probed)
        self._refresh_timer = QTimer(self, singleShot=True, interval=150,
                                     timeout=self.model.refresh)

    # ------------------------------------------------------------------ updates
    def refresh(self) -> None:
        self.model.refresh()
        self._apply_filter(self.search.text())
        missing = [it.path for it in self.pl.items if not it.duration]
        if missing:
            self._prober.enqueue(missing)

    def current_changed(self, old: int, new: int) -> None:
        self.model.row_changed(old)
        self.model.row_changed(new)
        if new >= 0:
            self.view.scrollTo(self.model.index(new, 0))

    def update_item(self, row: int) -> None:
        self.model.row_changed(row)

    def _probed(self, path: str, duration: float, title: str) -> None:
        for i, it in enumerate(self.pl.items):
            if it.path == path:
                it.duration = it.duration or duration
                it.title = it.title or title
                self.model.row_changed(i)

    def _apply_filter(self, text: str) -> None:
        visible = set(self.pl.filter(text))
        for r in range(len(self.pl.items)):
            self.view.setRowHidden(r, QModelIndex(), r not in visible)
        # Reordering a filtered view would be confusing; only allow it unfiltered.
        self.view.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly if text.strip()
                                  else QAbstractItemView.DragDropMode.DragDrop)

    def _reselect(self, rows: list[int]) -> None:
        sel = self.view.selectionModel()
        sel.clear()
        for r in rows:
            sel.select(self.model.index(r, 0), sel.SelectionFlag.Select | sel.SelectionFlag.Rows)
        self.changed.emit()

    def selected_rows(self) -> list[int]:
        return sorted({i.row() for i in self.view.selectionModel().selectedRows()})

    # ------------------------------------------------------------------ actions
    def remove_selected(self) -> None:
        rows = self.selected_rows()
        if rows:
            self.pl.remove(rows)
            self.refresh()
            self.changed.emit()

    def clear(self) -> None:
        self.pl.clear()
        self.refresh()
        self.changed.emit()

    def _sort(self) -> None:
        self.pl.sort()
        self.refresh()
        self.changed.emit()

    def _add_dialog(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, self.tr("Add to playlist"))
        if files:
            self.files_added.emit(files, -1)

    def load_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Load playlist"), "",
                                              "Playlists (*.m3u *.m3u8 *.pls *.xspf)")
        if path:
            self.files_added.emit([path], -1)

    def save_dialog(self) -> None:
        if not self.pl.items:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, self.tr("Save playlist"), "playlist.m3u8",
            "M3U8 (*.m3u8);;M3U (*.m3u);;PLS (*.pls);;XSPF (*.xspf)")
        if path:
            try:
                pl.save(path, self.pl.items)
            except (OSError, ValueError) as e:
                QMessageBox.warning(self, self.tr("Save playlist"), str(e))

    def _context_menu(self, pos) -> None:
        idx = self.view.indexAt(pos)
        m = QMenu(self)
        if idx.isValid():
            item = self.pl.items[idx.row()]
            m.addAction(self.tr("Play"), lambda: self.play_requested.emit(idx.row()))
            m.addAction(self.tr("Remove"), self.remove_selected)
            if not pl.is_url(item.path):
                from flicker.toolsui.common import show_in_explorer
                m.addAction(self.tr("Show in Explorer"), lambda: show_in_explorer(item.path))
                m.addAction(self.tr("Media info"), lambda: self.info_requested.emit(item.path))
            m.addSeparator()
        m.addAction(self.tr("Add files..."), self._add_dialog)
        m.addAction(self.tr("Sort by name"), self._sort)
        m.addAction(self.tr("Clear"), self.clear)
        m.exec(self.view.viewport().mapToGlobal(pos))
