"""Video editor: cut, colour, transform, speed, audio, motion blur, AI upscaling, export.

One clip at a time. The preview plays the source with the colour/crop/rotation filters
applied live (the same FFmpeg filters the export uses), skipping parts you removed.
Motion blur and upscaling only exist once rendered, so their tabs have a
"Render preview" button that renders two seconds from the playhead.
"""
from __future__ import annotations

import copy
import tempfile
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QProgressDialog, QPushButton, QScrollArea,
                               QSplitter, QTabWidget, QToolButton, QVBoxLayout, QWidget)

from flicker.tools import ai, edit as E
from flicker.tools.errors import ToolError
from flicker.toolsui.common import app_icon, run_in_thread
from flicker.toolsui.sliders import SliderRow
from flicker.toolsui.timeline import Timeline, make_strip
from flicker.util import format_time

# Colour sliders: key, label, range, slider -> value, value -> slider, tooltip
COLOR_UI = (
    ("brightness", "Brightness", -100, 100, lambda v: v / 100 * 0.3, lambda x: x / 0.3 * 100, ""),
    ("contrast", "Contrast", -100, 100, lambda v: 1 + v / 100 * 0.8, lambda x: (x - 1) / 0.8 * 100, ""),
    ("highlights", "Highlights", -100, 100, lambda v: v / 100, lambda x: x * 100, ""),
    ("shadows", "Shadows", -100, 100, lambda v: v / 100, lambda x: x * 100, ""),
    ("gamma", "Gamma", -100, 100, lambda v: 2 ** (v / 100), lambda x: __import__("math").log2(x) * 100,
     "Brightens or darkens the mid-tones"),
    ("saturation", "Saturation", -100, 100, lambda v: 1 + v / 100, lambda x: (x - 1) * 100, ""),
    ("vibrance", "Vibrance", -100, 100, lambda v: v / 100, lambda x: x * 100,
     "Boosts dull colours more than strong ones"),
    ("temperature", "Warmth", -100, 100,
     lambda v: int(6500 - v * 35) if v >= 0 else int(6500 - v * 60),
     lambda k: (6500 - k) / 35 if k <= 6500 else (6500 - k) / 60, "Warmer (orange) or cooler (blue)"),
    ("tint", "Tint", -100, 100, lambda v: v / 100, lambda x: x * 100, "Green or magenta"),
    ("hue", "Hue", -180, 180, lambda v: float(v), lambda x: x, "Shifts every colour around the wheel"),
    ("sharpen", "Sharpen", 0, 100, lambda v: v / 50, lambda x: x * 50, ""),
    ("denoise", "Denoise", 0, 100, lambda v: v / 10, lambda x: x * 10, "Smooths out grain and noise"),
)
ASPECTS = (("Off (no crop)", None), ("16:9", 16 / 9), ("9:16 (vertical)", 9 / 16), ("1:1", 1.0),
           ("4:3", 4 / 3), ("4:5", 4 / 5), ("21:9", 21 / 9))
SPEEDS = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0, 4.0)
HEIGHTS = ((0, "Original"), (2160, "2160p (4K)"), (1440, "1440p"), (1080, "1080p"),
           (720, "720p"), (480, "480p"))
QUALITY = (("smallest", "Smaller file"), ("balanced", "Balanced"), ("best", "Best quality"))
BLUR_QUALITY = ((4, "Fast (4 in-between frames)"), (8, "Good (8)"), (16, "Best (16)"),
                (32, "Extreme (32, slow)"))
OUT_FPS = (0, 120, 60, 50, 30, 25, 24)


def _scrolled(w: QWidget) -> QScrollArea:
    s = QScrollArea()
    s.setWidgetResizable(True)
    s.setWidget(w)
    s.setFrameShape(QScrollArea.Shape.NoFrame)
    return s


