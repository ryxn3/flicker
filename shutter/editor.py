"""Photo editor: filters, light, colour, effects, crop/straighten, AI upscale, save.

The preview is a small copy rendered with the same code as the saved image
(:func:`shutter.photo.render`), on a background thread so sliders stay smooth.
Hold "Compare" (or the \\ key) to see the original. AI upscaling runs when you save.
"""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout,
                               QGridLayout, QGroupBox, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QScrollArea, QSizePolicy, QSplitter, QToolButton,
                               QVBoxLayout, QWidget)

from flicker.tools import ai
from shutter import photo
from flicker.tools.errors import ToolError
from flicker.toolsui.common import run_in_thread
from shutter.branding import app_icon
from flicker.toolsui.sliders import SliderRow

PREVIEW_MAX = 1600
CROP_RATIOS = (("Free", None), ("Original", "orig"), ("1:1", 1.0), ("4:3", 4 / 3),
               ("3:2", 3 / 2), ("16:9", 16 / 9), ("4:5", 4 / 5), ("9:16", 9 / 16))


def to_qimage(img) -> QImage:
    if img.mode == "RGBA":
        data = img.tobytes("raw", "RGBA")
        q = QImage(data, img.width, img.height, img.width * 4, QImage.Format.Format_RGBA8888)
    else:
        rgb = img.convert("RGB")
        data = rgb.tobytes("raw", "RGB")
        q = QImage(data, rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888)
    return q.copy()           # own the pixels (data goes away)


