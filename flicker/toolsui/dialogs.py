"""Convert-with-options, compress and media info dialogs."""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox,
                               QHBoxLayout, QInputDialog, QLabel, QLineEdit, QPlainTextEdit,
                               QPushButton, QRadioButton, QSlider, QSpinBox, QVBoxLayout,
                               QWidget)

from flicker.paths import config_dir
from flicker.tools.formats import AUDIO, IMAGE, VIDEO, detect_kind, targets_for
from flicker.tools.naming import human_size
from flicker.tools.plan import QUALITIES, ConvertOptions
from flicker.toolsui.common import app_icon, run_in_thread
from flicker.util import format_time

_STATE = "tools.json"


def load_state() -> dict:
    try:
        return json.loads((config_dir() / _STATE).read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(key: str, value) -> None:
    state = load_state()
    state[key] = value
    try:
        (config_dir() / _STATE).write_text(json.dumps(state, indent=2), "utf-8")
    except OSError:
        pass


def _kinds(files: list[str]) -> set[str]:
    return {k for k in (detect_kind(f) for f in files) if k}


class OutputPicker(QGroupBox):
    """Next to original / chosen folder / replace original (Recycle Bin)."""

    def __init__(self, allow_replace: bool = True, parent=None) -> None:
        super().__init__(self.tr("Save to"), parent)
        self.next_to = QRadioButton(self.tr("Next to the original  (name (converted).ext)"))
        self.folder = QRadioButton(self.tr("Folder:"))
        self.replace = QRadioButton(self.tr("Replace the original (it goes to the Recycle Bin)"))
        self.path = QLineEdit()
        browse = QPushButton(self.tr("Browse..."))
        browse.clicked.connect(self._browse)
        self.next_to.setChecked(True)
        row = QHBoxLayout()
        row.addWidget(self.folder)
        row.addWidget(self.path, 1)
        row.addWidget(browse)
        lay = QVBoxLayout(self)
        lay.addWidget(self.next_to)
        lay.addLayout(row)
        if allow_replace:
            lay.addWidget(self.replace)
        else:
            self.replace.hide()

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, self.tr("Output folder"), self.path.text())
        if d:
            self.path.setText(d)
            self.folder.setChecked(True)

    def out_dir(self) -> str | None:
        return self.path.text() if self.folder.isChecked() and self.path.text() else None

    def state(self) -> dict:
        mode = "folder" if self.folder.isChecked() else "next"  # never remember "replace"
        return {"mode": mode, "path": self.path.text()}

    def restore(self, s: dict) -> None:
        self.path.setText(s.get("path", ""))
        if s.get("mode") == "folder" and s.get("path"):
            self.folder.setChecked(True)


def _combo(items: list[tuple[str, object]]) -> QComboBox:
    c = QComboBox()
    for label, data in items:
        c.addItem(label, data)
    return c


def _select(combo: QComboBox, data) -> None:
    i = combo.findData(data)
    if i >= 0:
        combo.setCurrentIndex(i)


