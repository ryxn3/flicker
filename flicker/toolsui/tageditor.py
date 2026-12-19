"""Edit info window: tags, cover art and chapters (audio/video). Photo info (EXIF) is
edited in Shutter (shutter/infoeditor.py).

Batch editing: with several files selected, fields whose values differ start empty with
a "multiple values" hint, and only the fields you actually edit are written.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QMessageBox, QPlainTextEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from flicker.tools import tags
from flicker.tools.errors import ToolError
from flicker.tools.formats import VIDEO, detect_kind
from flicker.tools.naming import human_size
from flicker.toolsui.common import app_icon, run_in_thread
from flicker.util import format_time, parse_time

MULTI = "(multiple values: type to set all)"
MULTILINE = {"comment", "lyrics", "description"}


class _Field:
    """One editable field that remembers whether the user changed it."""

    def __init__(self, key: str, multiline: bool) -> None:
        self.key = key
        self.widget = QPlainTextEdit() if multiline else QLineEdit()
        if multiline:
            self.widget.setFixedHeight(70)
            self.widget.textChanged.connect(self._touch)
        else:
            self.widget.textEdited.connect(self._touch)
        self.touched = False
        self.original = ""

    def _touch(self, *_):
        self.touched = True

    def set(self, values: list[str]) -> None:
        distinct = set(values)
        text = values[0] if len(distinct) == 1 else ""
        self.original = text
        if isinstance(self.widget, QPlainTextEdit):
            self.widget.blockSignals(True)
            self.widget.setPlainText(text)
            self.widget.blockSignals(False)
            self.widget.setPlaceholderText(MULTI if len(distinct) > 1 else "")
        else:
            self.widget.setText(text)
            self.widget.setPlaceholderText(MULTI if len(distinct) > 1 else "")
        self.touched = False

    def value(self) -> str:
        w = self.widget
        return (w.toPlainText() if isinstance(w, QPlainTextEdit) else w.text()).strip()

    def changed(self) -> bool:
        return self.touched and self.value() != self.original


def open_editors(files: list[str], parent=None) -> list[QDialog]:
    """An editor for the audio/video files in the selection (photos go to Shutter)."""
    media = [f for f in files if detect_kind(f) in ("video", "audio")]
    return [MediaTagEditor(media, parent)] if media else []


class _Base(QDialog):
    def __init__(self, files: list[str], parent=None) -> None:
        super().__init__(parent)
        self.files = files
        self.setWindowIcon(app_icon())
        name = Path(files[0]).name if len(files) == 1 else f"{len(files)} files"
        self.setWindowTitle(self.tr("Edit info: {0}").format(name))
        self.resize(620, 640)
        self.status = QLabel()
        self.buttons = QDialogButtonBox()
        self.btn_save = self.buttons.addButton(self.tr("Save"),
                                               QDialogButtonBox.ButtonRole.AcceptRole)
        self.btn_close = self.buttons.addButton(QDialogButtonBox.StandardButton.Close)
        self.btn_save.clicked.connect(self._save)
        self.btn_close.clicked.connect(self.reject)
        self.btn_save.setEnabled(False)

    def _busy(self, text: str) -> None:
        self.status.setText(text)
        self.btn_save.setEnabled(False)

    def _error(self, e: Exception) -> None:
        msg = str(e) if isinstance(e, ToolError) else self.tr("Something went wrong: {0}").format(e)
        self.status.setText("")
        QMessageBox.warning(self, self.windowTitle(), msg)
        self.btn_save.setEnabled(True)


# =========================================================================== audio / video
class MediaTagEditor(_Base):
    def __init__(self, files: list[str], parent=None) -> None:
        super().__init__(files, parent)
        self.all_video = all(detect_kind(f) == VIDEO for f in files)
        keys = tags.VIDEO_FIELDS if self.all_video else tags.AUDIO_FIELDS
        self.fields = {k: _Field(k, k in MULTILINE) for k in keys}
        self.cover_action = None          # None = keep, b"" = remove, bytes = set
        self.chapters_dirty = False
        self.loaded: list[tags.TagSet] = []

        form = QFormLayout()
        for k, f in self.fields.items():
            f.widget.setAccessibleName(tags.LABELS[k])
            form.addRow(self.tr(tags.LABELS[k]), f.widget)

        # ---- cover art
        self.cover = QLabel(self.tr("No cover"))
        self.cover.setFixedSize(150, 150)
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover.setStyleSheet("border: 1px solid palette(mid);")
        self.btn_cover_set = QPushButton(self.tr("Add / replace..."))
        self.btn_cover_rm = QPushButton(self.tr("Remove"))
        self.btn_cover_save = QPushButton(self.tr("Extract..."))
        self.btn_cover_set.clicked.connect(self._pick_cover)
        self.btn_cover_rm.clicked.connect(self._remove_cover)
        self.btn_cover_save.clicked.connect(self._extract_cover)
        cbox = QGroupBox(self.tr("Cover art"))
        cl = QHBoxLayout(cbox)
        cl.addWidget(self.cover)
        cb = QVBoxLayout()
        for b in (self.btn_cover_set, self.btn_cover_rm, self.btn_cover_save):
            cb.addWidget(b)
        cb.addStretch()
        cl.addLayout(cb)
        cl.addStretch()

        tabs = QTabWidget()
        page = QWidget()
        pl = QVBoxLayout(page)
        pl.addLayout(form)
        pl.addWidget(cbox)
        tabs.addTab(page, self.tr("Tags"))

        # ---- chapters (single file only)
        self.chapters = QTableWidget(0, 2)
        self.chapters.setHorizontalHeaderLabels([self.tr("Start"), self.tr("Title")])
        self.chapters.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.chapters.itemChanged.connect(lambda *_: setattr(self, "chapters_dirty", True))
        add = QPushButton(self.tr("Add chapter"))
        rm = QPushButton(self.tr("Remove chapter"))
        add.clicked.connect(self._add_chapter)
        rm.clicked.connect(self._remove_chapter)
        chap_page = QWidget()
        chl = QVBoxLayout(chap_page)
        chl.addWidget(QLabel(self.tr("Times like 1:23 or 1:02:03.5. Each chapter ends where "
                                     "the next one starts.")))
        chl.addWidget(self.chapters)
        row = QHBoxLayout()
        row.addWidget(add)
        row.addWidget(rm)
        row.addStretch()
        chl.addLayout(row)
        self._chap_page = chap_page   # keep it alive even when the tab isn't shown
        if len(files) == 1:
            tabs.addTab(chap_page, self.tr("Chapters"))

        # ---- read-only technical info
        self.info = QLabel(self.tr("Reading..."))
        self.info.setEnabled(False)          # greyed out: these can't be edited
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        ibox = QGroupBox(self.tr("File (read-only)"))
        QVBoxLayout(ibox).addWidget(self.info)

        self.backup = QCheckBox(self.tr("Keep a backup copy of the original file"))
        self.btn_undo = QPushButton(self.tr("Undo last edit"))
        self.btn_undo.clicked.connect(self._undo)
        self.btn_undo.setEnabled(any(tags.can_undo(f) for f in files))
        bottom = QHBoxLayout()
        bottom.addWidget(self.backup)
        bottom.addStretch()
        bottom.addWidget(self.btn_undo)

        lay = QVBoxLayout(self)
        lay.addWidget(tabs, 1)
        lay.addWidget(ibox)
        lay.addLayout(bottom)
        lay.addWidget(self.status)
        lay.addWidget(self.buttons)
        self._load()

    # ------------------------------------------------------------------ load
    def _load(self) -> None:
        self._busy(self.tr("Reading tags..."))

        def work():
            from flicker.tools.probe import probe
            sets = [tags.read(f) for f in self.files]
            info = probe(self.files[0])
            return sets, info
        run_in_thread(work, self._loaded)

    def _loaded(self, result) -> None:
        if isinstance(result, Exception):
            self._error(result)
            self.btn_save.setEnabled(False)
            return
        self.loaded, info = result
        for k, f in self.fields.items():
            f.set([t.fields.get(k, "") for t in self.loaded])
        covers = {t.cover for t in self.loaded}
        self._show_cover(self.loaded[0].cover if len(covers) == 1 else None,
                         multiple=len(covers) > 1)
        can_cover = all(t.supports_cover for t in self.loaded)
        for b in (self.btn_cover_set, self.btn_cover_rm):
            b.setEnabled(can_cover)
        if not can_cover:
            self.btn_cover_set.setToolTip(self.tr("This file type can't store cover art."))
        self.chapters.blockSignals(True)
        self.chapters.setRowCount(0)
        for c in self.loaded[0].chapters:
            self._add_chapter(c.start, c.title)
        self.chapters.blockSignals(False)
        self.chapters_dirty = False
        self.duration = info.duration
        parts = [f"Format: {info.format_name}", f"Duration: {format_time(info.duration)}",
                 f"Size: {human_size(info.size)}"]
        if info.bit_rate:
            parts.append(f"Bitrate: {info.bit_rate // 1000} kbps")
        for v in info.video[:1]:
            parts.append(f"Video: {v.codec} {v.width}x{v.height} {v.fps:.3g} fps")
        for a in info.audio[:1]:
            parts.append(f"Audio: {a.codec} {a.sample_rate} Hz, {a.channels} ch")
        if len(self.files) > 1:
            parts.insert(0, f"(showing the first of {len(self.files)} files)")
        self.info.setText("\n".join(parts))
        self.status.setText(getattr(self, "_after_load", ""))
        self._after_load = ""
        self.btn_save.setEnabled(True)

    # ------------------------------------------------------------------ cover
    def _show_cover(self, data: bytes | None, multiple: bool = False) -> None:
        pm = QPixmap()
        if data and pm.loadFromData(data):
            self.cover.setPixmap(pm.scaled(146, 146, Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation))
        else:
            self.cover.setPixmap(QPixmap())
            self.cover.setText(self.tr("Different covers") if multiple else self.tr("No cover"))
        self.btn_cover_save.setEnabled(bool(data))
        self._cover_data = data

    def _pick_cover(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Choose cover art"), "",
                                              "Images (*.jpg *.jpeg *.png *.webp *.bmp)")
        if not path:
            return
        data = Path(path).read_bytes()
        if Path(path).suffix.lower() not in (".jpg", ".jpeg", ".png"):
            # Tag formats only accept JPEG/PNG covers: convert other formats once here.
            import io
            from PIL import Image
            buf = io.BytesIO()
            Image.open(io.BytesIO(data)).convert("RGB").save(buf, "JPEG", quality=92)
            data = buf.getvalue()
        self.cover_action = data
        self._show_cover(data)

    def _remove_cover(self) -> None:
        self.cover_action = b""
        self._show_cover(None)

    def _extract_cover(self) -> None:
        data = getattr(self, "_cover_data", None)
        if not data:
            return
        ext = ".png" if data[:4] == b"\x89PNG" else ".jpg"
        default = str(Path(self.files[0]).with_name(Path(self.files[0]).stem + " cover" + ext))
        path, _ = QFileDialog.getSaveFileName(self, self.tr("Save cover art"), default)
        if path:
            Path(path).write_bytes(data)

    # ------------------------------------------------------------------ chapters
    def _add_chapter(self, start: float | None = None, title: str = "") -> None:
        if start is None or isinstance(start, bool):
            start = 0.0
            if self.chapters.rowCount():
                try:
                    start = parse_time(self.chapters.item(self.chapters.rowCount() - 1, 0)
                                       .text()) + 60
                except (ValueError, AttributeError):
                    start = 0.0
            title = f"Chapter {self.chapters.rowCount() + 1}"
            self.chapters_dirty = True
        r = self.chapters.rowCount()
        self.chapters.insertRow(r)
        self.chapters.setItem(r, 0, QTableWidgetItem(_fmt_precise(start)))
        self.chapters.setItem(r, 1, QTableWidgetItem(title))

    def _remove_chapter(self) -> None:
        rows = sorted({i.row() for i in self.chapters.selectedItems()}, reverse=True)
        for r in rows:
            self.chapters.removeRow(r)
        if rows:
            self.chapters_dirty = True

    def _chapter_list(self) -> list[tags.Chapter]:
        rows = []
        for r in range(self.chapters.rowCount()):
            start = parse_time(self.chapters.item(r, 0).text())
            title = self.chapters.item(r, 1).text() if self.chapters.item(r, 1) else ""
            rows.append((start, title))
        rows.sort()
        end_of_file = getattr(self, "duration", 0) or (rows[-1][0] + 1 if rows else 0)
        return [tags.Chapter(s, rows[i + 1][0] if i + 1 < len(rows) else end_of_file, t)
                for i, (s, t) in enumerate(rows)]

    # ------------------------------------------------------------------ save
    def _save(self) -> None:
        changes = {k: f.value() for k, f in self.fields.items() if f.changed()}
        cover = tags._KEEP if self.cover_action is None else (self.cover_action or None)
        try:
            chapters = self._chapter_list() if self.chapters_dirty else None
        except ValueError as e:
            self._error(ToolError(str(e)))
            return
        if not changes and cover is tags._KEEP and chapters is None:
            self.status.setText(self.tr("Nothing changed."))
            return
        backup = self.backup.isChecked()
        self._busy(self.tr("Saving..."))

        def work():
            errors = []
            for f in self.files:
                try:
                    tags.write(f, changes, cover=cover, chapters=chapters, backup=backup)
                except ToolError as e:
                    errors.append(f"{Path(f).name}: {e}")
            return errors
        run_in_thread(work, self._saved)

    def _saved(self, errors) -> None:
        if isinstance(errors, Exception):
            self._error(errors)
            return
        self.btn_undo.setEnabled(True)
        if errors:
            QMessageBox.warning(self, self.windowTitle(), "\n".join(errors))
        self.cover_action = None
        self._after_load = self.tr("Saved (no re-encoding).")
        self._load()

    def _undo(self) -> None:
        self._busy(self.tr("Undoing..."))

        def work():
            for f in self.files:
                if tags.can_undo(f):
                    tags.undo(f)
        run_in_thread(work, lambda r: self._error(r) if isinstance(r, Exception)
                      else (self.btn_undo.setEnabled(False), self._load()))


def _fmt_precise(seconds: float) -> str:
    base = format_time(seconds)
    frac = seconds - int(seconds)
    return f"{base}.{int(round(frac * 1000)):03d}" if frac > 0.0005 else base