class Canvas(QWidget):
    """Shows the preview, fitted; in crop mode, draws and edits the crop rectangle."""
    crop_changed = Signal(tuple)       # (x, y, w, h) fractions
    crop_committed = Signal()

    HANDLE = 9

    def __init__(self) -> None:
        super().__init__()
        self.image: QImage | None = None
        self.crop_mode = False
        self.crop = (0.0, 0.0, 1.0, 1.0)
        self.ratio: float | None = None          # w/h of the crop in pixels
        self._drag: str | None = None
        self._start = QPointF()
        self._start_crop = self.crop
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(320, 240)
        self.setMouseTracking(True)
        self.message = ""

    def set_image(self, img: QImage | None) -> None:
        self.image = img
        self.update()

    def _img_rect(self) -> QRectF:
        if not self.image or self.image.isNull():
            return QRectF()
        iw, ih = self.image.width(), self.image.height()
        s = min((self.width() - 20) / iw, (self.height() - 20) / ih)
        w, h = iw * s, ih * s
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def _crop_rect(self) -> QRectF:
        r = self._img_rect()
        x, y, w, h = self.crop
        return QRectF(r.x() + x * r.width(), r.y() + y * r.height(), w * r.width(), h * r.height())

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(24, 24, 26))
        r = self._img_rect()
        if self.image is not None and not r.isNull():
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawImage(r, self.image)
        if self.crop_mode and not r.isNull():
            c = self._crop_rect()
            shade = QColor(0, 0, 0, 150)
            p.fillRect(QRectF(r.left(), r.top(), r.width(), c.top() - r.top()), shade)
            p.fillRect(QRectF(r.left(), c.bottom(), r.width(), r.bottom() - c.bottom()), shade)
            p.fillRect(QRectF(r.left(), c.top(), c.left() - r.left(), c.height()), shade)
            p.fillRect(QRectF(c.right(), c.top(), r.right() - c.right(), c.height()), shade)
            p.setPen(QPen(QColor(255, 255, 255, 110), 1))
            for i in (1, 2):                              # rule of thirds
                x = c.left() + c.width() * i / 3
                y = c.top() + c.height() * i / 3
                p.drawLine(QPointF(x, c.top()), QPointF(x, c.bottom()))
                p.drawLine(QPointF(c.left(), y), QPointF(c.right(), y))
            p.setPen(QPen(QColor(255, 255, 255), 2))
            p.drawRect(c)
            p.setBrush(QColor(255, 255, 255))
            for pt in self._handles(c).values():
                p.drawRect(QRectF(pt.x() - 4, pt.y() - 4, 8, 8))
        if self.message:
            p.setPen(QColor(255, 255, 255))
            p.drawText(self.rect().adjusted(12, 12, -12, -12),
                       Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft, self.message)

    @staticmethod
    def _handles(c: QRectF) -> dict[str, QPointF]:
        return {"tl": c.topLeft(), "tr": c.topRight(), "bl": c.bottomLeft(),
                "br": c.bottomRight(), "t": QPointF(c.center().x(), c.top()),
                "b": QPointF(c.center().x(), c.bottom()), "l": QPointF(c.left(), c.center().y()),
                "r": QPointF(c.right(), c.center().y())}

    def _hit(self, pos: QPointF) -> str | None:
        c = self._crop_rect()
        for name, pt in self._handles(c).items():
            if abs(pt.x() - pos.x()) <= self.HANDLE and abs(pt.y() - pos.y()) <= self.HANDLE:
                return name
        return "move" if c.contains(pos) else None

    def mousePressEvent(self, e) -> None:
        if self.crop_mode and e.button() == Qt.MouseButton.LeftButton:
            self._drag = self._hit(e.position())
            self._start = e.position()
            self._start_crop = self.crop

    def mouseMoveEvent(self, e) -> None:
        if not self.crop_mode:
            return
        if self._drag is None:
            h = self._hit(e.position())
            cursors = {"tl": Qt.CursorShape.SizeFDiagCursor, "br": Qt.CursorShape.SizeFDiagCursor,
                       "tr": Qt.CursorShape.SizeBDiagCursor, "bl": Qt.CursorShape.SizeBDiagCursor,
                       "t": Qt.CursorShape.SizeVerCursor, "b": Qt.CursorShape.SizeVerCursor,
                       "l": Qt.CursorShape.SizeHorCursor, "r": Qt.CursorShape.SizeHorCursor,
                       "move": Qt.CursorShape.SizeAllCursor}
            self.setCursor(cursors.get(h, Qt.CursorShape.ArrowCursor))
            return
        r = self._img_rect()
        dx = (e.position().x() - self._start.x()) / r.width()
        dy = (e.position().y() - self._start.y()) / r.height()
        x, y, w, h = self._start_crop
        d = self._drag
        if d == "move":
            x = min(max(0.0, x + dx), 1 - w)
            y = min(max(0.0, y + dy), 1 - h)
        else:
            l, t, rr, b = x, y, x + w, y + h
            if "l" in d:
                l = min(max(0.0, l + dx), rr - 0.02)
            if "r" in d:
                rr = max(min(1.0, rr + dx), l + 0.02)
            if "t" in d:
                t = min(max(0.0, t + dy), b - 0.02)
            if "b" in d:
                b = max(min(1.0, b + dy), t + 0.02)
            x, y, w, h = l, t, rr - l, b - t
            if self.ratio and self.image:
                aspect = self.image.width() / self.image.height()
                want_h = w * aspect / self.ratio          # fraction height for this width
                if d in ("t", "b"):
                    w = h * self.ratio / aspect
                else:
                    h = want_h
                if x + w > 1:
                    w = 1 - x
                    h = w * aspect / self.ratio
                if y + h > 1:
                    h = 1 - y
                    w = h * self.ratio / aspect
                if "t" in d:
                    y = b - h
                if "l" in d:
                    x = rr - w
        self.crop = (x, y, w, h)
        self.crop_changed.emit(self.crop)
        self.update()

    def mouseReleaseEvent(self, _e) -> None:
        if self._drag is not None:
            self._drag = None
            self.crop_committed.emit()


