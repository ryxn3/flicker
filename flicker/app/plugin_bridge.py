"""Connects plugins to the player window: commands, menus, control-bar buttons, shortcuts,
panels, windows and dialogs.

Plugins live in another process and only send JSON. Everything they describe is
re-validated here (flicker.plugins.ui_schema) before Qt widgets are made from it; a bad
message raises ValueError, which the plugin manager reports as that plugin's error.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QGuiApplication, QIcon, QKeySequence
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout,
                               QInputDialog, QLabel, QLayout, QLineEdit, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit,
                               QProgressBar, QPushButton, QScrollArea, QSlider, QSpinBox,
                               QToolButton, QVBoxLayout, QWidget)

from flicker.app import shortcuts as sc
from flicker.plugins import ui_schema
from flicker.plugins.api import LIMITS
from flicker.themes.icons import ICON_IDS

log = logging.getLogger(__name__)
_MENU_INDEX = {"media": 0, "playback": 1, "audio": 2, "video": 3, "subtitle": 4, "tools": 5,
               "view": 6, "help": 7}
RADIAL_MAX = 4                # plugin slices on the circular menu, all plugins together
_URL = re.compile(r"^(https?://|mailto:)", re.I)


def resolve_icon(folder: Path | None, name: str, theme_icon: Callable[[str], QIcon]) -> QIcon:
    """A built-in icon id, or an image file inside the plugin's folder (else no icon)."""
    if not name:
        return QIcon()
    if name in ICON_IDS:
        return theme_icon(name)
    if folder is None:
        return QIcon()
    try:
        root = folder.resolve()
        path = (root / name).resolve()
    except OSError:
        return QIcon()
    if root not in path.parents or not path.is_file():
        log.warning("plugin icon %s not found in %s", name, folder)
        return QIcon()
    return QIcon(str(path))