def _note(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setEnabled(False)
    return lab


class VideoEditor(QDialog):
    def __init__(self, path: str, submit: Callable[[list], None], parent=None) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.WindowMinMaxButtonsHint
                            | Qt.WindowType.WindowCloseButtonHint)
        self.path = path
        self.submit = submit
        self.setWindowTitle(self.tr("Video Editor: {0}").format(Path(path).name))
        self.setWindowIcon(app_icon())
        self.resize(1280, 800)
        self.player = None
        self.edit: E.VideoEdit | None = None
        self.crop_ui = {"aspect": 0, "zoom": 100, "x": 0, "y": 0}
        self._history: list[dict] = []
        self._future: list[dict] = []
        self._loading = False
        self._dirty = False
        self.out_path = ""

        from flicker.app.main_window import VideoSurface
        self.video = VideoSurface()
        self.timeline = Timeline()
        self.time = QLabel("0:00 / 0:00")
        self.kept = QLabel()

        def tb(text: str, tip: str, fn) -> QToolButton:
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            return b
        transport = QHBoxLayout()
        self.play_btn = tb(self.tr("▶ Play"), self.tr("Play / pause (Space)"), self._toggle)
        transport.addWidget(self.play_btn)
        transport.addWidget(tb("◀|", self.tr("Previous frame (,)"), lambda: self._frame(False)))
        transport.addWidget(tb("|▶", self.tr("Next frame (.)"), lambda: self._frame(True)))
        transport.addWidget(self.time)
        transport.addStretch(1)
        transport.addWidget(tb(self.tr("✂ Split"), self.tr("Split at the playhead (S)"),
                               self._split))
        transport.addWidget(tb(self.tr("Remove / keep part"),
                               self.tr("Remove the selected part, or bring it back (Delete). "
                                       "Double-click a part does the same."), self._toggle_part))
        transport.addWidget(tb(self.tr("Cut before  [I]"),
                               self.tr("Remove everything before the playhead (I)"),
                               self._cut_before))
        transport.addWidget(tb(self.tr("Cut after  [O]"),
                               self.tr("Remove everything after the playhead (O)"), self._cut_after))
        transport.addWidget(tb("−", self.tr("Zoom out (Ctrl+wheel)"), lambda: self.timeline.zoom(0.66)))
        transport.addWidget(tb("+", self.tr("Zoom in (Ctrl+wheel)"), lambda: self.timeline.zoom(1.5)))
        self.undo_btn = tb(self.tr("↶ Undo"), self.tr("Undo (Ctrl+Z)"), self.undo)
        self.redo_btn = tb(self.tr("↷ Redo"), self.tr("Redo (Ctrl+Y)"), self.redo)
        transport.addWidget(self.undo_btn)
        transport.addWidget(self.redo_btn)

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(self.video, 1)
        lv.addLayout(transport)
        lv.addWidget(self.timeline)
        lv.addWidget(self.kept)

        self.tabs = QTabWidget()
        self.tabs.setMinimumWidth(380)
        splitter = QSplitter()
        splitter.addWidget(left)
        splitter.addWidget(self.tabs)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([880, 400])
        lay = QVBoxLayout(self)
        lay.addWidget(splitter)

        self.timeline.seek_requested.connect(self._seek)
        self.timeline.changed.connect(self._cuts_changed)
        for key, fn in (("Space", self._toggle), ("S", self._split), ("Delete", self._toggle_part),
                        ("I", self._cut_before), ("O", self._cut_after),
                        (",", lambda: self._frame(False)), (".", lambda: self._frame(True)),
                        ("Left", lambda: self._seek_rel(-5)), ("Right", lambda: self._seek_rel(5)),
                        ("Ctrl+Z", self.undo), ("Ctrl+Y", self.redo), ("Ctrl+Shift+Z", self.redo)):
            QShortcut(QKeySequence(key), self, fn)
        self.tabs.setEnabled(False)
        run_in_thread(lambda: __import__("flicker.tools.probe", fromlist=["probe"]).probe(path),
                      self._probed)

    # ================================================================ setup
    def _probed(self, info) -> None:
        if isinstance(info, Exception):
            QMessageBox.warning(self, self.windowTitle(), str(info))
            self.reject()
            return
        try:
            self.edit = E.VideoEdit.from_info(info)
        except ToolError as e:
            QMessageBox.warning(self, self.windowTitle(), str(e))
            self.reject()
            return
        self.edit.codec = "hevc" if (info.video[0].codec == "hevc") else "h264"
        self.timeline.set_duration(self.edit.duration)
        self._build_tabs()
        self.tabs.setEnabled(True)
        self._push()
        self._summary()
        run_in_thread(lambda: make_strip(self.path, self.edit.duration, 60),
                      lambda img: self.timeline.set_strip(img if not isinstance(img, Exception)
                                                          else None, 60))
        QTimer.singleShot(0, self._start_player)

    def _start_player(self) -> None:
        from flicker.engine import create_backend
        try:
            self.player = create_backend()
            self.player.attach(int(self.video.winId()))
        except OSError as e:
            QMessageBox.warning(self, self.windowTitle(),
                                self.tr("The preview isn't available ({0}).").format(e))
            self.player = None
            return
        p = self.player
        p.position_changed.connect(self._on_position)
        p.pause_changed.connect(lambda paused: self.play_btn.setText(
            self.tr("▶ Play") if paused else self.tr("❚❚ Pause")))
        # The live preview runs FFmpeg filters on the CPU; GPU-decoded frames (d3d11) can't
        # go into them, so decode on the GPU but copy frames back to memory.
        p.set_raw("hwdec", "auto-copy")
        p.load(self.path)
        QTimer.singleShot(300, p.pause)
        QTimer.singleShot(400, self._apply_preview)

    def _build_tabs(self) -> None:
        e = self.edit
        # ---------------------------------------------------------- colour
        w = QWidget()
        v = QVBoxLayout(w)
        self.color_rows: dict[str, SliderRow] = {}
        for key, label, lo, hi, _to, _from, tip in COLOR_UI:
            row = SliderRow(self.tr(label), lo, hi, 0, tooltip=self.tr(tip) if tip else "")
            row.value_changed.connect(lambda _v, k=key: self._color_changed(k))
            row.committed.connect(self._push)
            v.addWidget(row)
            self.color_rows[key] = row
        lut_row = QHBoxLayout()
        self.lut = QLineEdit()
        self.lut.setPlaceholderText(self.tr("No LUT (optional .cube colour look)"))
        self.lut.setReadOnly(True)
        pick = QPushButton(self.tr("Choose LUT..."))
        pick.clicked.connect(self._pick_lut)
        clear = QPushButton(self.tr("Clear"))
        clear.clicked.connect(lambda: self._set_lut(""))
        lut_row.addWidget(self.lut, 1)
        lut_row.addWidget(pick)
        lut_row.addWidget(clear)
        v.addLayout(lut_row)
        reset = QPushButton(self.tr("Reset colour"))
        reset.clicked.connect(self._reset_color)
        v.addWidget(reset, 0, Qt.AlignmentFlag.AlignLeft)
        v.addStretch(1)
        self.tabs.addTab(_scrolled(w), self.tr("Color"))

        # ---------------------------------------------------------- transform
        w = QWidget()
        f = QFormLayout(w)
        rot = QHBoxLayout()
        for text, fn in ((self.tr("⟲ Left"), lambda: self._rotate(-90)),
                         (self.tr("⟳ Right"), lambda: self._rotate(90))):
            b = QPushButton(text)
            b.clicked.connect(fn)
            rot.addWidget(b)
        self.flip_h = QCheckBox(self.tr("Mirror"))
        self.flip_v = QCheckBox(self.tr("Upside down"))
        for cb in (self.flip_h, self.flip_v):
            cb.toggled.connect(self._transform_changed)
            rot.addWidget(cb)
        f.addRow(self.tr("Rotate"), rot)
        self.aspect = QComboBox()
        for label, _r in ASPECTS:
            self.aspect.addItem(self.tr(label))
        self.aspect.currentIndexChanged.connect(self._crop_changed)
        f.addRow(self.tr("Crop to"), self.aspect)
        self.crop_zoom = SliderRow(self.tr("Zoom"), 100, 400, 100, fmt=lambda v: f"{v:.0f}%")
        self.crop_x = SliderRow(self.tr("Left / right"), -100, 100, 0)
        self.crop_y = SliderRow(self.tr("Up / down"), -100, 100, 0)
        for r in (self.crop_zoom, self.crop_x, self.crop_y):
            r.value_changed.connect(self._crop_changed)
            r.committed.connect(self._push)
            f.addRow(r)
        self.resize_box = QComboBox()
        for h, label in HEIGHTS:
            self.resize_box.addItem(self.tr(label), h)
        self.resize_box.currentIndexChanged.connect(self._resize_changed)
        f.addRow(self.tr("Resize"), self.resize_box)
        f.addRow(_note(self.tr("For a bigger and sharper video use the Upscale tab instead; "
                               "resizing up only stretches the pixels.")))
        self.tabs.addTab(_scrolled(w), self.tr("Transform"))

        # ---------------------------------------------------------- speed & audio
        w = QWidget()
        f = QFormLayout(w)
        self.speed = QComboBox()
        for s in SPEEDS:
            self.speed.addItem(f"{s:g}x", s)
        self.speed.setCurrentIndex(SPEEDS.index(1.0))
        self.speed.currentIndexChanged.connect(self._speed_changed)
        f.addRow(self.tr("Speed"), self.speed)

        def secs() -> QDoubleSpinBox:
            s = QDoubleSpinBox()
            s.setRange(0, 30)
            s.setSingleStep(0.5)
            s.setDecimals(1)
            s.setSuffix(" s")
            s.valueChanged.connect(self._fades_changed)
            s.editingFinished.connect(self._push)
            return s
        self.fade_in, self.fade_out = secs(), secs()
        self.afade_in, self.afade_out = secs(), secs()
        f.addRow(self.tr("Fade in from black"), self.fade_in)
        f.addRow(self.tr("Fade out to black"), self.fade_out)
        self.volume = SliderRow(self.tr("Volume"), 0, 300, 100, fmt=lambda v: f"{v:.0f}%")
        self.volume.value_changed.connect(self._volume_changed)
        self.volume.committed.connect(self._push)
        f.addRow(self.volume)
        if not e.has_audio:
            self.volume.setEnabled(False)
        f.addRow(self.tr("Audio fade in"), self.afade_in)
        f.addRow(self.tr("Audio fade out"), self.afade_out)
        self.tabs.addTab(_scrolled(w), self.tr("Speed && audio"))

        # ---------------------------------------------------------- motion blur
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(_note(self.tr(
            "Real, rendered motion blur: Flicker makes in-between frames with AI (RIFE, on "
            "your GPU) and blends them like a camera shutter that stays open. Moving things "
            "get smooth trails; still things stay sharp.\n\nTip: for gameplay recorded at "
            "60 fps or more, export at 30 or 24 fps with a 360° shutter for a cinematic "
            "look.")))
        self.blur_on = QCheckBox(self.tr("Add motion blur"))
        self.blur_on.toggled.connect(self._blur_changed)
        v.addWidget(self.blur_on)
        bf = QFormLayout()
        self.shutter = SliderRow(self.tr("Shutter"), 45, 360, 180, step=15,
                                 fmt=lambda x: f"{x:.0f}°",
                                 tooltip=self.tr("How long each frame is exposed. 180° is "
                                                 "the classic film look; 360° is the most blur."))
        self.shutter.value_changed.connect(self._blur_changed)
        self.shutter.committed.connect(self._push)
        bf.addRow(self.shutter)
        self.blur_quality = QComboBox()
        for k, label in BLUR_QUALITY:
            self.blur_quality.addItem(self.tr(label), k)
        self.blur_quality.setCurrentIndex(1)
        self.blur_quality.currentIndexChanged.connect(self._blur_changed)
        bf.addRow(self.tr("Smoothness"), self.blur_quality)
        self.out_fps = QComboBox()
        for fps in OUT_FPS:
            self.out_fps.addItem(self.tr("Same as source ({0:g} fps)").format(e.fps) if fps == 0
                                 else f"{fps} fps", fps)
        self.out_fps.currentIndexChanged.connect(self._blur_changed)
        bf.addRow(self.tr("Output frame rate"), self.out_fps)
        self.blur_soft = QCheckBox(self.tr("Soft trails (fade the ends of each trail)"))
        self.blur_soft.setChecked(True)
        self.blur_soft.toggled.connect(self._blur_changed)
        bf.addRow(self.blur_soft)
        v.addLayout(bf)
        prev = QPushButton(self.tr("Render preview (2 seconds from the playhead)"))
        prev.clicked.connect(self.render_preview)
        v.addWidget(prev)
        v.addStretch(1)
        self.tabs.addTab(_scrolled(w), self.tr("Motion blur"))

        # ---------------------------------------------------------- upscale
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(_note(self.tr(
            "AI upscaling makes the video bigger and sharper: it rebuilds detail and removes "
            "compression blocks and noise (it doesn't just stretch pixels). Everything runs "
            "on your GPU. For anime, Real-CUGAN gives the cleanest result and Anime4K is the "
            "fastest.")))
        uf = QFormLayout()
        self.factor = QComboBox()
        self.factor.currentIndexChanged.connect(self._upscale_changed)
        uf.addRow(self.tr("Upscale"), self.factor)
        self.model = QComboBox()
        for key, m in ai.MODELS.items():
            self.model.addItem(self.tr(m.label), key)
        self.model.currentIndexChanged.connect(self._upscale_changed)
        uf.addRow(self.tr("Model"), self.model)
        self.denoise = QComboBox()
        for key, label in ai.DENOISE_LABELS.items():
            self.denoise.addItem(self.tr(label), key)
        self.denoise.currentIndexChanged.connect(self._upscale_changed)
        self.denoise_label = QLabel(self.tr("Clean-up"))
        uf.addRow(self.denoise_label, self.denoise)
        v.addLayout(uf)
        self.model_help = _note("")
        v.addWidget(self.model_help)
        prev = QPushButton(self.tr("Render preview (2 seconds from the playhead)"))
        prev.clicked.connect(self.render_preview)
        v.addWidget(prev)
        v.addStretch(1)
        self.tabs.addTab(_scrolled(w), self.tr("Upscale (AI)"))
        self._fill_factors()

        # ---------------------------------------------------------- export
        w = QWidget()
        f = QFormLayout(w)
        self.fmt = QComboBox()
        for key, (label, _ext, _a) in E.FORMATS.items():
            self.fmt.addItem(label, key)
        self.codec = QComboBox()
        for key, label in E.CODECS.items():
            self.codec.addItem(self.tr(label), key)
        self.codec.setCurrentIndex(self.codec.findData(e.codec))
        self.quality = QComboBox()
        for key, label in QUALITY:
            self.quality.addItem(self.tr(label), key)
        self.quality.setCurrentIndex(2)
        self.hw = QCheckBox(self.tr("Use the GPU encoder when available (much faster)"))
        self.hw.setChecked(True)
        for wdg in (self.fmt, self.codec, self.quality):
            wdg.currentIndexChanged.connect(self._output_changed)
        self.hw.toggled.connect(self._output_changed)
        f.addRow(self.tr("Format"), self.fmt)
        f.addRow(self.tr("Codec"), self.codec)
        f.addRow(self.tr("Quality"), self.quality)
        f.addRow(self.hw)
        out_row = QHBoxLayout()
        self.out_edit = QLineEdit()
        self.out_edit.setPlaceholderText(self.tr("Next to the original, named \"... (edited)\""))
        browse = QPushButton(self.tr("Browse..."))
        browse.clicked.connect(self._browse)
        out_row.addWidget(self.out_edit, 1)
        out_row.addWidget(browse)
        f.addRow(self.tr("Save as"), out_row)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        f.addRow(self.summary)
        export = QPushButton(self.tr("Export"))
        export.setDefault(True)
        export.clicked.connect(self.export)
        f.addRow(export)
        self.tabs.addTab(_scrolled(w), self.tr("Export"))

    # ================================================================ player
    def _on_position(self, s: float) -> None:
        self.timeline.set_position(s)
        self.time.setText(f"{format_time(s)} / {format_time(self.edit.duration)}")
        # Skip removed parts while playing, so you watch what you'll export.
        if self.player and not self.player.is_paused():
            cuts = self.timeline.cuts
            i = cuts.part_at(s)
            if i in cuts.removed:
                nxt = next((a for a, b in cuts.keep() if a > s), None)
                if nxt is None:
                    self.player.pause()
                else:
                    self.player.seek(nxt)

    def _toggle(self) -> None:
        if self.player:
            self.player.toggle_pause()

    def _seek(self, t: float) -> None:
        if self.player:
            self.player.seek(t)

    def _seek_rel(self, d: float) -> None:
        if self.player:
            self.player.seek(d, absolute=False)

    def _frame(self, forward: bool) -> None:
        if self.player:
            self.player.frame_step(forward)
            QTimer.singleShot(120, lambda: self.timeline.set_position(self.player.position()))

    def _apply_preview(self) -> None:
        if not self.player or not self.edit:
            return
        vf = self.edit.video_filters(timeline=False)
        self.player.set_raw("vf", f"lavfi=[{','.join(vf)}]" if vf else "")
        self.player.set_speed(self.edit.speed)
        self.player.set_volume(min(200.0, self.edit.volume * 100))

    # ================================================================ edits
    def _current_pos(self) -> float:
        if self.player:
            try:
                return float(self.player.position())
            except (TypeError, ValueError):
                pass
        return self.timeline.position

    def _split(self) -> None:
        self.timeline.position = self._current_pos()
        if not self.timeline.split_at_playhead():
            self._flash(self.tr("Can't split here (too close to the start, the end or "
                                "another cut)."))

    def _toggle_part(self) -> None:
        self.timeline.toggle_selected()

    def _cut_before(self) -> None:
        self.timeline.position = self._current_pos()
        self.timeline.set_start()

    def _cut_after(self) -> None:
        self.timeline.position = self._current_pos()
        self.timeline.set_end()

    def _cuts_changed(self) -> None:
        self.edit.keep = self.timeline.cuts.keep()
        self._push()
        self._summary()

    def _color_changed(self, key: str) -> None:
        if self._loading:
            return
        for k, _l, _lo, _hi, to, _f, _t in COLOR_UI:
            if k == key:
                setattr(self.edit.color, k, to(self.color_rows[k].value()))
        self._apply_preview()
        self._dirty = True

    def _pick_lut(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Choose a LUT"), "",
                                              self.tr("3D LUT (*.cube)"))
        if path:
            self._set_lut(path)

    def _set_lut(self, path: str) -> None:
        self.edit.color.lut = path
        self.lut.setText(path)
        self._apply_preview()
        self._push()

    def _reset_color(self) -> None:
        self.edit.color = E.Color()
        self._load_widgets()
        self._apply_preview()
        self._push()

    def _rotate(self, delta: int) -> None:
        self.edit.rotate = (self.edit.rotate + delta) % 360
        self._crop_changed()
        self._push()

    def _transform_changed(self) -> None:
        if self._loading:
            return
        self.edit.flip_h = self.flip_h.isChecked()
        self.edit.flip_v = self.flip_v.isChecked()
        self._apply_preview()
        self._push()

    def _crop_changed(self, *_a) -> None:
        if self._loading:
            return
        e = self.edit
        self.crop_ui = {"aspect": self.aspect.currentIndex(), "zoom": self.crop_zoom.value(),
                        "x": self.crop_x.value(), "y": self.crop_y.value()}
        ratio = ASPECTS[self.crop_ui["aspect"]][1]
        zoom = self.crop_ui["zoom"] / 100
        for r in (self.crop_zoom, self.crop_x, self.crop_y):
            r.setEnabled(ratio is not None or r is self.crop_zoom)
        W, H = e.width, e.height
        if ratio is None and zoom <= 1.0:
            e.crop = None
        else:
            # The crop is on the source frame; for a rotated video the ratio applies to
            # the turned picture, so use the inverse ratio on the source.
            r = ratio if ratio is not None else W / H
            if e.rotate in (90, 270):
                r = 1 / r
            cw, ch = (W, W / r) if W / H < r else (H * r, H)
            cw, ch = cw / zoom, ch / zoom
            cw, ch = max(16, int(cw) // 2 * 2), max(16, int(ch) // 2 * 2)
            px, py = self.crop_ui["x"] / 100, self.crop_ui["y"] / 100
            x = int((W - cw) / 2 * (1 + px))
            y = int((H - ch) / 2 * (1 + py))
            e.crop = (max(0, min(W - cw, x)), max(0, min(H - ch, y)), cw, ch)
        self._fill_factors()
        self._apply_preview()
        self._summary()
        if not any(r.slider.isSliderDown() for r in (self.crop_zoom, self.crop_x, self.crop_y)):
            self._push()

    def _resize_changed(self) -> None:
        if self._loading:
            return
        self.edit.height_out = int(self.resize_box.currentData() or 0)
        self._summary()
        self._push()

    def _speed_changed(self) -> None:
        if self._loading:
            return
        self.edit.speed = float(self.speed.currentData())
        self._apply_preview()
        self._summary()
        self._push()

    def _fades_changed(self) -> None:
        if self._loading:
            return
        e = self.edit
        e.fade_in, e.fade_out = self.fade_in.value(), self.fade_out.value()
        e.audio_fade_in, e.audio_fade_out = self.afade_in.value(), self.afade_out.value()

    def _volume_changed(self, v: float) -> None:
        if self._loading:
            return
        self.edit.volume = v / 100
        self._apply_preview()

    def _blur_changed(self, *_a) -> None:
        if self._loading:
            return
        b = self.edit.blur
        b.enabled = self.blur_on.isChecked()
        b.shutter = self.shutter.value()
        b.quality = int(self.blur_quality.currentData())
        b.out_fps = float(self.out_fps.currentData())
        b.soft = self.blur_soft.isChecked()
        self._summary()
        if not self.shutter.slider.isSliderDown():
            self._push()

    def _fill_factors(self) -> None:
        """Upscale choices with the resulting size; too-big ones are disabled."""
        e = self.edit
        w, h = e.frame_size()
        cur = e.upscale.factor
        model = ai.MODELS[e.upscale.model]
        self._loading, was = True, self._loading
        self.factor.clear()
        self.factor.addItem(self.tr("Off"), 0)
        for f in ai.FACTORS:
            why = ai.video_limit_reason(w, h, f)
            if not why and f > model.max_factor:
                why = self.tr("{0} upscales up to {1}x").format(model.label, model.max_factor)
            self.factor.addItem(f"{f}x  →  {ai.even(w * f)} x {ai.even(h * f)}"
                                + (f"   ({self.tr('too big')})" if why else ""), f)
            if why:
                item = self.factor.model().item(self.factor.count() - 1)
                item.setEnabled(False)
                item.setToolTip(why)
        idx = self.factor.findData(cur)
        if idx < 0 or not self.factor.model().item(idx).isEnabled():
            idx = 0
            e.upscale.factor = 0
        self.factor.setCurrentIndex(idx)
        self._loading = was
        self.model_help.setText(model.help)
        cugan = model.engine == "realcugan"
        self.denoise.setVisible(cugan)
        self.denoise_label.setVisible(cugan)

    def _upscale_changed(self) -> None:
        if self._loading:
            return
        u = self.edit.upscale
        u.factor = int(self.factor.currentData() or 0)
        model_changed = u.model != self.model.currentData()
        u.model = self.model.currentData()
        u.denoise = self.denoise.currentData()
        if model_changed:
            self._fill_factors()        # e.g. Anime4K goes up to 4x
        self.model_help.setText(ai.MODELS[u.model].help)
        self.resize_box.setEnabled(not u.factor)
        self._summary()
        self._push()

    def _output_changed(self) -> None:
        if self._loading:
            return
        e = self.edit
        e.format, e.codec = self.fmt.currentData(), self.codec.currentData()
        e.quality, e.hw = self.quality.currentData(), self.hw.isChecked()
        self._summary()

    def _browse(self) -> None:
        from flicker.tools.naming import output_path
        start = self.out_edit.text() or str(output_path(self.path, self.edit.ext(), None, "edited"))
        path, _ = QFileDialog.getSaveFileName(self, self.tr("Export as"), start,
                                              f"{E.FORMATS[self.edit.format][0]} (*{self.edit.ext()})")
        if path:
            if not path.lower().endswith(self.edit.ext()):
                path += self.edit.ext()
            self.out_edit.setText(path)

    # ================================================================ summary / undo
    def _summary(self) -> None:
        e = self.edit
        if e is None or not hasattr(self, "summary"):
            return
        keep = self.timeline.cuts.keep()
        e.keep = keep
        try:
            dur = e.out_duration()
        except ToolError:
            dur = 0.0
        self.kept.setText(self.tr("Keeping {0} of {1}  ·  {2} part(s) removed").format(
            format_time(sum(b - a for a, b in keep)), format_time(e.duration),
            len(self.timeline.cuts.removed)))
        w, h = e.out_size()
        lines = [self.tr("Result: {0} x {1}, {2:g} fps, {3} long").format(
            w, h, round(e.out_fps(), 3), format_time(dur))]
        if e.uses_ai():
            what = " + ".join(x for x in (
                self.tr("motion blur") if e.blur.enabled else "",
                self.tr("{0}x AI upscale").format(e.upscale.factor) if e.upscale.factor else "")
                if x)
            lines.append(self.tr("Rendering {0} on the GPU: {1} (a rough guess).").format(
                what, e.time_estimate_note()))
        try:
            e.validate()
        except ToolError as err:
            lines.append("⚠ " + str(err))
        self.summary.setText("\n".join(lines))

    def _state(self) -> dict:
        d = self.edit.to_dict()
        d["_cuts"] = self.timeline.cuts.state()
        d["_crop_ui"] = dict(self.crop_ui)
        return d

    def _push(self) -> None:
        if self._loading or self.edit is None:
            return
        s = self._state()
        if self._history and self._history[-1] == s:
            return
        self._history.append(s)
        self._future.clear()
        if len(self._history) > 1:
            self._dirty = True
        self.undo_btn.setEnabled(len(self._history) > 1)
        self.redo_btn.setEnabled(False)

    def _restore(self, s: dict) -> None:
        s = copy.deepcopy(s)
        self.timeline.cuts.restore(s.pop("_cuts"))
        self.crop_ui = s.pop("_crop_ui")
        self.edit = E.VideoEdit.from_dict(s)
        self._load_widgets()
        self.timeline.update()
        self._apply_preview()
        self._summary()
        self.undo_btn.setEnabled(len(self._history) > 1)
        self.redo_btn.setEnabled(bool(self._future))

    def undo(self) -> None:
        if len(self._history) > 1:
            self._future.append(self._history.pop())
            self._restore(self._history[-1])

    def redo(self) -> None:
        if self._future:
            s = self._future.pop()
            self._history.append(s)
            self._restore(s)

    def _load_widgets(self) -> None:
        """Show ``self.edit`` in every control (after undo/redo or reset)."""
        e = self.edit
        self._loading = True
        try:
            for key, _l, _lo, _hi, _to, frm, _t in COLOR_UI:
                self.color_rows[key].set_value(round(frm(getattr(e.color, key))))
            self.lut.setText(e.color.lut)
            self.flip_h.setChecked(e.flip_h)
            self.flip_v.setChecked(e.flip_v)
            self.aspect.setCurrentIndex(self.crop_ui["aspect"])
            self.crop_zoom.set_value(self.crop_ui["zoom"])
            self.crop_x.set_value(self.crop_ui["x"])
            self.crop_y.set_value(self.crop_ui["y"])
            self.resize_box.setCurrentIndex(max(0, self.resize_box.findData(e.height_out)))
            self.speed.setCurrentIndex(max(0, self.speed.findData(e.speed)))
            self.fade_in.setValue(e.fade_in)
            self.fade_out.setValue(e.fade_out)
            self.afade_in.setValue(e.audio_fade_in)
            self.afade_out.setValue(e.audio_fade_out)
            self.volume.set_value(e.volume * 100)
            self.blur_on.setChecked(e.blur.enabled)
            self.shutter.set_value(e.blur.shutter)
            self.blur_quality.setCurrentIndex(max(0, self.blur_quality.findData(e.blur.quality)))
            self.out_fps.setCurrentIndex(max(0, self.out_fps.findData(e.blur.out_fps)))
            self.blur_soft.setChecked(e.blur.soft)
            self.model.setCurrentIndex(max(0, self.model.findData(e.upscale.model)))
            self.denoise.setCurrentIndex(max(0, self.denoise.findData(e.upscale.denoise)))
            self.fmt.setCurrentIndex(max(0, self.fmt.findData(e.format)))
            self.codec.setCurrentIndex(max(0, self.codec.findData(e.codec)))
            self.quality.setCurrentIndex(max(0, self.quality.findData(e.quality)))
            self.hw.setChecked(e.hw)
        finally:
            self._loading = False
        self._fill_factors()
        self.resize_box.setEnabled(not e.upscale.factor)

    # ================================================================ render
    def _flash(self, text: str) -> None:
        if self.player:
            self.player.show_osd(text, 2500)
        else:
            QMessageBox.information(self, self.windowTitle(), text)

    def _final_edit(self) -> E.VideoEdit:
        e = copy.deepcopy(self.edit)
        e.keep = self.timeline.cuts.keep()
        self._fades_changed()
        e.fade_in, e.fade_out = self.edit.fade_in, self.edit.fade_out
        e.audio_fade_in, e.audio_fade_out = self.edit.audio_fade_in, self.edit.audio_fade_out
        return e

    def render_preview(self) -> None:
        """Render two seconds from the playhead with everything applied, then play it."""
        e = self._final_edit()
        t = self._current_pos()
        e.keep = [(t, min(e.duration, t + 2.0))]
        e.fade_in = e.fade_out = e.audio_fade_in = e.audio_fade_out = 0
        e.format, e.codec, e.quality = "mkv", "h264", "balanced"
        try:
            e.validate()
        except ToolError as err:
            QMessageBox.warning(self, self.windowTitle(), str(err))
            return
        out = Path(tempfile.mkdtemp(prefix="flicker-preview-")) / "preview.mkv"
        job = E.render_job(e, str(out), title="Preview")
        dlg = QProgressDialog(self.tr("Rendering the preview..."), self.tr("Cancel"), 0, 1000, self)
        dlg.setWindowTitle(self.tr("Preview"))
        dlg.setMinimumDuration(0)
        dlg.canceled.connect(job.cancel)
        timer = QTimer(dlg, interval=200)
        timer.timeout.connect(lambda: dlg.setValue(int(job.progress * 1000)))
        timer.start()

        def run():
            from flicker.tools.jobs import State
            job._set(state=State.RUNNING)
            job.execute()
            return job

        def done(res) -> None:
            timer.stop()
            dlg.close()
            if isinstance(res, Exception):
                if not job.cancelled:
                    details = getattr(res, "details", "") or ""
                    QMessageBox.warning(self, self.windowTitle(),
                                        f"{res}\n\n{details[-600:]}".strip())
                return
            PreviewPlayer(str(out), self).show()
        run_in_thread(run, done)

    def export(self) -> None:
        e = self._final_edit()
        try:
            e.validate()
        except ToolError as err:
            QMessageBox.warning(self, self.windowTitle(), str(err))
            return
        out = self.out_edit.text().strip() or None
        if out and not out.lower().endswith(e.ext()):
            out = str(Path(out).with_suffix(e.ext()))
        if e.uses_ai():
            note = e.time_estimate_note()
            if QMessageBox.question(self, self.windowTitle(), self.tr(
                    "Rendering with AI takes {0} (a rough guess) and keeps your GPU busy. "
                    "You can keep using your PC, pause or cancel it in the jobs window.\n\n"
                    "Start rendering?").format(note)) != QMessageBox.StandardButton.Yes:
                return
        self.submit([E.render_job(e, out)])
        self._dirty = False
        self._flash(self.tr("Export started; see the jobs window."))

    # ================================================================ closing
    def done(self, r: int) -> None:
        if self._dirty and len(self._history) > 1:
            answer = QMessageBox.question(
                self, self.windowTitle(),
                self.tr("Close the editor? Your edits haven't been exported."),
                QMessageBox.StandardButton.Close | QMessageBox.StandardButton.Cancel)
            if answer != QMessageBox.StandardButton.Close:
                return
        if self.player:
            self.player.shutdown()
            self.player = None
        super().done(r)


class PreviewPlayer(QDialog):
    """Plays a rendered preview in a loop."""

    def __init__(self, path: str, parent=None) -> None:
        super().__init__(parent)
        from flicker.app.main_window import VideoSurface
        from flicker.engine import create_backend
        self.setWindowTitle(self.tr("Rendered preview (loops)"))
        self.resize(900, 560)
        self.path = path
        self.video = VideoSurface()
        lay = QVBoxLayout(self)
        lay.addWidget(self.video, 1)
        row = QGridLayout()
        close = QPushButton(self.tr("Close"))
        close.clicked.connect(self.accept)
        row.addWidget(_note(self.tr("This is exactly what the export will look like "
                                    "(two seconds of it).")), 0, 0)
        row.addWidget(close, 0, 1)
        lay.addLayout(row)
        self.player = create_backend()
        QTimer.singleShot(0, self._go)

    def _go(self) -> None:
        self.player.attach(int(self.video.winId()))
        self.player.set_loop_file(True)
        self.player.load(self.path)

    def done(self, r: int) -> None:
        if self.player:
            self.player.shutdown()
            self.player = None
        try:
            Path(self.path).unlink(missing_ok=True)
            Path(self.path).parent.rmdir()
        except OSError:
            pass
        super().done(r)
