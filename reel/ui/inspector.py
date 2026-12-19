"""Inspector: the settings of the selected clip (or transition, or the project).

Video clips: transform, crop, speed, opacity, fades and colour. Audio clips: volume,
fades and speed. Titles: text, font, colours, position, box. Transitions: type and
length. Changes apply live; each burst of changes becomes one undo step.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox,
                               QFontComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
                               QPlainTextEdit, QPushButton, QScrollArea, QSpinBox,
                               QVBoxLayout, QWidget)

from flicker.tools.edit import Color
from flicker.toolsui.sliders import SliderRow
from reel import ops
from reel.model import Clip, Transform, TRANSITIONS


def color_ui():
    from flicker.toolsui.videoeditor import COLOR_UI
    return COLOR_UI


def spin(lo: float, hi: float, value: float, step: float = 1.0, decimals: int = 0,
         suffix: str = "") -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(decimals)
    s.setSingleStep(step)
    s.setValue(value)
    s.setSuffix(suffix)
    s.setKeyboardTracking(False)
    s.setAccelerated(True)
    return s


class ColorButton(QPushButton):
    def __init__(self, color: str, on_change) -> None:
        super().__init__()
        self._color = color
        self._on_change = on_change
        self.setFixedWidth(64)
        self.clicked.connect(self._pick)
        self._paint()

    def _paint(self) -> None:
        self.setStyleSheet(f"background-color: {self._color}; border: 1px solid palette(mid);"
                           "min-height: 18px;")

    def _pick(self) -> None:
        c = QColorDialog.getColor(QColor(self._color), self, "Colour")
        if c.isValid():
            self._color = c.name()
            self._paint()
            self._on_change(self._color)


class Inspector(QScrollArea):
    def __init__(self, win) -> None:
        super().__init__()
        self.win = win
        self.setWidgetResizable(True)
        self.setMinimumWidth(300)
        self._commit_label = ""
        self._commit = QTimer(self, singleShot=True, interval=600, timeout=self._do_commit)
        self.rebuild()

    # ------------------------------------------------------------------ plumbing
    def changed(self, label: str) -> None:
        """Something was edited: show it now, record it for undo shortly."""
        self._commit_label = label
        self._commit.start()
        self.win.project_changed(record=False)

    def _do_commit(self) -> None:
        if self._commit_label:
            self.win.commit(self._commit_label, refresh_inspector=False)
            self._commit_label = ""

    def flush(self) -> None:
        if self._commit.isActive():
            self._commit.stop()
            self._do_commit()

    def rebuild(self) -> None:
        self.flush()
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        head = QLabel("Inspector")
        f = head.font()
        f.setBold(True)
        head.setFont(f)
        lay.addWidget(head)
        p = self.win.project
        tr = p.clip(self.win.selected_transition) if self.win.selected_transition else None
        clips = [c for c in (p.clip(i) for i in self.win.selected) if c is not None]
        if tr is not None and tr.transition is not None:
            self.transition_ui(lay, tr)
        elif clips:
            video = next((c for c in clips if c.kind in ("video", "title")), None)
            audio = next((c for c in clips if c.kind == "audio"), None)
            main = video or audio
            self.clip_ui(lay, main, len(clips))
            if main.kind == "title":
                self.title_ui(lay, main)
            if video is not None:
                self.video_ui(lay, video)
            if audio is not None:
                self.audio_ui(lay, audio)
            if video is not None and video.kind == "video":
                self.color_ui(lay, video)
        else:
            self.project_ui(lay)
        lay.addStretch(1)
        self.setWidget(w)

    def group(self, lay: QVBoxLayout, title: str) -> QFormLayout:
        g = QGroupBox(title)
        form = QFormLayout(g)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        lay.addWidget(g)
        return form

    def bind(self, widget: QDoubleSpinBox, apply, label: str) -> QDoubleSpinBox:
        widget.valueChanged.connect(lambda v: (apply(v), self.changed(label)))
        return widget

    # ------------------------------------------------------------------ sections
    def project_ui(self, lay: QVBoxLayout) -> None:
        p = self.win.project
        form = self.group(lay, "Project")
        form.addRow("Name", QLabel(p.name))
        form.addRow("Resolution", QLabel(f"{p.width} x {p.height}"))
        form.addRow("Frame rate", QLabel(f"{p.fps:g} fps"))
        form.addRow("Length", QLabel(p.timecode(p.duration())))
        form.addRow("Media", QLabel(str(len(p.media))))
        b = QPushButton("Project settings...")
        b.clicked.connect(self.win.project_settings)
        form.addRow(b)
        tip = QLabel("Select a clip on the timeline to adjust it here.")
        tip.setWordWrap(True)
        tip.setStyleSheet("color: palette(placeholder-text);")
        lay.addWidget(tip)

    def clip_ui(self, lay: QVBoxLayout, c: Clip, n: int) -> None:
        p = self.win.project
        form = self.group(lay, "Clip" if n <= 2 else f"Clip ({n} selected)")
        m = p.media_for(c)
        name = QLabel(c.name or (m.name if m else c.kind))
        name.setWordWrap(True)
        form.addRow("Name", name)
        form.addRow("Start", QLabel(p.timecode(c.start)))
        form.addRow("Length", QLabel(f"{p.timecode(c.length)}  ({c.length / p.fps:.2f} s)"))
        if m is not None and not m.still:
            form.addRow("Source in", QLabel(f"{c.src_in:.2f} s of {m.duration:.2f} s"))
        en = QCheckBox("Enabled")
        en.setChecked(c.enabled)
        en.toggled.connect(lambda on: self._set_all(c, "enabled", on, "Enable clip"))
        form.addRow(en)
        if c.kind != "title" and (m is None or not m.still):
            sp = spin(10, 1600, c.speed * 100, 5, 0, " %")
            sp.valueChanged.connect(lambda v: (ops.set_speed(p, c, v / 100),
                                               self.changed("Change speed")))
            form.addRow("Speed", sp)

    def _set_all(self, c: Clip, attr: str, value, label: str) -> None:
        for x in self.win.project.linked(c) if attr == "enabled" else [c]:
            setattr(x, attr, value)
        self.changed(label)

    def video_ui(self, lay: QVBoxLayout, c: Clip) -> None:
        tr = c.transform
        if c.kind == "video":
            form = self.group(lay, "Transform")
            form.addRow("Zoom", self.bind(spin(1, 1000, tr.zoom * 100, 5, 0, " %"),
                                          lambda v: setattr(tr, "zoom", v / 100), "Zoom"))
            pos = QHBoxLayout()
            pos.addWidget(self.bind(spin(-8000, 8000, tr.x, 10), lambda v: setattr(tr, "x", v),
                                    "Position"))
            pos.addWidget(self.bind(spin(-8000, 8000, tr.y, 10), lambda v: setattr(tr, "y", v),
                                    "Position"))
            form.addRow("Position X / Y", pos)
            form.addRow("Rotation", self.bind(spin(-360, 360, tr.rotation, 1, 1, "°"),
                                              lambda v: setattr(tr, "rotation", v), "Rotate"))
            flips = QHBoxLayout()
            for attr, label in (("flip_h", "Flip horizontal"), ("flip_v", "Flip vertical")):
                cb = QCheckBox(label)
                cb.setChecked(getattr(tr, attr))
                cb.toggled.connect(lambda on, a=attr: (setattr(tr, a, on), self.changed("Flip")))
                flips.addWidget(cb)
            form.addRow(flips)
            reset = QPushButton("Reset transform")
            reset.clicked.connect(lambda: (setattr(c, "transform", Transform()),
                                           self.changed("Reset transform"), self.rebuild()))
            form.addRow(reset)
            crop = self.group(lay, "Crop (source pixels)")
            for attr, label in (("crop_left", "Left"), ("crop_right", "Right"),
                                ("crop_top", "Top"), ("crop_bottom", "Bottom")):
                crop.addRow(label, self.bind(spin(0, 8000, getattr(tr, attr), 2),
                                             lambda v, a=attr: setattr(tr, a, int(v)), "Crop"))
        form = self.group(lay, "Composite")
        form.addRow("Opacity", self.bind(spin(0, 100, c.opacity * 100, 5, 0, " %"),
                                         lambda v: setattr(c, "opacity", v / 100), "Opacity"))
        form.addRow("Fade in", self.bind(spin(0, 60, c.fade_in, 0.1, 2, " s"),
                                         lambda v: setattr(c, "fade_in", v), "Fade in"))
        form.addRow("Fade out", self.bind(spin(0, 60, c.fade_out, 0.1, 2, " s"),
                                          lambda v: setattr(c, "fade_out", v), "Fade out"))

    def audio_ui(self, lay: QVBoxLayout, c: Clip) -> None:
        form = self.group(lay, "Audio")
        form.addRow("Volume", self.bind(spin(-60, 24, c.volume_db, 0.5, 1, " dB"),
                                        lambda v: setattr(c, "volume_db", v), "Volume"))
        form.addRow("Fade in", self.bind(spin(0, 60, c.fade_in, 0.1, 2, " s"),
                                         lambda v: setattr(c, "fade_in", v), "Audio fade in"))
        form.addRow("Fade out", self.bind(spin(0, 60, c.fade_out, 0.1, 2, " s"),
                                          lambda v: setattr(c, "fade_out", v), "Audio fade out"))

    def color_ui(self, lay: QVBoxLayout, c: Clip) -> None:
        g = QGroupBox("Colour")
        v = QVBoxLayout(g)
        for key, label, lo, hi, to_value, from_value, tip in color_ui():
            row = SliderRow(label, lo, hi, 0, tooltip=tip)
            row.set_value(from_value(getattr(c.color, key)))

            def apply(val, key=key, to_value=to_value):
                setattr(c.color, key, to_value(val))
                self.changed("Colour")
            row.value_changed.connect(apply)
            v.addWidget(row)
        reset = QPushButton("Reset colour")
        reset.clicked.connect(lambda: (setattr(c, "color", Color()), self.changed("Reset colour"),
                                       self.rebuild()))
        v.addWidget(reset)
        lay.addWidget(g)

    def title_ui(self, lay: QVBoxLayout, c: Clip) -> None:
        t = c.title
        form = self.group(lay, "Title")
        text = QPlainTextEdit(t.text)
        text.setFixedHeight(70)

        def set_text():
            t.text = text.toPlainText()
            c.name = (t.text.splitlines() or ["Title"])[0][:40]
            self.changed("Edit title")
        text.textChanged.connect(set_text)
        form.addRow("Text", text)
        font = QFontComboBox()
        font.setCurrentFont(QFont(t.font))
        font.currentFontChanged.connect(lambda f: (setattr(t, "font", f.family()),
                                                   self.changed("Title font")))
        form.addRow("Font", font)
        size = QHBoxLayout()
        size.addWidget(self.bind(spin(6, 600, t.size, 2), lambda v: setattr(t, "size", int(v)),
                                 "Title size"))
        bold = QCheckBox("Bold")
        bold.setChecked(t.bold)
        bold.toggled.connect(lambda on: (setattr(t, "bold", on), self.changed("Title bold")))
        size.addWidget(bold)
        size.addWidget(ColorButton(t.color, lambda col: (setattr(t, "color", col),
                                                         self.changed("Title colour"))))
        form.addRow("Size", size)
        pos = QHBoxLayout()
        pos.addWidget(self.bind(spin(0, 100, t.x * 100, 5, 0, " %"),
                                lambda v: setattr(t, "x", v / 100), "Title position"))
        pos.addWidget(self.bind(spin(0, 100, t.y * 100, 5, 0, " %"),
                                lambda v: setattr(t, "y", v / 100), "Title position"))
        form.addRow("Position X / Y", pos)
        presets = QComboBox()
        for label, xy in (("Centre", (0.5, 0.5)), ("Lower third", (0.08, 0.85)),
                          ("Top", (0.5, 0.08)), ("Bottom", (0.5, 0.92))):
            presets.addItem(label, xy)
        presets.setCurrentIndex(-1)
        presets.setPlaceholderText("Place at...")
        presets.activated.connect(lambda i: (setattr(t, "x", presets.itemData(i)[0]),
                                             setattr(t, "y", presets.itemData(i)[1]),
                                             self.changed("Title position"), self.rebuild()))
        form.addRow("", presets)
        outline = QHBoxLayout()
        outline.addWidget(self.bind(spin(0, 40, t.outline, 1), lambda v: setattr(t, "outline", int(v)),
                                    "Title outline"))
        outline.addWidget(ColorButton(t.outline_color, lambda col: (setattr(t, "outline_color", col),
                                                                    self.changed("Outline colour"))))
        form.addRow("Outline", outline)
        box = QHBoxLayout()
        cb = QCheckBox("Box")
        cb.setChecked(t.box)
        cb.toggled.connect(lambda on: (setattr(t, "box", on), self.changed("Title box")))
        box.addWidget(cb)
        box.addWidget(ColorButton(t.box_color, lambda col: (setattr(t, "box_color", col),
                                                            self.changed("Box colour"))))
        box.addWidget(self.bind(spin(0, 100, t.box_opacity * 100, 5, 0, " %"),
                                lambda v: setattr(t, "box_opacity", v / 100), "Box opacity"))
        form.addRow("Background box", box)
        bg = QHBoxLayout()
        bgc = QCheckBox("Solid background")
        bgc.setChecked(bool(t.background))
        btn = ColorButton(t.background or "#000000",
                          lambda col: (setattr(t, "background", col), bgc.setChecked(True),
                                       self.changed("Title background")))
        bgc.toggled.connect(lambda on: (setattr(t, "background", btn._color if on else ""),
                                        self.changed("Title background")))
        bg.addWidget(bgc)
        bg.addWidget(btn)
        form.addRow(bg)

    def transition_ui(self, lay: QVBoxLayout, c: Clip) -> None:
        p = self.win.project
        tr = c.transition
        track = p.track_of(c)
        form = self.group(lay, "Transition")
        kind = QComboBox()
        for key, label in TRANSITIONS.items():
            if track.kind == "audio" and key != "dissolve":
                continue
            kind.addItem(label if track.kind == "video" else "Crossfade", key)
        kind.setCurrentIndex(max(0, kind.findData(tr.kind)))
        kind.currentIndexChanged.connect(lambda i: (setattr(tr, "kind", kind.itemData(i)),
                                                    self.changed("Transition type")))
        form.addRow("Type", kind)
        prev = track.previous(c)
        limit = min(prev.length, c.length) if prev else c.length
        dur = spin(1, limit, tr.frames, 1, 0, " frames")
        secs = QLabel(f"{tr.frames / p.fps:.2f} s")

        def set_dur(v):
            tr.frames = int(v)
            secs.setText(f"{tr.frames / p.fps:.2f} s")
            self.changed("Transition length")
        dur.valueChanged.connect(set_dur)
        row = QHBoxLayout()
        row.addWidget(dur)
        row.addWidget(secs)
        form.addRow("Length", row)
        rm = QPushButton("Remove transition")
        rm.clicked.connect(lambda: self.win.remove_transition(c))
        form.addRow(rm)
        note = QLabel("Centred on the cut: both clips need about half the length of "
                      "extra source past the cut (otherwise their first/last frame is held).")
        note.setWordWrap(True)
        note.setStyleSheet("color: palette(placeholder-text);")
        lay.addWidget(note)
