"""Right-click "Upscale (AI)..." and "Motion blur..." dialogs (any number of files)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QLabel, QVBoxLayout)

from flicker.tools import ai
from flicker.tools.formats import IMAGE, detect_kind
from flicker.toolsui.common import app_icon
from flicker.toolsui.sliders import SliderRow


def media_size(path: str) -> tuple[int, int, str]:
    """(width, height, kind) of an image or video; (0, 0, kind) if unreadable."""
    kind = detect_kind(path)
    try:
        if kind == IMAGE:
            from PIL import Image
            from flicker.tools.images import _open
            img = _open(path)
            w, h = img.size
            if (img.getexif() or {}).get(0x0112) in (5, 6, 7, 8):
                w, h = h, w
            return w, h, kind
        if kind == "video":
            from flicker.tools.probe import probe
            info = probe(path)
            if info.video:
                v = info.video[0]
                rot = abs(int(v.rotation or 0)) % 180 == 90
                return (v.height, v.width, kind) if rot else (v.width, v.height, kind)
    except Exception:       # unreadable files are reported by the job itself
        pass
    return 0, 0, kind


def _note(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setEnabled(False)
    return lab


class UpscaleDialog(QDialog):
    def __init__(self, files: list[str], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Upscale with AI"))
        self.setWindowIcon(app_icon())
        self.resize(520, 340)
        self.files = [f for f in files if detect_kind(f) in (IMAGE, "video")]
        sizes = [media_size(f) for f in self.files[:30]]
        self.has_video = any(k == "video" for _w, _h, k in sizes)
        lay = QVBoxLayout(self)
        names = ", ".join(Path(f).name for f in self.files[:3])
        more = len(self.files) - 3
        lay.addWidget(QLabel(names + (self.tr(" and {0} more").format(more) if more > 0 else "")))
        lay.addWidget(_note(self.tr(
            "AI upscaling makes pictures and videos bigger and sharper: it rebuilds detail "
            "and removes blur, noise and compression blocks. It runs on your GPU; nothing is "
            "uploaded.")))
        form = QFormLayout()
        self.factor = QComboBox()
        first = next(((w, h) for w, h, _k in sizes if w), None)
        for f in ai.FACTORS:
            too_big = [k for w, h, k in sizes if w and (
                ai.video_limit_reason(w, h, f) if k == "video" else ai.image_limit_reason(w, h, f))]
            label = f"{f}x"
            if first:
                label += f"  →  {first[0] * f:,} x {first[1] * f:,}"
            if too_big:
                label += self.tr("  (too big for {0} file(s))").format(len(too_big))
            self.factor.addItem(label, f)
            if too_big and len(too_big) == len([s for s in sizes if s[0]]):
                self.factor.model().item(self.factor.count() - 1).setEnabled(False)
        self.factor.setCurrentIndex(self.factor.findData(4) if self.factor.model().item(2).isEnabled()
                                    else 0)
        form.addRow(self.tr("Make it"), self.factor)
        self.model = QComboBox()
        for key, m in ai.MODELS.items():
            if m.images or self.has_video:
                self.model.addItem(self.tr(m.label), key)
        self.model.currentIndexChanged.connect(self._help)
        form.addRow(self.tr("Model"), self.model)
        self.denoise = QComboBox()
        for key, label in ai.DENOISE_LABELS.items():
            self.denoise.addItem(self.tr(label), key)
        self.denoise_label = QLabel(self.tr("Clean-up"))
        form.addRow(self.denoise_label, self.denoise)
        self._size_ok = [self.factor.model().item(i).isEnabled()
                         for i in range(self.factor.count())]
        self.fmt = QComboBox()
        self.fmt.addItem(self.tr("Same as original"), "")
        self.fmt.addItem("PNG (lossless)", "png")
        self.fmt.addItem("JPG", "jpg")
        self.fmt.addItem("TIFF", "tiff")
        if any(k == IMAGE for _w, _h, k in sizes):
            form.addRow(self.tr("Save images as"), self.fmt)
        lay.addLayout(form)
        self.help = _note("")
        lay.addWidget(self.help)
        if self.has_video:
            lay.addWidget(_note(self.tr(
                "Videos: every frame is upscaled, so this takes a while (minutes for a short "
                "clip, hours for a film with the Photos model). The result is saved as HEVC "
                "with the original audio. Files bigger than 8K are skipped.")))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.addButton(self.tr("Upscale"), QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addStretch(1)
        lay.addWidget(buttons)
        self._help()

    def _help(self) -> None:
        m = ai.MODELS[self.model.currentData()]
        self.help.setText(m.help)
        cugan = m.engine == "realcugan"
        self.denoise.setVisible(cugan)
        self.denoise_label.setVisible(cugan)
        # Factors this model can't do (Anime4K: up to 4x) are greyed out too.
        for i in range(self.factor.count()):
            ok = self._size_ok[i] and int(self.factor.itemData(i)) <= m.max_factor
            self.factor.model().item(i).setEnabled(ok)
        if not self.factor.model().item(self.factor.currentIndex()).isEnabled():
            ok = [i for i in range(self.factor.count()) if self.factor.model().item(i).isEnabled()]
            if ok:
                self.factor.setCurrentIndex(ok[-1])

    def values(self) -> dict:
        return {"factor": int(self.factor.currentData()), "model": self.model.currentData(),
                "image_format": self.fmt.currentData(), "denoise": self.denoise.currentData()}


class MotionBlurDialog(QDialog):
    def __init__(self, files: list[str], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Motion blur"))
        self.setWindowIcon(app_icon())
        self.resize(520, 320)
        self.files = [f for f in files if detect_kind(f) == "video"]
        lay = QVBoxLayout(self)
        lay.addWidget(_note(self.tr(
            "Rendered motion blur: AI makes in-between frames (RIFE, on your GPU) and blends "
            "them like a camera shutter, so fast motion gets real, smooth trails. For more "
            "control (preview, cuts, colour), open the file in the Video Editor.")))
        form = QFormLayout()
        self.shutter = SliderRow(self.tr("Shutter"), 45, 360, 180, step=15,
                                 fmt=lambda x: f"{x:.0f}°")
        form.addRow(self.shutter)
        self.quality = QComboBox()
        for k, label in ((4, "Fast (4 in-between frames)"), (8, "Good (8)"), (16, "Best (16)"),
                         (32, "Extreme (32, slow)")):
            self.quality.addItem(self.tr(label), k)
        self.quality.setCurrentIndex(1)
        form.addRow(self.tr("Smoothness"), self.quality)
        self.fps = QComboBox()
        for fps in (0, 60, 50, 30, 25, 24):
            self.fps.addItem(self.tr("Same as source") if fps == 0 else f"{fps} fps", fps)
        form.addRow(self.tr("Output frame rate"), self.fps)
        lay.addLayout(form)
        self.cinematic = QCheckBox(self.tr("Cinematic preset (30 fps, 360°): great for 60+ fps "
                                           "gameplay"))
        self.cinematic.toggled.connect(self._cinematic)
        lay.addWidget(self.cinematic)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.addButton(self.tr("Render"), QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addStretch(1)
        lay.addWidget(buttons)

    def _cinematic(self, on: bool) -> None:
        if on:
            self.shutter.set_value(360, quiet=False)
            self.fps.setCurrentIndex(self.fps.findData(30))

    def values(self) -> dict:
        return {"shutter": self.shutter.value(), "quality": int(self.quality.currentData()),
                "out_fps": float(self.fps.currentData())}
