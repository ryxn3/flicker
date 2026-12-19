"""Photo info window: edit EXIF fields (title, author, date taken, ...) and remove the
location, for one photo or a batch. Moved here from Flicker's Edit info window."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (QCheckBox, QFormLayout, QLabel, QMessageBox, QTabWidget,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from flicker.tools import exif
from flicker.tools.errors import ToolError
from flicker.toolsui.common import run_in_thread
from flicker.toolsui.tageditor import _Base, _Field
from shutter.branding import app_icon


class PhotoInfoEditor(_Base):
    def __init__(self, files: list[str], parent=None) -> None:
        super().__init__(files, parent)
        self.setWindowIcon(app_icon())
        self.fields = {k: _Field(k, k == "description") for k in exif.EDITABLE}
        form = QFormLayout()
        for k, f in self.fields.items():
            f.widget.setAccessibleName(exif.LABELS[k])
            form.addRow(self.tr(exif.LABELS[k]), f.widget)
        self.fields["date_taken"].widget.setPlaceholderText("YYYY:MM:DD HH:MM:SS")
        self.remove_gps = QCheckBox(self.tr("Remove location (GPS)"))
        self.gps_label = QLabel()
        lossy = [f for f in files if Path(f).suffix.lower() not in exif.LOSSLESS_EXTS
                 and Path(f).suffix.lower() not in (".tif", ".tiff")]
        note = QLabel(self.tr("JPG and PNG are edited without touching the image. Other "
                              "formats are re-saved at high quality.") if lossy else "")
        note.setWordWrap(True)
        page = QWidget()
        pl = QVBoxLayout(page)
        pl.addLayout(form)
        pl.addWidget(self.remove_gps)
        pl.addWidget(self.gps_label)
        pl.addWidget(note)
        pl.addStretch()
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([self.tr("Field"), self.tr("Value")])
        self.tree.setColumnWidth(0, 220)
        tabs = QTabWidget()
        tabs.addTab(page, self.tr("Edit"))
        tabs.addTab(self.tree, self.tr("All metadata (read-only)"))
        lay = QVBoxLayout(self)
        lay.addWidget(tabs, 1)
        lay.addWidget(self.status)
        lay.addWidget(self.buttons)
        self._load()

    def _load(self) -> None:
        self._busy(self.tr("Reading metadata..."))
        run_in_thread(lambda: [exif.read(f) for f in self.files], self._loaded)

    def _loaded(self, result) -> None:
        if isinstance(result, Exception):
            self._error(result)
            self.btn_save.setEnabled(False)
            return
        for k, f in self.fields.items():
            f.set([r["fields"].get(k, "") for r in result])
        with_gps = sum(r["has_gps"] for r in result)
        self.gps_label.setText(self.tr("{0} of {1} photo(s) contain a location.")
                               .format(with_gps, len(result)) if with_gps
                               else self.tr("No location stored."))
        self.remove_gps.setEnabled(bool(with_gps))
        self.tree.clear()
        for section, values in result[0]["sections"].items():
            top = QTreeWidgetItem([section, ""])
            for k, v in values.items():
                top.addChild(QTreeWidgetItem([str(k), str(v)]))
            self.tree.addTopLevelItem(top)
            top.setExpanded(True)
        self.status.setText(getattr(self, "_after_load", "") or (
            self.tr("(showing the first of {0} photos)").format(len(result))
            if len(result) > 1 else ""))
        self._after_load = ""
        self.btn_save.setEnabled(True)

    def _save(self) -> None:
        changes = {k: f.value() for k, f in self.fields.items() if f.changed()}
        gps = self.remove_gps.isChecked()
        if not changes and not gps:
            self.status.setText(self.tr("Nothing changed."))
            return
        self._busy(self.tr("Saving..."))

        def work():
            errors = []
            for f in self.files:
                try:
                    exif.write(f, changes, remove_gps=gps)
                except (ToolError, OSError) as e:
                    errors.append(f"{Path(f).name}: {e}")
            return errors

        def done(errors):
            if isinstance(errors, Exception):
                self._error(errors)
                return
            if errors:
                QMessageBox.warning(self, self.windowTitle(), "\n".join(errors))
            self.remove_gps.setChecked(False)
            self._after_load = self.tr("Saved.")
            self._load()
        run_in_thread(work, done)
