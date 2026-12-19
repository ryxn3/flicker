"""Shutter's photo viewer window: zoom/pan canvas, folder navigation, filmstrip, info
panel, slideshow, and every photo tool one click (or key) away."""
from __future__ import annotations

import os
import random
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QColor, QGuiApplication, QIcon, QImage, QImageReader,
                           QKeySequence, QPainter, QPixmap)
from PySide6.QtWidgets import (QFileDialog, QLabel, QListWidget, QListWidgetItem, QMainWindow,
                               QMenu, QMessageBox, QSizePolicy, QSplitter, QToolBar,
                               QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from flicker.tools.formats import IMAGE, IMAGE_EXTS, targets_for
from flicker.tools.naming import human_size
from flicker.toolsui.common import run_in_thread, show_in_explorer
from flicker.util import natural_key
from shutter.branding import app_icon
from shutter.settings import settings

ZOOM_MIN, ZOOM_MAX = 0.02, 32.0
BG_COLORS = {"black": "#000000", "dark": "#1e1e1e", "light": "#d9d9d9", "white": "#ffffff"}


def is_photo(path: str | Path) -> bool:
    return Path(path).suffix.lower() in IMAGE_EXTS


def load_qimage(path: str, auto_rotate: bool = True, max_side: int = 0) -> QImage:
    """Qt's own decoders first (fast); Pillow for what Qt can't read (HEIC, AVIF...)."""
    reader = QImageReader(path)
    reader.setAutoTransform(auto_rotate)
    if max_side and reader.size().isValid():
        s = reader.size()
        if max(s.width(), s.height()) > max_side:
            reader.setScaledSize(s.scaled(max_side, max_side, Qt.AspectRatioMode.KeepAspectRatio))
    img = reader.read()
    if not img.isNull():
        return img
    try:
        from PIL import ImageOps
        from flicker.tools.images import _open
        pil = _open(path)
        if getattr(pil, "is_animated", False):
            pil.seek(0)
        if auto_rotate:
            pil = ImageOps.exif_transpose(pil)
        if max_side:
            pil.thumbnail((max_side, max_side))
        pil = pil.convert("RGBA")
        data = pil.tobytes("raw", "RGBA")
        return QImage(data, pil.width, pil.height, pil.width * 4,
                      QImage.Format.Format_RGBA8888).copy()
    except Exception:
        return QImage()


def sort_photos(files: list[Path], order: str, reverse: bool) -> list[Path]:
    def taken(p: Path):
        try:
            from flicker.tools import exif
            return exif.read(str(p))["fields"].get("date_taken") or "~"
        except Exception:
            return "~"
    keys: dict[str, Callable] = {
        "name": lambda p: natural_key(p.name),
        "date": lambda p: p.stat().st_mtime if p.exists() else 0,
        "size": lambda p: p.stat().st_size if p.exists() else 0,
        "type": lambda p: (p.suffix.lower(), natural_key(p.name)),
        "taken": lambda p: (taken(p), natural_key(p.name)),
    }
    return sorted(files, key=keys.get(order, keys["name"]), reverse=reverse)


def folder_photos(folder: Path) -> list[Path]:
    show_hidden = bool(settings().get("files.show_hidden"))
    try:
        return [p for p in folder.iterdir() if p.is_file() and is_photo(p)
                and (show_hidden or not p.name.startswith("."))]
    except OSError:
        return []


# =========================================================================== canvas
class Canvas(QWidget):
    """Draws one image with zoom and pan. Zoom is relative to image pixels (1.0 = 100 %)."""
    zoom_changed = Signal(float)
    wheel_step = Signal(int)        # +1 next / -1 previous (when the wheel navigates)
    double_clicked = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.pix: QPixmap | None = None
        self.zoom = 1.0
        self.fitted = True
        self.center = QPointF(0, 0)      # image point shown at the widget centre
        self.rotation = 0                 # view-only rotation, degrees
        self.message = ""
        self._drag: QPointF | None = None
        self.setMinimumSize(200, 150)

    # -------------------------------------------------------------- image
    def set_image(self, img: QImage | None, message: str = "") -> None:
        self.pix = QPixmap.fromImage(img) if img is not None and not img.isNull() else None
        self.rotation = 0
        self.message = message
        self.fit()

    def _size(self) -> tuple[float, float]:
        if not self.pix:
            return 1.0, 1.0
        w, h = self.pix.width(), self.pix.height()
        return (h, w) if self.rotation % 180 else (w, h)

    def fit_zoom(self) -> float:
        w, h = self._size()
        mode = settings().get("view.fit", "fit")
        fx, fy = self.width() / w, self.height() / h
        if mode == "actual":
            return 1.0
        z = max(fx, fy) if mode == "fill" else min(fx, fy)
        return min(z, 1.0) if mode == "fit" else z

    def fit(self) -> None:
        self.fitted = True
        w, h = self._size()
        self.center = QPointF(w / 2, h / 2)
        self._set_zoom(self.fit_zoom())

    def actual(self) -> None:
        self.fitted = False
        self._set_zoom(1.0)

    def zoom_by(self, factor: float, anchor: QPointF | None = None) -> None:
        if not self.pix:
            return
        anchor = anchor if anchor is not None else QPointF(self.width() / 2, self.height() / 2)
        before = self._to_image(anchor)
        self.fitted = False
        self._set_zoom(self.zoom * factor)
        after = self._to_image(anchor)
        self.center += before - after          # keep the point under the cursor still
        self._clamp()
        self.update()

    def _set_zoom(self, z: float) -> None:
        self.zoom = max(ZOOM_MIN, min(ZOOM_MAX, z))
        self._clamp()
        self.zoom_changed.emit(self.zoom)
        self.update()

    def rotate_view(self, degrees: int) -> None:
        self.rotation = (self.rotation + degrees) % 360
        self.fit()

    def _to_image(self, p: QPointF) -> QPointF:
        return self.center + (p - QPointF(self.width() / 2, self.height() / 2)) / self.zoom

    def _clamp(self) -> None:
        w, h = self._size()
        vw, vh = self.width() / self.zoom / 2, self.height() / self.zoom / 2
        x = w / 2 if w <= 2 * vw else max(vw, min(w - vw, self.center.x()))
        y = h / 2 if h <= 2 * vh else max(vh, min(h - vh, self.center.y()))
        self.center = QPointF(x, y)

    # -------------------------------------------------------------- painting
    def _background(self, p: QPainter) -> None:
        bg = settings().get("view.background", "theme")
        if bg == "checker":
            size = 12
            light, dark = QColor("#cfcfcf"), QColor("#a8a8a8")
            for y in range(0, self.height(), size):
                for x in range(0, self.width(), size):
                    p.fillRect(x, y, size, size, light if (x // size + y // size) % 2 else dark)
        elif bg in BG_COLORS:
            p.fillRect(self.rect(), QColor(BG_COLORS[bg]))
        else:
            p.fillRect(self.rect(), self.palette().window())

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        self._background(p)
        if self.pix:
            smooth = settings().get("view.smooth", True) and self.zoom < 4
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, smooth)
            p.translate(self.width() / 2, self.height() / 2)
            p.scale(self.zoom, self.zoom)
            p.translate(-self.center)
            w, h = self._size()
            p.translate(w / 2, h / 2)
            p.rotate(self.rotation)
            pw, ph = self.pix.width(), self.pix.height()
            p.drawPixmap(QRectF(-pw / 2, -ph / 2, pw, ph), self.pix, QRectF(self.pix.rect()))
            p.resetTransform()
        if self.message or not self.pix:
            p.setPen(self.palette().text().color())
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                       self.message or self.tr("Drop photos or a folder here, or press Ctrl+O."))
        p.end()

    def resizeEvent(self, _e) -> None:
        if self.fitted:
            self.fit()
        else:
            self._clamp()

    # -------------------------------------------------------------- mouse
    def wheelEvent(self, e) -> None:
        delta = e.angleDelta().y()
        if not delta:
            return
        zoom = settings().get("view.wheel", "navigate") == "zoom"
        if zoom != bool(e.modifiers() & Qt.KeyboardModifier.ControlModifier):
            step = 1 + settings().get("view.zoom_step", 25) / 100
            self.zoom_by(step if delta > 0 else 1 / step, e.position())
        else:
            self.wheel_step.emit(-1 if delta > 0 else 1)

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self.pix:
            self._drag = e.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, e) -> None:
        if self._drag is not None:
            self.center -= (e.position() - self._drag) / self.zoom
            self._drag = e.position()
            self.fitted = False
            self._clamp()
            self.update()

    def mouseReleaseEvent(self, _e) -> None:
        self._drag = None
        self.unsetCursor()

    def mouseDoubleClickEvent(self, _e) -> None:
        self.double_clicked.emit()