class Toast(QLabel):
    """Small message near the bottom of a window (used when no video shows the OSD)."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("SeekPreview")           # same look as the seek tooltip
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setContentsMargins(12, 6, 12, 6)
        self.hide()
        self._timer = QTimer(self, singleShot=True, timeout=self.hide)

    def show_text(self, text: str, ms: int) -> None:
        self.setText(text)
        self.adjustSize()
        p = self.parentWidget()
        self.move((p.width() - self.width()) // 2, p.height() - self.height() - 90)
        self.raise_()
        self.show()
        self._timer.start(max(800, ms))


# =============================================================================== views
class ViewWidget(QScrollArea):
    """Renders a UI description (see ui_schema) and reports what the user does.

    ``on_event(event)`` gets {"id", "action", "value"?, "item"?, "values"}. With
    ``on_event=None`` (forms) nothing is reported; read ``values()`` instead.
    """

    def __init__(self, on_event: Callable[[dict], None] | None,
                 icon: Callable[[str], QIcon] | None = None) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self._on_event = on_event
        self._icon = icon or (lambda _n: QIcon())
        self._rec: dict[str, dict] = {}        # widget id -> {"spec", "outer", "inner"}
        self._building = False
        self.items: list[dict] = []

    # ------------------------------------------------------------------ public
    def set_items(self, items: list[dict]) -> None:
        items = ui_schema.validate(items)
        scroll = self.verticalScrollBar().value()
        self._rec = {}
        self.items = items
        body = QWidget()
        lay = QVBoxLayout(body)
        self._building = True
        try:
            for spec in items:
                lay.addWidget(self._build(spec))
        finally:
            self._building = False
        lay.addStretch()
        self.setWidget(body)
        QTimer.singleShot(0, lambda: self.verticalScrollBar().setValue(scroll))

    def update_widget(self, widget_id: str, spec: dict) -> None:
        rec = self._rec.get(widget_id)
        if rec is None:
            raise ValueError(f"no widget with id {widget_id!r} on screen")
        if spec.get("type") != rec["spec"]["type"]:
            raise ValueError("update can't change a widget's type")
        spec = ui_schema.validate([spec])[0]
        old = rec["outer"]
        t = spec["type"]
        if t in ("heading", "text", "progress") and spec.get("label", "") == \
                rec["spec"].get("label", ""):
            self._apply_common(old, spec)           # cheap, frequent: update in place
            if t == "progress":
                self._set_progress(rec["inner"], spec)
            else:
                rec["inner"].setText(spec["text"])
            rec["spec"] = spec
            return
        parent = old.parentWidget()
        lay = parent.layout() if parent else None
        self._building = True
        try:
            new = self._build(spec)
        finally:
            self._building = False
        if lay is not None:
            lay.replaceWidget(old, new)
        old.hide()
        old.deleteLater()
        self._replace_spec(widget_id, spec)

    def values(self) -> dict:
        out = {}
        for wid, rec in self._rec.items():
            t, w = rec["spec"]["type"], rec["inner"]
            if t == "checkbox":
                out[wid] = w.isChecked()
            elif t == "slider":
                out[wid] = self._slider_value(rec)
            elif t == "number":
                out[wid] = w.value() if rec["spec"]["decimals"] else int(w.value())
            elif t == "dropdown":
                out[wid] = w.currentData()
            elif t == "input":
                out[wid] = w.toPlainText() if rec["spec"]["multiline"] else w.text()
            elif t == "list":
                it = w.currentItem()
                out[wid] = it.data(Qt.ItemDataRole.UserRole) if it and it.isSelected() \
                    else None
        return out

    def widget(self, widget_id: str) -> QWidget | None:        # for tests
        rec = self._rec.get(widget_id)
        return rec["inner"] if rec else None

    # ------------------------------------------------------------------ internals
    def _replace_spec(self, widget_id: str, spec: dict) -> None:
        def patch(ws):
            return [spec if w.get("id") == widget_id else
                    ({**w, "items": patch(w["items"])} if w.get("type") == "row" else w)
                    for w in ws]
        self.items = patch(self.items)

    def _emit(self, wid: str, action: str, **extra) -> None:
        if self._building or self._on_event is None:
            return
        self._on_event({"id": wid, "action": action, **extra, "values": self.values()})

    def _apply_common(self, outer: QWidget, spec: dict) -> None:
        outer.setVisible(spec["visible"])
        outer.setEnabled(spec["enabled"])
        outer.setToolTip(spec["tooltip"])

    def _labelled(self, spec: dict, inner: QWidget, beside: QWidget | None = None) -> QWidget:
        if not spec.get("label") and beside is None:
            return inner
        outer = QWidget()
        v = QVBoxLayout(outer)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        if spec.get("label"):
            lab = QLabel(spec["label"])
            lab.setTextFormat(Qt.TextFormat.PlainText)
            v.addWidget(lab)
        if beside is not None:
            h = QHBoxLayout()
            h.addWidget(inner, 1)
            h.addWidget(beside)
            v.addLayout(h)
        else:
            v.addWidget(inner)
        return outer

    def _debounced(self, parent: QWidget, ms: int, fn: Callable[[], None]) -> Callable:
        t = QTimer(parent, singleShot=True, interval=ms)
        t.timeout.connect(fn)
        return lambda *_: None if self._building else t.start()

    def _build(self, spec: dict) -> QWidget:
        t, wid = spec["type"], spec.get("id")
        inner: QWidget
        if t in ("heading", "text"):
            inner = QLabel(spec["text"])
            inner.setWordWrap(True)
            inner.setTextFormat(Qt.TextFormat.PlainText)
            if t == "heading":
                f = inner.font()
                f.setBold(True)
                f.setPointSizeF(f.pointSizeF() * 1.1)
                inner.setFont(f)
            else:
                if spec.get("muted"):
                    inner.setStyleSheet("color: palette(mid);")
                if spec.get("selectable"):
                    inner.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            outer = inner
        elif t == "button":
            inner = QPushButton(spec["label"])
            inner.setAutoDefault(False)
            if spec["icon"]:
                inner.setIcon(self._icon(spec["icon"]))
            if spec["primary"]:
                f = inner.font()
                f.setBold(True)
                inner.setFont(f)
            inner.clicked.connect(lambda _=False: self._emit(wid, "click"))
            outer = inner
        elif t == "checkbox":
            inner = QCheckBox(spec["label"])
            inner.setChecked(spec["value"])
            inner.toggled.connect(lambda on: self._emit(wid, "change", value=on))
            outer = inner
        elif t == "slider":
            outer = self._slider(spec)
            inner = outer.slider
        elif t == "number":
            inner = QDoubleSpinBox() if spec["decimals"] else QSpinBox()
            if spec["decimals"]:
                inner.setDecimals(spec["decimals"])
            inner.setRange(spec["min"], spec["max"])
            inner.setSingleStep(spec["step"])
            inner.setSuffix(spec["suffix"])
            inner.setValue(spec["value"])
            inner.valueChanged.connect(self._debounced(inner, 400, lambda: self._emit(
                wid, "change", value=self.values().get(wid))))
            outer = self._labelled(spec, inner)
        elif t == "dropdown":
            inner = QComboBox()
            for label, value in spec["options"]:
                inner.addItem(label, value)
            inner.setCurrentIndex(max(0, [o[1] for o in spec["options"]].index(spec["value"])))
            inner.currentIndexChanged.connect(
                lambda _i: self._emit(wid, "change", value=inner.currentData()))
            outer = self._labelled(spec, inner)
        elif t == "input":
            outer = self._input(spec)
            inner = outer.field
        elif t == "list":
            inner = self._list(spec)
            outer = self._labelled(spec, inner) if spec.get("label") else inner
        elif t == "progress":
            inner = QProgressBar()
            self._set_progress(inner, spec)
            outer = self._labelled(spec, inner)
        elif t == "separator":
            inner = outer = QFrame()
            inner.setFrameShape(QFrame.Shape.HLine)
        else:                                  # row
            outer = inner = QWidget()
            h = QHBoxLayout(inner)
            h.setContentsMargins(0, 0, 0, 0)
            for child in spec["items"]:
                h.addWidget(self._build(child), 1 if child["type"] in (
                    "slider", "input", "dropdown", "progress", "text", "list") else 0)
            if not any(c["type"] in ("slider", "input", "dropdown", "progress", "text",
                                     "list") for c in spec["items"]):
                h.addStretch(1)
        self._apply_common(outer, spec)
        if wid:
            self._rec[wid] = {"spec": spec, "outer": outer, "inner": inner}
        return outer

    def _slider(self, spec: dict) -> QWidget:
        wid, scale = spec["id"], 10 ** spec["decimals"]
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(round(spec["min"] * scale), round(spec["max"] * scale))
        s.setSingleStep(max(1, round(spec["step"] * scale)))
        s.setPageStep(max(1, round(spec["step"] * scale * 10)))
        s.setValue(round(spec["value"] * scale))
        shown = QLabel() if spec["show_value"] else None

        def fmt() -> None:
            if shown is not None:
                v = s.value() / scale
                shown.setText(f"{v:.{spec['decimals']}f}{spec['suffix']}")
        fmt()
        s.valueChanged.connect(lambda _v: fmt())
        fire = lambda: self._emit(wid, "change", value=self.values().get(wid))  # noqa: E731
        later = self._debounced(s, 200, fire)
        s.valueChanged.connect(lambda _v: None if s.isSliderDown() else later())
        s.sliderReleased.connect(fire)
        if shown is not None:
            shown.setMinimumWidth(48)
            shown.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        outer = self._labelled({**spec, "label": spec["label"]}, s, shown) \
            if (spec["label"] or shown) else s
        outer.slider = s
        return outer

    def _slider_value(self, rec: dict):
        spec = rec["spec"]
        scale = 10 ** spec["decimals"]
        v = rec["inner"].value() / scale
        return round(v, spec["decimals"]) if spec["decimals"] else int(v)

    def _input(self, spec: dict) -> QWidget:
        wid = spec["id"]
        if spec["multiline"]:
            f = QPlainTextEdit(spec["value"])
            f.setPlaceholderText(spec["placeholder"])
            f.setMinimumHeight(80)
            f.textChanged.connect(self._debounced(f, 500, lambda: self._emit(
                wid, "change", value=f.toPlainText())))
        else:
            f = QLineEdit(spec["value"])
            f.setPlaceholderText(spec["placeholder"])
            if spec["password"]:
                f.setEchoMode(QLineEdit.EchoMode.Password)
            last = {"v": spec["value"]}

            def finished() -> None:
                if f.text() != last["v"]:
                    last["v"] = f.text()
                    self._emit(wid, "change", value=f.text())
            f.editingFinished.connect(finished)
            f.returnPressed.connect(lambda: self._emit(wid, "submit", value=f.text()))
        outer = self._labelled(spec, f)
        if outer is f:
            outer = QWidget()
            v = QVBoxLayout(outer)
            v.setContentsMargins(0, 0, 0, 0)
            v.addWidget(f)
        outer.field = f
        return outer

    def _list(self, spec: dict) -> QListWidget:
        lw = QListWidget()
        lw.setMinimumHeight(spec["height"])
        lw.setMaximumHeight(max(spec["height"], 160) * 3)
        list_id = spec["id"]
        for entry in spec["items"]:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, entry["id"])
            lw.addItem(item)
            row = QWidget()
            rl = QHBoxLayout(row)
            rl.setContentsMargins(4, 2, 4, 2)
            if entry["icon"]:
                ic = QLabel()
                ic.setPixmap(self._icon(entry["icon"]).pixmap(16, 16))
                rl.addWidget(ic)
            lab = QLabel(entry["text"])
            lab.setTextFormat(Qt.TextFormat.PlainText)
            rl.addWidget(lab, 1)
            if entry["button"]:
                b = QPushButton(entry["button"])
                b.setAutoDefault(False)
                b.clicked.connect(lambda _=False, e=entry["id"]: self._emit(
                    list_id, "button", item=e))
                rl.addWidget(b)
            item.setSizeHint(row.sizeHint())
            lw.setItemWidget(item, row)
            if entry["id"] == spec["selected"]:
                lw.setCurrentItem(item)
        lw.itemSelectionChanged.connect(lambda: self._emit(
            list_id, "select", item=self.values().get(list_id)))
        lw.itemDoubleClicked.connect(lambda it: self._emit(
            list_id, "activate", item=it.data(Qt.ItemDataRole.UserRole)))
        return lw

    @staticmethod
    def _set_progress(bar: QProgressBar, spec: dict) -> None:
        if spec["value"] is None:
            bar.setRange(0, 0)                    # busy (no known amount)
            bar.setFormat(spec["text"])
            return
        bar.setRange(0, 1000)
        bar.setValue(round(spec["value"] / spec["max"] * 1000))
        bar.setFormat(spec["text"] or "%p%")


class PluginWindow(QDialog):
    """A plugin's own (non-modal) window."""

    def __init__(self, parent, title: str, on_event, icon) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.view = ViewWidget(on_event, icon)
        self._on_event = on_event
        self.closing_quietly = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.addWidget(self.view)

    def done(self, r: int) -> None:            # Esc / close button
        super().done(r)
        if not self.closing_quietly:
            self._on_event({"id": None, "action": "closed", "values": self.view.values()})
        self.closing_quietly = False