class ConvertDialog(QDialog):
    """Pick format + quality, with an advanced section; remembers the last settings."""

    def __init__(self, files: list[str], parent=None) -> None:
        super().__init__(parent)
        self.files = files
        self.setWindowTitle(self.tr("Convert {0} file(s)").format(len(files)))
        self.setWindowIcon(app_icon())
        kinds = _kinds(files)
        self.kinds = kinds

        targets = []
        for k in (VIDEO, AUDIO, IMAGE):
            if k in kinds:
                for t in targets_for(k):
                    # Mixed selections: offer only targets every selected kind can become.
                    if all(t.key in {x.key for x in targets_for(o)} for o in kinds):
                        if t.key not in [x.key for x in targets]:
                            targets.append(t)
        self.format = _combo([(t.label, t.key) for t in targets])

        self.quality = QSlider(Qt.Orientation.Horizontal)
        self.quality.setRange(0, 2)
        self.quality.setPageStep(1)
        self.quality.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.quality.setAccessibleName(self.tr("Quality"))
        self.q_label = QLabel()
        self.quality.valueChanged.connect(self._quality_text)
        qrow = QHBoxLayout()
        qrow.addWidget(QLabel(self.tr("Smallest")))
        qrow.addWidget(self.quality, 1)
        qrow.addWidget(QLabel(self.tr("Best")))

        # ---- advanced
        self.adv = QGroupBox(self.tr("Advanced"))
        self.adv.setCheckable(True)
        self.adv.setChecked(False)
        self.vcodec = _combo([(self.tr("Automatic"), None), ("H.264", "h264"),
                              ("H.265 / HEVC", "hevc"), ("AV1", "av1"), ("VP9", "vp9")])
        self.crf = QSpinBox()
        self.crf.setRange(0, 63)
        self.crf.setSpecialValueText(self.tr("Automatic"))
        self.vbitrate = QLineEdit()
        self.vbitrate.setPlaceholderText(self.tr("e.g. 4M (overrides quality)"))
        self.height = _combo([(self.tr("Original"), None)] +
                             [(f"{h}p", h) for h in (2160, 1440, 1080, 720, 480, 360)])
        self.fps = _combo([(self.tr("Original"), None)] +
                          [(str(f), float(f)) for f in (24, 25, 30, 50, 60)])
        self.abitrate = _combo([(self.tr("Automatic"), None)] +
                               [(f"{b} kbps", f"{b}k") for b in (64, 96, 128, 160, 192, 256, 320)])
        self.rate = _combo([(self.tr("Original"), None), ("44.1 kHz", 44100), ("48 kHz", 48000)])
        self.img_q = QSpinBox()
        self.img_q.setRange(0, 100)
        self.img_q.setSpecialValueText(self.tr("Automatic"))
        self.hw = QCheckBox(self.tr("Use hardware (GPU) encoding when available"))
        self.hw.setChecked(True)
        self.reencode = QCheckBox(self.tr("Always re-encode (don't just copy streams)"))
        form = QFormLayout(self.adv)
        if VIDEO in kinds:
            form.addRow(self.tr("Video codec"), self.vcodec)
            form.addRow(self.tr("Quality (CRF)"), self.crf)
            form.addRow(self.tr("Video bitrate"), self.vbitrate)
            form.addRow(self.tr("Resolution"), self.height)
            form.addRow(self.tr("Frame rate"), self.fps)
        if kinds & {VIDEO, AUDIO}:
            form.addRow(self.tr("Audio bitrate"), self.abitrate)
            form.addRow(self.tr("Sample rate"), self.rate)
        if IMAGE in kinds:
            form.addRow(self.tr("Image quality"), self.img_q)
        if VIDEO in kinds:
            form.addRow(self.hw)
        if kinds & {VIDEO, AUDIO}:
            form.addRow(self.reencode)

        self.output = OutputPicker()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.ok = buttons.addButton(self.tr("Convert"), QDialogButtonBox.ButtonRole.AcceptRole)
        save = buttons.addButton(self.tr("Save as preset..."),
                                 QDialogButtonBox.ButtonRole.ActionRole)
        save.clicked.connect(self._save_preset)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.ok.setEnabled(bool(targets))

        lay = QVBoxLayout(self)
        top = QFormLayout()
        top.addRow(self.tr("Convert to"), self.format)
        top.addRow(self.tr("Quality"), qrow)
        top.addRow("", self.q_label)
        lay.addLayout(top)
        lay.addWidget(self.adv)
        lay.addWidget(self.output)
        lay.addWidget(buttons)
        self._restore()
        self._quality_text(self.quality.value())

    def _quality_text(self, v: int) -> None:
        self.q_label.setText([self.tr("Smallest file, lower quality"),
                              self.tr("Balanced (recommended)"),
                              self.tr("Best quality, larger file")][v])

    def options(self) -> ConvertOptions:
        o = ConvertOptions(quality=QUALITIES[self.quality.value()],
                           out_dir=self.output.out_dir(),
                           replace=self.output.replace.isChecked())
        if self.adv.isChecked():
            o = dataclasses.replace(
                o, video_codec=self.vcodec.currentData(), crf=self.crf.value() or None,
                video_bitrate=self.vbitrate.text().strip() or None,
                height=self.height.currentData(), fps=self.fps.currentData(),
                audio_bitrate=self.abitrate.currentData(), sample_rate=self.rate.currentData(),
                image_quality=self.img_q.value() or None, hw=self.hw.isChecked(),
                force_reencode=self.reencode.isChecked())
        return o

    def target(self) -> str:
        return self.format.currentData()

    def _remember(self) -> None:
        o = dataclasses.asdict(self.options())
        o.pop("replace", None)
        o.pop("out_dir", None)
        save_state("convert_dialog", {"to": self.target(), "options": o,
                                      "advanced": self.adv.isChecked(),
                                      "output": self.output.state()})

    def _restore(self) -> None:
        s = load_state().get("convert_dialog", {})
        _select(self.format, s.get("to"))
        o = s.get("options", {})
        self.quality.setValue(QUALITIES.index(o.get("quality", "balanced")))
        self.adv.setChecked(bool(s.get("advanced")))
        _select(self.vcodec, o.get("video_codec"))
        self.crf.setValue(o.get("crf") or 0)
        self.vbitrate.setText(o.get("video_bitrate") or "")
        _select(self.height, o.get("height"))
        _select(self.fps, o.get("fps"))
        _select(self.abitrate, o.get("audio_bitrate"))
        _select(self.rate, o.get("sample_rate"))
        self.img_q.setValue(o.get("image_quality") or 0)
        self.hw.setChecked(o.get("hw", True))
        self.reencode.setChecked(o.get("force_reencode", False))
        self.output.restore(s.get("output", {}))

    def accept(self) -> None:
        self._remember()
        super().accept()

    def _save_preset(self) -> None:
        name, ok = QInputDialog.getText(self, self.tr("Save preset"), self.tr(
            "Preset name (it will appear in the right-click \"Convert to\" menu):"),
            text=f"{self.format.currentText()} ({QUALITIES[self.quality.value()]})")
        if not ok or not name.strip():
            return
        o = dataclasses.asdict(self.options())
        o.pop("replace", None)
        from flicker.toolsui.presets import add_preset
        add_preset(name.strip(), self.target(), sorted(self.kinds), o)