# =========================================================================== window
class Viewer(QMainWindow):
    """One viewer window. ``run`` is the app's action dispatcher (action, param, files)."""

    def __init__(self, run: Callable[[str, str, list[str]], None],
                 open_settings: Callable[[], None]) -> None:
        super().__init__()
        self.run = run
        self.open_settings = open_settings
        self.setWindowIcon(app_icon())
        self.setAcceptDrops(True)
        self.files: list[Path] = []
        self.index = -1
        self._thumb_queue: list[int] = []
        self._load_gen = 0

        self.canvas = Canvas()
        self.canvas.zoom_changed.connect(self._update_status)
        self.canvas.wheel_step.connect(self.step)
        self.canvas.double_clicked.connect(self.toggle_fullscreen)

        self.strip = QListWidget()
        self.strip.setViewMode(QListWidget.ViewMode.ListMode)
        self.strip.setFlow(QListWidget.Flow.LeftToRight)
        self.strip.setWrapping(False)
        self.strip.setIconSize(QSize(72, 72))
        self.strip.setGridSize(QSize(82, 82))
        self.strip.setFixedHeight(100)
        self.strip.setUniformItemSizes(True)
        self.strip.setStyleSheet(
            "QListWidget::item { border: 2px solid transparent; border-radius: 4px; }"
            "QListWidget::item:selected { background: transparent;"
            " border: 2px solid palette(highlight); }")
        self.strip.setMovement(QListWidget.Movement.Static)
        self.strip.setHorizontalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.strip.setAccessibleName(self.tr("Photos in this folder"))
        self.strip.currentRowChanged.connect(lambda r: r != self.index and r >= 0 and self.show_index(r))

        self.info = QTreeWidget()
        self.info.setHeaderLabels([self.tr("Info"), ""])
        self.info.setColumnWidth(0, 130)
        self.info.setMinimumWidth(260)
        self.info.setAccessibleName(self.tr("Photo info"))

        split = QSplitter()
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(0)
        lv.addWidget(self.canvas, 1)
        lv.addWidget(self.strip)
        split.addWidget(left)
        split.addWidget(self.info)
        split.setStretchFactor(0, 1)
        split.setCollapsible(0, False)
        self.setCentralWidget(split)

        self.status = QLabel()
        self.statusBar().addWidget(self.status, 1)
        self.zoom_label = QLabel()
        self.statusBar().addPermanentWidget(self.zoom_label)

        self.slide_timer = QTimer(self, timeout=self._slide_next)
        self._build_actions()
        self.apply_settings()
        self._restore_geometry()
        self._update_title()

    # -------------------------------------------------------------- actions
    def _act(self, text: str, slot, keys=(), icon: str = "") -> QAction:
        a = QAction(self.tr(text), self)
        if icon:
            a.setIcon(QIcon.fromTheme(icon))
        if keys:
            a.setShortcuts([QKeySequence(k) for k in keys])
            a.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        a.triggered.connect(slot)
        self.addAction(a)
        return a

    def _build_actions(self) -> None:
        A = self._act
        self.a_open = A("Open...", self.open_dialog, ["Ctrl+O"])
        self.a_prev = A("◀ Previous", lambda: self.step(-1), ["Left", "PgUp", "Backspace"])
        self.a_next = A("Next ▶", lambda: self.step(1), ["Right", "PgDown", "Space"])
        A("First", lambda: self.show_index(0), ["Home"])
        A("Last", lambda: self.show_index(len(self.files) - 1), ["End"])
        step = lambda: 1 + settings().get("view.zoom_step", 25) / 100  # noqa: E731
        self.a_zin = A("Zoom in", lambda: self.canvas.zoom_by(step()), ["+", "=", "Ctrl+="])
        self.a_zout = A("Zoom out", lambda: self.canvas.zoom_by(1 / step()), ["-", "Ctrl+-"])
        self.a_fit = A("Fit", self.canvas.fit, ["0", "Ctrl+0"])
        self.a_100 = A("100 %", self.canvas.actual, ["1", "Ctrl+1"])
        self.a_rl = A("⟲ Rotate left (view)", lambda: self.canvas.rotate_view(-90), ["Ctrl+L"])
        self.a_rr = A("⟳ Rotate right (view)", lambda: self.canvas.rotate_view(90), ["Ctrl+R"])
        self.a_edit = A("Edit", lambda: self._tool("edit"), ["E"])
        self.a_info = A("Info", self.toggle_info, ["I"])
        self.a_info.setCheckable(True)
        self.a_show = A("Slideshow", self.toggle_slideshow, ["F5"])
        self.a_full = A("Full screen", self.toggle_fullscreen, ["F", "F11"])
        A("Leave full screen / stop", self._escape, ["Esc"])
        self.a_delete = A("Delete", self.delete_current, ["Delete"])
        self.a_settings = A("Settings", self.open_settings, ["Ctrl+,"])
        A("Copy image", self.copy_image, ["Ctrl+C"])
        A("Show in Explorer", self.reveal, ["Ctrl+Shift+E"])
        A("Edit photo info", lambda: self._tool("edit-info"), ["Ctrl+I"])

        for a, short in ((self.a_prev, "◀"), (self.a_next, "▶"), (self.a_zout, "−"),
                         (self.a_zin, "+"), (self.a_rl, "⟲"), (self.a_rr, "⟳")):
            a.setIconText(short)          # compact toolbar; menus keep the full text
            a.setToolTip(a.text().strip("◀▶ ⟲⟳") + f"  ({a.shortcut().toString()})")
        tb = QToolBar(self.tr("Main"))
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.addToolBar(tb)
        for a in (self.a_open, None, self.a_prev, self.a_next, None, self.a_zout, self.a_zin,
                  self.a_fit, self.a_100, None, self.a_rl, self.a_rr, None, self.a_edit):
            tb.addSeparator() if a is None else tb.addAction(a)
        tools = QToolButton()
        tools.setText(self.tr("Tools"))
        tools.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        tools.setMenu(self._tools_menu())
        tb.addWidget(tools)
        tb.addSeparator()
        for a in (self.a_info, self.a_show, self.a_full, self.a_delete):
            tb.addAction(a)
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        tb.addWidget(spacer)
        tb.addAction(self.a_settings)
        self.toolbar = tb

    def _tools_menu(self) -> QMenu:
        m = QMenu(self)
        m.addAction(self.tr("Edit photo..."), lambda: self._tool("edit"))
        conv = m.addMenu(self.tr("Convert to"))
        for t in targets_for(IMAGE):
            conv.addAction(t.label, lambda _=False, k=t.key: self._tool("convert", k))
        m.addAction(self.tr("Convert with options..."), lambda: self._tool("convert-dialog"))
        m.addAction(self.tr("Resize..."), lambda: self._tool("resize"))
        rot = m.addMenu(self.tr("Rotate / flip (save a copy)"))
        from flicker.tools.exif import OP_LABELS
        for op, label in OP_LABELS.items():
            rot.addAction(self.tr(label), lambda _=False, o=op: self._tool("rotate", o))
        m.addAction(self.tr("Upscale (AI)..."), lambda: self._tool("upscale"))
        m.addAction(self.tr("Remove background (AI)"), lambda: self._tool("remove-background"))
        m.addAction(self.tr("Restore old / blurry photo (AI)..."), lambda: self._tool("restore"))
        m.addAction(self.tr("Find duplicate photos..."), lambda: self._tool("duplicates"))
        m.addSeparator()
        m.addAction(self.tr("Edit photo info..."), lambda: self._tool("edit-info"))
        m.addAction(self.tr("Remove location"), lambda: self._tool("remove-location"))
        m.addAction(self.tr("Privacy clean (location + camera)"),
                    lambda: self._tool("privacy-clean"))
        m.addAction(self.tr("Remove all metadata"), lambda: self._tool("strip"))
        m.addSeparator()
        m.addAction(self.tr("Make slideshow video from this folder..."),
                    lambda: self.run("slideshow", "", [str(p) for p in self.files]))
        m.addAction(self.tr("Show jobs"), lambda: self.run("jobs", "", []))
        m.addSeparator()
        m.addAction(self.tr("Show in Explorer"), self.reveal)
        m.addAction(self.tr("Copy image"), self.copy_image)
        return m

    def _tool(self, action: str, param: str = "") -> None:
        if self.current():
            self.run(action, param, [str(self.current())])

    # -------------------------------------------------------------- settings
    def apply_settings(self) -> None:
        s = settings()
        self.strip.setVisible(bool(s.get("view.show_filmstrip", True)))
        self.info.setVisible(bool(s.get("view.show_info")))
        self.a_info.setChecked(self.info.isVisible())
        self.slide_timer.setInterval(int(float(s.get("slideshow.seconds", 4)) * 1000))
        if self.files:
            cur = self.current()
            self.files = sort_photos(self.files, s.get("view.sort", "name"),
                                     bool(s.get("view.sort_reverse")))
            self.index = self.files.index(cur) if cur in self.files else 0
            self._fill_strip()
            self.show_index(self.index, force=True)
        self.canvas.update()

    def _restore_geometry(self) -> None:
        g = settings().get("ui.window")
        if isinstance(g, list) and len(g) == 4:
            self.setGeometry(*g)
        else:
            self.resize(1200, 800)

    # -------------------------------------------------------------- files
    def open_paths(self, paths: list[str]) -> None:
        """One photo: browse its folder. Several: browse just those. A folder: its photos."""
        ps = [Path(p) for p in paths if p]
        if not ps:
            return
        if len(ps) == 1 and ps[0].is_dir():
            files, start = folder_photos(ps[0]), None
        elif len(ps) == 1:
            files, start = folder_photos(ps[0].parent), ps[0].resolve()
            if start not in [f.resolve() for f in files]:
                files.append(ps[0])
        else:
            files, start = [], None
            for p in ps:
                files += folder_photos(p) if p.is_dir() else ([p] if is_photo(p) else [])
        s = settings()
        self.files = sort_photos(files, s.get("view.sort", "name"), bool(s.get("view.sort_reverse")))
        self._fill_strip()
        idx = 0
        if start is not None:
            idx = next((i for i, f in enumerate(self.files) if f.resolve() == start), 0)
        if self.files:
            self.show_index(idx, force=True)
        else:
            self.index = -1
            self.canvas.set_image(None, self.tr("No photos found there."))
            self._update_title()

    def open_dialog(self) -> None:
        exts = " ".join(f"*{e}" for e in sorted(IMAGE_EXTS))
        start = str(self.current().parent) if self.current() else str(Path.home() / "Pictures")
        files, _ = QFileDialog.getOpenFileNames(self, self.tr("Open photos"), start,
                                                self.tr("Photos ({0})").format(exts))
        if files:
            self.open_paths(files)

    def current(self) -> Path | None:
        return self.files[self.index] if 0 <= self.index < len(self.files) else None

    def step(self, delta: int) -> None:
        if not self.files:
            return
        n = self.index + delta
        if not 0 <= n < len(self.files):
            if not settings().get("view.wrap", True):
                return
            n %= len(self.files)
        self.show_index(n)

    def show_index(self, i: int, force: bool = False) -> None:
        if not self.files or not 0 <= i < len(self.files):
            return
        if i == self.index and not force:
            return
        self.index = i
        path = str(self.files[i])
        self._load_gen += 1
        gen = self._load_gen
        auto = bool(settings().get("files.auto_rotate", True))
        self.canvas.message = self.tr("Loading...") if self.canvas.pix is None else ""
        self.strip.blockSignals(True)
        self.strip.setCurrentRow(i)
        self.strip.blockSignals(False)
        self._update_title()
        run_in_thread(lambda: load_qimage(path, auto), lambda img: self._loaded(gen, path, img))
        if self.info.isVisible():
            self._load_info(path)
        self._preload(i + 1)

    def _loaded(self, gen: int, path: str, img) -> None:
        if gen != self._load_gen:
            return                          # the user has already moved on
        if isinstance(img, Exception) or img.isNull():
            self.canvas.set_image(None, self.tr("Couldn't open {0}. It may be damaged or in "
                                                "a format Shutter can't read.")
                                  .format(Path(path).name))
        else:
            self.canvas.set_image(img)
            self._size = (img.width(), img.height())
        self._update_status()

    def _preload(self, i: int) -> None:
        """Warm the OS file cache for the next photo so stepping feels instant."""
        if 0 <= i < len(self.files):
            p = self.files[i]
            run_in_thread(lambda: p.read_bytes()[:0] if p.stat().st_size < 64 << 20 else b"",
                          lambda _r: None)

    # -------------------------------------------------------------- filmstrip
    def _fill_strip(self) -> None:
        self.strip.blockSignals(True)
        self.strip.clear()
        blank = QPixmap(72, 72)
        blank.fill(QColor(128, 128, 128, 40))
        for f in self.files:
            it = QListWidgetItem(QIcon(blank), "")
            it.setToolTip(f.name)
            self.strip.addItem(it)
        self.strip.blockSignals(False)
        self._thumb_queue = list(range(len(self.files)))
        if self.strip.isVisible():
            self._next_thumbs()

    def _next_thumbs(self) -> None:
        """Thumbnails a few at a time on a worker thread, nearest the current photo first."""
        if not self._thumb_queue:
            return
        here = max(self.index, 0)
        self._thumb_queue.sort(key=lambda i: abs(i - here))
        batch, self._thumb_queue = self._thumb_queue[:8], self._thumb_queue[8:]
        files = list(self.files)
        auto = bool(settings().get("files.auto_rotate", True))

        def work():
            return [(i, load_qimage(str(files[i]), auto, 144)) for i in batch if i < len(files)]

        def done(result):
            if isinstance(result, Exception) or files != self.files:
                return
            for i, img in result:
                if not img.isNull() and i < self.strip.count():
                    self.strip.item(i).setIcon(QIcon(QPixmap.fromImage(img)))
            QTimer.singleShot(0, self._next_thumbs)
        run_in_thread(work, done)

    # -------------------------------------------------------------- info panel
    def toggle_info(self) -> None:
        on = not self.info.isVisible()
        self.info.setVisible(on)
        self.a_info.setChecked(on)
        settings().set("view.show_info", on)
        settings().save()
        if on and self.current():
            self._load_info(str(self.current()))

    def _load_info(self, path: str) -> None:
        def work():
            from flicker.tools import exif
            st = os.stat(path)
            try:
                data = exif.read(path)
            except Exception:
                data = {"fields": {}, "sections": {}, "has_gps": False}
            return st, data

        def done(res):
            if isinstance(res, Exception) or not self.current() or str(self.current()) != path:
                return
            st, data = res
            from datetime import datetime
            self.info.clear()

            def section(title: str, rows: dict) -> None:
                top = QTreeWidgetItem([title, ""])
                for k, v in rows.items():
                    if v not in ("", None):
                        child = QTreeWidgetItem([str(k), str(v)])
                        child.setToolTip(1, str(v))
                        top.addChild(child)
                if top.childCount():
                    self.info.addTopLevelItem(top)
                    top.setExpanded(True)
            w, h = getattr(self, "_size", (0, 0))
            section(self.tr("File"), {
                self.tr("Name"): Path(path).name, self.tr("Folder"): str(Path(path).parent),
                self.tr("Size"): human_size(st.st_size),
                self.tr("Dimensions"): f"{w} x {h} px" if w else "",
                self.tr("Megapixels"): f"{w * h / 1e6:.1f} MP" if w else "",
                self.tr("Modified"): datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
            })
            from flicker.tools import exif
            section(self.tr("Photo"), {exif.LABELS.get(k, k): v
                                       for k, v in data.get("fields", {}).items()})
            section(self.tr("Location"), {self.tr("GPS"): self.tr("Yes (this photo has a "
                                                                   "location)")
                                          if data.get("has_gps") else self.tr("None stored")})
            for name, values in data.get("sections", {}).items():
                if name in ("EXIF", "Camera", "GPS"):
                    section(name, values)
        run_in_thread(work, done)

    # -------------------------------------------------------------- slideshow / full screen
    def toggle_slideshow(self) -> None:
        if self.slide_timer.isActive():
            self.stop_slideshow()
            return
        if not self.files:
            return
        s = settings()
        self._order = list(range(len(self.files)))
        if s.get("slideshow.shuffle"):
            random.shuffle(self._order)
        self._was_full = self.isFullScreen()
        if s.get("slideshow.fullscreen", True) and not self.isFullScreen():
            self.toggle_fullscreen()
        self.slide_timer.setInterval(int(float(s.get("slideshow.seconds", 4)) * 1000))
        self.slide_timer.start()
        self.a_show.setText(self.tr("Stop slideshow"))

    def _slide_next(self) -> None:
        order = getattr(self, "_order", [])
        if not order:
            return
        pos = order.index(self.index) if self.index in order else -1
        if pos + 1 >= len(order):
            if not settings().get("slideshow.loop", True):
                self.stop_slideshow()
                return
            pos = -1
        self.show_index(order[pos + 1])

    def stop_slideshow(self) -> None:
        self.slide_timer.stop()
        self.a_show.setText(self.tr("Slideshow"))
        if self.isFullScreen() and not getattr(self, "_was_full", False):
            self.toggle_fullscreen()

    def toggle_fullscreen(self) -> None:
        full = not self.isFullScreen()
        for w in (self.toolbar, self.statusBar()):
            w.setVisible(not full)
        self.strip.setVisible(not full and bool(settings().get("view.show_filmstrip", True)))
        if full:
            self._info_was = self.info.isVisible()
            self.info.hide()
            self.showFullScreen()
        else:
            self.info.setVisible(getattr(self, "_info_was", False))
            self.showNormal()

    def _escape(self) -> None:
        if self.slide_timer.isActive():
            self.stop_slideshow()
        elif self.isFullScreen():
            self.toggle_fullscreen()

    # -------------------------------------------------------------- file actions
    def delete_current(self) -> None:
        cur = self.current()
        if not cur:
            return
        if settings().get("files.confirm_delete", True):
            if QMessageBox.question(self, self.tr("Delete photo"), self.tr(
                    "Move {0} to the Recycle Bin?").format(cur.name)) != \
                    QMessageBox.StandardButton.Yes:
                return
        try:
            from send2trash import send2trash
            send2trash(str(cur))
        except Exception as e:
            QMessageBox.warning(self, self.tr("Delete photo"), str(e))
            return
        i = self.index
        del self.files[i]
        self.strip.takeItem(i)
        self.index = -1
        if self.files:
            self.show_index(min(i, len(self.files) - 1))
        else:
            self.canvas.set_image(None, self.tr("No more photos here."))
            self._update_title()

    def copy_image(self) -> None:
        if self.canvas.pix:
            QGuiApplication.clipboard().setPixmap(self.canvas.pix)
            self.statusBar().showMessage(self.tr("Copied to the clipboard."), 2500)

    def reveal(self) -> None:
        if self.current():
            show_in_explorer(str(self.current()))

    def refresh_folder(self) -> None:
        """Pick up new files (e.g. a just-saved edit) without losing your place."""
        cur = self.current()
        if cur:
            self.open_paths([str(cur)])

    # -------------------------------------------------------------- chrome
    def _update_title(self) -> None:
        cur = self.current()
        if cur:
            self.setWindowTitle(f"{cur.name} ({self.index + 1}/{len(self.files)}) - Shutter")
        else:
            self.setWindowTitle("Shutter")
        self._update_status()

    def _update_status(self, *_a) -> None:
        cur = self.current()
        w, h = getattr(self, "_size", (0, 0))
        if cur and self.canvas.pix:
            try:
                size = human_size(cur.stat().st_size)
            except OSError:
                size = ""
            self.status.setText(f"{w} x {h} px   {size}   {cur.parent}")
        else:
            self.status.setText("")
        self.zoom_label.setText(f"{self.canvas.zoom * 100:.0f} %" if self.canvas.pix else "")

    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e) -> None:
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.open_paths(paths)

    def contextMenuEvent(self, e) -> None:
        if self.canvas.underMouse():
            m = self._tools_menu()
            m.insertAction(m.actions()[0], self.a_next)
            m.insertAction(self.a_next, self.a_prev)
            m.insertSeparator(m.actions()[2])
            m.exec(e.globalPos())

    def closeEvent(self, e) -> None:
        self.slide_timer.stop()
        if not self.isFullScreen() and not self.isMaximized():
            g = self.geometry()
            settings().set("ui.window", [g.x(), g.y(), g.width(), g.height()])
            settings().save()
        super().closeEvent(e)