class FormDialog(QDialog):
    """api.ui.form(): a UI description with OK/Cancel; returns the values."""

    def __init__(self, parent, a: dict, icon=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(str(a.get("title", "")))
        lay = QVBoxLayout(self)
        if a.get("text"):
            t = QLabel(str(a["text"]))
            t.setWordWrap(True)
            t.setTextFormat(Qt.TextFormat.PlainText)
            lay.addWidget(t)
        self.view = ViewWidget(None, icon)
        items = ui_schema.validate(a.get("items", []))
        if any(w["type"] == "button" for w in ui_schema.walk(items)):
            raise ValueError("forms can't contain buttons")
        self.view.set_items(items)
        self.view.setMinimumWidth(320)
        lay.addWidget(self.view, 1)
        box = QDialogButtonBox()
        box.addButton(str(a.get("ok") or "OK"), QDialogButtonBox.ButtonRole.AcceptRole)
        box.addButton(str(a.get("cancel") or "Cancel"), QDialogButtonBox.ButtonRole.RejectRole)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)


# ============================================================================ settings
class PluginSettingsDialog(QDialog):
    """Form for a plugin's declared settings page."""

    def __init__(self, title: str, fields: list[dict], values: dict, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.fields, self.widgets = fields, {}
        form = QFormLayout(self)
        for f in fields:
            key, kind = f["key"], f["type"]
            v = values.get(key, f.get("default"))
            if kind == "toggle":
                w = QCheckBox(f.get("label", key))
                w.setChecked(bool(v))
                form.addRow(w)
            else:
                if kind == "number":
                    w = QDoubleSpinBox()
                    w.setRange(float(f.get("min", -1e9)), float(f.get("max", 1e9)))
                    w.setDecimals(int(f.get("decimals", 0)))
                    w.setSuffix(str(f.get("suffix", "")))
                    w.setValue(float(v or 0))
                elif kind == "slider":
                    w = _SettingsSlider(f, v)
                elif kind == "dropdown":
                    w = QComboBox()
                    for opt in f.get("options", []):
                        label, val = (opt if isinstance(opt, (list, tuple)) else (opt, opt))
                        w.addItem(str(label), val)
                    w.setCurrentIndex(max(0, w.findData(v)))
                elif kind in ("file", "folder"):
                    w = _PathField(kind, str(v or ""), str(f.get("placeholder", "")),
                                   str(f.get("filter", "")))
                else:
                    w = QLineEdit(str(v or ""))
                    w.setPlaceholderText(str(f.get("placeholder", "")))
                form.addRow(f.get("label", key), w)
            if f.get("help"):
                hint = QLabel(str(f["help"]))
                hint.setWordWrap(True)
                form.addRow("", hint)
            self.widgets[key] = (kind, w, f)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self) -> dict:
        out = {}
        for key, (kind, w, f) in self.widgets.items():
            if kind == "toggle":
                out[key] = w.isChecked()
            elif kind == "number":
                out[key] = w.value() if int(f.get("decimals", 0)) else int(w.value())
            elif kind == "slider":
                out[key] = w.value()
            elif kind == "dropdown":
                out[key] = w.currentData()
            else:
                out[key] = w.text()
        return out


