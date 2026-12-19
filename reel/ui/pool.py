"""Media pool: imported files as thumbnails. Drag them onto the timeline; double-click
opens one in the source viewer."""
from __future__ import annotations

from PySide6.QtCore import QMimeData, QSize, Qt
from PySide6.QtGui import QColor, QDrag, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QMenu, QToolButton, QVBoxLayout, QWidget)

from reel.model import Media
from reel.ui.timeline import MEDIA_MIME
from flicker.util import format_time

ICON = QSize(112, 63)


class PoolList(QListWidget):
    def __init__(self, pool) -> None:
        super().__init__()
        self.pool = pool
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setIconSize(ICON)
        self.setGridSize(QSize(ICON.width() + 18, ICON.height() + 40))
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setMovement(QListWidget.Movement.Static)
        self.setWordWrap(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setAccessibleName("Media pool")

    def startDrag(self, _actions) -> None:
        ids = [it.data(Qt.ItemDataRole.UserRole) for it in self.selectedItems()]
        if not ids:
            return
        md = QMimeData()
        md.setData(MEDIA_MIME, "\n".join(ids).encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(md)
        it = self.selectedItems()[0]
        drag.setPixmap(it.icon().pixmap(ICON))
        drag.exec(Qt.DropAction.CopyAction)

    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e) -> None:
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e) -> None:
        if e.mimeData().hasUrls():
            self.pool.win.import_files([u.toLocalFile() for u in e.mimeData().urls()
                                        if u.isLocalFile()])
            e.acceptProposedAction()


def placeholder(kind: str) -> QPixmap:
    pm = QPixmap(ICON)
    pm.fill(QColor(48, 64, 92) if kind != "audio" else QColor(40, 90, 66))
    p = QPainter(pm)
    p.setPen(QColor(230, 230, 230))
    f = p.font()
    f.setPointSize(18)
    p.setFont(f)
    p.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter,
               {"audio": "♪", "image": "▣"}.get(kind, "▶"))
    p.end()
    return pm


class MediaPool(QWidget):
    def __init__(self, win) -> None:
        super().__init__()
        self.win = win
        self.list = PoolList(self)
        self.list.itemDoubleClicked.connect(
            lambda it: win.open_in_source(it.data(Qt.ItemDataRole.UserRole)))
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        title = QLabel("Media Pool")
        f = title.font()
        f.setBold(True)
        title.setFont(f)
        imp = QToolButton()
        imp.setText("Import...")
        imp.setToolTip("Import media files (Ctrl+I)")
        imp.clicked.connect(win.import_dialog)
        head = QHBoxLayout()
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(imp)
        self.hint = QLabel("Import or drop video, audio and photos here, then drag them "
                           "onto the timeline.")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: palette(placeholder-text);")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 2, 4, 4)
        lay.addLayout(head)
        lay.addWidget(self.list, 1)
        lay.addWidget(self.hint)
        self._items: dict[str, QListWidgetItem] = {}

    def refresh(self) -> None:
        """Rebuild from the project (keeps icons already made)."""
        icons = {mid: it.icon() for mid, it in self._items.items()}
        self.list.clear()
        self._items = {}
        for m in self.win.project.media:
            it = QListWidgetItem(self._label(m))
            it.setData(Qt.ItemDataRole.UserRole, m.id)
            it.setToolTip(m.path)
            it.setIcon(icons.get(m.id) or QIcon(placeholder(m.kind)))
            if self.win.is_offline(m):
                it.setForeground(QColor(220, 80, 70))
                it.setToolTip("Offline: " + m.path)
            self.list.addItem(it)
            self._items[m.id] = it
            if m.id not in icons and m.kind != "audio":
                self.win.request_poster(m)
        self.hint.setVisible(not self.win.project.media)

    def _label(self, m: Media) -> str:
        if m.still:
            info = f"{m.width}x{m.height}"
        else:
            info = format_time(m.duration)
        return f"{m.name}\n{info}"

    def set_poster(self, media_id: str, img: QImage) -> None:
        it = self._items.get(media_id)
        if it is not None and img is not None and not img.isNull():
            pm = QPixmap(ICON)
            pm.fill(QColor(0, 0, 0))
            p = QPainter(pm)
            scaled = img.scaled(ICON, Qt.AspectRatioMode.KeepAspectRatio,
                                Qt.TransformationMode.SmoothTransformation)
            p.drawImage((ICON.width() - scaled.width()) // 2,
                        (ICON.height() - scaled.height()) // 2, scaled)
            p.end()
            it.setIcon(QIcon(pm))

    def selected_ids(self) -> list[str]:
        return [it.data(Qt.ItemDataRole.UserRole) for it in self.list.selectedItems()]

    def reveal(self, media_id: str) -> None:
        it = self._items.get(media_id)
        if it is not None:
            self.list.setCurrentItem(it)
            self.list.scrollToItem(it)

    def _menu(self, pos) -> None:
        ids = self.selected_ids()
        m = QMenu(self)
        m.addAction("Import...", self.win.import_dialog)
        if ids:
            m.addAction("Open in source viewer", lambda: self.win.open_in_source(ids[0]))
            m.addAction("Add to the end of the timeline", lambda: self.win.append_media(ids))
            m.addSeparator()
            m.addAction("Remove from project", lambda: self.win.remove_media(ids))
        m.exec(self.list.viewport().mapToGlobal(pos))