SIZE_PRESETS = [("8 MB", 8), ("10 MB  (Discord)", 10), ("25 MB  (email)", 25), ("50 MB", 50)]


class CompressDialog(QDialog):
    def __init__(self, files: list[str], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Compress {0} file(s)").format(len(files)))
        self.setWindowIcon(app_icon())
        total = sum(Path(f).stat().st_size for f in files if Path(f).is_file())
        info = QLabel(self.tr("Current size: {0}. Pick the size each file should fit in:")
                      .format(human_size(total)))
        self.group = QButtonGroup(self)
        lay = QVBoxLayout(self)
        lay.addWidget(info)
        for i, (label, mb) in enumerate(SIZE_PRESETS):
            r = QRadioButton(label)
            r.setProperty("mb", mb)
            self.group.addButton(r, i)
            lay.addWidget(r)
        custom_row = QHBoxLayout()
        self.custom = QRadioButton(self.tr("Custom:"))
        self.group.addButton(self.custom, len(SIZE_PRESETS))
        self.custom_mb = QDoubleSpinBox()
        self.custom_mb.setRange(0.5, 100000)
        self.custom_mb.setSuffix(" MB")
        self.custom_mb.setValue(load_state().get("compress_custom", 15))
        self.custom_mb.valueChanged.connect(lambda: self.custom.setChecked(True))
        custom_row.addWidget(self.custom)
        custom_row.addWidget(self.custom_mb)
        custom_row.addStretch()
        lay.addLayout(custom_row)
        self.output = OutputPicker(allow_replace=False)
        lay.addWidget(self.output)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.addButton(self.tr("Compress"), QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        last = load_state().get("compress_choice", 1)
        (self.group.button(last) or self.group.button(1)).setChecked(True)

    def target_bytes(self) -> int:
        b = self.group.checkedButton()
        mb = self.custom_mb.value() if b is self.custom else b.property("mb")
        return int(mb * 1_000_000)

    def accept(self) -> None:
        save_state("compress_choice", self.group.checkedId())
        save_state("compress_custom", self.custom_mb.value())
        super().accept()


class MediaInfoDialog(QDialog):
    """Read-only media info; probing runs off the UI thread."""

    def __init__(self, path: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Media info: {0}").format(Path(path).name))
        self.setWindowIcon(app_icon())
        self.resize(560, 460)
        self.text = QPlainTextEdit(self.tr("Reading..."))
        self.text.setReadOnly(True)
        copy = QPushButton(self.tr("Copy"))
        copy.clicked.connect(lambda: (self.text.selectAll(), self.text.copy()))
        lay = QVBoxLayout(self)
        lay.addWidget(self.text)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(copy)
        lay.addLayout(row)
        if detect_kind(path) == IMAGE:
            run_in_thread(lambda: _image_info(path), self._show)
        else:
            from flicker.tools.probe import probe
            run_in_thread(lambda: _media_text(probe(path)), self._show)

    def _show(self, result) -> None:
        self.text.setPlainText(str(result) if isinstance(result, Exception) else result)


def _media_text(info) -> str:
    lines = [f"File: {info.path}", f"Format: {info.format_name}",
             f"Duration: {format_time(info.duration)}", f"Size: {human_size(info.size)}"]
    if info.bit_rate:
        lines.append(f"Overall bitrate: {info.bit_rate // 1000} kbps")
    for s in info.streams:
        lines.append("")
        lines.append(f"Stream #{s.index}: {s.type}{' (cover art)' if s.is_cover else ''}")
        lines.append(f"  Codec: {s.codec}")
        if s.type == "video" and not s.is_cover:
            lines += [f"  Resolution: {s.width} x {s.height}", f"  Frame rate: {s.fps:.3f}",
                      f"  Pixel format: {s.pix_fmt}"]
        if s.type == "audio":
            lines += [f"  Channels: {s.channels}", f"  Sample rate: {s.sample_rate} Hz"]
        if s.bit_rate:
            lines.append(f"  Bitrate: {s.bit_rate // 1000} kbps")
        if s.language:
            lines.append(f"  Language: {s.language}")
        if s.title:
            lines.append(f"  Title: {s.title}")
    if info.chapters:
        lines += ["", f"Chapters: {info.chapters}"]
    if info.tags:
        lines += ["", "Metadata:"] + [f"  {k}: {v}" for k, v in info.tags.items()]
    return "\n".join(lines)


def _image_info(path: str) -> str:
    from PIL import ExifTags
    from flicker.tools.images import _open
    img = _open(path)
    p = Path(path)
    lines = [f"File: {p}", f"Format: {img.format}", f"Size: {human_size(p.stat().st_size)}",
             f"Dimensions: {img.width} x {img.height}", f"Mode: {img.mode}"]
    if getattr(img, "is_animated", False):
        lines.append(f"Frames: {img.n_frames}")
    exif = img.getexif()
    if exif:
        lines += ["", "EXIF:"]
        for tag, value in exif.items():
            lines.append(f"  {ExifTags.TAGS.get(tag, tag)}: {value}")
        gps = exif.get_ifd(ExifTags.IFD.GPSInfo)
        if gps:
            lines.append("  GPS: " + ", ".join(
                f"{ExifTags.GPSTAGS.get(k, k)}={v}" for k, v in gps.items()))
    return "\n".join(lines)


def ask_number(parent: QWidget | None, title: str, label: str, value: float,
               minimum: float, maximum: float, suffix: str = "") -> float | None:
    dlg = QInputDialog(parent)
    dlg.setWindowTitle(title)
    dlg.setWindowIcon(app_icon())
    dlg.setLabelText(label)
    dlg.setInputMode(QInputDialog.InputMode.DoubleInput)
    dlg.setDoubleRange(minimum, maximum)
    dlg.setDoubleDecimals(1)
    dlg.setDoubleValue(value)
    return dlg.doubleValue() if dlg.exec() else None