class _SettingsSlider(QWidget):
    def __init__(self, f: dict, v) -> None:
        super().__init__()
        self.dec = int(f.get("decimals", 0))
        self.scale = 10 ** self.dec
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.s = QSlider(Qt.Orientation.Horizontal)
        self.s.setRange(round(float(f.get("min", 0)) * self.scale),
                        round(float(f.get("max", 100)) * self.scale))
        self.s.setSingleStep(max(1, round(float(f.get("step", 1)) * self.scale)))
        self.s.setValue(round(float(v if v is not None else f.get("min", 0)) * self.scale))
        self.lab = QLabel()
        self.lab.setMinimumWidth(48)
        suffix = str(f.get("suffix", ""))
        self.s.valueChanged.connect(lambda _v: self.lab.setText(
            f"{self.value():.{self.dec}f}{suffix}"))
        self.lab.setText(f"{self.value():.{self.dec}f}{suffix}")
        lay.addWidget(self.s, 1)
        lay.addWidget(self.lab)

    def value(self):
        v = self.s.value() / self.scale
        return round(v, self.dec) if self.dec else int(v)


class _PathField(QWidget):
    def __init__(self, kind: str, value: str, placeholder: str, filt: str) -> None:
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.edit = QLineEdit(value)
        self.edit.setPlaceholderText(placeholder)
        b = QPushButton(self.tr("Browse..."))
        b.setAutoDefault(False)

        def browse() -> None:
            if kind == "folder":
                p = QFileDialog.getExistingDirectory(self, "", self.edit.text())
            else:
                p, _ = QFileDialog.getSaveFileName(self, "", self.edit.text(), filt,
                                                   options=QFileDialog.Option.DontConfirmOverwrite)
            if p:
                self.edit.setText(p)
        b.clicked.connect(browse)
        lay.addWidget(self.edit, 1)
        lay.addWidget(b)

    def text(self) -> str:
        return self.edit.text()


# ========================================================================= control bar
class PluginControls(QWidget):
    """The "Plugin buttons" item of the control bar: every plugin's buttons, in order."""

    def __init__(self) -> None:
        super().__init__()
        self.setAccessibleName("Plugin buttons")
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(2)
        self.buttons: dict[tuple[str, str], tuple[QToolButton, dict]] = {}
        self.placed = False                      # the layout has room for us
        self.icon_size = 20
        self.resolver: Callable[[str, str], QIcon] = lambda _p, _n: QIcon()

    def set_placed(self, placed: bool) -> None:
        self.placed = placed
        self.sync()

    def sync(self) -> None:
        self.setVisible(self.placed and any(not b.isHidden() for b, _ in
                                            self.buttons.values()))

    def refresh_icons(self, size: int | None = None) -> None:
        from PySide6.QtCore import QSize
        if size:
            self.icon_size = size
        for (pid, _bid), (b, spec) in self.buttons.items():
            b.setIconSize(QSize(self.icon_size, self.icon_size))
            if spec.get("icon"):
                b.setIcon(self.resolver(pid, spec["icon"]))


