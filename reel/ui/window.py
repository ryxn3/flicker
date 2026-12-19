"""Reel's main window: media pool, source and timeline viewers, inspector, timeline.

The window owns the project and the undo history. Panels call its methods to edit;
every edit runs an operation from :mod:`reel.ops`, then :meth:`MainWindow.commit` records
it, repaints and refreshes the program viewer's preview.
"""
from __future__ import annotations

import logging
import math
import os
import tempfile
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QKeySequence
from PySide6.QtWidgets import (QButtonGroup, QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QMainWindow, QMessageBox, QSlider, QSplitter, QToolButton,
                               QWidget)

from flicker.tools.errors import ToolError
from flicker.toolsui.common import run_in_thread
from reel import APP_NAME, ops, render
from reel.media import poster, probe_media, thumbnails, waveform
from reel.model import Clip, Media, Project, PROJECT_EXT, Track, snap_fps
from reel.preview import PreviewEngine
from reel.settings import settings
from reel.ui.dialogs import ExportDialog, ProjectDialog, ShortcutsDialog
from reel.ui.inspector import Inspector
from reel.ui.pool import MediaPool
from reel.ui.timeline import TimelinePanel
from reel.ui.viewer import Viewer

log = logging.getLogger(__name__)
MEDIA_FILTER = ("Media (*.mp4 *.m4v *.mov *.mkv *.webm *.avi *.wmv *.flv *.ts *.m2ts *.mts "
                "*.mpg *.mpeg *.3gp *.mp3 *.wav *.flac *.m4a *.aac *.ogg *.opus *.wma "
                "*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff *.gif *.heic *.avif);;All files (*)")


class _Relay(QObject):
    chunk_ready = Signal(object)


