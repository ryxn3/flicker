"""View -> Customize Controls: choose which buttons the control bar shows, and where.

Drag items from the list on the left into a row (or between rows), drag them back out
to remove them. Everything can also be done with the buttons and the keyboard. Changes
preview live on the real control bar; Cancel puts back what was there.
"""
from __future__ import annotations

import json

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox,
                               QGridLayout, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QPushButton, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from flicker import controlbar
from flicker.controlbar import BY_ID, GROUPS, ITEMS, MAX_ROWS, PRESETS

MIME = "application/x-flicker-control"
ROLE = Qt.ItemDataRole.UserRole

# How non-icon items look in the editor rows.
_TEXT = {"seekbar": "━━━ Seek bar ━━━", "time": "0:00 / 9:03", "elapsed": "0:05",
         "remaining": "-8:58", "volume": "Volume ▬▬▬", "speed": "1.5x", "speed-menu": "1x ▾",
         "spacer": "⟷ space ⟷", "gap": "gap", "separator": "│"}

ICON_SIZES = ((0, "Theme default"), (16, "Small (16 px)"), (20, "Medium (20 px)"),
              (24, "Large (24 px)"), (32, "Extra large (32 px)"))


def _mime(cid: str, source: str, index: int):
    from PySide6.QtCore import QMimeData
    m = QMimeData()
    m.setData(MIME, json.dumps({"id": cid, "source": source, "index": index}).encode())
    return m


def _read(event) -> dict | None:
    md = event.mimeData()
    if not md.hasFormat(MIME):
        return None
    try:
        return json.loads(bytes(md.data(MIME)).decode())
    except ValueError:
        return None


class _Row(QListWidget):
    """One control bar row: items left to right, reorderable by drag and drop."""

    def __init__(self, dialog: "CustomizeControlsDialog", number: int) -> None:
        super().__init__()
        self.dialog = dialog
        self.number = number
        self.setFlow(QListWidget.Flow.LeftToRight)
        self.setWrapping(True)             # long rows wrap here instead of scrolling
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setViewMode(QListWidget.ViewMode.ListMode)
        self.setMinimumHeight(84)
        self.setIconSize(QSize(22, 22))
        self.setSpacing(3)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setAccessibleName(f"Row {number}")
        self.itemDoubleClicked.connect(lambda it: dialog.remove_item(self, self.row(it)))

    def ids(self) -> list[str]:
        return [self.item(i).data(ROLE) for i in range(self.count())]

    def mimeTypes(self):
        return [MIME]

    def mimeData(self, items):
        it = items[0]
        return _mime(it.data(ROLE), f"row{self.number}", self.row(it))

    def supportedDropActions(self):
        return Qt.DropAction.MoveAction | Qt.DropAction.CopyAction

    def dragEnterEvent(self, e) -> None:
        if _read(e) is not None:
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e) -> None:
        if _read(e) is not None:
            e.setDropAction(Qt.DropAction.CopyAction)
            e.accept()
        else:
            e.ignore()

    def _drop_index(self, pos) -> int:
        it = self.itemAt(pos)
        if it is None:
            return self.count()
        r = self.visualItemRect(it)
        return self.row(it) + (1 if pos.x() > r.center().x() else 0)

    def dropEvent(self, e) -> None:
        info = _read(e)
        if info is None:
            e.ignore()
            return
        index = self._drop_index(e.position().toPoint())
        self.dialog.drop(info, self, index)
        # We moved/added the item ourselves; CopyAction stops Qt removing the source row.
        e.setDropAction(Qt.DropAction.CopyAction)
        e.accept()

    def keyPressEvent(self, e) -> None:
        if e.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self.currentRow() >= 0:
            self.dialog.remove_item(self, self.currentRow())
            return
        super().keyPressEvent(e)

    def focusInEvent(self, e) -> None:
        self.dialog.active_row = self
        super().focusInEvent(e)


class _Palette(QTreeWidget):
    """Everything that can go on the bar, grouped. Drop an item here to remove it."""

    def __init__(self, dialog: "CustomizeControlsDialog") -> None:
        super().__init__()
        self.dialog = dialog
        self.setHeaderHidden(True)
        self.setIconSize(QSize(20, 20))
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setAccessibleName("Available controls")
        self.itemDoubleClicked.connect(lambda it, _c: dialog.add_selected())

    def mimeTypes(self):
        return [MIME]

    def mimeData(self, items):
        return _mime(items[0].data(0, ROLE), "palette", -1)

    def supportedDropActions(self):
        return Qt.DropAction.CopyAction | Qt.DropAction.MoveAction

    def dragEnterEvent(self, e) -> None:
        info = _read(e)
        if info is not None and info["source"] != "palette":
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e) -> None:
        info = _read(e)
        if info is not None and info["source"] != "palette":
            e.setDropAction(Qt.DropAction.CopyAction)
            e.accept()
        else:
            e.ignore()

    def dropEvent(self, e) -> None:
        info = _read(e)
        if info is not None and info["source"].startswith("row"):
            row = self.dialog.rows[int(info["source"][3:]) - 1]
            self.dialog.remove_item(row, int(info["index"]))
            e.setDropAction(Qt.DropAction.CopyAction)
            e.accept()
        else:
            e.ignore()

    def keyPressEvent(self, e) -> None:
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.dialog.add_selected()
            return
        super().keyPressEvent(e)