class PlayerBridge:
    """What plugins can do to the player window."""

    def __init__(self, win) -> None:
        self.win = win
        self.manager = None                     # set by the window
        self._menus: dict[str, list] = {}       # plugin -> [QAction | QMenu]
        self._items: dict[tuple[str, str], QAction] = {}
        self._context: list[tuple[str, str]] = []   # menu="context" items, in order
        self._radial: list[tuple[str, str]] = []    # radial=True items, in order
        self._item_icons: dict[tuple[str, str], str] = {}
        self._shortcuts: dict[tuple[str, str], dict] = {}
        self._panels: dict[tuple[str, str], ViewWidget] = {}
        self._windows: dict[tuple[str, str], PluginWindow] = {}
        self._plugins_menu: QMenu | None = None
        self.toast = Toast(win)
        self.controls: PluginControls = getattr(win, "plugin_controls", None) or PluginControls()
        self.controls.resolver = self._icon

    # ------------------------------------------------------------------ status
    def player_state(self) -> dict:
        return self.win._plugin_state()

    def plugin_loaded(self, pid: str) -> None:
        pass

    def plugin_failed(self, pid: str, name: str, error: str) -> None:
        self._notify(f"Plugin \"{name}\" turned off: {error}", 5000)

    def plugin_error(self, pid: str, name: str, message: str) -> None:
        self._notify(f"Plugin \"{name}\" error: {message}", 4000)

    def contributions_changed(self) -> None:
        from flicker.toolsui.presets import refresh_menus
        QTimer.singleShot(0, refresh_menus)     # rewrite right-click menus off this call

    def action_done(self, pid: str, action: str, ok: bool) -> None:
        pass

    def clear_plugin(self, pid: str) -> None:
        for obj in self._menus.pop(pid, []):
            if isinstance(obj, QMenu):
                obj.menuAction().setVisible(False)
                obj.deleteLater()
            else:
                for menu in self.win._menus:
                    menu.removeAction(obj)
                obj.deleteLater()
        for key in [k for k in self._items if k[0] == pid]:
            del self._items[key]
            self._item_icons.pop(key, None)
        self._context = [k for k in self._context if k[0] != pid]
        self._radial = [k for k in self._radial if k[0] != pid]
        for key in [k for k in self._shortcuts if k[0] == pid]:
            self._unbind(self._shortcuts.pop(key))
        for key in [k for k in self._panels if k[0] == pid]:
            self._remove_panel(key)
        for key in [k for k in self._windows if k[0] == pid]:
            w = self._windows.pop(key)
            w.closing_quietly = True
            w.close()
            w.deleteLater()
        for key in [k for k in self.controls.buttons if k[0] == pid]:
            self._remove_control(key)
        if self._plugins_menu and self._plugins_menu.isEmpty():
            self._plugins_menu.menuAction().setVisible(False)

    # ------------------------------------------------------------------ helpers
    def _name(self, pid: str) -> str:
        return self.manager.name(pid) if self.manager else pid

    def _folder(self, pid: str) -> Path | None:
        return self.manager.plugin_folder(pid) if self.manager else None

    def _icon(self, pid: str, name: str) -> QIcon:
        return resolve_icon(self._folder(pid), name, self.win.themes.icon)

    def _callback(self, cb: int, data=None, label: str = "") -> None:
        if self.manager:
            self.manager.callback(cb, data, label=label)

    def _notify(self, text: str, ms: int) -> None:
        if self.win.player and self.win._current and not self.win._mini:
            self.win.player.show_osd(text, ms)
        else:
            self.toast.show_text(text, ms)

    # ------------------------------------------------------------------ commands
    def command(self, pid: str, name: str, a: dict) -> None:
        w, p = self.win, self.win.player
        simple = {"play": lambda: p and p.play(), "pause": lambda: p and p.pause(),
                  "toggle": w.toggle_pause, "stop": w.stop,
                  "next": lambda: w.play_next(manual=True), "previous": w.play_previous,
                  "quit": w.close}
        if name in simple:
            simple[name]()
        elif name == "seek" and p:
            if a.get("relative"):
                w._seek_rel(float(a.get("seconds", 0)))
            else:
                w._seek_abs(max(0.0, float(a.get("seconds", 0))))
        elif name == "speed":
            w.set_speed(float(a.get("value", 1)))
        elif name == "volume":
            w.volume.setValue(int(float(a.get("value", 100))))
        elif name == "load":
            w.open_paths([str(x) for x in a.get("paths", [])], play=not a.get("append"))
        elif name == "track" and p:
            w._select_track(a.get("kind", "audio"), a.get("id"))
        elif name == "osd":
            self._notify(str(a.get("text", ""))[:300], int(a.get("ms", 2000)))
        elif name == "message":
            QTimer.singleShot(0, lambda: QMessageBox.information(
                w, str(a.get("title", "")), str(a.get("text", ""))))
        elif name == "menu_add":
            self._menu_add(pid, a)
        elif name in ("menu_check", "menu_update"):
            self._menu_update(pid, a)
        elif name == "menu_remove":
            self._menu_remove(pid, str(a.get("id", "")))
        elif name == "control_add":
            self._control_add(pid, a)
        elif name == "control_update":
            self._control_update(pid, a)
        elif name == "control_remove":
            self._remove_control((pid, str(a.get("id", ""))))
        elif name == "shortcut_add":
            self._shortcut_add(pid, a)
        elif name == "shortcut_remove":
            d = self._shortcuts.pop((pid, str(a.get("id", ""))), None)
            if d:
                self._unbind(d)
        elif name == "panel_set":
            self._panel_set(pid, a)
        elif name == "panel_update":
            self._view(self._panels, pid, a).update_widget(str(a.get("widget", "")),
                                                           a.get("spec") or {})
        elif name == "panel_show":
            self._panel_show(pid, a)
        elif name == "panel_remove":
            self._remove_panel((pid, str(a.get("id", ""))))
        elif name == "window_set":
            self._window_set(pid, a)
        elif name == "window_update":
            win = self._windows.get((pid, str(a.get("id", ""))))
            if win is None:
                raise ValueError(f"no window {a.get('id')!r}")
            win.view.update_widget(str(a.get("widget", "")), a.get("spec") or {})
        elif name == "window_close":
            win = self._windows.get((pid, str(a.get("id", ""))))
            if win and win.isVisible():
                win.closing_quietly = True
                win.close()
        elif name == "clipboard_set":
            QGuiApplication.clipboard().setText(str(a.get("text", ""))[:100_000])
        elif name == "open_url":
            url = str(a.get("url", ""))
            if not _URL.match(url):
                raise ValueError("open_url only opens http(s) and mailto links")
            QDesktopServices.openUrl(QUrl(url))
        elif name == "settings_open":
            QTimer.singleShot(0, lambda: self.open_settings(pid))
        elif name == "theme_register":
            from flicker.themes.manager import manager
            tid = str(a.get("id", ""))
            manager().register(tid, str(a.get("text", "")), a.get("folder"))
        else:
            log.warning("plugin %s: unknown command %s", pid, name)

    # ------------------------------------------------------------------ menus
    def _menu_add(self, pid: str, a: dict) -> None:
        iid = str(a.get("id", ""))
        key = (pid, iid)
        if key in self._items:
            self._menu_remove(pid, iid)            # re-adding replaces the item
        if sum(1 for k in self._items if k[0] == pid) >= LIMITS["menu_items"]:
            raise ValueError(f"at most {LIMITS['menu_items']} menu items per plugin")
        name = self._name(pid)
        act = QAction(str(a.get("label", ""))[:ui_schema.MAX_LABEL], self.win)
        act.setCheckable(bool(a.get("checkable")))
        act.setChecked(bool(a.get("checked")))
        act.setEnabled(bool(a.get("enabled", True)))
        icon = ui_schema.check_icon(a.get("icon", ""))
        if icon:
            act.setIcon(self._icon(pid, icon))
            self._item_icons[key] = icon
        cb = int(a.get("cb", 0))
        act.triggered.connect(lambda checked=False: self._callback(
            cb, bool(checked) if act.isCheckable() else None, "menu item"))
        menu_name = a.get("menu", "tools")
        if menu_name == "context":
            self._context.append(key)
            self._menus.setdefault(pid, []).append(act)
        elif menu_name == "tools":
            # Tools > Plugins > <plugin name> > item
            if self._plugins_menu is None:
                tools = self.win._menus[_MENU_INDEX["tools"]]
                self._plugins_menu = QMenu(self.win.tr("Plugins"), self.win)
                tools.insertMenu(tools.actions()[-2] if len(tools.actions()) > 2 else None,
                                 self._plugins_menu)
            self._plugins_menu.menuAction().setVisible(True)
            sub = next((m for m in self._menus.get(pid, []) if isinstance(m, QMenu)), None)
            if sub is None:
                sub = self._plugins_menu.addMenu(name)
                self._menus.setdefault(pid, []).append(sub)
            sub.addAction(act)
        else:
            target = self.win._menus[_MENU_INDEX.get(menu_name, _MENU_INDEX["tools"])]
            if not any(isinstance(x, QAction) and x.isSeparator() and x in target.actions()
                       for x in self._menus.get(pid, [])):
                sep = target.addSeparator()
                self._menus.setdefault(pid, []).append(sep)
            target.addAction(act)
            self._menus.setdefault(pid, []).append(act)
        self._items[key] = act
        if a.get("radial"):
            if len(self._radial) >= RADIAL_MAX:
                raise ValueError(f"the circular menu is full ({RADIAL_MAX} plugin slices "
                                 "for all plugins together)")
            self._radial.append(key)

    def _menu_update(self, pid: str, a: dict) -> None:
        key = (pid, str(a.get("id", "")))
        act = self._items.get(key)
        if act is None:
            return
        if "label" in a:
            act.setText(str(a["label"])[:ui_schema.MAX_LABEL])
        if "checked" in a:
            act.setChecked(bool(a["checked"]))
        if "enabled" in a:
            act.setEnabled(bool(a["enabled"]))
        if "visible" in a:
            act.setVisible(bool(a["visible"]))
        if "icon" in a:
            icon = ui_schema.check_icon(a["icon"])
            act.setIcon(self._icon(pid, icon))
            self._item_icons[key] = icon

    def _menu_remove(self, pid: str, iid: str) -> None:
        key = (pid, iid)
        act = self._items.pop(key, None)
        self._item_icons.pop(key, None)
        if key in self._context:
            self._context.remove(key)
        if key in self._radial:
            self._radial.remove(key)
        if act:
            act.setVisible(False)
            for m in self.win._menus:
                m.removeAction(act)
            if self._plugins_menu:
                for sub in self._plugins_menu.findChildren(QMenu):
                    sub.removeAction(act)

    def context_actions(self) -> list[QAction]:
        """Plugin items for the top of the classic right-click menu."""
        return [self._items[k] for k in self._context
                if k in self._items and self._items[k].isVisible()]

    def radial_items(self, make) -> list:
        """Circular-menu slices: ``make(label, icon, trigger, checked, enabled)``."""
        out = []
        for key in self._radial:
            act = self._items.get(key)
            if act is None or not act.isVisible():
                continue
            icon_name = self._item_icons.get(key, "")
            out.append(make(act.text().replace("&", ""),
                            self._icon(key[0], icon_name) if icon_name else None,
                            act.trigger, act.isCheckable() and act.isChecked(),
                            act.isEnabled()))
        return out

    # ------------------------------------------------------------------ control bar
    def _control_add(self, pid: str, a: dict) -> None:
        bid = str(a.get("id", ""))
        key = (pid, bid)
        if key in self.controls.buttons:
            self._remove_control(key)
        if sum(1 for k in self.controls.buttons if k[0] == pid) >= LIMITS["controls"]:
            raise ValueError(f"at most {LIMITS['controls']} control-bar buttons per plugin")
        spec = {"label": str(a.get("label", ""))[:ui_schema.MAX_LABEL],
                "icon": ui_schema.check_icon(a.get("icon", "")),
                "text": str(a.get("text", ""))[:24], "checkable": bool(a.get("checkable")),
                "menu": ui_schema.menu_entries(a["menu"]) if a.get("menu") else [],
                "cb": int(a.get("cb", 0))}
        if not spec["icon"] and not spec["text"]:
            raise ValueError("a control-bar button needs an icon or a text")
        b = QToolButton()
        b.setAutoRaise(True)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.setObjectName(f"PluginButton_{pid}_{bid}")
        self.controls.buttons[key] = (b, spec)
        self._style_button(pid, b, spec)
        b.setCheckable(spec["checkable"])
        b.setChecked(bool(a.get("checked")))
        b.setEnabled(bool(a.get("enabled", True)))
        cb = spec["cb"]
        if spec["menu"]:
            b.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            b.setStyleSheet("QToolButton::menu-indicator { image: none; width: 0px; }")
            self._fill_button_menu(b, spec)
        elif spec["checkable"]:
            b.clicked.connect(lambda checked: self._callback(cb, bool(checked), "button"))
        else:
            b.clicked.connect(lambda _=False: self._callback(cb, None, "button"))
        self.controls.lay.addWidget(b)
        self.controls.sync()

    def _fill_button_menu(self, b: QToolButton, spec: dict) -> None:
        old = b.menu()
        m = QMenu(b)
        for e in spec["menu"]:
            if e.get("separator"):
                m.addSeparator()
                continue
            act = m.addAction(e["label"])
            act.setCheckable(e["checkable"])
            act.setChecked(e["checked"])
            act.setEnabled(e["enabled"])
            act.triggered.connect(lambda _=False, eid=e["id"], cb=spec["cb"]:
                                  self._callback(cb, eid, "button menu"))
        b.setMenu(m)
        if old is not None:
            old.deleteLater()

    def _style_button(self, pid: str, b: QToolButton, spec: dict) -> None:
        from PySide6.QtCore import QSize
        tip = f"{spec['label']} ({self._name(pid)})" if spec["label"] else self._name(pid)
        b.setToolTip(tip)
        b.setAccessibleName(spec["label"] or spec["text"])
        b.setText(spec["text"])
        b.setIconSize(QSize(self.controls.icon_size, self.controls.icon_size))
        b.setIcon(self._icon(pid, spec["icon"]) if spec["icon"] else QIcon())
        b.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon if spec["icon"] and spec["text"] else
            Qt.ToolButtonStyle.ToolButtonIconOnly if spec["icon"] else
            Qt.ToolButtonStyle.ToolButtonTextOnly)

    def _control_update(self, pid: str, a: dict) -> None:
        entry = self.controls.buttons.get((pid, str(a.get("id", ""))))
        if entry is None:
            return
        b, spec = entry
        if "label" in a:
            spec["label"] = str(a["label"])[:ui_schema.MAX_LABEL]
        if "icon" in a:
            spec["icon"] = ui_schema.check_icon(a["icon"])
        if "text" in a:
            spec["text"] = str(a["text"])[:24]
        if not spec["icon"] and not spec["text"]:
            raise ValueError("a control-bar button needs an icon or a text")
        self._style_button(pid, b, spec)
        if "checked" in a and spec["checkable"]:
            b.setChecked(bool(a["checked"]))
        if "enabled" in a:
            b.setEnabled(bool(a["enabled"]))
        if "visible" in a:
            b.setVisible(bool(a["visible"]))
        if "menu" in a and spec["menu"]:
            spec["menu"] = ui_schema.menu_entries(a["menu"])
            self._fill_button_menu(b, spec)
        self.controls.sync()

    def _remove_control(self, key) -> None:
        entry = self.controls.buttons.pop(key, None)
        if entry:
            b = entry[0]
            self.controls.lay.removeWidget(b)
            b.hide()
            b.deleteLater()
        self.controls.sync()

    def control_button(self, pid: str, bid: str) -> QToolButton | None:     # for tests
        entry = self.controls.buttons.get((pid, bid))
        return entry[0] if entry else None

    # ------------------------------------------------------------------ shortcuts
    def _overrides(self) -> dict:
        return dict(self.win.cfg.get("plugins.shortcuts", {}) or {})

    def _shortcut_add(self, pid: str, a: dict) -> None:
        sid = str(a.get("id", ""))
        key = (pid, sid)
        if key in self._shortcuts:
            self._unbind(self._shortcuts.pop(key))
        if sum(1 for k in self._shortcuts if k[0] == pid) >= LIMITS["shortcuts"]:
            raise ValueError(f"at most {LIMITS['shortcuts']} shortcuts per plugin")
        label = str(a.get("label", "") or sid)[:80]
        act = QAction(f"{self._name(pid)}: {label}", self.win)
        act.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
        cb = int(a.get("cb", 0))
        act.triggered.connect(lambda _=False: self._callback(cb, None, "shortcut"))
        self.win.addAction(act)
        d = {"pid": pid, "id": sid, "label": label, "action": act, "mpv": [],
             "default": [str(k) for k in a.get("keys", []) if isinstance(k, str)][:4]}
        self._shortcuts[key] = d
        self._bind(d, notify=True)

    def _bind(self, d: dict, notify: bool = False) -> None:
        custom = self._overrides().get(f"{d['pid']}:{d['id']}")
        wanted = custom if isinstance(custom, list) else d["default"]
        taken = {s.toString(QKeySequence.SequenceFormat.PortableText).lower()
                 for act in self.win.actions.values() for s in act.shortcuts()}
        keys = [k for k in wanted if isinstance(k, str) and k.lower() not in taken]
        skipped = [k for k in wanted if isinstance(k, str) and k.lower() in taken]
        if skipped and notify:
            self._notify(f"Plugin shortcut {', '.join(skipped)} is already used by Flicker",
                         4000)
        d["action"].setShortcuts([QKeySequence(k) for k in keys])
        d["mpv"] = []
        if self.win.player:
            for k in keys:
                name = sc.mpv_key(k)
                if name:
                    self.win.player.bind_key(name, d["action"].trigger)
                    d["mpv"].append(name)

    def _unbind(self, d: dict, remove: bool = True) -> None:
        for k in d.get("mpv", []):
            if self.win.player:
                self.win.player.unbind_key(k)
        d["mpv"] = []
        if remove:
            self.win.removeAction(d["action"])
            d["action"].deleteLater()

    def apply_shortcuts(self) -> None:
        """Re-read the user's keys for plugin shortcuts (after Settings saved)."""
        for d in self._shortcuts.values():
            self._unbind(d, remove=False)
            self._bind(d)

    def shortcut_list(self) -> list[tuple[str, str, list[str]]]:
        """(settings key "plugin-id:shortcut-id", label, default keys) for Settings."""
        return [(f"{d['pid']}:{d['id']}", f"{self._name(d['pid'])}: {d['label']}",
                 list(d["default"])) for d in self._shortcuts.values()]

    def shortcut_actions(self) -> list[QAction]:
        return [d["action"] for d in self._shortcuts.values()]

    # ------------------------------------------------------------------ panels/windows
    def _view(self, table: dict, pid: str, a: dict) -> ViewWidget:
        v = table.get((pid, str(a.get("id", ""))))
        if v is None:
            raise ValueError(f"no panel {a.get('id')!r} (call set() first)")
        return v

    def _panel_set(self, pid: str, a: dict) -> None:
        key = (pid, str(a.get("id", "")))
        cb = int(a.get("cb", 0))
        w = self._panels.get(key)
        if w is None:
            if sum(1 for k in self._panels if k[0] == pid) >= LIMITS["panels"]:
                raise ValueError(f"at most {LIMITS['panels']} panels per plugin")
            w = ViewWidget(lambda ev: self._callback(cb, ev, "panel"),
                           lambda n: self._icon(pid, n))
            w.setObjectName(f"PluginPanel_{pid}_{key[1]}")
            w.set_items(list(a.get("items", [])))      # validate before showing a tab
            self._panels[key] = w
            self.win.sidebar.addTab(w, str(a.get("title", key[1]))[:40])
            return
        w.set_items(list(a.get("items", [])))
        i = self.win.sidebar.indexOf(w)
        if i >= 0:
            self.win.sidebar.setTabText(i, str(a.get("title", key[1]))[:40])

    def _panel_show(self, pid: str, a: dict) -> None:
        w = self._view(self._panels, pid, a)
        if not self.win.sidebar.isVisible() and "playlist" in self.win.actions:
            self.win.toggle_playlist()
        self.win.sidebar.setCurrentWidget(w)

    def _remove_panel(self, key) -> None:
        w = self._panels.pop(key, None)
        if w:
            i = self.win.sidebar.indexOf(w)
            if i >= 0:
                self.win.sidebar.removeTab(i)
            w.deleteLater()

    def panel(self, pid: str, panel_id: str) -> ViewWidget | None:          # for tests
        return self._panels.get((pid, panel_id))

    def _window_set(self, pid: str, a: dict) -> None:
        key = (pid, str(a.get("id", "")))
        cb = int(a.get("cb", 0))
        win = self._windows.get(key)
        title = f"{str(a.get('title', key[1]))[:60]} - {self._name(pid)}"
        if win is None:
            if sum(1 for k in self._windows if k[0] == pid) >= LIMITS["windows"]:
                raise ValueError(f"at most {LIMITS['windows']} windows per plugin")
            win = PluginWindow(self.win, title, lambda ev: self._callback(cb, ev, "window"),
                               lambda n: self._icon(pid, n))
            win.view.set_items(list(a.get("items", [])))
            self._windows[key] = win
            win.resize(int(a.get("width") or 360), int(a.get("height") or 0) or
                       min(600, win.sizeHint().height() + 40))
        else:
            win.setWindowTitle(title)
            win.view.set_items(list(a.get("items", [])))
        if a.get("show", True):
            win.show()
            win.raise_()
            win.activateWindow()

    def window(self, pid: str, window_id: str) -> PluginWindow | None:     # for tests
        return self._windows.get((pid, window_id))

    # ------------------------------------------------------------------ settings
    def open_settings(self, pid: str) -> None:
        fields = self.manager.pages.get(pid, []) if self.manager else []
        if not fields:
            return
        d = PluginSettingsDialog(f"{self._name(pid)} settings", fields,
                                 self.manager.plugin_settings(pid), self.win)
        if d.exec():
            self.manager.save_plugin_settings(pid, d.values())

    # ------------------------------------------------------------------ dialogs
    def request(self, pid: str, name: str, a: dict, reply: Callable) -> None:
        run_request(self.win, name, a, reply, icon=lambda n: self._icon(pid, n))