class MainWindow(QMainWindow):
    def __init__(self, files: list[str] | None = None) -> None:
        super().__init__()
        s = settings()
        self.project = Project.new(width=int(s.get("project.width", 1920)),
                                   height=int(s.get("project.height", 1080)),
                                   fps=float(s.get("project.fps", 30.0)))
        self.history = ops.History(self.project)
        self.fresh = True                 # adopt the first clip's size/rate
        self.selected: set[int] = set()
        self.selected_transition: int | None = None
        self.tool = "select"
        self.snapping = bool(s.get("timeline.snapping", True))
        self.linked_selection = bool(s.get("timeline.linked_selection", True))
        self.target_video = self.project.video_tracks[0].id
        self.target_audio = self.project.audio_tracks[0].id
        self.active = "program"
        self.source_media: str | None = None
        self.source_in: float | None = None
        self.source_out: float | None = None
        self.thumbs: dict = {}
        self.waves: dict = {}
        self._pending: set[tuple[str, str]] = set()
        self._offline: set[str] = set()
        self.jobs = None

        self.setWindowTitle(APP_NAME)
        from reel.branding import app_icon
        self.setWindowIcon(app_icon())
        self.resize(1500, 920)

        # preview engine (program viewer)
        self._relay = _Relay()
        self._relay.chunk_ready.connect(self._chunk_ready)
        folder = Path(tempfile.gettempdir()) / f"reel-preview-{os.getpid()}"
        self.preview = PreviewEngine(folder, on_ready=self._relay.chunk_ready.emit)
        self._preview_timer = QTimer(self, singleShot=True, interval=350,
                                     timeout=self._update_preview)
        self._reload_timer = QTimer(self, singleShot=True, interval=250,
                                    timeout=self._reload_program)

        # panels
        self.pool = MediaPool(self)
        self.source = Viewer("Source", show_scrub=True)
        self.program = Viewer("Timeline", show_scrub=False)
        self.inspector = Inspector(self)
        for b_text, tip, fn in (("Insert", "Insert the source clip at the playhead (F9)",
                                 lambda: self.source_edit("insert")),
                                ("Overwrite", "Overwrite at the playhead (F10)",
                                 lambda: self.source_edit("overwrite")),
                                ("Append", "Add to the end of the timeline (F12)",
                                 lambda: self.source_edit("append"))):
            b = QToolButton()
            b.setText(b_text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            self.source.top_extra.addWidget(b)
        for text, tip, fn in (("[ In", "Mark In (I)", lambda: self.mark("in")),
                              ("Out ]", "Mark Out (O)", lambda: self.mark("out"))):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.setAutoRaise(True)
            b.clicked.connect(fn)
            self.source.extra.addWidget(b)
        self.source.activated.connect(lambda: self.set_active("source"))
        self.program.activated.connect(lambda: self.set_active("program"))
        self.program.position_changed.connect(self._program_pos)
        self.source.position_changed.connect(lambda _t: None)

        self.toolbar = self._make_toolbar()
        self.timeline_panel = TimelinePanel(self, self.toolbar)
        self.timeline = self.timeline_panel.view
        self.timeline.seek_requested.connect(self.seek_frame)
        self.timeline.view_changed.connect(self._sync_zoom_slider)

        top = QSplitter(Qt.Orientation.Horizontal)
        for w in (self.pool, self.source, self.program, self.inspector):
            top.addWidget(w)
        top.setStretchFactor(0, 2)
        top.setStretchFactor(1, 4)
        top.setStretchFactor(2, 4)
        top.setStretchFactor(3, 2)
        top.setSizes([260, 460, 460, 320])
        main = QSplitter(Qt.Orientation.Vertical)
        main.addWidget(top)
        main.addWidget(self.timeline_panel)
        main.setSizes([520, 400])
        self.splitters = (top, main)
        self.setCentralWidget(main)
        self.status_label = QLabel()
        self.statusBar().addWidget(self.status_label, 1)
        self.preview_label = QLabel()
        self.statusBar().addPermanentWidget(self.preview_label)

        self._make_actions()
        self.set_active("program")
        geo = s.get("ui.geometry")
        if geo:
            try:
                self.restoreGeometry(bytes.fromhex(geo))
            except ValueError:
                pass
        self.refresh_all()
        QTimer.singleShot(0, self._start_players)
        if files:
            QTimer.singleShot(0, lambda: self.open_paths(files))

    # ================================================================== layout bits
    def _make_toolbar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("TimelineToolbar")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(6, 3, 6, 3)
        lay.setSpacing(3)

        def tb(text: str, tip: str, fn=None, checkable=False) -> QToolButton:
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.setCheckable(checkable)
            b.setAutoRaise(True)
            if fn:
                (b.toggled if checkable else b.clicked).connect(fn)
            lay.addWidget(b)
            return b

        def sep():
            line = QFrame()
            line.setFrameShape(QFrame.Shape.VLine)
            line.setFrameShadow(QFrame.Shadow.Sunken)
            lay.addWidget(line)

        self.tool_group = QButtonGroup(self)
        self.tool_btns = {}
        for key, text, tip in (("select", "⇱ Select", "Select tool (A): move clips, drag "
                                "edges to trim"),
                               ("blade", "✂ Blade", "Blade tool (B): click a clip to cut it"),
                               ("trim", "⇔ Trim", "Trim tool (T): drag an edge to ripple-trim, "
                                "drag a clip to slip its source")):
            b = tb(text, tip, checkable=True)
            self.tool_group.addButton(b)
            self.tool_btns[key] = b
            b.clicked.connect(lambda _c=False, k=key: self.set_tool(k))
        self.tool_btns["select"].setChecked(True)
        sep()
        tb("Split", "Split at the playhead (Ctrl+B)", self.split_playhead)
        tb("Ripple delete", "Delete the selected clips and close the gap (Delete)",
           self.ripple_delete_selected)
        sep()
        self.snap_btn = tb("🧲 Snap", "Snapping (N)", self.set_snapping, checkable=True)
        self.snap_btn.setChecked(self.snapping)
        self.linksel_btn = tb("⛓ Linked selection", "Select and move linked video and audio "
                              "together (Ctrl+Shift+L)", self.set_linked_selection,
                              checkable=True)
        self.linksel_btn.setChecked(self.linked_selection)
        tb("Link / Unlink", "Link or unlink the selected clips (Ctrl+Alt+L)", self.toggle_link)
        sep()
        tb("T+ Title", "Add a title at the playhead (Ctrl+Shift+T)", lambda: self.add_title())
        tb("⧓ Transition", "Add a cross dissolve at the nearest cut (Ctrl+T)",
           lambda: self.add_transition())
        tb("+V", "Add a video track", lambda: self.add_track("video"))
        tb("+A", "Add an audio track", lambda: self.add_track("audio"))
        lay.addStretch(1)
        self.tc_label = QLabel("00:00:00:00")
        f = self.tc_label.font()
        f.setFamily("Consolas")
        f.setPointSizeF(f.pointSizeF() + 2)
        f.setBold(True)
        self.tc_label.setFont(f)
        lay.addWidget(self.tc_label)
        lay.addSpacing(12)
        tb("−", "Zoom out (-)", lambda: self.timeline.set_zoom(self.timeline.ppf / 1.5))
        self.zoom = QSlider(Qt.Orientation.Horizontal)
        self.zoom.setRange(0, 1000)
        self.zoom.setFixedWidth(150)
        self.zoom.setToolTip("Timeline zoom")
        self.zoom.valueChanged.connect(self._zoom_slider)
        lay.addWidget(self.zoom)
        tb("+", "Zoom in (+)", lambda: self.timeline.set_zoom(self.timeline.ppf * 1.5))
        tb("Fit", "Zoom to fit (Shift+Z)", lambda: self.timeline.zoom_fit())
        return bar

    _Z_LO, _Z_HI = 0.02, 40.0

    def _zoom_slider(self, v: int) -> None:
        if getattr(self, "_zoom_sync", False):
            return
        ppf = self._Z_LO * (self._Z_HI / self._Z_LO) ** (v / 1000)
        self.timeline.set_zoom(ppf)

    def _sync_zoom_slider(self) -> None:
        self._zoom_sync = True
        v = math.log(self.timeline.ppf / self._Z_LO) / math.log(self._Z_HI / self._Z_LO)
        self.zoom.setValue(round(v * 1000))
        self._zoom_sync = False

    def _make_actions(self) -> None:
        mb = self.menuBar()
        self.actions_by_name: dict[str, QAction] = {}

        def act(menu, name: str, text: str, fn, keys=None, checkable=False, checked=False):
            a = QAction(text, self)
            if keys:
                a.setShortcuts([QKeySequence(k) for k in ([keys] if isinstance(keys, str) else keys)])
                a.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
            a.setCheckable(checkable)
            if checkable:
                a.setChecked(checked)
                a.toggled.connect(fn)
            else:
                a.triggered.connect(lambda _c=False: fn())
            if menu is not None:
                menu.addAction(a)
            else:
                self.addAction(a)
            self.actions_by_name[name] = a
            return a

        f = mb.addMenu("&File")
        act(f, "new", "&New project", self.new_project, "Ctrl+N")
        act(f, "open", "&Open project...", self.open_dialog, "Ctrl+O")
        self.recent_menu = f.addMenu("Open &recent")
        self.recent_menu.aboutToShow.connect(self._fill_recent)
        act(f, "save", "&Save", self.save, "Ctrl+S")
        act(f, "saveas", "Save &as...", self.save_as, "Ctrl+Shift+S")
        f.addSeparator()
        act(f, "import", "&Import media...", self.import_dialog, "Ctrl+I")
        act(f, "export", "&Export video...", self.export, "Ctrl+E")
        act(f, "jobs", "Show &jobs", self.show_jobs)
        f.addSeparator()
        act(f, "settings", "Project se&ttings...", self.project_settings)
        f.addSeparator()
        act(f, "quit", "&Quit", self.close, "Ctrl+Q")

        e = mb.addMenu("&Edit")
        self.undo_action = act(e, "undo", "&Undo", self.undo, "Ctrl+Z")
        self.redo_action = act(e, "redo", "&Redo", self.redo, ["Ctrl+Shift+Z", "Ctrl+Y"])
        e.addSeparator()
        act(e, "split", "&Split at playhead", self.split_playhead, ["Ctrl+B", "Ctrl+\\"])
        act(e, "ripple", "Ripple &delete", self.ripple_delete_selected, "Delete")
        act(e, "lift", "Delete leaving a &gap", self.lift_selected, "Backspace")
        act(e, "silence", "Remove &silence...", self.remove_silence)
        act(e, "enable", "Enable / disable clips", self.toggle_enabled, "D")
        act(e, "link", "&Link / unlink", self.toggle_link, "Ctrl+Alt+L")
        e.addSeparator()
        act(e, "selall", "Select &all", self.select_all, "Ctrl+A")
        act(e, "selnone", "Deselect", lambda: self.select([]), "Escape")

        t = mb.addMenu("&Timeline")
        tools = QActionGroup(self)
        for name, text, key in (("select", "&Select tool", "A"), ("blade", "&Blade tool", "B"),
                                ("trim", "&Trim tool", "T")):
            a = act(t, "tool_" + name, text, lambda n=name: self.set_tool(n), key)
            a.setCheckable(True)
            a.setChecked(name == "select")
            tools.addAction(a)
        t.addSeparator()
        act(t, "insert", "&Insert source clip", lambda: self.source_edit("insert"), "F9")
        act(t, "overwrite", "&Overwrite source clip", lambda: self.source_edit("overwrite"), "F10")
        act(t, "append", "&Append source clip", lambda: self.source_edit("append"), "F12")
        t.addSeparator()
        act(t, "title", "Add &title", lambda: self.add_title(), "Ctrl+Shift+T")
        act(t, "transition", "Add trans&ition", lambda: self.add_transition(), "Ctrl+T")
        act(t, "addv", "Add &video track", lambda: self.add_track("video"))
        act(t, "adda", "Add a&udio track", lambda: self.add_track("audio"))
        t.addSeparator()
        self.snap_action = act(t, "snap", "S&napping", self.set_snapping, "N", True,
                               self.snapping)
        self.linksel_action = act(t, "linksel", "Lin&ked selection", self.set_linked_selection,
                                  "Ctrl+Shift+L", True, self.linked_selection)
        t.addSeparator()
        act(t, "zin", "Zoom in", lambda: self.timeline.set_zoom(self.timeline.ppf * 1.5),
            ["+", "="])
        act(t, "zout", "Zoom out", lambda: self.timeline.set_zoom(self.timeline.ppf / 1.5), "-")
        act(t, "zfit", "Zoom to fit", lambda: self.timeline.zoom_fit(), "Shift+Z")

        pb = mb.addMenu("&Playback")
        act(pb, "play", "Play / pause", lambda: self.viewer().toggle(), "Space")
        act(pb, "j", "Play backwards", lambda: self.viewer().shuttle_back(), "J")
        act(pb, "k", "Stop", lambda: self.viewer().stop(), "K")
        act(pb, "l", "Play forwards / faster", lambda: self.viewer().shuttle_forward(), "L")
        pb.addSeparator()
        act(pb, "markin", "Mark &In", lambda: self.mark("in"), "I")
        act(pb, "markout", "Mark &Out", lambda: self.mark("out"), "O")
        act(pb, "clearmarks", "Clear In and Out", lambda: self.mark("clear"), "Alt+X")
        pb.addSeparator()
        act(pb, "prevf", "Previous frame", lambda: self.step(-1), "Left")
        act(pb, "nextf", "Next frame", lambda: self.step(1), "Right")
        act(pb, "prevs", "Back one second", lambda: self.step(-round(self.project.fps)),
            "Shift+Left")
        act(pb, "nexts", "Forward one second", lambda: self.step(round(self.project.fps)),
            "Shift+Right")
        act(pb, "prevedit", "Previous edit point", lambda: self.jump_edit(-1), "Up")
        act(pb, "nextedit", "Next edit point", lambda: self.jump_edit(1), "Down")
        act(pb, "home", "Go to start", lambda: self.go_end(False), "Home")
        act(pb, "end", "Go to end", lambda: self.go_end(True), "End")
        pb.addSeparator()
        self.source_action = act(pb, "activesrc", "Source viewer active",
                                 lambda: self.set_active("source"), "Shift+1")
        act(pb, "activeprog", "Timeline viewer active", lambda: self.set_active("program"),
            "Shift+2")

        h = mb.addMenu("&Help")
        act(h, "keys", "&Keyboard shortcuts", lambda: ShortcutsDialog(self).exec(), "F1")
        act(h, "about", "&About Reel", self.about)

    def _player_keys(self, which: str) -> dict:
        """mpv key names -> actions, for when the native video window has focus."""
        names = {"SPACE": "play", "j": "j", "k": "k", "l": "l", "i": "markin", "o": "markout",
                 "LEFT": "prevf", "RIGHT": "nextf", "UP": "prevedit", "DOWN": "nextedit",
                 "HOME": "home", "END": "end", "DEL": "ripple", "BS": "lift", "F9": "insert",
                 "F10": "overwrite", "F12": "append", "ctrl+z": "undo", "ctrl+y": "redo",
                 "ctrl+b": "split", "ctrl+s": "save", "a": "tool_select", "b": "tool_blade",
                 "t": "tool_trim", "n": "snap"}
        return {k: (lambda n=n: self.actions_by_name[n].trigger()) for k, n in names.items()}

    def _start_players(self) -> None:
        for name, v in (("source", self.source), ("program", self.program)):
            if v.start_player():
                v.bind_keys(self._player_keys(name))
        self.program.fps = self.project.fps
        self._update_preview()

    # ================================================================== state helpers
    def status(self, text: str) -> None:
        self.status_label.setText(text)

    def viewer(self) -> Viewer:
        return self.source if self.active == "source" else self.program

    def set_active(self, which: str) -> None:
        self.active = which
        self.source.set_active(which == "source")
        self.program.set_active(which == "program")

    def activate_program(self) -> None:
        if self.active != "program":
            self.set_active("program")

    def is_offline(self, m: Media) -> bool:
        return m.id in self._offline

    def set_tool(self, tool: str) -> None:
        self.tool = tool
        self.tool_btns[tool].setChecked(True)
        self.actions_by_name["tool_" + tool].setChecked(True)
        self.status({"select": "Select tool", "blade": "Blade tool: click a clip to cut it",
                     "trim": "Trim tool: drag edges to ripple-trim, drag clips to slip"}[tool])

    def set_snapping(self, on: bool) -> None:
        self.snapping = bool(on)
        for w in (getattr(self, "snap_btn", None), getattr(self, "snap_action", None)):
            if w is None:
                continue
            w.blockSignals(True)
            w.setChecked(self.snapping)
            w.blockSignals(False)
        settings().set("timeline.snapping", self.snapping)

    def set_linked_selection(self, on: bool) -> None:
        self.linked_selection = bool(on)
        for w in (getattr(self, "linksel_btn", None), getattr(self, "linksel_action", None)):
            if w is None:
                continue
            w.blockSignals(True)
            w.setChecked(self.linked_selection)
            w.blockSignals(False)
        settings().set("timeline.linked_selection", self.linked_selection)

    def set_target(self, track: Track) -> None:
        if track.kind == "video":
            self.target_video = track.id
        else:
            self.target_audio = track.id
        self.timeline.update()

    def target(self, kind: str) -> Track:
        t = self.project.track(self.target_video if kind == "video" else self.target_audio)
        if t is None or t.kind != kind:
            t = self.project.track_list(kind)[0]
        return t

    def expand_linked(self, clips: list[Clip]) -> list[Clip]:
        if not self.linked_selection:
            return list(clips)
        out, seen = [], set()
        for c in clips:
            for x in self.project.linked(c):
                if x.id not in seen:
                    seen.add(x.id)
                    out.append(x)
        return out

    def selected_clips(self) -> list[Clip]:
        return [c for c in (self.project.clip(i) for i in sorted(self.selected)) if c is not None]

    def select(self, ids, transition: int | None = None) -> None:
        self.selected = set(ids)
        self.selected_transition = transition
        self.inspector.rebuild()
        self.timeline.update()

    def select_all(self) -> None:
        self.select({c.id for c in self.project.clips()})

    # ================================================================== change tracking
    def commit(self, label: str, refresh_inspector: bool = True) -> None:
        self.history.commit(self.project, label)
        self.project_changed()
        if refresh_inspector:
            self.selected = {i for i in self.selected if self.project.clip(i) is not None}
            if self.selected_transition and not (self.project.clip(self.selected_transition)
                                                 and self.project.clip(self.selected_transition).transition):
                self.selected_transition = None
            self.inspector.rebuild()
        if label:
            self.status(label)

    def project_changed(self, record: bool = True) -> None:
        self.timeline.update()
        self.timeline_panel.sync()
        self.program.fps = self.project.fps
        self.program.duration = self.project.duration() / self.project.fps
        self._preview_timer.start()
        self._update_title()

    def _update_title(self) -> None:
        name = Path(self.project.path).name if self.project.path else self.project.name
        dirty = "*" if self.history.dirty() else ""
        self.setWindowTitle(f"{dirty}{name} - {APP_NAME}")
        self.undo_action.setEnabled(self.history.can_undo())
        self.redo_action.setEnabled(self.history.can_redo())
        self.undo_action.setText(f"&Undo {self.history.undo_label()}".strip())
        self.redo_action.setText(f"&Redo {self.history.redo_label()}".strip())

    def refresh_all(self) -> None:
        self._offline = {m.id for m in self.project.missing_media()}
        self.pool.refresh()
        self.selected = {i for i in self.selected if self.project.clip(i) is not None}
        self.inspector.rebuild()
        self.project_changed()
        self.tc_label.setText(self.project.timecode(self.project.playhead))
        self._sync_zoom_slider()

    def set_project(self, p: Project, keep_selection: bool = False) -> None:
        self.project = p
        if not keep_selection:
            self.selected = set()
            self.selected_transition = None
        if self.project.track(self.target_video) is None:
            self.target_video = p.video_tracks[0].id
        if self.project.track(self.target_audio) is None:
            self.target_audio = p.audio_tracks[0].id
        self.refresh_all()

    def undo(self) -> None:
        self.inspector.flush()
        p = self.history.undo()
        if p is not None:
            p.path = self.project.path
            self.set_project(p, keep_selection=True)
            self.status("Undone")

    def redo(self) -> None:
        self.inspector.flush()
        p = self.history.redo()
        if p is not None:
            p.path = self.project.path
            self.set_project(p, keep_selection=True)
            self.status("Redone")

    # ================================================================== analysis
    def _analyse(self, media: Media, kind: str, fn, store) -> None:
        key = (media.id, kind)
        if key in self._pending or self.is_offline(media):
            return
        self._pending.add(key)

        def done(res, media=media):
            self._pending.discard(key)
            store(media, None if isinstance(res, Exception) else res)
        run_in_thread(fn, done)

    def request_thumbs(self, media: Media) -> None:
        def store(m, img):
            self.thumbs[m.id] = img if img is not None else False
            self.timeline.update()
        self._analyse(media, "thumbs", lambda: thumbnails(media), store)

    def request_wave(self, media: Media) -> None:
        def store(m, peaks):
            self.waves[m.id] = peaks or b""
            self.timeline.update()
        self._analyse(media, "wave", lambda: waveform(media.path), store)

    def request_poster(self, media: Media) -> None:
        self._analyse(media, "poster", lambda: poster(media),
                      lambda m, img: img is not None and self.pool.set_poster(m.id, img))

    # ================================================================== preview
    def _update_preview(self) -> None:
        if self.project.duration() <= 0:
            self.preview.update(self.project, 0, self._preview_height())
            self.program.unload()
            self.program.duration = 0
            self.preview_label.setText("")
            return
        self.preview.update(self.project, self.project.playhead, self._preview_height())
        self._show_preview_status()
        self._reload_timer.start(150)

    def _preview_height(self) -> int:
        return int(settings().get("preview.height", 360))

    def _show_preview_status(self) -> None:
        total = len(self.preview.chunks)
        ready = self.preview.ready_count()
        if total and ready < total:
            self.preview_label.setText(f"Preview: rendering {ready}/{total}")
            self.program.status.setText(f"rendering {ready}/{total}")
        else:
            self.preview_label.setText("Preview up to date" if total else "")
            self.program.status.setText("")

    def _chunk_ready(self, chunk) -> None:
        self._show_preview_status()
        if not self._reload_timer.isActive():
            self._reload_timer.start(2000 if self.program.playing() else 250)

    def _reload_program(self) -> None:
        if self.program.player is None:
            return
        edl = self.preview.write_edl()
        if edl is None:
            self.program.unload()
            return
        playing = self.program.playing() and self.program._shuttle > 0
        t = self.project.playhead / self.project.fps
        if playing:
            t = self.program.player.position()
        self.program.fps = self.project.fps
        self.program.duration = self.project.duration() / self.project.fps
        self.program.load(edl, start=t, paused=not playing)

    def _program_pos(self, t: float) -> None:
        f = min(round(t * self.project.fps), max(0, self.project.duration()))
        if f != self.project.playhead:
            self.project.playhead = f
            self.tc_label.setText(self.project.timecode(f))
            if self.program.playing():
                self.timeline.ensure_visible(f)
            self.timeline.update()

    def seek_frame(self, frame: int) -> None:
        frame = max(0, frame)
        self.project.playhead = frame
        self.tc_label.setText(self.project.timecode(frame))
        self.program.fps = self.project.fps
        self.program.duration = self.project.duration() / self.project.fps
        if self.program.playing():
            self.program.stop()
        self.program.seek(frame / self.project.fps)
        self.project.playhead = frame        # seek() may clamp; the playhead may sit past the end
        self.timeline.update()

    # ================================================================== transport
    def step(self, frames: int) -> None:
        if self.active == "source":
            self.source.step(frames)
        else:
            self.seek_frame(self.project.playhead + frames)
            self.timeline.ensure_visible(self.project.playhead)

    def jump_edit(self, direction: int) -> None:
        pts = ops.edit_points(self.project)
        ph = self.project.playhead
        if direction > 0:
            nxt = next((p for p in pts if p > ph), None)
        else:
            nxt = next((p for p in reversed(pts) if p < ph), None)
        if nxt is not None:
            self.set_active("program")
            self.seek_frame(nxt)
            self.timeline.ensure_visible(nxt)

    def go_end(self, end: bool) -> None:
        if self.active == "source":
            self.source.seek(self.source.duration if end else 0)
        else:
            self.seek_frame(self.project.duration() if end else 0)
            self.timeline.ensure_visible(self.project.playhead)

    def mark(self, which: str) -> None:
        if self.active == "source" and self.source_media:
            t = self.source.position()
            if which == "in":
                self.source_in = t
                if self.source_out is not None and self.source_out <= t:
                    self.source_out = None
            elif which == "out":
                self.source_out = t
                if self.source_in is not None and self.source_in >= t:
                    self.source_in = None
            else:
                self.source_in = self.source_out = None
            self.source.scrub.mark_in, self.source.scrub.mark_out = self.source_in, self.source_out
            self.source.scrub.update()
            self._source_status()
            return
        p = self.project
        if which == "in":
            p.mark_in = p.playhead
            if p.mark_out is not None and p.mark_out < p.mark_in:
                p.mark_out = None
        elif which == "out":
            p.mark_out = p.playhead
            if p.mark_in is not None and p.mark_in > p.mark_out:
                p.mark_in = None
        else:
            p.mark_in = p.mark_out = None
        self.commit({"in": "Mark In", "out": "Mark Out"}.get(which, "Clear marks"),
                    refresh_inspector=False)

    def _source_status(self) -> None:
        m = self.project.media_by_id(self.source_media) if self.source_media else None
        if m is None:
            self.source.status.setText("")
            return
        a = self.source_in or 0.0
        b = self.source_out if self.source_out is not None else m.duration
        self.source.status.setText(f"In-Out {max(0.0, b - a):.2f} s" if not m.still else "Photo")

    # ================================================================== source viewer
    def open_in_source(self, media_id: str, at: float = 0.0) -> None:
        m = self.project.media_by_id(media_id)
        if m is None:
            return
        if self.is_offline(m):
            QMessageBox.warning(self, APP_NAME, f"{m.name} is offline:\n{m.path}")
            return
        if self.source_media != media_id:
            self.source_in = self.source_out = None
        self.source_media = media_id
        self.source.fps = m.fps or self.project.fps
        self.source.duration = m.duration if not m.still else 0.0
        self.source.scrub.duration = m.duration
        self.source.scrub.mark_in, self.source.scrub.mark_out = self.source_in, self.source_out
        self.source.title.setText(f"Source: {m.name}")
        self.source.load(m.path, start=at)
        self.set_active("source")
        self._source_status()

    def open_clip_in_source(self, clip: Clip) -> None:
        if clip.kind == "title" or not clip.media:
            return
        m = self.project.media_by_id(clip.media)
        if m is None:
            return
        self.source_in = None if m.still else clip.src_in
        self.source_out = None if m.still else clip.src_out(self.project.fps)
        keep_in, keep_out = self.source_in, self.source_out
        self.source_media = None          # reload
        self.open_in_source(clip.media, at=clip.src_in)
        self.source_in, self.source_out = keep_in, keep_out
        self.source.scrub.mark_in, self.source.scrub.mark_out = keep_in, keep_out
        self.source.scrub.update()
        self._source_status()

    def source_edit(self, mode: str) -> None:
        m = self.project.media_by_id(self.source_media) if self.source_media else None
        if m is None:
            sel = self.pool.selected_ids()
            m = self.project.media_by_id(sel[0]) if sel else None
        if m is None:
            self.status("Open a clip in the source viewer first (double-click it in the media pool).")
            return
        p = self.project
        a = self.source_in or 0.0
        if m.still:
            n = m.frames(p.fps)
        else:
            b = self.source_out if self.source_out is not None else m.duration
            n = max(1, math.floor((b - a) * p.fps + 1e-6))
        start = p.duration() if mode == "append" else p.playhead
        self._adopt(m)
        clips = ops.make_clips(p, m, start, src_in=a, length=n)
        ops.place(p, clips, {"video": self.target("video"), "audio": self.target("audio")},
                  "insert" if mode == "insert" else "overwrite")
        self.selected = {c.id for c in clips}
        self.commit({"insert": "Insert", "overwrite": "Overwrite", "append": "Append"}[mode])
        self.seek_frame(start + n)
        self.timeline.ensure_visible(start + n)

    # ================================================================== media
    def import_dialog(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Import media", self._last_dir(),
                                                MEDIA_FILTER)
        if paths:
            settings().set("last_dir", str(Path(paths[0]).parent))
            self.import_files(paths)

    def _last_dir(self) -> str:
        return settings().get("last_dir") or str(Path.home() / "Videos")

    def import_files(self, paths: list[str], place_at=None) -> None:
        files: list[str] = []
        for p in paths:
            pp = Path(p)
            if pp.suffix.lower() == PROJECT_EXT:
                self.open_project(str(pp))
                return
            if pp.is_dir():
                files += [str(x) for x in sorted(pp.iterdir()) if x.is_file()]
            elif pp.is_file():
                files.append(str(pp))
        if not files:
            return
        self.status(f"Importing {len(files)} file(s)...")

        def work():
            out, errors = [], []
            for f in files:
                try:
                    out.append(probe_media(f))
                except (ToolError, OSError) as e:
                    errors.append(f"{Path(f).name}: {e}")
            return out, errors

        def done(res):
            if isinstance(res, Exception):
                QMessageBox.warning(self, APP_NAME, str(res))
                return
            media, errors = res
            added = [self.project.add_media(m) for m in media]
            if added:
                self.pool.refresh()
                if place_at is not None:
                    track, frame, insert = place_at
                    self.drop_media(added, track, frame, insert, label="Import and add")
                else:
                    self.commit(f"Import {len(added)} file(s)", refresh_inspector=False)
            if errors:
                QMessageBox.warning(self, APP_NAME, "Some files couldn't be imported:\n\n"
                                    + "\n".join(errors[:12]))
        run_in_thread(work, done)

    def remove_media(self, ids: list[str]) -> None:
        used = [i for i in ids if any(c.media == i for c in self.project.clips())]
        if used and QMessageBox.question(
                self, APP_NAME, "Some of these files are used on the timeline. Remove them and "
                                "their clips?") != QMessageBox.StandardButton.Yes:
            return
        for i in ids:
            self.project.remove_media(i)
            if self.source_media == i:
                self.source_media = None
                self.source.unload()
        self.pool.refresh()
        self.commit("Remove media")

    def _adopt(self, m: Media) -> None:
        """A new, empty project takes its size and frame rate from the first video."""
        p = self.project
        if not self.fresh or p.duration() > 0 or not m.has_video or m.still:
            return
        self.fresh = False
        if m.width and m.height:
            p.width, p.height = m.width // 2 * 2, m.height // 2 * 2
        if m.fps:
            p.fps = snap_fps(m.fps)
        self.status(f"Project set to {p.width}x{p.height}, {p.fps:g} fps (from {m.name}). "
                    "Change it in File > Project settings.")

    def drop_tracks(self, row: Track | None, media: Media) -> tuple[Track | None, Track | None]:
        p = self.project
        if row is not None and row.kind == "video":
            vt = row
            i = p.video_tracks.index(row)
            at = self.target("audio")
            if i < len(p.audio_tracks) and not p.audio_tracks[i].lock and at.id == p.audio_tracks[0].id:
                at = p.audio_tracks[i]
        elif row is not None:
            at = row
            vt = self.target("video")
        else:
            vt, at = self.target("video"), self.target("audio")
        return (None if vt.lock else vt), (None if at.lock else at)

    def drop_media(self, media: list[Media], track: Track | None, frame: int, insert: bool,
                   label: str = "Add clips") -> None:
        p = self.project
        if not media:
            return
        self._adopt(media[0])
        new_ids = set()
        for m in media:
            if self.is_offline(m):
                continue
            vt, at = self.drop_tracks(track, m)
            vt = vt or ops.target_track(p, "video", None)
            at = at or ops.target_track(p, "audio", None)
            clips = ops.make_clips(p, m, frame)
            ops.place(p, clips, {"video": vt, "audio": at}, "insert" if insert else "overwrite")
            new_ids |= {c.id for c in clips}
            frame = max(c.end for c in clips)
        self.selected = new_ids
        self.commit(label)

    def append_media(self, ids: list[str]) -> None:
        media = [m for m in (self.project.media_by_id(i) for i in ids) if m]
        self.drop_media(media, None, self.project.duration(), False, "Append to timeline")

    # ================================================================== edits
    def move_clips(self, clips: list[Clip], delta: int, dtrack: int,
                   lead_kind: str = "video") -> None:
        """Move clips; ``dtrack`` applies to tracks of the dragged clip's kind (its linked
        partners of the other kind stay on their tracks)."""
        kinds = {"video": 0, "audio": 0, lead_kind: dtrack}
        if ops.move_clips(self.project, clips, delta, kinds):
            self.commit("Move")
        else:
            self.project_changed()
            self.status("Can't move there (locked track, no track there, or before the start).")

    def trim_clips(self, clips: list[Clip], edge: str, delta: int, ripple: bool) -> None:
        applied = ops.trim(self.project, clips, edge, delta, ripple)
        if applied:
            self.commit("Ripple trim" if ripple else "Trim")

    def blade(self, clip: Clip, frame: int) -> None:
        targets = self.expand_linked([clip])
        targets = [c for c in targets if not self.project.track_of(c).lock]
        if ops.split_linked(self.project, targets, frame):
            self.commit("Split")

    def split_playhead(self) -> None:
        f = self.project.playhead
        sel = [c for c in self.selected_clips() if c.start < f < c.end]
        if sel:
            done = ops.split_linked(self.project, self.expand_linked(sel), f)
        else:
            done = ops.split_at(self.project, f)
        if done:
            self.commit("Split at playhead")
        else:
            self.status("Nothing to split at the playhead.")

    def remove_silence(self) -> None:
        """Cut the quiet parts of the selected clips (or of every sound clip)."""
        from PySide6.QtWidgets import QInputDialog
        from reel import silence
        chosen = self.selected_clips() or self.project.clips()
        clips = silence.sound_clips(self.project, chosen)
        if not clips:
            self.status("No clips with sound to check.")
            return
        levels = [("Normal (quieter than -35 dB for 0.6 s)", -35.0, 0.6),
                  ("Only long pauses (1.2 s)", -35.0, 1.2),
                  ("Aggressive (-30 dB, 0.35 s)", -30.0, 0.35),
                  ("Noisy recording (-25 dB, 0.6 s)", -25.0, 0.6)]
        what = "the selected clips" if self.selected else "the whole timeline"
        name, ok = QInputDialog.getItem(self, "Remove silence",
                                        f"Cut the quiet parts out of {what}.\n"
                                        "Everything after each cut moves left (Undo puts it back).",
                                        [lv[0] for lv in levels], 0, False)
        if not ok:
            return
        _, db, secs = next(lv for lv in levels if lv[0] == name)
        paths = {}
        for c in clips:
            m = self.project.media_by_id(c.media)
            if m is not None and Path(m.path).exists():
                paths[m.id] = m.path
        self.status("Listening for silence...")

        def work():
            return {mid: silence.detect(p, db, secs, os.path.getmtime(p))
                    for mid, p in paths.items()}

        def done(res) -> None:
            if isinstance(res, Exception):
                self.status(f"Couldn't check the sound: {res}")
                return
            ranges = silence.timeline_ranges(self.project, clips, res)
            if not ranges:
                self.status("No silence found.")
                return
            removed = silence.cut_ranges(self.project, ranges)
            self.selected = set()
            self.commit("Remove silence")
            self.status(f"Removed {len(ranges)} quiet parts "
                        f"({removed / self.project.fps:.1f} s).")
        run_in_thread(work, done)

    def lift_selected(self) -> None:
        if self.selected_transition:
            c = self.project.clip(self.selected_transition)
            if c is not None:
                self.remove_transition(c)
            return
        clips = self.selected_clips()
        if clips:
            ops.lift(self.project, clips)
            self.selected = set()
            self.commit("Delete")

    def ripple_delete_selected(self) -> None:
        if self.selected_transition:
            self.lift_selected()
            return
        clips = self.selected_clips()
        if clips:
            ops.ripple_delete(self.project, clips)
            self.selected = set()
            self.commit("Ripple delete")
        else:
            t = self.target("video")
            for tr in (self.target("video"), self.target("audio")):
                if ops.close_gap(self.project, tr, self.project.playhead):
                    t = tr
                    self.commit("Close gap")
                    return
            self.status("Select clips to delete (or put the playhead in a gap).")

    def close_gap(self, track: Track, frame: int) -> None:
        if ops.close_gap(self.project, track, frame):
            self.commit("Close gap")

    def toggle_enabled(self) -> None:
        clips = self.selected_clips()
        if not clips:
            return
        on = not all(c.enabled for c in clips)
        for c in clips:
            c.enabled = on
        self.commit("Enable clips" if on else "Disable clips")

    def link_selected(self) -> None:
        ops.link(self.project, self.selected_clips())
        self.commit("Link")

    def unlink_selected(self) -> None:
        ops.unlink(self.project, self.selected_clips())
        self.commit("Unlink")

    def toggle_link(self) -> None:
        clips = self.selected_clips()
        if not clips:
            return
        if any(c.link for c in clips):
            self.unlink_selected()
        elif len(clips) > 1:
            self.link_selected()

    def add_track(self, kind: str) -> None:
        t = self.project.add_track(kind)
        self.commit(f"Add {self.project.track_name(t)}")

    def remove_track(self, t: Track) -> None:
        if t.clips and QMessageBox.question(
                self, APP_NAME, f"Delete {self.project.track_name(t)} and its "
                                f"{len(t.clips)} clip(s)?") != QMessageBox.StandardButton.Yes:
            return
        if self.project.remove_track(t.id):
            self.commit("Delete track")

    def toggle_track(self, t: Track, key: str) -> None:
        setattr(t, key, not getattr(t, key))
        label = {"mute": "Hide track" if t.kind == "video" else "Mute track",
                 "solo": "Solo track", "lock": "Lock track"}[key]
        self.commit(label, refresh_inspector=False)

    def add_title(self, frame: int | None = None) -> None:
        p = self.project
        frame = p.playhead if frame is None else frame
        n = p.frames(5.0)
        track = None
        for t in p.video_tracks[1:]:
            if not t.lock and all(c.end <= frame or c.start >= frame + n for c in t.clips):
                track = t
                break
        if track is None:
            track = p.add_track("video")
        c = ops.add_title(p, track, frame)
        self.selected = {c.id}
        self.selected_transition = None
        self.commit("Add title")

    def add_transition(self, clip: Clip | None = None, kind: str = "dissolve") -> None:
        p = self.project
        if clip is None:
            cands = [c for c in self.selected_clips()
                     if p.track_of(c).previous(c) is not None and c.transition is None]
            if cands:
                clip = cands[0]
            else:
                best = None
                for t in [self.target("video"), *p.video_tracks, self.target("audio"),
                          *p.audio_tracks]:
                    c = ops.cut_near(p, t, p.playhead)
                    if c is not None and (best is None or abs(c.start - p.playhead)
                                          < abs(best.start - p.playhead)):
                        best = c
                clip = best
        if clip is None:
            self.status("No cut to put a transition on: two clips must touch on a track.")
            return
        group = self.expand_linked([clip])
        ok = False
        for c in group:
            t = p.track_of(c)
            if t.previous(c) is not None and (c is clip or c.start == clip.start):
                ok = ops.add_transition(p, c, kind if t.kind == "video" else "dissolve") or ok
        if ok:
            self.selected_transition = clip.id
            self.selected = set()
            self.commit("Add transition")

    def remove_transition(self, clip: Clip) -> None:
        for c in self.expand_linked([clip]):
            if c.start == clip.start:
                c.transition = None
        if self.selected_transition == clip.id:
            self.selected_transition = None
        self.commit("Remove transition")

    def set_transition_kind(self, clip: Clip, kind: str) -> None:
        if clip.transition is not None:
            clip.transition.kind = kind
            self.commit("Transition type")

    def quick_fades(self, clip: Clip) -> None:
        for c in self.expand_linked([clip]):
            c.fade_in = c.fade_out = min(0.5, c.length / self.project.fps / 3)
        self.commit("Fade in / out")

    # ================================================================== files
    def open_paths(self, paths: list[str]) -> None:
        proj = [p for p in paths if Path(p).suffix.lower() == PROJECT_EXT]
        if proj:
            self.open_project(proj[0])
        media = [p for p in paths if Path(p).suffix.lower() != PROJECT_EXT]
        if media:
            self.import_files(media)

    def maybe_save(self) -> bool:
        self.inspector.flush()
        if not self.history.dirty():
            return True
        r = QMessageBox.question(self, APP_NAME, "Save the changes to this project?",
                                 QMessageBox.StandardButton.Save
                                 | QMessageBox.StandardButton.Discard
                                 | QMessageBox.StandardButton.Cancel)
        if r == QMessageBox.StandardButton.Save:
            return self.save()
        return r == QMessageBox.StandardButton.Discard

    def new_project(self) -> None:
        if not self.maybe_save():
            return
        s = settings()
        p = Project.new(width=int(s.get("project.width", 1920)),
                        height=int(s.get("project.height", 1080)),
                        fps=float(s.get("project.fps", 30.0)))
        self.history = ops.History(p)
        self.fresh = True
        self.source_media = None
        self.source.unload()
        self.set_project(p)
        self.timeline.zoom_fit()

    def open_dialog(self) -> None:
        if not self.maybe_save():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Open project", self._last_dir(),
                                              f"Reel projects (*{PROJECT_EXT})")
        if path:
            self.open_project(path, ask=False)

    def open_project(self, path: str, ask: bool = True) -> bool:
        if ask and not self.maybe_save():
            return False
        try:
            p = Project.load(path)
        except ValueError as e:
            QMessageBox.warning(self, APP_NAME, str(e))
            return False
        self.history = ops.History(p)
        self.fresh = False
        self.source_media = None
        self.source.unload()
        self.thumbs.clear()
        self.waves.clear()
        self.set_project(p)
        self.timeline.zoom_fit()
        settings().add_recent(str(Path(path).resolve()))
        settings().save()
        missing = self.project.missing_media()
        if missing:
            QMessageBox.warning(self, APP_NAME, "Some media files can't be found (shown in red):\n\n"
                                + "\n".join(m.path for m in missing[:10]))
        self.status(f"Opened {Path(path).name}")
        return True

    def save(self) -> bool:
        if not self.project.path:
            return self.save_as()
        return self._save_to(self.project.path)

    def save_as(self) -> bool:
        start = self.project.path or str(Path(self._last_dir()) / f"{self.project.name}{PROJECT_EXT}")
        path, _ = QFileDialog.getSaveFileName(self, "Save project", start,
                                              f"Reel projects (*{PROJECT_EXT})")
        if not path:
            return False
        if not path.lower().endswith(PROJECT_EXT):
            path += PROJECT_EXT
        if self.project.name == "Untitled":
            self.project.name = Path(path).stem
        return self._save_to(path)

    def _save_to(self, path: str) -> bool:
        self.inspector.flush()
        try:
            self.project.save(path)
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"The project couldn't be saved:\n{e}")
            return False
        self.history.mark_saved()
        settings().add_recent(str(Path(path).resolve()))
        settings().save()
        self._update_title()
        self.status(f"Saved {Path(path).name}")
        return True

    def _fill_recent(self) -> None:
        self.recent_menu.clear()
        recent = settings().get("recent", [])
        for path in recent:
            a = self.recent_menu.addAction(path, lambda p=path: self.open_project(p))
            a.setEnabled(Path(path).exists())
        if not recent:
            self.recent_menu.addAction("(none)").setEnabled(False)

    def project_settings(self) -> None:
        dlg = ProjectDialog(self.project, self)
        if dlg.exec():
            v = dlg.values()
            p = self.project
            p.name = v["name"]
            p.width, p.height = v["width"], v["height"]
            ops.change_fps(p, v["fps"])
            self.fresh = False
            s = settings()
            s.set("project.width", p.width)
            s.set("project.height", p.height)
            s.set("project.fps", p.fps)
            self.commit("Project settings")

    # ================================================================== export
    def show_jobs(self):
        if self.jobs is None:
            from flicker.toolsui.jobwindow import JobWindow
            from reel.branding import app_icon
            self.jobs = JobWindow("Reel", app_icon(), app_icon())
        self.jobs.show()
        self.jobs.raise_()
        return self.jobs

    def export(self) -> None:
        self.inspector.flush()
        if self.project.duration() <= 0:
            QMessageBox.information(self, APP_NAME, "The timeline is empty: add some clips first.")
            return
        dlg = ExportDialog(self.project, self)
        if not dlg.exec():
            return
        out = dlg.out_path()
        if Path(out).exists() and QMessageBox.question(
                self, APP_NAME, f"{Path(out).name} exists. Replace it?") != \
                QMessageBox.StandardButton.Yes:
            return
        try:
            job = render.export_job(self.project, dlg.options(), out)
        except ToolError as e:
            QMessageBox.warning(self, APP_NAME, str(e))
            return
        self.show_jobs().add_jobs([job])
        self.status(f"Exporting to {out}")

    # ================================================================== misc
    def about(self) -> None:
        from reel import __version__
        QMessageBox.about(self, f"About {APP_NAME}",
                          f"<h3>{APP_NAME} {__version__}</h3><p>A timeline video editor, part "
                          "of the Flicker family. Playback by libmpv, rendering by FFmpeg.</p>"
                          "<p>Licensed under the GPL v3 or later.</p>")

    def closeEvent(self, e) -> None:
        if not self.maybe_save():
            e.ignore()
            return
        if self.jobs is not None and not self.jobs.confirm_quit():
            e.ignore()
            return
        if self.jobs is not None:
            self.jobs.queue.cancel_all()
            self.jobs.tray.hide()
        s = settings()
        s.set("ui.geometry", bytes(self.saveGeometry()).hex())
        s.save()
        self.source.shutdown()
        self.program.shutdown()
        self.preview.shutdown()
        self.preview.clear_cache()
        e.accept()
        from PySide6.QtWidgets import QApplication
        QApplication.instance().quit()

    def sizeHint(self) -> QSize:
        return QSize(1500, 920)
