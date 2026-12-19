"""Shutter -> Find duplicate photos: scan a folder, review groups, recycle the extras."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel,
                               QMessageBox, QProgressBar, QPushButton, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from shutter import duplicates as D


def _mb(n: int) -> str:
    return f"{n / 1048576:.1f} MB"


def _thumb(path: str) -> QIcon:
    from PIL import Image, ImageOps
    try:
        with Image.open(path) as im:
            im.draft("RGB", (160, 160))
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((96, 96))
            q = QImage(im.tobytes(), im.width, im.height, im.width * 3, QImage.Format.Format_RGB888)
            return QIcon(QPixmap.fromImage(q.copy()))
    except Exception:                             # noqa: BLE001
        return QIcon()


class _Relay(QObject):
    progress = Signal(int, int)
    done = Signal(object)


class DuplicatesWindow(QWidget):
    def __init__(self, folder: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Find duplicate photos - Shutter"))
        self.resize(820, 600)
        self.folder = QLabel(folder or str(Path.home() / "Pictures"))
        pick = QPushButton(self.tr("Folder..."))
        pick.clicked.connect(self._pick)
        self.sub = QCheckBox(self.tr("Include subfolders"))
        self.sub.setChecked(True)
        self.strict = QComboBox()
        self.strict.addItem(self.tr("Same picture (resized / re-saved copies)"), "very")
        self.strict.addItem(self.tr("Exact copies only"), "exact")
        self.strict.addItem(self.tr("Look-alikes (bursts, small edits)"), "similar")
        self.scan_btn = QPushButton(self.tr("Scan"))
        self.scan_btn.setDefault(True)
        self.scan_btn.clicked.connect(self._scan)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        self.summary = QLabel(self.tr("Pick a folder and press Scan. Nothing is deleted "
                                      "until you choose to."))
        self.summary.setWordWrap(True)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([self.tr("Photo"), self.tr("Size"), self.tr("Pixels"),
                                   self.tr("Folder")])
        self.tree.setIconSize(QSize(72, 72))
        self.tree.setColumnWidth(0, 340)
        self.tree.itemDoubleClicked.connect(self._open)
        self.recycle = QPushButton(self.tr("Move ticked photos to the Recycle Bin"))
        self.recycle.setEnabled(False)
        self.recycle.clicked.connect(self._recycle)
        top = QHBoxLayout()
        top.addWidget(self.folder, 1)
        top.addWidget(pick)
        opts = QHBoxLayout()
        opts.addWidget(self.sub)
        opts.addWidget(self.strict, 1)
        opts.addWidget(self.scan_btn)
        bottom = QHBoxLayout()
        bottom.addWidget(QLabel(self.tr("The best copy (most pixels) of each group is left "
                                        "unticked. Double-click to open a photo.")), 1)
        bottom.addWidget(self.recycle)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addLayout(opts)
        lay.addWidget(self.bar)
        lay.addWidget(self.summary)
        lay.addWidget(self.tree, 1)
        lay.addLayout(bottom)
        self.relay = _Relay(self)
        self.relay.progress.connect(lambda i, n: (self.bar.setMaximum(n), self.bar.setValue(i)))
        self.relay.done.connect(self._show)
        self._stop = threading.Event()

    def _pick(self) -> None:
        d = QFileDialog.getExistingDirectory(self, self.tr("Folder to check"), self.folder.text())
        if d:
            self.folder.setText(d)

    def _scan(self) -> None:
        folder, rec = self.folder.text(), self.sub.isChecked()
        dist = D.STRICTNESS[self.strict.currentData()]
        self.scan_btn.setEnabled(False)
        self.tree.clear()
        self.bar.setVisible(True)
        self.bar.setValue(0)
        self.summary.setText(self.tr("Reading photos..."))

        def work() -> None:
            files = D.photo_files(folder, rec)
            photos = D.scan(files, lambda i, n: self.relay.progress.emit(i, n), self._stop.is_set)
            self.relay.done.emit((len(files), D.group(photos, dist)))
        threading.Thread(target=work, name="duplicates", daemon=True).start()

    def _show(self, result) -> None:
        total, groups = result
        self.scan_btn.setEnabled(True)
        self.bar.setVisible(False)
        if not groups:
            self.summary.setText(self.tr("No duplicates among {0} photos.").format(total))
            return
        extra = sum(g.extra_bytes for g in groups)
        self.summary.setText(self.tr("{0} groups in {1} photos. Recycling the ticked copies "
                                     "frees {2}.").format(len(groups), total, _mb(extra)))
        for n, g in enumerate(groups, 1):
            head = QTreeWidgetItem([self.tr("Group {0}: {1} photos").format(n, len(g.photos)),
                                    _mb(g.extra_bytes), "", ""])
            self.tree.addTopLevelItem(head)
            keep = g.keep
            for p in g.photos:
                it = QTreeWidgetItem([Path(p.path).name, _mb(p.size), f"{p.width} x {p.height}",
                                      str(Path(p.path).parent)])
                it.setIcon(0, _thumb(p.path))
                it.setData(0, Qt.ItemDataRole.UserRole, p.path)
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(0, Qt.CheckState.Unchecked if p is keep else Qt.CheckState.Checked)
                if p is keep:
                    it.setToolTip(0, self.tr("Best copy: kept"))
                head.addChild(it)
            head.setExpanded(n <= 30)
        self.recycle.setEnabled(True)

    def _ticked(self) -> list[QTreeWidgetItem]:
        out = []
        for i in range(self.tree.topLevelItemCount()):
            head = self.tree.topLevelItem(i)
            for j in range(head.childCount()):
                if head.child(j).checkState(0) == Qt.CheckState.Checked:
                    out.append(head.child(j))
        return out

    def _open(self, item, _col) -> None:
        path = item.data(0, Qt.ItemDataRole.UserRole)
        if path:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _recycle(self) -> None:
        items = self._ticked()
        if not items:
            return
        # Never empty a group completely: keep at least one copy of every picture.
        for i in range(self.tree.topLevelItemCount()):
            head = self.tree.topLevelItem(i)
            kids = [head.child(j) for j in range(head.childCount())]
            if kids and all(k.checkState(0) == Qt.CheckState.Checked for k in kids):
                QMessageBox.warning(self, "Shutter", self.tr(
                    "Every photo in \"{0}\" is ticked. Untick at least one to keep.")
                    .format(head.text(0)))
                return
        if QMessageBox.question(self, "Shutter", self.tr(
                "Move {0} photos to the Recycle Bin? You can restore them from there.")
                .format(len(items))) != QMessageBox.StandardButton.Yes:
            return
        from send2trash import send2trash
        failed = []
        for it in items:
            path = it.data(0, Qt.ItemDataRole.UserRole)
            try:
                send2trash(path)
                it.parent().removeChild(it)
            except OSError as e:
                failed.append(f"{Path(path).name}: {e}")
        for i in reversed(range(self.tree.topLevelItemCount())):
            if self.tree.topLevelItem(i).childCount() < 2:
                self.tree.takeTopLevelItem(i)
        if failed:
            QMessageBox.warning(self, "Shutter", "\n".join(failed[:20]))

    def closeEvent(self, e) -> None:
        self._stop.set()
        super().closeEvent(e)