def run_request(parent, name: str, a: dict, reply: Callable, icon=None) -> None:
    """Show a plugin's dialog and send the answer back (shared by the player and the
    right-click helper). Always replies, also when something goes wrong."""
    def show() -> None:
        try:
            reply(_dialog(parent, name, a, icon))
        except Exception:                       # bad description etc.: answer None
            log.exception("plugin dialog %s failed", name)
            reply(None)
    QTimer.singleShot(0, show)      # don't open dialogs inside the message handler


def _dialog(parent, name: str, a: dict, icon):
    title = str(a.get("title", ""))
    if name == "ask":
        box = QMessageBox(parent)
        box.setWindowTitle(title)
        box.setText(str(a.get("text", "")))
        buttons = [box.addButton(str(b), QMessageBox.ButtonRole.AcceptRole)
                   for b in (a.get("buttons") or ["OK"])[:6]]
        box.exec()
        clicked = box.clickedButton()
        return clicked.text() if clicked in buttons else None
    if name == "input":
        text, ok = QInputDialog.getText(parent, title, str(a.get("label", "")),
                                        text=str(a.get("default", "")))
        return text if ok else None
    if name == "form":
        d = FormDialog(parent, a, icon)
        return d.view.values() if d.exec() else None
    if name == "choose_file":
        if a.get("save"):
            path, _ = QFileDialog.getSaveFileName(parent, title, str(a.get("start", "")),
                                                  str(a.get("filter", "")))
        else:
            path, _ = QFileDialog.getOpenFileName(parent, title, str(a.get("start", "")),
                                                  str(a.get("filter", "")))
        return path or None
    if name == "choose_folder":
        return QFileDialog.getExistingDirectory(parent, title, str(a.get("start", ""))) or None
    if name == "paste":                         # permission checked by the manager
        return QGuiApplication.clipboard().text()
    return None