class CustomizeControlsDialog(QDialog):
    changed = Signal(object, int)        # rows (None = theme's layout), icon size (0 = theme)

    def __init__(self, main) -> None:
        super().__init__(main)
        self.main = main
        self.setWindowTitle(self.tr("Customize Controls"))
        self.resize(980, 560)
        self.icon = main.themes.icon
        self._loading = False
        self.use_theme = not main.cfg.get("ui.controls")

        lay = QVBoxLayout(self)
        intro = QLabel(self.tr(
            "Drag controls from the list into a row, or between rows, to place them. Drag one "
            "back to the list (or double-click it, or press Delete) to remove it. "
            "<b>Flexible space</b> pushes what follows to the right. Changes show on the "
            "player right away."))
        intro.setWordWrap(True)
        lay.addWidget(intro)

        top = QHBoxLayout()
        top.addWidget(QLabel(self.tr("Start from:")))
        self.preset = QComboBox()
        self.preset.addItem(self.tr("Theme default"), "__theme__")
        for name in PRESETS:
            self.preset.addItem(self.tr(name), name)
        self.preset.addItem(self.tr("Custom"), "__custom__")
        self.preset.activated.connect(self._preset_chosen)
        top.addWidget(self.preset)
        top.addSpacing(24)
        top.addWidget(QLabel(self.tr("Button size:")))
        self.size_box = QComboBox()
        for px, label in ICON_SIZES:
            text = self.tr(label)
            if px == 0:
                text += f" ({main.theme_icon_size()} px)"
            self.size_box.addItem(text, px)
        cur = int(main.cfg.get("ui.controls_icon_size", 0) or 0)
        self.size_box.setCurrentIndex(max(0, self.size_box.findData(cur)))
        self.size_box.currentIndexChanged.connect(lambda _i: self._emit())
        top.addWidget(self.size_box)
        top.addStretch(1)
        lay.addLayout(top)

        body = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(QLabel(self.tr("Available controls")))
        self.palette_view = _Palette(self)
        self.palette_view.setMinimumWidth(270)
        left.addWidget(self.palette_view, 1)
        body.addLayout(left)

        mid = QVBoxLayout()
        mid.addStretch(1)
        self.add_btn = QPushButton(self.tr("Add →"))
        self.add_btn.clicked.connect(self.add_selected)
        mid.addWidget(self.add_btn)
        mid.addStretch(1)
        body.addLayout(mid)

        right = QVBoxLayout()
        self.rows: list[_Row] = []
        grid = QGridLayout()
        for n in range(1, MAX_ROWS + 1):
            label = QLabel(self.tr("Row {0}").format(n))
            row = _Row(self, n)
            label.setBuddy(row)
            grid.addWidget(label, (n - 1) * 2, 0)
            grid.addWidget(row, (n - 1) * 2 + 1, 0)
            self.rows.append(row)
        right.addLayout(grid)
        note = QLabel(self.tr("Empty rows aren't shown. The mini player keeps only the "
                              "essentials (play, previous/next, time, seek bar, mute, "
                              "fullscreen)."))
        note.setWordWrap(True)
        note.setEnabled(False)
        right.addWidget(note)
        edit = QHBoxLayout()
        for text, fn in ((self.tr("◀ Move left"), lambda: self._move(-1)),
                         (self.tr("Move right ▶"), lambda: self._move(1)),
                         (self.tr("▲ Row up"), lambda: self._move_row(-1)),
                         (self.tr("▼ Row down"), lambda: self._move_row(1)),
                         (self.tr("Remove"), self._remove_current)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            edit.addWidget(b)
        edit.addStretch(1)
        right.addLayout(edit)
        right.addStretch(1)
        wrap = QWidget()
        wrap.setLayout(right)
        body.addWidget(wrap, 1)
        lay.addLayout(body, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        reset = buttons.addButton(self.tr("Reset to Theme Default"),
                                  QDialogButtonBox.ButtonRole.ResetRole)
        reset.clicked.connect(self.reset)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

        self.active_row = self.rows[-1]
        self._load(main.control_layout())
        self.preset.setCurrentIndex(0 if self.use_theme else self.preset.findData("__custom__"))

    # ------------------------------------------------------------------ model
    def layout_rows(self) -> list[list[str]]:
        return [r.ids() for r in self.rows]

    def result_rows(self):
        """What to save: None while it's still the theme's layout."""
        return None if self.use_theme else controlbar.clean(self.layout_rows())

    def icon_size(self) -> int:
        return int(self.size_box.currentData() or 0)

    def _item_for(self, cid: str) -> QListWidgetItem:
        item = BY_ID[cid]
        it = QListWidgetItem()
        it.setData(ROLE, cid)
        it.setToolTip(self.tr(item.label))
        if item.icon:
            it.setIcon(self.icon(item.icon))
        else:
            it.setText(_TEXT.get(cid, self.tr(item.label)))
        return it

    def _load(self, rows: list[list[str]]) -> None:
        self._loading = True
        for r in self.rows:
            r.clear()
        if len(rows) < MAX_ROWS:
            rows = rows + [[]] * (MAX_ROWS - len(rows))
        for r, ids in zip(self.rows, rows):
            for cid in ids:
                r.addItem(self._item_for(cid))
        self._loading = False
        self._refresh_palette()

    def _refresh_palette(self) -> None:
        used = {c for r in self.rows for c in r.ids()}
        selected = self.palette_view.currentItem()
        sel_id = selected.data(0, ROLE) if selected else None
        self.palette_view.clear()
        for group in GROUPS:
            head = QTreeWidgetItem([self.tr(group)])
            head.setFlags(Qt.ItemFlag.ItemIsEnabled)
            f = head.font(0)
            f.setBold(True)
            head.setFont(0, f)
            self.palette_view.addTopLevelItem(head)
            for item in ITEMS:
                if item.group != group:
                    continue
                child = QTreeWidgetItem([self.tr(item.label)])
                child.setData(0, ROLE, item.id)
                if item.icon:
                    child.setIcon(0, self.icon(item.icon))
                if item.id in used and not item.repeat:
                    child.setFlags(Qt.ItemFlag.NoItemFlags)       # already on the bar
                    child.setText(0, self.tr(item.label) + "  ✓")
                    child.setForeground(0, self.palette().color(
                        QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text))
                    child.setToolTip(0, self.tr("Already on the control bar"))
                else:
                    child.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                                   | Qt.ItemFlag.ItemIsDragEnabled)
                head.addChild(child)
                if item.id == sel_id:
                    self.palette_view.setCurrentItem(child)
        self.palette_view.expandAll()

    def _edited(self) -> None:
        if self._loading:
            return
        self.use_theme = False
        self.preset.setCurrentIndex(self.preset.findData("__custom__"))
        self._refresh_palette()
        self._emit()

    def _emit(self) -> None:
        self.changed.emit(self.result_rows(), self.icon_size())

    # ------------------------------------------------------------------ editing
    def drop(self, info: dict, target: _Row, index: int) -> None:
        cid = info.get("id")
        if cid not in BY_ID:
            return
        source = info.get("source", "")
        if source.startswith("row"):
            src = self.rows[int(source[3:]) - 1]
            i = int(info["index"])
            if not 0 <= i < src.count():
                return
            it = src.takeItem(i)
            if src is target and i < index:
                index -= 1
        else:
            if not BY_ID[cid].repeat and any(cid in r.ids() for r in self.rows):
                return
            it = self._item_for(cid)
        target.insertItem(index, it)
        target.setCurrentItem(it)
        self.active_row = target
        self._edited()

    def add_selected(self) -> None:
        cur = self.palette_view.currentItem()
        cid = cur.data(0, ROLE) if cur else None
        if not cid or not (cur.flags() & Qt.ItemFlag.ItemIsEnabled):
            return
        row = self.active_row
        index = row.currentRow() + 1 if row.currentRow() >= 0 else row.count()
        self.drop({"id": cid, "source": "palette"}, row, index)

    def remove_item(self, row: _Row, index: int) -> None:
        if 0 <= index < row.count():
            row.takeItem(index)
            self._edited()

    def _current(self):
        row = self.active_row
        return row, row.currentRow()

    def _remove_current(self) -> None:
        row, i = self._current()
        self.remove_item(row, i)

    def _move(self, delta: int) -> None:
        row, i = self._current()
        j = i + delta
        if i < 0 or not 0 <= j < row.count():
            return
        it = row.takeItem(i)
        row.insertItem(j, it)
        row.setCurrentRow(j)
        self._edited()

    def _move_row(self, delta: int) -> None:
        row, i = self._current()
        n = self.rows.index(row) + delta
        if i < 0 or not 0 <= n < len(self.rows):
            return
        it = row.takeItem(i)
        target = self.rows[n]
        target.insertItem(min(i, target.count()), it)
        target.setCurrentItem(it)
        target.setFocus()
        self.active_row = target
        self._edited()

    # ------------------------------------------------------------------ presets
    def _preset_chosen(self, _index: int) -> None:
        key = self.preset.currentData()
        if key == "__custom__":
            return
        if key == "__theme__":
            self.reset()
            return
        self._load(controlbar.clean(PRESETS[key]))
        self.use_theme = False
        self._emit()

    def reset(self) -> None:
        self._load(controlbar.theme_rows(self.main._theme_controls()))
        self.use_theme = True
        self.size_box.setCurrentIndex(0)
        self.preset.setCurrentIndex(0)
        self._emit()