class PhotoEditor(QDialog):
    def __init__(self, path: str, submit: Callable[[list], None], parent=None,
                 defaults: dict | None = None) -> None:
        super().__init__(parent)
        self.defaults = defaults or {}    # Shutter settings: format, quality, keep_metadata
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.WindowMinMaxButtonsHint
                            | Qt.WindowType.WindowCloseButtonHint)
        self.path = path
        self.submit = submit
        self.setWindowTitle(self.tr("Photo Editor: {0}").format(Path(path).name))
        self.setWindowIcon(app_icon())
        self.resize(1300, 820)
        self.edit = photo.PhotoEdit()
        self.full_size = (0, 0)
        self.base = None              # oriented preview-size copy (Pillow)
        self.scale = 1.0              # preview / full
        self._gen = 0
        self._busy = False
        self._again = False
        self._history: list[dict] = [self.edit.to_dict()]
        self._future: list[dict] = []
        self._loading = False
        self._saved = True

        self.canvas = Canvas()
        self.canvas.crop_changed.connect(self._crop_dragged)
        self.canvas.crop_committed.connect(self._push)
        self.compare = QPushButton(self.tr("Hold to compare"))
        self.compare.pressed.connect(lambda: self._show_original(True))
        self.compare.released.connect(lambda: self._show_original(False))
        self.info = QLabel()
        bar = QHBoxLayout()
        self.undo_btn = QToolButton(text=self.tr("↶ Undo"))
        self.redo_btn = QToolButton(text=self.tr("↷ Redo"))
        self.undo_btn.clicked.connect(self.undo)
        self.redo_btn.clicked.connect(self.redo)
        reset = QToolButton(text=self.tr("Reset all"))
        reset.clicked.connect(self.reset_all)
        for w in (self.undo_btn, self.redo_btn, reset, self.compare):
            bar.addWidget(w)
        bar.addStretch(1)
        bar.addWidget(self.info)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(self.canvas, 1)
        lv.addLayout(bar)

        self.panel = QWidget()
        self.pv = QVBoxLayout(self.panel)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.panel)
        scroll.setMinimumWidth(400)
        splitter = QSplitter()
        splitter.addWidget(left)
        splitter.addWidget(scroll)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([880, 420])
        QVBoxLayout(self).addWidget(splitter)
        for key, fn in (("Ctrl+Z", self.undo), ("Ctrl+Y", self.redo), ("Ctrl+Shift+Z", self.redo),
                        ("Ctrl+S", self.save_copy)):
            QShortcut(QKeySequence(key), self, fn)
        self.panel.setEnabled(False)
        self.canvas.message = self.tr("Loading...")
        run_in_thread(self._load, self._loaded)

    # ================================================================ loading
    def _load(self):
        from PIL import Image
        _orig, img = photo.load(self.path)
        full = img.size
        prev = img.copy()
        prev.thumbnail((PREVIEW_MAX, PREVIEW_MAX), Image.Resampling.LANCZOS)
        if prev.mode not in ("RGB", "RGBA"):
            prev = prev.convert("RGBA" if "A" in prev.getbands() else "RGB")
        return full, prev

    def _loaded(self, res) -> None:
        if isinstance(res, Exception):
            QMessageBox.warning(self, self.windowTitle(), str(res))
            self.reject()
            return
        self.full_size, self.base = res
        self.scale = self.base.width / self.full_size[0]
        self.original_q = to_qimage(self.base)
        self.canvas.message = ""
        self._build_panel()
        self._apply_defaults()
        self.panel.setEnabled(True)
        self._update_buttons()
        self._render()
        run_in_thread(self._filter_thumbs, self._got_thumbs)

    def _apply_defaults(self) -> None:
        d = self.defaults
        if d.get("format"):
            self.fmt.setCurrentIndex(max(0, self.fmt.findData(d["format"])))
        if d.get("quality"):
            self.quality.set_value(int(d["quality"]))
        if "keep_metadata" in d:
            self.keep_meta.setChecked(bool(d["keep_metadata"]))

    def _build_panel(self) -> None:
        v = self.pv
        # filters
        box = QGroupBox(self.tr("Filters"))
        grid = QGridLayout(box)
        self.filter_buttons: dict[str, QToolButton] = {}
        for i, name in enumerate(photo.FILTERS):
            b = QToolButton()
            b.setText(self.tr(name).replace("&", "&&"))
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            b.setMinimumWidth(84)
            b.clicked.connect(lambda _=False, n=name: self.apply_filter(n))
            grid.addWidget(b, i // 4, i % 4)
            self.filter_buttons[name] = b
        v.addWidget(box)
        # sliders by group
        self.rows: dict[str, SliderRow] = {}
        for group in ("Light", "Color", "Effects"):
            box = QGroupBox(self.tr(group))
            bl = QVBoxLayout(box)
            for key, label, g, lo, hi in photo.ADJUSTMENTS:
                if g != group:
                    continue
                fmt = (lambda x: f"{x / 100:+.2f} EV") if key == "exposure" else None
                row = SliderRow(self.tr(label), lo, hi, 0, fmt=fmt)
                row.value_changed.connect(lambda val, k=key: self._slider(k, val))
                row.committed.connect(self._push)
                bl.addWidget(row)
                self.rows[key] = row
            v.addWidget(box)
        # crop & rotate
        box = QGroupBox(self.tr("Crop and rotate"))
        f = QFormLayout(box)
        self.crop_btn = QPushButton(self.tr("Crop..."))
        self.crop_btn.setCheckable(True)
        self.crop_btn.toggled.connect(self._crop_mode)
        self.ratio = QComboBox()
        for label, _r in CROP_RATIOS:
            self.ratio.addItem(self.tr(label))
        self.ratio.currentIndexChanged.connect(self._ratio_changed)
        crop_row = QHBoxLayout()
        crop_row.addWidget(self.crop_btn)
        crop_row.addWidget(self.ratio, 1)
        clear = QPushButton(self.tr("Remove crop"))
        clear.clicked.connect(self._clear_crop)
        crop_row.addWidget(clear)
        f.addRow(crop_row)
        self.straighten = SliderRow(self.tr("Straighten"), -45, 45, 0, step=0.1,
                                    fmt=lambda x: f"{x:+.1f}°")
        self.straighten.value_changed.connect(lambda x: self._set("straighten", x))
        self.straighten.committed.connect(self._push)
        f.addRow(self.straighten)
        rot = QHBoxLayout()
        for text, fn in ((self.tr("⟲ Left"), lambda: self._rotate(-90)),
                         (self.tr("⟳ Right"), lambda: self._rotate(90)),
                         (self.tr("⇋ Mirror"), lambda: self._toggle("flip_h")),
                         (self.tr("⇵ Flip"), lambda: self._toggle("flip_v"))):
            b = QPushButton(text)
            b.clicked.connect(fn)
            rot.addWidget(b)
        f.addRow(rot)
        v.addWidget(box)
        # size
        box = QGroupBox(self.tr("Size and AI upscale"))
        f = QFormLayout(box)
        self.factor = QComboBox()
        self.factor.currentIndexChanged.connect(self._size_changed)
        f.addRow(self.tr("AI upscale"), self.factor)
        self.model = QComboBox()
        for key, m in ai.MODELS.items():
            if m.images and key != "fast":
                self.model.addItem(self.tr(m.label.replace(" and real video", "")), key)
        self.model.currentIndexChanged.connect(self._size_changed)
        f.addRow(self.tr("Model"), self.model)
        self.denoise = QComboBox()
        for key, label in ai.DENOISE_LABELS.items():
            self.denoise.addItem(self.tr(label), key)
        self.denoise.currentIndexChanged.connect(self._size_changed)
        self.denoise_label = QLabel(self.tr("Clean-up"))
        f.addRow(self.denoise_label, self.denoise)
        self.resize_box = QComboBox()
        for px, label in ((0, "Keep size"), (7680, "7680 px (8K)"), (3840, "3840 px (4K)"),
                          (2560, "2560 px"), (1920, "1920 px"), (1280, "1280 px"),
                          (1080, "1080 px"), (800, "800 px")):
            self.resize_box.addItem(self.tr(label), px)
        self.resize_box.currentIndexChanged.connect(self._size_changed)
        f.addRow(self.tr("Longest side"), self.resize_box)
        note = QLabel(self.tr("AI upscaling rebuilds detail (not just bigger pixels). It runs "
                              "when you save, on your GPU, in seconds to a few minutes."))
        note.setWordWrap(True)
        note.setEnabled(False)
        f.addRow(note)
        v.addWidget(box)
        # save
        box = QGroupBox(self.tr("Save"))
        f = QFormLayout(box)
        self.fmt = QComboBox()
        orig = photo.format_for(self.path)
        self.fmt.addItem(self.tr("Same as original ({0})").format(orig.upper()), "")
        for key in photo.SAVE_FORMATS:
            self.fmt.addItem(key.upper(), key)
        self.fmt.currentIndexChanged.connect(self._update_info)
        f.addRow(self.tr("Format"), self.fmt)
        self.quality = SliderRow(self.tr("Quality"), 50, 100, 92, fmt=lambda x: f"{x:.0f}")
        f.addRow(self.quality)
        self.keep_meta = QCheckBox(self.tr("Keep camera info (EXIF)"))
        self.keep_meta.setChecked(True)
        f.addRow(self.keep_meta)
        row = QHBoxLayout()
        save = QPushButton(self.tr("Save copy"))
        save.setToolTip(self.tr("Saves next to the original as \"name (edited)\" (Ctrl+S)"))
        save.setDefault(True)
        save.clicked.connect(self.save_copy)
        save_as = QPushButton(self.tr("Save as..."))
        save_as.clicked.connect(self.save_as)
        row.addWidget(save)
        row.addWidget(save_as)
        f.addRow(row)
        v.addWidget(box)
        v.addStretch(1)
        self._fill_factors()
        self._sync_denoise()

    def _filter_thumbs(self):
        from PIL import Image
        small = self.base.copy()
        small.thumbnail((96, 96), Image.Resampling.LANCZOS)
        out = {}
        for name, values in photo.FILTERS.items():
            e = photo.PhotoEdit(**values)
            out[name] = to_qimage(photo.render(small, e, small.width / self.full_size[0]))
        return out

    def _got_thumbs(self, res) -> None:
        if isinstance(res, Exception):
            return
        from PySide6.QtGui import QIcon, QPixmap
        from PySide6.QtCore import QSize
        for name, img in res.items():
            b = self.filter_buttons[name]
            b.setIcon(QIcon(QPixmap.fromImage(img)))
            b.setIconSize(QSize(72, 72))

    # ================================================================ rendering
    def _render(self) -> None:
        """Render the preview on a thread; if edits arrive meanwhile, render once more."""
        if self.base is None:
            return
        if self._busy:
            self._again = True
            return
        self._busy = True
        e = copy.deepcopy(self.edit)
        crop_mode = self.canvas.crop_mode
        if crop_mode:
            e.crop = None                 # show the whole picture with the crop box on top
        base, scale = self.base, self.scale

        def work():
            return to_qimage(photo.render(base, e, scale))

        def done(img) -> None:
            self._busy = False
            if isinstance(img, Exception):
                self.canvas.message = str(img)
            else:
                self.canvas.set_image(img)
            if self._again:
                self._again = False
                self._render()
        run_in_thread(work, done)
        self._update_info()

    def _show_original(self, on: bool) -> None:
        if on:
            self._shown = self.canvas.image
            self.canvas.set_image(self.original_q)
        elif getattr(self, "_shown", None) is not None:
            self.canvas.set_image(self._shown)

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Backslash and not e.isAutoRepeat():
            self._show_original(True)
        else:
            super().keyPressEvent(e)

    def keyReleaseEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Backslash and not e.isAutoRepeat():
            self._show_original(False)
        else:
            super().keyReleaseEvent(e)

    def _update_info(self) -> None:
        if not self.full_size[0]:
            return
        w, h = photo.output_size(*self.full_size, self.edit)
        text = self.tr("{0} x {1} px  →  {2} x {3} px").format(*self.full_size, w, h)
        if self.edit.upscale:
            text += self.tr("  (AI {0}x)").format(self.edit.upscale)
        self.info.setText(text)

    # ================================================================ edits
    def _set(self, key: str, value) -> None:
        if self._loading:
            return
        setattr(self.edit, key, value)
        self._saved = False
        self._render()

    def _slider(self, key: str, value: float) -> None:
        self._set(key, int(round(value)))
        if key == "saturation" and self.edit.sepia:
            self.edit.sepia = 0

    def apply_filter(self, name: str) -> None:
        values = photo.FILTERS[name]
        keys = [a[0] for a in photo.ADJUSTMENTS] + ["sepia"]
        for k in keys:
            setattr(self.edit, k, int(values.get(k, 0)))
        self._load_widgets()
        self._saved = False
        self._render()
        self._push()

    def _rotate(self, delta: int) -> None:
        self.edit.rotate = (self.edit.rotate + delta) % 360
        self.edit.crop = None                 # the old crop box no longer fits
        self._fill_factors()
        self._render()
        self._push()

    def _toggle(self, key: str) -> None:
        setattr(self.edit, key, not getattr(self.edit, key))
        self._render()
        self._push()

    def _crop_mode(self, on: bool) -> None:
        self.canvas.crop_mode = on
        self.crop_btn.setText(self.tr("Done cropping") if on else self.tr("Crop..."))
        if on:
            self.canvas.crop = self.edit.crop or (0.0, 0.0, 1.0, 1.0)
            self._ratio_changed()
        else:
            c = self.canvas.crop
            self.edit.crop = None if c == (0.0, 0.0, 1.0, 1.0) else c
            self._fill_factors()
            self._push()
        self._render()

    def _ratio_changed(self) -> None:
        r = CROP_RATIOS[self.ratio.currentIndex()][1]
        if r == "orig":
            w, h = photo.output_size(*self.full_size, photo.PhotoEdit(
                rotate=self.edit.rotate, straighten=self.edit.straighten))
            r = w / h
        self.canvas.ratio = r
        if r and self.canvas.crop_mode and self.canvas.image:
            # Fit the largest box with that ratio, centred.
            aspect = self.canvas.image.width() / self.canvas.image.height()
            w, h = 1.0, aspect / r
            if h > 1:
                w, h = r / aspect, 1.0
            self.canvas.crop = ((1 - w) / 2, (1 - h) / 2, w, h)
            self.canvas.update()

    def _crop_dragged(self, crop: tuple) -> None:
        self.edit.crop = crop
        self._update_info()

    def _clear_crop(self) -> None:
        self.edit.crop = None
        self.canvas.crop = (0.0, 0.0, 1.0, 1.0)
        self.crop_btn.setChecked(False)
        self._fill_factors()
        self._render()
        self._push()

    def _fill_factors(self) -> None:
        e = self.edit
        cw, ch = photo.output_size(*self.full_size, photo.PhotoEdit(
            rotate=e.rotate, straighten=e.straighten, crop=e.crop))
        self._loading, was = True, self._loading
        self.factor.clear()
        self.factor.addItem(self.tr("Off"), 0)
        for f in ai.FACTORS:
            why = ai.image_limit_reason(cw, ch, f)
            self.factor.addItem(f"{f}x  →  {cw * f:,} x {ch * f:,} px"
                                + (f"  ({self.tr('too big')})" if why else ""), f)
            if why:
                item = self.factor.model().item(self.factor.count() - 1)
                item.setEnabled(False)
                item.setToolTip(why)
        idx = self.factor.findData(e.upscale)
        if idx < 0 or not self.factor.model().item(idx).isEnabled():
            idx, e.upscale = 0, 0
        self.factor.setCurrentIndex(idx)
        self._loading = was
        self._update_info()

    def _sync_denoise(self) -> None:
        cugan = ai.MODELS[self.model.currentData()].engine == "realcugan"
        self.denoise.setVisible(cugan)
        self.denoise_label.setVisible(cugan)

    def _size_changed(self) -> None:
        if self._loading:
            return
        self.edit.upscale = int(self.factor.currentData() or 0)
        self.edit.upscale_model = self.model.currentData()
        self.edit.upscale_denoise = self.denoise.currentData()
        self.edit.resize_long = int(self.resize_box.currentData() or 0)
        self._sync_denoise()
        self._update_info()
        self._push()

    # ================================================================ history
    def _push(self) -> None:
        if self._loading:
            return
        d = self.edit.to_dict()
        if self._history[-1] != d:
            self._history.append(d)
            self._future.clear()
            self._saved = False
        self._update_buttons()

    def _update_buttons(self) -> None:
        self.undo_btn.setEnabled(len(self._history) > 1)
        self.redo_btn.setEnabled(bool(self._future))

    def _restore(self, d: dict) -> None:
        self.edit = photo.PhotoEdit.from_dict(copy.deepcopy(d))
        self.canvas.crop = self.edit.crop or (0.0, 0.0, 1.0, 1.0)
        self._load_widgets()
        self._fill_factors()
        self._render()
        self._update_buttons()

    def undo(self) -> None:
        if len(self._history) > 1:
            self._future.append(self._history.pop())
            self._restore(self._history[-1])

    def redo(self) -> None:
        if self._future:
            d = self._future.pop()
            self._history.append(d)
            self._restore(d)

    def reset_all(self) -> None:
        self.edit = photo.PhotoEdit()
        self.crop_btn.setChecked(False)
        self.canvas.crop = (0.0, 0.0, 1.0, 1.0)
        self._load_widgets()
        self._fill_factors()
        self._render()
        self._push()

    def _load_widgets(self) -> None:
        self._loading = True
        try:
            for key, row in self.rows.items():
                row.set_value(getattr(self.edit, key))
            self.straighten.set_value(self.edit.straighten)
            self.model.setCurrentIndex(max(0, self.model.findData(self.edit.upscale_model)))
            self.denoise.setCurrentIndex(
                max(0, self.denoise.findData(self.edit.upscale_denoise)))
            self.resize_box.setCurrentIndex(max(0, self.resize_box.findData(self.edit.resize_long)))
        finally:
            self._loading = False
        self._sync_denoise()

    # ================================================================ saving
    def _target(self, path: str | None) -> str:
        from flicker.tools.naming import output_path
        fmt = self.fmt.currentData() or photo.format_for(self.path)
        if path:
            return path
        return str(output_path(self.path, photo.SAVE_FORMATS[fmt][1], None, "edited"))

    def save_copy(self) -> None:
        self._save(None)

    def save_as(self) -> None:
        fmt = self.fmt.currentData() or photo.format_for(self.path)
        start = self._target(None)
        path, _ = QFileDialog.getSaveFileName(
            self, self.tr("Save as"), start,
            self.tr("Images (*.jpg *.png *.webp *.tiff *.avif)"))
        if path:
            if Path(path).resolve() == Path(self.path).resolve():
                QMessageBox.warning(self, self.windowTitle(), self.tr(
                    "Choose a different name: Shutter doesn't overwrite your original."))
                return
            if not Path(path).suffix:
                path += photo.SAVE_FORMATS[fmt][1]
            self._save(path)

    def _save(self, path: str | None) -> None:
        if self.canvas.crop_mode:
            self.crop_btn.setChecked(False)
        e = copy.deepcopy(self.edit)
        out = self._target(path)
        w, h = photo.output_size(*self.full_size, e)
        if photo.format_for(out) == "webp" and max(w, h) > 16383:
            QMessageBox.warning(self, self.windowTitle(), self.tr(
                "WebP can't be bigger than 16,383 px per side; choose PNG, JPG or TIFF."))
            return
        quality = int(self.quality.value())
        keep = self.keep_meta.isChecked()
        src = self.path
        from flicker.tools.framepipe import PipelineJob

        def run(job) -> None:
            original, img = photo.load(src)
            job._set(progress=0.1)
            result = photo.render(img, e, 1.0, job=job)
            job._set(progress=0.85)
            final = photo.save(result, src, out, quality=quality, keep_metadata=keep,
                               original=original)
            job.output = str(final)
            job.message = self.tr("Saved ({0} x {1} px)").format(*result.size)
        self.submit([PipelineJob(self.tr("Save {0}").format(Path(out).name), src, run)])
        self._saved = True
        self.canvas.message = self.tr("Saving to {0} (see the jobs window)").format(Path(out).name)
        self.canvas.update()
        QTimer.singleShot(4000, lambda: (setattr(self.canvas, "message", ""), self.canvas.update()))

    def done(self, r: int) -> None:
        if not self._saved and len(self._history) > 1:
            answer = QMessageBox.question(
                self, self.windowTitle(), self.tr("Close without saving your edits?"),
                QMessageBox.StandardButton.Close | QMessageBox.StandardButton.Cancel)
            if answer != QMessageBox.StandardButton.Close:
                return
        super().done(r)
