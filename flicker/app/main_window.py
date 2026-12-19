"""Main player window: video, controls, menus, playlist panel and all player actions."""
from __future__ import annotations

import logging
import subprocess
import time
from pathlib import Path

from PySide6.QtCore import QByteArray, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QCursor, QKeySequence
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QInputDialog, QLabel, QListWidget,
                               QListWidgetItem, QMainWindow, QMenu, QMessageBox, QSizeGrip,
                               QSlider, QSplitter, QStackedWidget, QStyle, QTableWidget,
                               QTableWidgetItem, QToolButton, QVBoxLayout, QWidget, QDialog,
                               QHeaderView)

from flicker import APP_NAME, __version__
from flicker import playlist as pl
from flicker.app import shortcuts
from flicker.app.seekbar import SeekBar
from flicker.engine import PlayerBackend, create_backend
from flicker.log import mark
from flicker.settings import settings
from flicker.util import format_time, parse_time

log = logging.getLogger(__name__)

MEDIA_FILTER = (
    "Media files (*.mp4 *.mkv *.webm *.avi *.mov *.m4v *.wmv *.flv *.ts *.m2ts *.mpg *.mpeg "
    "*.3gp *.ogv *.mp3 *.flac *.wav *.m4a *.aac *.ogg *.opus *.wma *.aiff *.alac "
    "*.m3u *.m3u8 *.pls *.xspf);;All files (*)")
SUB_FILTER = "Subtitles (*.srt *.ass *.ssa *.vtt *.sub *.idx *.sup *.smi);;All files (*)"
SPEEDS = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0, 4.0)
ASPECTS = (("Auto", None), ("16:9", "16:9"), ("4:3", "4:3"), ("21:9", "64:27"),
           ("1:1", "1:1"), ("2.35:1", "2.35:1"))
CROPS = (("None", None), ("16:9", 16 / 9), ("4:3", 4 / 3), ("21:9", 64 / 27),
         ("1.85:1", 1.85), ("2.35:1", 2.35), ("1:1", 1.0))


class VideoSurface(QWidget):
    """A native child window that mpv renders into directly (fastest path, full hwdec).

    mpv's own embedded window is disabled for input on Windows, so mouse clicks on the
    video land here, not in mpv: they are turned into the same signals mpv's mouse
    bindings would give (right-click menu, double-click full screen, wheel volume...)."""
    right_clicked = Signal()
    double_clicked = Signal()
    wheel = Signal(int)                # +1 up, -1 down
    back = Signal()
    forward = Signal()
    moved = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setObjectName("VideoSurface")      # background = theme "video" colour
        self.setMinimumSize(160, 90)
        self.setMouseTracking(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)  # we show our own

    def mousePressEvent(self, e) -> None:
        b = e.button()
        if b == Qt.MouseButton.RightButton:
            self.right_clicked.emit()
        elif b == Qt.MouseButton.BackButton:
            self.back.emit()
        elif b == Qt.MouseButton.ForwardButton:
            self.forward.emit()
        else:
            super().mousePressEvent(e)

    def mouseDoubleClickEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit()
        else:
            super().mouseDoubleClickEvent(e)

    def wheelEvent(self, e) -> None:
        dy = e.angleDelta().y()
        if dy:
            self.wheel.emit(1 if dy > 0 else -1)

    def mouseMoveEvent(self, e) -> None:
        self.moved.emit()
        super().mouseMoveEvent(e)


class EmptyState(QWidget):
    """Shown when nothing is playing: the logo, a drop hint and recent files."""
    open_requested = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("EmptyState")          # coloured by the theme stylesheet
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.logo = QLabel()
        self.logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.logo.setAccessibleName("Flicker")
        hint = QLabel(self.tr("Drop a file here or press Ctrl+O"))
        hint.setObjectName("EmptyHint")            # larger text, set by the theme stylesheet
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.recent_label = QLabel(self.tr("Recent"))
        self.recent_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.recent = QListWidget()
        self.recent.setAccessibleName(self.tr("Recent files"))
        self.recent.setMaximumWidth(520)
        self.recent.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.recent.itemActivated.connect(lambda it: self.open_requested.emit(it.data(256)))
        self.recent.itemClicked.connect(lambda it: self.open_requested.emit(it.data(256)))
        lay = QVBoxLayout(self)
        lay.addStretch(2)
        lay.addWidget(self.logo)
        lay.addSpacing(14)
        lay.addWidget(hint)
        lay.addSpacing(18)
        lay.addWidget(self.recent_label)
        lay.addWidget(self.recent, 3, Qt.AlignmentFlag.AlignHCenter)
        lay.addStretch(1)

    def showEvent(self, event) -> None:
        # Rendered here (not in __init__) so it's sharp at the screen's real scale.
        from flicker.branding import logo_pixmap
        size = 112 if self.height() > 360 else 64      # smaller in the mini player
        self.logo.setPixmap(logo_pixmap(size, self.devicePixelRatioF()))
        super().showEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # Hide the logo when there's no room (mini player, tiny windows).
        self.logo.setVisible(self.height() > 260)

    def set_recent(self, entries: list[dict]) -> None:
        self.recent.clear()
        for e in entries[:8]:
            path = e["path"]
            name = e.get("title") or (path if pl.is_url(path) else Path(path).name)
            pos, dur = float(e.get("pos", 0)), float(e.get("dur", 0))
            if pos >= 10 and dur:
                name += f"   ({format_time(pos)} / {format_time(dur)})"
            it = QListWidgetItem(name)
            it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it.setData(256, path)       # Qt.UserRole
            it.setToolTip(path)
            self.recent.addItem(it)
        self.recent_label.setVisible(bool(entries))
        self.recent.setVisible(bool(entries))
        self.recent.setFixedHeight(min(8, len(entries)) * 28 + 4)


class _DragArea(QWidget):
    """Empty space in the controls that moves a borderless window when dragged."""

    def mousePressEvent(self, e) -> None:
        win = self.window()
        if e.button() == Qt.MouseButton.LeftButton and getattr(win, "_borderless", False):
            win.windowHandle().startSystemMove()
        super().mousePressEvent(e)


class MainWindow(QMainWindow):
    def __init__(self, files: list[str]) -> None:
        super().__init__()
        self.cfg = settings()
        self.setWindowTitle(APP_NAME)
        self.resize(1000, 620)
        self.setAcceptDrops(True)
        self._pending = files
        self.player: PlayerBackend | None = None
        self.pl = pl.Playlist(loop=pl.Loop(self.cfg.get("playback.loop", "off")))
        self.pl.set_shuffle(bool(self.cfg.get("playback.shuffle", False)))
        self._duration = 0.0
        self._position = 0.0
        self._current = ""
        self._tracks = []
        self._chapters = []
        self._ab: list[float | None] = [None, None]
        self._view = {"zoom": 0.0, "pan_x": 0.0, "pan_y": 0.0, "rotate": 0, "flip_h": False,
                      "flip_v": False, "aspect": None, "crop": None,
                      "eq": {k: 0 for k in ("brightness", "contrast", "saturation", "gamma",
                                            "hue")}}
        self._mini = False
        self._borderless = False
        self._normal_geometry = None
        self._file_actions: list[QAction] = []
        self.actions: dict[str, QAction] = {}
        self._effects = None
        self._sub_dialog = None
        self._instance = None
        self._instance_request.connect(self._on_instance_request)
        self.media = None
        from flicker.history import History
        self.history = History()

        self._build_ui()
        self._build_actions()
        self._build_menus()
        self._apply_theme()
        self._set_controls_enabled(False)
        # Plugins run in their own process; this only reads manifests (fast).
        from flicker.app.plugin_bridge import PlayerBridge
        from flicker.plugins.client import PluginManager
        self.plugin_bridge = PlayerBridge(self)
        self.plugins = PluginManager(self.plugin_bridge)
        self.plugin_bridge.manager = self.plugins
        self._started_current = False
        self._now_tags: dict = {}
        self._pos_events = QTimer(self, interval=1000, timeout=self._position_event)
        self.empty.set_recent(self.history.recent(int(self.cfg.get("general.recent_count", 15))))
        geo = self.cfg.get("ui.window")
        if self.cfg.get("general.remember_window", True) and isinstance(geo, str):
            self.restoreGeometry(QByteArray.fromHex(geo.encode()))
        # Remember where each file is, so it can resume (cheap: every 5 s).
        self._pos_timer = QTimer(self, interval=5000, timeout=self._remember_position)
        self._pos_timer.start()
        self._hist_timer = QTimer(self, interval=30000, timeout=self.history.save)
        self._hist_timer.start()
        # Start mpv now, before the window is shown: it opens the file on its own threads
        # while Qt shows and paints the window (libmpv itself was preloaded in main.py).
        self._init_player()

    # ================================================================ UI
    def _build_ui(self) -> None:
        self.stack = QStackedWidget()
        self.empty = EmptyState()
        self.empty.open_requested.connect(lambda p: self.open_paths([p]))
        self.video = VideoSurface()
        self.stack.addWidget(self.empty)
        self.stack.addWidget(self.video)

        from flicker.app.playlist_panel import PlaylistPanel
        self.panel = PlaylistPanel(self.pl)
        self.panel.play_requested.connect(self.play_index)
        self.panel.files_added.connect(lambda paths, row: self.open_paths(
            paths, play=not self.pl.items, at=None if row < 0 else row))
        self.panel.changed.connect(self._save_playlist_state)
        self.panel.info_requested.connect(self._media_info_for)
        # Sidebar: the playlist, plus any panels plugins add (as extra tabs).
        from PySide6.QtWidgets import QTabWidget
        self.sidebar = QTabWidget()
        self.sidebar.setDocumentMode(True)
        self.sidebar.setTabBarAutoHide(True)        # no tab bar while it's just the playlist
        self.sidebar.addTab(self.panel, self.tr("Playlist"))
        self.splitter = QSplitter()
        self.splitter.addWidget(self.stack)
        self.splitter.addWidget(self.sidebar)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setSizes([760, 260])
        self.sidebar.setVisible(bool(self.cfg.get("ui.playlist_visible", False)))

        # Icons come from the theme (see _apply_theme); buttons start without one.
        self._paused = True
        self._muted = False
        self.btn_play = self._button(self.tr("Play/Pause"))
        self.btn_stop = self._button(self.tr("Stop"))
        self.btn_prev = self._button(self.tr("Previous"))
        self.btn_next = self._button(self.tr("Next"))
        self.btn_mute = self._button(self.tr("Mute"))
        self.btn_playlist = self._button(self.tr("Playlist"))
        self.btn_full = self._button(self.tr("Fullscreen"))
        self.btn_settings = self._button(self.tr("Settings"))
        self.speed_label = QLabel("")
        self.speed_label.setToolTip(self.tr("Playback speed"))

        self.seek = SeekBar()
        from flicker.app.thumbs import ThumbnailProvider
        self.thumbs = ThumbnailProvider()
        self.seek.thumbs = self.thumbs
        self.thumbs.ready.connect(self.seek.thumbnail_ready)
        self.time_label = QLabel("0:00 / 0:00")
        self.time_label.setMinimumWidth(110)
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 200)
        self.volume.setValue(int(self.cfg.get("playback.volume", 100)))
        self.volume.setFixedWidth(100)
        self.volume.setAccessibleName(self.tr("Volume"))
        self.volume.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.volume.setToolTip(f"{self.volume.value()}%")

        self.elapsed_label = QLabel("--:--")
        self.elapsed_label.setToolTip(self.tr("Elapsed time"))
        self.remaining_label = QLabel("--:--")
        self.remaining_label.setToolTip(self.tr("Remaining time"))
        for lab in (self.elapsed_label, self.remaining_label):
            lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lab.setMinimumWidth(48)

        self.grip = QSizeGrip(self)
        self.grip.hide()
        # Control id (see flicker/controlbar.py) -> widget. Single-use widgets live here;
        # optional buttons are created the first time a layout uses them, and layout
        # helpers (spacer, gap, separator) are made fresh for every layout.
        self.control_widgets = {
            "play": self.btn_play, "stop": self.btn_stop, "prev": self.btn_prev,
            "next": self.btn_next, "time": self.time_label, "seekbar": self.seek,
            "elapsed": self.elapsed_label, "remaining": self.remaining_label,
            "speed": self.speed_label, "playlist": self.btn_playlist, "mute": self.btn_mute,
            "volume": self.volume, "fullscreen": self.btn_full, "settings": self.btn_settings}
        # Buttons plugins add (see flicker/app/plugin_bridge.py); hidden while there are none.
        from flicker.app.plugin_bridge import PluginControls
        self.plugin_controls = PluginControls()
        self.control_widgets["plugins"] = self.plugin_controls
        self._layout_helpers: list[QWidget] = []
        self.btn_playlist.setCheckable(True)

        self.controls = QWidget()
        self.controls.setObjectName("ControlBar")
        self.controls.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.controls.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.controls.customContextMenuRequested.connect(self._controls_context_menu)
        col = QVBoxLayout(self.controls)
        col.setContentsMargins(0, 2, 0, 0)
        col.setSpacing(0)
        from flicker.controlbar import MAX_ROWS
        self.control_rows: list[QHBoxLayout] = []
        for _ in range(MAX_ROWS):
            row = QHBoxLayout()
            row.setSpacing(2)
            col.addLayout(row)
            self.control_rows.append(row)

        central = QWidget()
        central.setObjectName("Central")
        self.central_layout = QVBoxLayout(central)
        self.central_layout.setContentsMargins(0, 0, 0, 0)
        self.central_layout.setSpacing(0)
        self.central_layout.addWidget(self.splitter, 1)
        self.central_layout.addWidget(self.controls)
        self.setCentralWidget(central)

        from flicker.app.fullscreen import FullscreenBar
        self.fs_bar = FullscreenBar(self)

        from flicker.themes.manager import manager
        self.themes = manager()
        self.themes.changed.connect(lambda _t: self._apply_theme())
        # _apply_theme() (icons + control bar) runs once the actions and menus exist.

    # ================================================================ theme
    def _apply_theme(self) -> None:
        """(Re)build the control bar and its icons from the theme and the user's layout."""
        self._layout_controls()         # creates any buttons the layout needs
        self._refresh_icons()

    def _theme_controls(self) -> dict:
        t = self.themes.current or self.themes.get("flicker-dark")
        return t.data["controls"]

    def theme_icon_size(self) -> int:
        t = self.themes.current or self.themes.get("flicker-dark")
        return int(t.data["icons"].get("size", 20))

    def _icon_size(self) -> int:
        try:
            user = int(self.cfg.get("ui.controls_icon_size", 0) or 0)
        except (TypeError, ValueError):
            user = 0
        return user if 12 <= user <= 48 else self.theme_icon_size()

    def control_layout(self) -> list[list[str]]:
        """The rows in use (user's layout, else the theme's), ignoring mini mode."""
        from flicker import controlbar
        return controlbar.effective_rows(self._theme_controls(), self.cfg.get("ui.controls"))

    def _refresh_icons(self) -> None:
        from PySide6.QtCore import QSize
        from flicker.controlbar import BY_ID
        ic = self.themes.icon
        size = QSize(self._icon_size(), self._icon_size())
        for cid, w in self.control_widgets.items():
            if isinstance(w, QToolButton):
                w.setIconSize(size)
                name = BY_ID[cid].icon
                if name:
                    w.setIcon(ic(name))
        self.btn_play.setIcon(ic("play" if self._paused else "pause"))
        self.btn_mute.setIcon(ic("muted" if self._muted else "volume"))
        self.btn_full.setIcon(ic("fullscreen_exit" if self.isFullScreen() else "fullscreen"))
        self.plugin_controls.refresh_icons(self._icon_size())
        self._sync_loop_button()

    def _layout_controls(self) -> None:
        from flicker import controlbar
        rows = controlbar.with_plugin_buttons(self.control_layout())
        if self._mini:
            rows = controlbar.mini_rows(rows)
        for row in self.control_rows:       # detach (not delete) everything
            while row.count():
                row.takeAt(0)
        for w in self._layout_helpers:      # spacers/separators are rebuilt every time
            w.hide()
            w.deleteLater()
        self._layout_helpers = []
        shown: set[str] = set()
        last = None
        for row, ids in zip(self.control_rows, rows):
            # A row with just the seek bar runs edge to edge, like before.
            row.setContentsMargins(*((0, 0, 0, 0) if ids == ["seekbar"] else (6, 0, 6, 4)))
            stretchy = False
            for cid in ids:
                w = self._control_widget(cid)
                if w is None:
                    continue
                stretch = 1 if cid in ("spacer", "seekbar") else 0
                stretchy = stretchy or bool(stretch)
                row.addWidget(w, stretch)
                shown.add(cid)
            if not stretchy:
                row.addStretch(1)
            last = row
        for cid, w in self.control_widgets.items():
            w.setVisible(cid in shown)
        self.plugin_controls.set_placed("plugins" in shown)     # visible only with buttons
        if last is not None:
            last.addWidget(self.grip, 0,
                           Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)
        self._control_tooltips()

    def _control_widget(self, cid: str) -> QWidget | None:
        """The widget for a control id, creating optional buttons on first use."""
        from flicker.controlbar import BY_ID
        if cid in ("spacer", "gap", "separator"):
            if cid == "spacer":
                w = _DragArea()             # also drags a borderless window
            elif cid == "gap":
                w = QWidget()
                w.setFixedWidth(12)
            else:
                from PySide6.QtWidgets import QFrame
                w = QFrame()
                w.setObjectName("ControlSeparator")
                w.setFrameShape(QFrame.Shape.VLine)
                w.setFrameShadow(QFrame.Shadow.Plain)
                w.setFixedSize(9, max(16, self._icon_size()))
                w.setStyleSheet("QFrame { color: palette(mid); }")
            self._layout_helpers.append(w)
            return w
        w = self.control_widgets.get(cid)
        if w is None and cid in BY_ID:
            w = self._make_control(BY_ID[cid])
            self.control_widgets[cid] = w
        return w

    def _make_control(self, item) -> QWidget:
        """An optional control bar button (see flicker/controlbar.py)."""
        b = self._button(self.tr(item.label))
        from PySide6.QtCore import QSize
        b.setIconSize(QSize(self._icon_size(), self._icon_size()))
        if item.icon:
            b.setIcon(self.themes.icon(item.icon))
        if item.kind == "menu":
            menu = {"audio-track": self.audio_track_menu, "subtitles": self.sub_track_menu,
                    "speed-menu": self.speed_menu}[item.id]
            b.setMenu(menu)
            b.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            b.setStyleSheet("QToolButton::menu-indicator { image: none; width: 0px; }")
            if item.id == "speed-menu":
                b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
                b.setText(f"{getattr(self, '_speed', 1.0):g}x")
                b.setMinimumWidth(42)
            return b
        if item.id == "loop":
            b.setCheckable(True)
            b.clicked.connect(lambda: self.cycle_loop())
            return b
        act = self.actions[item.action]
        if act.isCheckable():
            b.setCheckable(True)
            b.setChecked(act.isChecked())
            act.toggled.connect(b.setChecked)
        b.clicked.connect(lambda _=False, a=act: a.trigger())
        return b

    def _control_tooltips(self) -> None:
        """Tooltips name the control and its keyboard shortcut."""
        from flicker.controlbar import BY_ID
        for cid, w in self.control_widgets.items():
            item = BY_ID.get(cid)
            if not item or not isinstance(w, QToolButton) or cid == "loop":
                continue
            label = self.tr(item.label)
            act = self.actions.get(item.action)
            key = act.shortcut().toString(QKeySequence.SequenceFormat.NativeText) if act else ""
            w.setToolTip(f"{label} ({key})" if key else label)
        self._sync_loop_button()

    def _sync_loop_button(self) -> None:
        b = self.control_widgets.get("loop")
        if not b:
            return
        mode = self.pl.loop
        b.setChecked(mode != pl.Loop.OFF)
        b.setIcon(self.themes.icon("loop_one" if mode == pl.Loop.FILE else "loop"))
        name = {pl.Loop.OFF: self.tr("Loop: off"), pl.Loop.FILE: self.tr("Loop: this file"),
                pl.Loop.PLAYLIST: self.tr("Loop: playlist")}[mode]
        key = self.actions["loop-cycle"].shortcut().toString(
            QKeySequence.SequenceFormat.NativeText)
        b.setToolTip(f"{name} ({key})" if key else name)

    def _controls_context_menu(self, pos) -> None:
        m = QMenu(self)
        m.addAction(self.actions["customize-controls"])
        m.exec(self.controls.mapToGlobal(pos))

    def customize_controls(self) -> None:
        from flicker.app.customize_controls import CustomizeControlsDialog
        before = (self.cfg.get("ui.controls"), self.cfg.get("ui.controls_icon_size", 0))
        d = CustomizeControlsDialog(self)
        d.changed.connect(self.set_control_layout)            # live preview
        if d.exec():
            self.cfg.save()
        else:
            self.set_control_layout(*before)

    def set_control_layout(self, rows, icon_size: int = 0) -> None:
        """Use ``rows`` (None = the theme's layout) and an icon size (0 = the theme's)."""
        from flicker import controlbar
        rows = controlbar.clean(rows) if rows else None
        self.cfg.set("ui.controls", rows or None)
        self.cfg.set("ui.controls_icon_size", int(icon_size or 0))
        self._apply_theme()
        if self.isFullScreen():
            self.fs_bar.place()

    def _button(self, label: str) -> QToolButton:
        b = QToolButton()
        b.setToolTip(label)
        b.setAccessibleName(label)
        b.setAutoRaise(True)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        return b

    # ================================================================ actions
    def _build_actions(self) -> None:
        keys = shortcuts.effective(self.cfg.get("shortcuts", {}))
        p = lambda fn: (lambda: self.player and fn())   # no-op until the engine is up
        defs = [
            ("open-file", self.tr("&Open File..."), self.open_file_dialog),
            ("open-folder", self.tr("Open &Folder..."), self.open_folder_dialog),
            ("open-url", self.tr("Open &Network Stream..."), self.open_url_dialog),
            ("open-subtitle", self.tr("Load &Subtitle File..."), self.open_subtitle_dialog),
            ("save-playlist", self.tr("Save Playlist..."), self.panel.save_dialog),
            ("media-info", self.tr("Media &Information"), self.media_info),
            ("quit", self.tr("&Quit"), self.close),
            ("play-pause", self.tr("Play / Pause"), self.toggle_pause),
            ("stop", self.tr("Stop"), self.stop),
            ("next", self.tr("Next"), lambda: self.play_next(manual=True)),
            ("previous", self.tr("Previous"), self.play_previous),
            ("seek-fwd", self.tr("Jump forward (short)"), lambda: self._seek_rel(self._short())),
            ("seek-back", self.tr("Jump back (short)"), lambda: self._seek_rel(-self._short())),
            ("seek-fwd-short", self.tr("Jump forward 1 s"), lambda: self._seek_rel(1)),
            ("seek-back-short", self.tr("Jump back 1 s"), lambda: self._seek_rel(-1)),
            ("seek-fwd-long", self.tr("Jump forward (long)"), lambda: self._seek_rel(self._long())),
            ("seek-back-long", self.tr("Jump back (long)"), lambda: self._seek_rel(-self._long())),
            ("jump-to", self.tr("Jump to Time..."), self.jump_to_dialog),
            ("frame-next", self.tr("Next Frame"), p(lambda: self.player.frame_step(True))),
            ("frame-prev", self.tr("Previous Frame"), p(lambda: self.player.frame_step(False))),
            ("chapter-next", self.tr("Next Chapter"), lambda: self._chapter_step(1)),
            ("chapter-prev", self.tr("Previous Chapter"), lambda: self._chapter_step(-1)),
            ("speed-up", self.tr("Faster"), lambda: self._speed_step(1)),
            ("speed-down", self.tr("Slower"), lambda: self._speed_step(-1)),
            ("speed-reset", self.tr("Normal Speed"), lambda: self.set_speed(1.0)),
            ("loop-cycle", self.tr("Cycle Loop Mode"), self.cycle_loop),
            ("ab-loop", self.tr("A-B Loop (set A, set B, clear)"), self.ab_loop),
            ("shuffle", self.tr("Shuffle"), self.toggle_shuffle),
            ("volume-up", self.tr("Volume Up"), lambda: self._volume_step(5)),
            ("volume-down", self.tr("Volume Down"), lambda: self._volume_step(-5)),
            ("mute", self.tr("Mute"), self.toggle_mute),
            ("audio-next", self.tr("Next Audio Track"), lambda: self._cycle_track("audio")),
            ("audio-delay-up", self.tr("Audio Delay +50 ms"), lambda: self._audio_delay(0.05)),
            ("audio-delay-down", self.tr("Audio Delay -50 ms"), lambda: self._audio_delay(-0.05)),
            ("sub-next", self.tr("Next Subtitle Track"), lambda: self._cycle_track("sub")),
            ("sub-toggle", self.tr("Show Subtitles"), self.toggle_subs),
            ("sub-delay-up", self.tr("Subtitle Delay +50 ms"), lambda: self._sub_delay(0.05)),
            ("sub-delay-down", self.tr("Subtitle Delay -50 ms"), lambda: self._sub_delay(-0.05)),
            ("sub-bigger", self.tr("Bigger Subtitles"), lambda: self._sub_size(0.1)),
            ("sub-smaller", self.tr("Smaller Subtitles"), lambda: self._sub_size(-0.1)),
            ("fullscreen", self.tr("&Fullscreen"), self.toggle_fullscreen),
            ("exit-fullscreen", self.tr("Exit Fullscreen / Mini Player"), self._escape),
            ("always-on-top", self.tr("Always on &Top"), self.toggle_on_top),
            ("mini-player", self.tr("&Mini Player"), self.toggle_mini),
            ("compact", self.tr("&Compact (borderless)"), self.toggle_compact),
            ("playlist", self.tr("&Playlist"), self.toggle_playlist),
            ("effects", self.tr("&Effects and Adjustments..."), self.show_effects),
            ("show-time", self.tr("Show Time"), self._osd_time),
            ("screenshot", self.tr("Take &Screenshot"), lambda: self.screenshot(True)),
            ("screenshot-clean", self.tr("Screenshot without Subtitles"),
             lambda: self.screenshot(False)),
            ("zoom-in", self.tr("Zoom In"), lambda: self._zoom(0.1)),
            ("zoom-out", self.tr("Zoom Out"), lambda: self._zoom(-0.1)),
            ("zoom-reset", self.tr("Reset Zoom and Pan"), self._zoom_reset),
            ("pan-left", self.tr("Pan Left"), lambda: self._pan(-0.05, 0)),
            ("pan-right", self.tr("Pan Right"), lambda: self._pan(0.05, 0)),
            ("pan-up", self.tr("Pan Up"), lambda: self._pan(0, -0.05)),
            ("pan-down", self.tr("Pan Down"), lambda: self._pan(0, 0.05)),
            ("rotate", self.tr("Rotate 90°"), lambda: self.set_rotation(
                (self._view["rotate"] + 90) % 360)),
            ("aspect-cycle", self.tr("Cycle Aspect Ratio"), self._cycle_aspect),
            ("deinterlace", self.tr("Cycle Deinterlace"), self._cycle_deinterlace),
            ("settings", self.tr("&Settings..."), self.show_settings),
            ("restart", self.tr("Restart from Beginning"), lambda: self._seek_abs(0)),
            ("customize-controls", self.tr("Customize &Controls..."), self.customize_controls),
        ]
        checkable = {"shuffle", "mute", "sub-toggle", "fullscreen", "always-on-top",
                     "mini-player", "compact", "playlist"}
        for action_id, label, slot in defs:
            a = QAction(label, self)
            a.setShortcuts([QKeySequence(s) for s in keys.get(action_id, [])])
            # Application-wide so shortcuts also work from the fullscreen bar window.
            a.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
            a.setCheckable(action_id in checkable)
            a.triggered.connect(lambda _=False, fn=slot: fn())
            self.addAction(a)           # active even when the menu bar is hidden
            self.actions[action_id] = a
        self.actions["shuffle"].setChecked(self.pl.shuffle)
        self.actions["sub-toggle"].setChecked(True)
        self.actions["playlist"].setChecked(self.sidebar.isVisible())
        self.actions["always-on-top"].setChecked(bool(self.cfg.get("ui.always_on_top")))

        self.btn_play.clicked.connect(self.toggle_pause)
        self.btn_stop.clicked.connect(self.stop)
        self.btn_prev.clicked.connect(self.play_previous)
        self.btn_next.clicked.connect(lambda: self.play_next(manual=True))
        self.btn_mute.clicked.connect(self.toggle_mute)
        self.btn_playlist.clicked.connect(self.toggle_playlist)
        self.btn_full.clicked.connect(self.toggle_fullscreen)
        self.btn_settings.clicked.connect(self.show_settings)
        self.btn_playlist.setChecked(self.actions["playlist"].isChecked())
        self.actions["playlist"].toggled.connect(self.btn_playlist.setChecked)

    def _bind_mpv_keys(self) -> None:
        """Mirror every shortcut into mpv (used while the video window has focus)."""
        for name in getattr(self, "_mpv_keys", []):
            self.player.unbind_key(name)
        self._mpv_keys = []
        for action in self.actions.values():
            for seq in action.shortcuts():
                name = shortcuts.mpv_key(seq.toString(QKeySequence.SequenceFormat.PortableText))
                if name:
                    self.player.bind_key(name, action.trigger)
                    self._mpv_keys.append(name)

    def _apply_shortcuts(self) -> None:
        keys = shortcuts.effective(self.cfg.get("shortcuts", {}))
        for action_id, action in self.actions.items():
            action.setShortcuts([QKeySequence(s) for s in keys.get(action_id, [])])
        if self.player:
            self._bind_mpv_keys()
        self._control_tooltips()

    # ================================================================ menus
    def _build_menus(self) -> None:
        A = self.actions
        mb = self.menuBar()

        media = mb.addMenu(self.tr("&Media"))
        for k in ("open-file", "open-folder", "open-url"):
            media.addAction(A[k])
        self.recent_menu = media.addMenu(self.tr("Open &Recent"))
        self.recent_menu.aboutToShow.connect(self._fill_recent_menu)
        media.addSeparator()
        media.addAction(A["save-playlist"])
        media.addAction(A["media-info"])
        media.addSeparator()
        media.addAction(A["quit"])

        play = mb.addMenu(self.tr("&Playback"))
        for k in ("play-pause", "stop", "previous", "next"):
            play.addAction(A[k])
        play.addSeparator()
        for k in ("seek-fwd", "seek-back", "seek-fwd-long", "seek-back-long", "jump-to"):
            play.addAction(A[k])
        play.addSeparator()
        speed = play.addMenu(self.tr("Spee&d"))
        self.speed_menu = speed            # also the control bar's speed button menu
        for k in ("speed-up", "speed-down", "speed-reset"):
            speed.addAction(A[k])
        speed.addSeparator()
        self._speed_group = QActionGroup(self)
        for s in SPEEDS:
            a = speed.addAction(f"{s:g}x")
            a.setCheckable(True)
            a.setChecked(s == 1.0)
            a.setData(s)
            self._speed_group.addAction(a)
            a.triggered.connect(lambda _=False, v=s: self.set_speed(v))
        play.addAction(A["frame-next"])
        play.addAction(A["frame-prev"])
        play.addSeparator()
        loop = play.addMenu(self.tr("&Loop"))
        self._loop_group = QActionGroup(self)
        for mode, label in ((pl.Loop.OFF, self.tr("Off")), (pl.Loop.FILE, self.tr("Loop File")),
                            (pl.Loop.PLAYLIST, self.tr("Loop Playlist"))):
            a = loop.addAction(label)
            a.setCheckable(True)
            a.setChecked(self.pl.loop == mode)
            a.setData(mode.value)
            self._loop_group.addAction(a)
            a.triggered.connect(lambda _=False, m=mode: self.set_loop(m))
        loop.addSeparator()
        loop.addAction(A["loop-cycle"])
        loop.addAction(A["ab-loop"])
        play.addAction(A["shuffle"])
        self.chapter_menu = play.addMenu(self.tr("&Chapters"))
        self.chapter_menu.aboutToShow.connect(self._fill_chapter_menu)

        audio = mb.addMenu(self.tr("&Audio"))
        self.audio_track_menu = audio.addMenu(self.tr("Audio &Track"))
        self.audio_track_menu.aboutToShow.connect(lambda: self._fill_track_menu("audio"))
        self.device_menu = audio.addMenu(self.tr("Audio &Device"))
        self.device_menu.aboutToShow.connect(self._fill_device_menu)
        audio.addSeparator()
        for k in ("volume-up", "volume-down", "mute"):
            audio.addAction(A[k])
        self.normalize_action = audio.addAction(self.tr("&Normalize Volume"))
        self.normalize_action.setCheckable(True)
        self.normalize_action.setChecked(bool(self.cfg.get("audio.normalize")))
        self.normalize_action.toggled.connect(self._set_normalize)
        audio.addAction(self.tr("&Equalizer..."), lambda: self.show_effects(tab=1))
        self.visualizer_action = audio.addAction(self.tr("&Visualizer for Audio Files"))
        self.visualizer_action.setCheckable(True)
        self.visualizer_action.setChecked(bool(self.cfg.get("audio.visualizer", True)))
        self.visualizer_action.toggled.connect(self._set_visualizer)
        audio.addSeparator()
        audio.addAction(A["audio-delay-up"])
        audio.addAction(A["audio-delay-down"])
        audio.addAction(self.tr("Reset Audio Delay"), lambda: self._audio_delay(None))
        audio.addAction(self.tr("Load External Audio Track..."), self._open_audio_dialog)

        video = mb.addMenu(self.tr("&Video"))
        self.video_track_menu = video.addMenu(self.tr("Video &Track"))
        self.video_track_menu.aboutToShow.connect(lambda: self._fill_track_menu("video"))
        for k in ("fullscreen", "always-on-top", "mini-player", "compact"):
            video.addAction(A[k])
        video.addSeparator()
        self._radio_menu(video.addMenu(self.tr("&Aspect Ratio")),
                         [(self.tr(n), v) for n, v in ASPECTS], lambda v: self.set_aspect(v),
                         "aspect", extra=[(self.tr("Custom..."), self._custom_aspect)])
        self._radio_menu(video.addMenu(self.tr("C&rop")), [(self.tr(n), v) for n, v in CROPS],
                         lambda v: self.set_crop(v), "crop")
        zoom = video.addMenu(self.tr("&Zoom and Pan"))
        for k in ("zoom-in", "zoom-out", "zoom-reset", "pan-left", "pan-right", "pan-up",
                  "pan-down"):
            zoom.addAction(A[k])
        self._radio_menu(video.addMenu(self.tr("R&otate")),
                         [("0°", 0), ("90°", 90), ("180°", 180), ("270°", 270)],
                         lambda v: self.set_rotation(v), "rotate")
        self.flip_h = video.addAction(self.tr("Flip &Horizontally"))
        self.flip_v = video.addAction(self.tr("Flip &Vertically"))
        for a in (self.flip_h, self.flip_v):
            a.setCheckable(True)
            a.toggled.connect(lambda _=False: self._apply_flip())
        self._deint = self._radio_menu(
            video.addMenu(self.tr("&Deinterlace")),
            [(self.tr("Automatic"), "auto"), (self.tr("On"), "yes"), (self.tr("Off"), "no")],
            self._set_deinterlace, "deint", current=self.cfg.get("video.deinterlace", "auto"))
        video.addSeparator()
        video.addAction(A["effects"])
        self.hwdec_action = video.addAction(self.tr("&Hardware Decoding"))
        self.hwdec_action.setCheckable(True)
        self.hwdec_action.setChecked(bool(self.cfg.get("video.hwdec", True)))
        self.hwdec_action.toggled.connect(self._set_hwdec)
        # Optional extras (Settings -> Extras); the menu items are quick on/off switches.
        self.upscale_action = video.addAction(self.tr("Live Anime &Upscaling"))
        self.upscale_action.setCheckable(True)
        self.upscale_action.setChecked(bool(self.cfg.get("extras.live_upscale")))
        self.upscale_action.toggled.connect(
            lambda on: self._set_extra("extras.live_upscale", on))
        self.smooth_action = video.addAction(self.tr("S&mooth Motion"))
        self.smooth_action.setCheckable(True)
        self.smooth_action.setChecked(bool(self.cfg.get("extras.smooth_motion")))
        self.smooth_action.toggled.connect(
            lambda on: self._set_extra("extras.smooth_motion", on))
        self._radio_menu(video.addMenu(self.tr("HD&R")),
                         [(self.tr("Tone-map to this display"), "tonemap"),
                          (self.tr("Pass through (HDR display)"), "passthrough")],
                         self._set_hdr, "hdr", current=self.cfg.get("video.hdr", "tonemap"))
        video.addSeparator()
        video.addAction(A["screenshot"])
        video.addAction(A["screenshot-clean"])
        video.addAction(self.tr("Open Screenshot Folder"), self._open_screenshot_dir)

        sub = mb.addMenu(self.tr("&Subtitle"))
        self.sub_track_menu = sub.addMenu(self.tr("Subtitle &Track"))
        self.sub_track_menu.aboutToShow.connect(lambda: self._fill_track_menu("sub"))
        self.sub2_menu = sub.addMenu(self.tr("&Secondary Subtitle"))
        self.sub2_menu.aboutToShow.connect(lambda: self._fill_track_menu("sub2"))
        sub.addAction(A["open-subtitle"])
        sub.addAction(A["sub-toggle"])
        sub.addSeparator()
        for k in ("sub-delay-up", "sub-delay-down"):
            sub.addAction(A[k])
        sub.addAction(self.tr("Reset Subtitle Delay"), lambda: self._sub_delay(None))
        sub.addAction(A["sub-bigger"])
        sub.addAction(A["sub-smaller"])
        sub.addAction(self.tr("Subtitle St&yle..."), self.show_sub_style)
        self.autosub_action = sub.addAction(self.tr("&Auto-load Matching Subtitles"))
        self.autosub_action.setCheckable(True)
        self.autosub_action.setChecked(bool(self.cfg.get("subtitles.auto_load", True)))
        self.autosub_action.toggled.connect(self._set_autosub)
        sub.addSeparator()
        self.sync_sub_action = sub.addAction(self.tr("S&ync Subtitles to Audio"),
                                             self._sync_subtitles)
        self.gen_sub_action = sub.addAction(self.tr("&Generate Subtitles (AI)..."),
                                            self._generate_subtitles)
        self.gen_sub_action.setVisible(bool(self.cfg.get("extras.ai_subtitles")))
        for act in (self.sync_sub_action, self.gen_sub_action):
            self._file_actions.append(act)
            act.setEnabled(False)

        # Tools run in the separate flicker-tools helper, so a long conversion never
        # slows down playback and keeps going if the player is closed.
        tools = mb.addMenu(self.tr("&Tools"))
        for label, action, needs_file in (
                (self.tr("Convert..."), "convert-dialog", True),
                (self.tr("Compress..."), "compress-dialog", True),
                (self.tr("Trim / Cut..."), "trim", True),
                (self.tr("Edit Info..."), "edit-info", True),
                (None, None, False),
                (self.tr("Open in Editor..."), "edit", True),
                (self.tr("Upscale (AI)..."), "upscale", True),
                (self.tr("Motion Blur..."), "motion-blur", True),
                (self.tr("Make GIF / WebP Clip..."), "clip", True),
                (self.tr("Cast to TV..."), "cast", True),
                (None, None, False),
                (self.tr("Flicker Tools..."), "hub", False)):
            if label is None:
                tools.addSeparator()
                continue
            act = tools.addAction(label)
            act.triggered.connect(lambda _=False, a=action: self._launch_tool(a))
            if needs_file:
                self._file_actions.append(act)
                act.setEnabled(False)
        tools.addSeparator()
        tools.addAction(A["settings"])

        view = mb.addMenu(self.tr("V&iew"))
        view.addAction(A["playlist"])
        view.addAction(A["show-time"])
        view.addAction(A["fullscreen"])
        view.addSeparator()
        view.addAction(A["customize-controls"])

        helpm = mb.addMenu(self.tr("&Help"))
        helpm.addAction(self.tr("&Keyboard Shortcuts"), self.show_shortcuts)
        helpm.addAction(self.tr("Check for &Updates..."),
                        lambda: getattr(self, "updater", None) and self.updater.check_now())
        helpm.addAction(self.tr("&About Flicker"), self.show_about)
        self._menus = [media, play, audio, video, sub, tools, view, helpm]

    def _radio_menu(self, menu: QMenu, items, on_pick, key: str, current=None, extra=()):
        group = QActionGroup(self)
        for label, value in items:
            a = menu.addAction(label)
            a.setCheckable(True)
            a.setData(value)
            a.setChecked(value == current if current is not None else value == items[0][1])
            group.addAction(a)
            a.triggered.connect(lambda _=False, v=value: on_pick(v))
        for label, fn in extra:
            menu.addSeparator()
            menu.addAction(label, fn)
        setattr(self, f"_group_{key}", group)
        return group

    def _check_group(self, key: str, value) -> None:
        for a in getattr(self, f"_group_{key}").actions():
            a.setChecked(a.data() == value)

    def _settings_menu(self) -> QMenu:
        m = QMenu(self)
        for menu in self._menus[2:5]:     # Audio, Video, Subtitle
            m.addMenu(menu)
        return m

    def _context_menu(self) -> None:
        if self.cfg.get("ui.radial_menu"):
            self._radial_menu()
        else:
            self._classic_context_menu()

    def _radial_menu(self) -> None:
        """Circular quick menu (Settings > General; off by default)."""
        from flicker.app.radial_menu import RadialItem, RadialMenu
        A, ic = self.actions, self.themes.icon

        def item(key: str, icon: str, label: str | None = None) -> RadialItem:
            a = A[key]
            return RadialItem(label or a.text().replace("&", ""), ic(icon), a.trigger,
                              a.isCheckable() and a.isChecked(), a.isEnabled())
        playing = bool(self.player) and not self.player.is_paused() and             self.stack.currentWidget() is not self.empty
        center = RadialItem(self.tr("Pause") if playing else self.tr("Play"),
                            ic("pause" if playing else "play"), A["play-pause"].trigger)
        items = [              # clockwise from the top; opposites mirror each other
            item("fullscreen", "fullscreen_exit" if self.isFullScreen() else "fullscreen",
                 self.tr("Full screen")),
            item("next", "next", self.tr("Next")),
            item("seek-fwd", "seek_fwd", self.tr("Forward")),
            item("screenshot", "screenshot", self.tr("Screenshot")),
            RadialItem(self.tr("More..."), ic("settings"), self._classic_context_menu),
            item("mute", "muted" if A["mute"].isChecked() else "volume", self.tr("Mute")),
            item("seek-back", "seek_back", self.tr("Back")),
            item("previous", "prev", self.tr("Previous")),
        ]
        # Plugin slices (menu items added with radial=True) go after the built-in ones.
        items += self.plugin_bridge.radial_items(RadialItem)
        t = self.themes.current or self.themes.get("flicker-dark")
        colors = {k: t.color(k) for k in ("surface", "surface_alt", "text", "text_muted",
                                          "accent", "accent_text", "border")}
        self._radial = RadialMenu(center, items, colors, self)
        self._radial.popup()

    def _classic_context_menu(self) -> None:
        A = self.actions
        m = QMenu(self)
        for k in ("play-pause", "stop", "previous", "next"):
            m.addAction(A[k])
        m.addSeparator()
        plugin_items = self.plugin_bridge.context_actions()    # api.menu.add(menu="context")
        if plugin_items:
            m.addActions(plugin_items)
            m.addSeparator()
        for menu in self._menus:
            m.addMenu(menu)
        m.addSeparator()
        m.addAction(A["fullscreen"])
        m.addAction(A["playlist"])
        m.exec(QCursor.pos())

    def _fill_track_menu(self, kind: str) -> None:
        menu = {"audio": self.audio_track_menu, "video": self.video_track_menu,
                "sub": self.sub_track_menu, "sub2": self.sub2_menu}[kind]
        menu.clear()
        tracks = [t for t in (self.player.tracks() if self.player else [])
                  if t.type == ("sub" if kind == "sub2" else kind) and not t.album_art]
        group = QActionGroup(menu)
        if kind in ("sub", "sub2", "video"):
            off = menu.addAction(self.tr("Off"))
            off.setCheckable(True)
            off.setChecked(not any(t.selected for t in tracks) if kind != "sub2" else True)
            group.addAction(off)
            off.triggered.connect(lambda: self._select_track(kind, None))
        for t in tracks:
            a = menu.addAction(t.label)
            a.setCheckable(True)
            if kind != "sub2":
                a.setChecked(t.selected)
            group.addAction(a)
            a.triggered.connect(lambda _=False, tid=t.id: self._select_track(kind, tid))
        if not tracks:
            menu.addAction(self.tr("(none)")).setEnabled(False)
        if kind == "sub":
            menu.addSeparator()
            menu.addAction(self.actions["open-subtitle"])

    def _fill_recent_menu(self) -> None:
        self.recent_menu.clear()
        entries = self.history.recent(int(self.cfg.get("general.recent_count", 15)))
        for e in entries:
            path = e["path"]
            label = e.get("title") or (path if pl.is_url(path) else Path(path).name)
            a = self.recent_menu.addAction(label.replace("&", "&&"))
            a.setToolTip(path)
            a.triggered.connect(lambda _=False, p=path: self.open_paths([p]))
        if not entries:
            self.recent_menu.addAction(self.tr("(empty)")).setEnabled(False)
            return
        self.recent_menu.addSeparator()
        self.recent_menu.addAction(self.tr("Clear Recent"), self._clear_recent)

    def _clear_recent(self) -> None:
        self.history.clear_recent()
        self.history.save()
        self.empty.set_recent([])

    def _fill_device_menu(self) -> None:
        self.device_menu.clear()
        current = self.cfg.get("audio.device", "auto")
        group = QActionGroup(self.device_menu)
        for name, desc in (self.player.audio_devices() if self.player else []):
            a = self.device_menu.addAction(desc or name)
            a.setCheckable(True)
            a.setChecked(name == current)
            group.addAction(a)
            a.triggered.connect(lambda _=False, n=name: self._set_device(n))

    def _fill_chapter_menu(self) -> None:
        self.chapter_menu.clear()
        self.chapter_menu.addAction(self.actions["chapter-next"])
        self.chapter_menu.addAction(self.actions["chapter-prev"])
        if not self._chapters:
            return
        self.chapter_menu.addSeparator()
        cur = self.player.current_chapter() if self.player else -1
        for i, c in enumerate(self._chapters):
            a = self.chapter_menu.addAction(
                f"{format_time(c.time)}  {c.title or self.tr('Chapter {0}').format(i + 1)}")
            a.setCheckable(True)
            a.setChecked(i == cur)
            a.triggered.connect(lambda _=False, n=i: self.player.set_chapter(n))

    # ================================================================ engine
    def _init_player(self) -> None:
        mark("engine start")
        try:
            self.player = create_backend()
            self.player.attach(int(self.video.winId()))
        except OSError as e:  # libmpv missing or failed to load
            log.exception("could not start playback engine")
            QMessageBox.critical(self, APP_NAME, self.tr(
                "The playback engine (libmpv) could not be loaded.\n\n"
                "Run 'python scripts/setup_deps.py' and try again.\n\nDetails: {0}").format(e))
            return
        mark("engine ready")
        p = self.player
        p.position_changed.connect(self._on_position)
        p.duration_changed.connect(self._on_duration)
        p.pause_changed.connect(self._on_pause)
        p.volume_changed.connect(self._on_volume)
        p.mute_changed.connect(self._on_mute)
        p.speed_changed.connect(self._on_speed)
        p.idle_changed.connect(self._on_idle)
        p.file_loaded.connect(self._on_file_loaded)
        p.playback_ended.connect(self._on_ended)
        p.error.connect(self._on_error)
        p.tracks_changed.connect(self._on_tracks)
        p.chapters_changed.connect(self._on_chapters)
        p.title_changed.connect(self._on_title)
        p.video_double_clicked.connect(self.toggle_fullscreen)
        p.video_wheel.connect(lambda d: self._volume_step(5 * d))
        p.video_right_clicked.connect(self._context_menu)
        p.video_back.connect(self.play_previous)
        p.video_forward.connect(lambda: self.play_next(manual=True))
        p.mouse_moved.connect(self._on_mouse_moved)
        # Clicks usually land on the video surface itself (mpv's window ignores input).
        v = self.video
        v.right_clicked.connect(self._context_menu)
        v.double_clicked.connect(self.toggle_fullscreen)
        v.wheel.connect(lambda d: self._volume_step(5 * d))
        v.back.connect(self.play_previous)
        v.forward.connect(lambda: self.play_next(manual=True))
        v.moved.connect(self._on_mouse_moved)
        self.seek.seek_requested.connect(self._seek_abs)
        self.volume.valueChanged.connect(self._volume_slider)
        self._apply_settings()
        self._bind_mpv_keys()
        if self.actions["always-on-top"].isChecked():
            self._apply_on_top(True)
        from flicker.platform.media_controls import MediaControls
        self.media = MediaControls()
        self.media.play.connect(lambda: self.player.play())
        self.media.pause.connect(lambda: self.player.pause())
        self.media.toggle.connect(self.toggle_pause)
        self.media.stop.connect(self.stop)
        self.media.next.connect(lambda: self.play_next(manual=True))
        self.media.previous.connect(self.play_previous)
        if self.cfg.get("general.media_keys", True):
            QTimer.singleShot(300, self.media.start)   # after the first frame is up
        # Plugins load in the background, well after the window is usable.
        QTimer.singleShot(800, lambda: self.plugins.start(self._plugin_state()))
        # Optional update check (off unless turned on in Settings -> Extras).
        from flicker.app.update_ui import Updater
        self.updater = Updater(self.cfg, self, self.close)
        QTimer.singleShot(4000, self.updater.maybe_check)
        if self._pending:
            files, self._pending = self._pending, []
            self.open_paths(files)

    def _apply_settings(self) -> None:
        c, p = self.cfg, self.player
        p.set_volume(c.get("playback.volume", 100))
        p.set_mute(bool(c.get("playback.muted", False)))
        p.set_hwdec(bool(c.get("video.hwdec", True)))
        p.set_deinterlace(c.get("video.deinterlace", "auto"))
        p.set_hdr_mode(c.get("video.hdr", "tonemap"))
        p.set_live_upscale(bool(c.get("extras.live_upscale")))
        p.set_smooth_motion(bool(c.get("extras.smooth_motion")))
        if c.get("audio.device", "auto") != "auto":
            p.set_audio_device(c.get("audio.device"))
        self._apply_audio_filters()
        p.set_visualizer(bool(c.get("audio.visualizer", True)))
        p.set_sub_auto_load(bool(c.get("subtitles.auto_load", True)))
        p.set_languages(c.get("audio.languages", ""), c.get("subtitles.languages", ""))
        self._apply_sub_style()
        for line in (c.get("advanced.mpv_options", "") or "").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                name, value = line.split("=", 1)
                if not p.set_raw(name.strip().lstrip("-"), value):
                    log.warning("ignored option from settings: %s", line)

    def _generate_subtitles(self) -> None:
        if self._current and self.player:
            from flicker.app import subtitle_tools
            subtitle_tools.generate(self, self.cfg, self._current, self.player)

    def _sync_subtitles(self) -> None:
        if self._current and self.player:
            from flicker.app import subtitle_tools
            subtitle_tools.synchronize(self, self._current, self.player, self._tracks)

    def _set_extra(self, key: str, on: bool) -> None:
        self.cfg.set(key, on)
        self.cfg.save()
        if self.player is None:
            return
        if key == "extras.live_upscale":
            mode = self.player.set_live_upscale(on)
            if on and not mode:
                self.player.show_osd(self.tr("Live upscaling: on (applies to videos below 4K)"))
            else:
                self.player.show_osd(self.tr("Live upscaling: Anime4K mode {0}").format(mode)
                                     if on else self.tr("Live upscaling: off"))
        elif key == "extras.smooth_motion":
            self.player.set_smooth_motion(on)
            self.player.show_osd(self.tr("Smooth motion: on") if on
                                 else self.tr("Smooth motion: off"))

    def show_settings(self) -> None:
        from flicker.app.settings_dialog import SettingsDialog
        labels = {k: a.text().replace("&", "") for k, a in self.actions.items()}
        d = SettingsDialog(self.cfg, labels, self.player.audio_devices() if self.player else [],
                           self.history, self, plugins=self.plugins)
        d.applied.connect(self._settings_applied)
        d.exec()

    def _settings_applied(self) -> None:
        """Re-apply everything after the Settings window saved."""
        c = self.cfg
        from flicker.themes.manager import apply_from_settings
        apply_from_settings()
        if self.player:
            self._apply_settings()
            self._apply_audio_filters()
        self._apply_shortcuts()
        self.plugin_bridge.apply_shortcuts()
        for action, key in ((self.normalize_action, "audio.normalize"),
                            (self.visualizer_action, "audio.visualizer"),
                            (self.hwdec_action, "video.hwdec"),
                            (self.upscale_action, "extras.live_upscale"),
                            (self.smooth_action, "extras.smooth_motion"),
                            (self.autosub_action, "subtitles.auto_load")):
            action.blockSignals(True)
            action.setChecked(bool(c.get(key)))
            action.blockSignals(False)
        self.gen_sub_action.setVisible(bool(c.get("extras.ai_subtitles")))
        self._check_group("deint", c.get("video.deinterlace", "auto"))
        self._check_group("hdr", c.get("video.hdr", "tonemap"))
        self.empty.set_recent(self.history.recent(int(c.get("general.recent_count", 15))))
        if self.media is not None:
            if c.get("general.media_keys", True):
                self.media.start()
                if self._current:
                    self._update_media_controls(self._current)
            else:
                self.media.update("stopped")

    # ================================================================ single instance
    def start_instance_server(self, lock) -> None:
        """We are the first player: accept files from later launches."""
        from flicker.shell import ipc
        try:
            server = ipc.Server(ipc.PLAYER_PIPE)
        except OSError:
            log.warning("single-instance pipe unavailable")
            lock.release()
            return
        self._instance = (server, lock)
        server.start(self._instance_request.emit)    # IPC thread -> UI thread

    _instance_request = Signal(dict)

    def _on_instance_request(self, req: dict) -> None:
        if req.get("action") != "open":
            return
        files = [f for f in req.get("files", []) if isinstance(f, str)]
        enqueue = bool(req.get("enqueue")) or bool(self.cfg.get("general.enqueue"))
        if files:
            self.open_paths(files, play=not enqueue or not self.pl.items)
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()

    # ================================================================ plugins
    def _plugin_state(self) -> dict:
        """What plugins see via api.player.state()."""
        i = self.pl.current
        item = self.pl.items[i] if 0 <= i < len(self.pl.items) else None
        return {
            "path": self._current, "title": item.display if item else "",
            "artist": self._now_tags.get("artist", ""), "album": self._now_tags.get("album", ""),
            "position": round(self._position, 2), "duration": round(self._duration, 2),
            "paused": self._paused, "playing": bool(self._current) and not self._paused,
            "volume": self.volume.value(), "speed": getattr(self, "_speed", 1.0),
            "playlist_count": len(self.pl.items), "playlist_index": i,
            "tracks": [{"type": t.type, "id": t.id, "title": t.title, "lang": t.lang,
                        "selected": t.selected} for t in self._tracks if not t.album_art]}

    def _plugin_event(self, name: str, **extra) -> None:
        if self.plugins.running:
            data = self._plugin_state()
            data.update(extra)
            self.plugins.emit_event(name, data)

    def _position_event(self) -> None:
        """Once a second while playing: keep plugins' view of the position fresh, and
        send the "position" event to plugins that asked for it."""
        if not (self.plugins.running and self._current and not self._paused):
            return
        pos = {"position": round(self._position, 2), "duration": round(self._duration, 2)}
        if self.plugins.wants_position:
            self.plugins.emit_event("position", pos)
        else:
            self.plugins.send({"t": "state", "data": pos})

    # ================================================================ resume
    def _remember_position(self) -> None:
        if self.player and self._current and self._duration > 0:
            self.history.update(self._current, self._position, self._duration)

    # ================================================================ opening
    def open_paths(self, paths: list[str], play: bool = True, at: int | None = None) -> None:
        """Add files/folders/playlists/URLs; plays the first new item unless ``play``
        is False. Subtitle files load onto the current video instead."""
        subs = [p for p in paths if Path(p).suffix.lower() in pl.SUBTITLE_EXTS
                and not pl.is_url(p)]
        if subs and self.player and self._current and len(subs) == len(paths):
            for s in subs:
                self.player.add_subtitle(s)
            self.player.show_osd(self.tr("Subtitle loaded: {0}").format(Path(subs[-1]).name))
            return
        if self.player is None:
            self._pending += paths
            return
        from flicker.toolsui.common import run_in_thread
        # Folder scans can take a moment on slow drives: do them off the UI thread.
        run_in_thread(lambda: pl.expand_paths([p for p in paths if p not in subs]),
                      lambda r: self._add_expanded(r, play, at))

    def _add_expanded(self, result, play: bool, at: int | None) -> None:
        if isinstance(result, Exception) or not result:
            if isinstance(result, Exception):
                QMessageBox.warning(self, APP_NAME, str(result))
            return
        first = self.pl.add(result, at)
        self.panel.refresh()
        if play or self.pl.current < 0:
            self.play_index(first)

    def play_index(self, index: int) -> None:
        if not (0 <= index < len(self.pl.items)) or self.player is None:
            return
        old = self.pl.current
        self.pl.current = index
        self.panel.current_changed(old, index)
        item = self.pl.items[index]
        log.info("opening %s", item.path)
        self._remember_position()          # save where the previous file was left
        self._set_ab(None, None)
        start = self.history.resume_position(item.path) if self.cfg.get("playback.resume") else 0
        if start and self.cfg.get("extras.resume_prompt"):
            box = QMessageBox(QMessageBox.Icon.Question, APP_NAME,
                              self.tr("Continue from {0}?").format(format_time(start)),
                              parent=self)
            box.setInformativeText(Path(item.path).name)
            cont = box.addButton(self.tr("Continue"), QMessageBox.ButtonRole.AcceptRole)
            box.addButton(self.tr("Start over"), QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(cont)
            box.exec()
            if box.clickedButton() is not cont:
                start = 0
        self._resumed_at = start
        self.player.load(item.path, start=start)

    def play_next(self, manual: bool = False) -> None:
        nxt = self.pl.next_index(manual=manual)
        if nxt is not None:
            self.play_index(nxt)
        elif manual and self.player:
            self.player.show_osd(self.tr("End of playlist"))

    def play_previous(self) -> None:
        if self._position > 3 and self.player:   # like VLC/most players: restart first
            self.player.seek(0)
            return
        prv = self.pl.prev_index()
        if prv is not None:
            self.play_index(prv)

    def open_file_dialog(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, self.tr("Open Files"), "", MEDIA_FILTER)
        if files:
            self.open_paths(files)

    def open_folder_dialog(self) -> None:
        d = QFileDialog.getExistingDirectory(self, self.tr("Open Folder"))
        if d:
            self.open_paths([d])

    def open_url_dialog(self) -> None:
        url, ok = QInputDialog.getText(self, self.tr("Open Network Stream"), self.tr(
            "URL (HTTP, HLS .m3u8, DASH .mpd, RTSP, RTMP):"))
        url = url.strip()
        if ok and url:
            if not pl.is_url(url):
                QMessageBox.warning(self, APP_NAME, self.tr(
                    "That doesn't look like a URL (e.g. https://example.com/live.m3u8)."))
                return
            self.open_paths([url])

    def open_subtitle_dialog(self) -> None:
        if not self.player or not self._current:
            return
        start = str(Path(self._current).parent) if not pl.is_url(self._current) else ""
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Load Subtitle File"), start,
                                              SUB_FILTER)
        if path:
            self.player.add_subtitle(path)

    def _open_audio_dialog(self) -> None:
        if not self.player or not self._current:
            return
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Load Audio Track"))
        if path:
            self.player.add_audio(path)

    def jump_to_dialog(self) -> None:
        if not self.player or not self._duration:
            return
        text, ok = QInputDialog.getText(self, self.tr("Jump to Time"), self.tr(
            "Time (e.g. 1:23:45, 12:30 or 90):"), text=format_time(self._position))
        if ok:
            try:
                self._seek_abs(min(parse_time(text), self._duration))
            except ValueError as e:
                QMessageBox.warning(self, APP_NAME, str(e))

    # ================================================================ transport
    def toggle_pause(self) -> None:
        if not self.player:
            return
        if self.stack.currentWidget() is self.empty:
            # Stopped: Play restarts the current (or first) item, like VLC.
            if self.pl.items:
                self.play_index(max(0, self.pl.current))
            else:
                self.open_file_dialog()
            return
        self.player.toggle_pause()

    def stop(self) -> None:
        if self.player:
            self.player.stop()

    def _short(self) -> float:
        return float(self.cfg.get("playback.seek_short", 5))

    def _long(self) -> float:
        return float(self.cfg.get("playback.seek_long", 60))

    def _seek_rel(self, seconds: float) -> None:
        if self.player and self._current:
            self.player.seek(seconds, absolute=False)
            target = max(0.0, min(self._duration or 1e9, self._position + seconds))
            self._plugin_event("seek", position=round(target, 2))
            self.player.show_osd(f"{format_time(target)} / {format_time(self._duration)}")

    def _seek_abs(self, seconds: float) -> None:
        if self.player:
            self.player.seek(seconds)
            if self._current:
                self._plugin_event("seek", position=round(seconds, 2))

    def _osd_time(self) -> None:
        if self.player and self._current:
            self.player.show_osd(f"{format_time(self._position)} / {format_time(self._duration)}"
                                 f"  ({time.strftime('%H:%M')})", 2500)

    def set_speed(self, speed: float) -> None:
        if self.player:
            self.player.set_speed(speed)

    def _speed_step(self, direction: int) -> None:
        if not self.player:
            return
        cur = getattr(self, "_speed", 1.0)
        options = [s for s in SPEEDS if (s > cur + 1e-6 if direction > 0 else s < cur - 1e-6)]
        if options:
            self.set_speed(options[0] if direction > 0 else options[-1])

    def _chapter_step(self, delta: int) -> None:
        if self.player and self._chapters:
            cur = self.player.current_chapter()
            n = max(0, min(len(self._chapters) - 1, cur + delta))
            self.player.set_chapter(n)
            c = self._chapters[n]
            self.player.show_osd(c.title or self.tr("Chapter {0}").format(n + 1))

    def set_loop(self, mode: pl.Loop) -> None:
        self.pl.loop = mode
        if self.player:
            self.player.set_loop_file(mode == pl.Loop.FILE)
            self.player.show_osd({pl.Loop.OFF: self.tr("Loop off"),
                                  pl.Loop.FILE: self.tr("Loop file"),
                                  pl.Loop.PLAYLIST: self.tr("Loop playlist")}[mode])
        for a in self._loop_group.actions():
            a.setChecked(a.data() == mode.value)
        self._sync_loop_button()
        self.cfg.set("playback.loop", mode.value)
        self.cfg.save()

    def cycle_loop(self) -> None:
        order = [pl.Loop.OFF, pl.Loop.FILE, pl.Loop.PLAYLIST]
        self.set_loop(order[(order.index(self.pl.loop) + 1) % 3])

    def ab_loop(self) -> None:
        if not self.player or not self._current:
            return
        a, b = self._ab
        if a is None:
            self._set_ab(self._position, None)
            self.player.show_osd(self.tr("Loop start (A): {0}").format(format_time(self._position)))
        elif b is None:
            if self._position <= a:
                self.player.show_osd(self.tr("B must be after A"))
                return
            self._set_ab(a, self._position)
            self.player.show_osd(self.tr("Looping {0} - {1}").format(
                format_time(a), format_time(self._position)))
        else:
            self._set_ab(None, None)
            self.player.show_osd(self.tr("A-B loop off"))

    def _set_ab(self, a, b) -> None:
        self._ab = [a, b]
        self.seek.set_ab(a, b)
        if self.player:
            self.player.set_ab_loop(a, b)

    def toggle_shuffle(self) -> None:
        on = not self.pl.shuffle
        self.pl.set_shuffle(on)
        self.actions["shuffle"].setChecked(on)
        if self.player:
            self.player.show_osd(self.tr("Shuffle on") if on else self.tr("Shuffle off"))
        self.cfg.set("playback.shuffle", on)
        self.cfg.save()

    # ================================================================ audio
    def _volume_step(self, delta: int) -> None:
        self.volume.setValue(self.volume.value() + delta)
        if self.player:
            self.player.show_osd(self.tr("Volume {0}%").format(self.volume.value()))

    def _volume_slider(self, value: int) -> None:
        if self.player:
            self.player.set_volume(value)
        self.cfg.set("playback.volume", value)
        self._save_soon()

    def toggle_mute(self) -> None:
        if self.player:
            muted = not getattr(self, "_muted", False)
            self.player.set_mute(muted)
            self.player.show_osd(self.tr("Muted") if muted else self.tr("Unmuted"))

    def _audio_delay(self, delta: float | None) -> None:
        if not self.player:
            return
        d = 0.0 if delta is None else self.player.audio_delay() + delta
        self.player.set_audio_delay(d)
        self.player.show_osd(self.tr("Audio delay {0:+.0f} ms").format(d * 1000))

    def _set_device(self, name: str) -> None:
        self.player.set_audio_device(name)
        self.cfg.set("audio.device", name)
        self.cfg.save()

    def _eq_gains(self) -> list[float]:
        from flicker.app.dialogs import EQ_PRESETS
        name = self.cfg.get("audio.eq_preset", "Flat")
        custom = self.cfg.get("audio.eq_custom", {}) or {}
        return list(EQ_PRESETS.get(name) or custom.get(name) or
                    self.cfg.get("audio.eq_gains", [0] * 10))

    def _apply_audio_filters(self) -> None:
        if self.player:
            self.player.set_audio_filters(self._eq_gains(), bool(self.cfg.get("audio.normalize")))

    def _set_normalize(self, on: bool) -> None:
        self.cfg.set("audio.normalize", on)
        self.cfg.save()
        self._apply_audio_filters()
        if self.player:
            self.player.show_osd(self.tr("Normalize volume on") if on
                                 else self.tr("Normalize volume off"))

    def _set_visualizer(self, on: bool) -> None:
        self.cfg.set("audio.visualizer", on)
        self.cfg.save()
        if self.player:
            self.player.set_visualizer(on)

    # ================================================================ tracks / subtitles
    def _select_track(self, kind: str, tid) -> None:
        if kind == "sub2":
            self.player.set_secondary_sub(tid)
            return
        self.player.select_track(kind, tid)
        t = next((t for t in self._tracks if t.type == kind and t.id == tid), None)
        name = {"audio": self.tr("Audio"), "sub": self.tr("Subtitles"),
                "video": self.tr("Video")}[kind]
        self.player.show_osd(f"{name}: {t.label if t else self.tr('off')}")
        self._plugin_event("track_changed", kind=kind, id=tid)

    def _cycle_track(self, kind: str) -> None:
        tracks = [t for t in self._tracks if t.type == kind and not t.album_art]
        if not self.player or not tracks:
            if self.player:
                self.player.show_osd(self.tr("No other tracks"))
            return
        ids = [t.id for t in tracks] + ([None] if kind == "sub" else [])
        cur = next((t.id for t in tracks if t.selected), None)
        nxt = ids[(ids.index(cur) + 1) % len(ids)] if cur in ids else ids[0]
        self._select_track(kind, nxt)

    def toggle_subs(self) -> None:
        if self.player:
            on = self.actions["sub-toggle"].isChecked()
            self.player.set_sub_visible(on)
            self.player.show_osd(self.tr("Subtitles shown") if on else self.tr("Subtitles hidden"))

    def _sub_delay(self, delta: float | None) -> None:
        if not self.player:
            return
        d = 0.0 if delta is None else self.player.sub_delay() + delta
        self.player.set_sub_delay(d)
        self.player.show_osd(self.tr("Subtitle delay {0:+.0f} ms").format(d * 1000))

    def _sub_size(self, delta: float) -> None:
        size = max(0.3, min(4.0, float(self.cfg.get("subtitles.size", 1.0)) + delta))
        self.cfg.set("subtitles.size", round(size, 2))
        self._save_soon()
        self._apply_sub_style()
        if self.player:
            self.player.show_osd(self.tr("Subtitle size {0:.0f}%").format(size * 100))

    def _apply_sub_style(self) -> None:
        if self.player:
            s = self.cfg.get("subtitles")
            self.player.set_sub_style(s.get("font", ""), float(s.get("size", 1.0)),
                                      s.get("color", "#FFFFFF"), s.get("outline_color", "#000000"),
                                      float(s.get("outline", 3.0)), int(s.get("position", 100)))

    def _set_autosub(self, on: bool) -> None:
        self.cfg.set("subtitles.auto_load", on)
        self.cfg.save()
        if self.player:
            self.player.set_sub_auto_load(on)

    def show_sub_style(self) -> None:
        from flicker.app.dialogs import SubtitleStyleDialog
        if self._sub_dialog is None:
            self._sub_dialog = SubtitleStyleDialog(dict(self.cfg.get("subtitles")), self)

            def changed(style: dict) -> None:
                for k, v in style.items():
                    self.cfg.set(f"subtitles.{k}", v)
                self._save_soon()
                self._apply_sub_style()
            self._sub_dialog.style_changed.connect(changed)
        self._sub_dialog.show()
        self._sub_dialog.raise_()

    # ================================================================ video
    def set_aspect(self, ratio) -> None:
        self._view["aspect"] = ratio
        if self.player:
            self.player.set_aspect(ratio)
            self.player.show_osd(self.tr("Aspect ratio: {0}").format(ratio or self.tr("auto")))
        self._check_group("aspect", ratio)

    def _custom_aspect(self) -> None:
        text, ok = QInputDialog.getText(self, self.tr("Custom Aspect Ratio"),
                                        self.tr("Aspect ratio (e.g. 5:4 or 1.66):"))
        if ok and text.strip():
            t = text.strip()
            try:
                if ":" in t:
                    w, h = (float(x) for x in t.split(":"))
                    assert w > 0 and h > 0
                else:
                    assert float(t) > 0
            except (ValueError, AssertionError):
                QMessageBox.warning(self, APP_NAME, self.tr("Use a ratio like 5:4 or 1.66."))
                return
            self.set_aspect(t)

    def _cycle_aspect(self) -> None:
        values = [v for _, v in ASPECTS]
        cur = self._view["aspect"]
        self.set_aspect(values[(values.index(cur) + 1) % len(values)] if cur in values else None)

    def set_crop(self, ratio) -> None:
        self._view["crop"] = ratio
        if self.player:
            self.player.set_crop(ratio)
        self._check_group("crop", ratio)

    def _zoom(self, delta: float) -> None:
        self._view["zoom"] = max(-2.0, min(3.0, self._view["zoom"] + delta))
        if self.player:
            self.player.set_zoom(self._view["zoom"])
            self.player.show_osd(self.tr("Zoom {0:.0f}%").format(2 ** self._view["zoom"] * 100))

    def _pan(self, dx: float, dy: float) -> None:
        self._view["pan_x"] = max(-1.0, min(1.0, self._view["pan_x"] + dx))
        self._view["pan_y"] = max(-1.0, min(1.0, self._view["pan_y"] + dy))
        if self.player:
            self.player.set_pan(self._view["pan_x"], self._view["pan_y"])

    def _zoom_reset(self) -> None:
        self._view.update(zoom=0.0, pan_x=0.0, pan_y=0.0)
        if self.player:
            self.player.set_zoom(0)
            self.player.set_pan(0, 0)
            self.player.show_osd(self.tr("Zoom reset"))

    def set_rotation(self, degrees: int) -> None:
        self._view["rotate"] = degrees
        if self.player:
            self.player.set_rotation(degrees)
            self.player.show_osd(self.tr("Rotation {0}°").format(degrees))
        self._check_group("rotate", degrees)

    def _apply_flip(self) -> None:
        if self.player:
            self.player.set_flip(self.flip_h.isChecked(), self.flip_v.isChecked())

    def _set_deinterlace(self, mode: str) -> None:
        self.cfg.set("video.deinterlace", mode)
        self.cfg.save()
        if self.player:
            self.player.set_deinterlace(mode)
            self.player.show_osd(self.tr("Deinterlace: {0}").format(
                {"auto": self.tr("automatic"), "yes": self.tr("on"), "no": self.tr("off")}[mode]))
        self._check_group("deint", mode)

    def _cycle_deinterlace(self) -> None:
        order = ["auto", "yes", "no"]
        cur = self.cfg.get("video.deinterlace", "auto")
        self._set_deinterlace(order[(order.index(cur) + 1) % 3] if cur in order else "auto")

    def _set_hwdec(self, on: bool) -> None:
        self.cfg.set("video.hwdec", on)
        self.cfg.save()
        if self.player:
            self.player.set_hwdec(on)

    def _set_hdr(self, mode: str) -> None:
        self.cfg.set("video.hdr", mode)
        self.cfg.save()
        if self.player:
            self.player.set_hdr_mode(mode)

    def show_effects(self, tab: int = 0) -> None:
        from flicker.app.dialogs import EffectsDialog
        if self._effects is None:
            d = EffectsDialog(self._view["eq"], self._eq_gains(),
                              self.cfg.get("audio.eq_preset", "Flat"),
                              self.cfg.get("audio.eq_custom", {}) or {},
                              bool(self.cfg.get("audio.normalize")),
                              self.player.audio_delay() if self.player else 0.0,
                              self.player.sub_delay() if self.player else 0.0, self)

            def video_eq(values: dict) -> None:
                self._view["eq"] = values
                if self.player:
                    self.player.set_video_eq(**values)

            def eq(gains: list) -> None:
                self.cfg.set("audio.eq_preset", d.preset_name())
                self.cfg.set("audio.eq_gains", gains)
                self.cfg.set("audio.eq_custom", d.custom)
                self._save_soon()
                self._apply_audio_filters()

            d.video_eq_changed.connect(video_eq)
            d.eq_changed.connect(eq)
            d.normalize_changed.connect(self.normalize_action.setChecked)
            d.audio_delay_changed.connect(lambda v: self.player and self.player.set_audio_delay(v))
            d.sub_delay_changed.connect(lambda v: self.player and self.player.set_sub_delay(v))
            self._effects = d
        from PySide6.QtWidgets import QTabWidget
        tabs = self._effects.findChild(QTabWidget)
        if tabs:
            tabs.setCurrentIndex(tab)
        self._effects.show()
        self._effects.raise_()

    def screenshot(self, with_subs: bool) -> None:
        if not self.player or not self._current:
            return
        folder = Path(self.cfg.get("video.screenshot_dir") or Path.home() / "Pictures" / "Flicker")
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, self.tr("Can't create {0}: {1}").format(folder, e))
            return
        base = Path(self._current).stem if not pl.is_url(self._current) else "stream"
        stamp = format_time(self._position).replace(":", "-")
        path = folder / f"{base} {stamp}.png"
        n = 2
        while path.exists():
            path = folder / f"{base} {stamp} ({n}).png"
            n += 1
        self.player.screenshot(str(path), with_subs)
        self.player.show_osd(self.tr("Screenshot saved: {0}").format(path.name))

    def _open_screenshot_dir(self) -> None:
        from flicker.toolsui.common import show_in_explorer
        folder = Path(self.cfg.get("video.screenshot_dir") or Path.home() / "Pictures" / "Flicker")
        folder.mkdir(parents=True, exist_ok=True)
        show_in_explorer(str(folder))

    # ================================================================ window modes
    def toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self._exit_fullscreen()
            return
        if self._mini:
            self.toggle_mini()
        self.menuBar().hide()
        self.sidebar.hide()
        self.central_layout.removeWidget(self.controls)
        self.fs_bar.take(self.controls)
        self.showFullScreen()
        self.btn_full.setIcon(self.themes.icon("fullscreen_exit"))
        self.actions["fullscreen"].setChecked(True)
        QTimer.singleShot(100, self.fs_bar.poke)

    def _exit_fullscreen(self) -> None:
        if not self.isFullScreen():
            return
        c = self.fs_bar.release()
        if c:
            self.central_layout.addWidget(c)
        self.showNormal()
        self.btn_full.setIcon(self.themes.icon("fullscreen"))
        self.menuBar().setVisible(not self._borderless)
        self.sidebar.setVisible(self.actions["playlist"].isChecked() and not self._mini)
        self.actions["fullscreen"].setChecked(False)

    def _escape(self) -> None:
        if self.isFullScreen():
            self._exit_fullscreen()
        elif self._mini:
            self.toggle_mini()

    def _on_mouse_moved(self) -> None:
        if self.isFullScreen():
            self.fs_bar.poke()

    def toggle_on_top(self) -> None:
        on = self.actions["always-on-top"].isChecked()
        self._apply_on_top(on)
        self.cfg.set("ui.always_on_top", on)
        self.cfg.save()

    def _apply_on_top(self, on: bool) -> None:
        from flicker.platform.window import set_topmost
        set_topmost(self, on or self._mini)

    def toggle_compact(self) -> None:
        if self._mini:
            self.toggle_mini()
        self._set_borderless(not self._borderless)
        self.actions["compact"].setChecked(self._borderless)

    def _set_borderless(self, on: bool) -> None:
        from flicker.platform.window import set_borderless
        if self.isFullScreen():
            self._exit_fullscreen()
        self._borderless = on
        set_borderless(self, on)
        self.menuBar().setVisible(not on)
        self.grip.setVisible(on)

    def toggle_mini(self) -> None:
        """Picture-in-picture style: small, borderless, always on top, video + seek bar."""
        if self.isFullScreen():
            self._exit_fullscreen()
        if not self._mini:
            self._normal_geometry = self.geometry()
            self._mini = True
            self._was_borderless = self._borderless
            self._set_borderless(True)
            self.sidebar.hide()
            self._layout_controls()          # hides MINI_HIDDEN controls
            screen = self.screen().availableGeometry()
            w, h = 480, 270 + self.controls.sizeHint().height()
            self.setGeometry(screen.right() - w - 24, screen.bottom() - h - 24, w, h)
        else:
            self._mini = False
            self._layout_controls()
            self._set_borderless(getattr(self, "_was_borderless", False))
            self.sidebar.setVisible(self.actions["playlist"].isChecked())
            if self._normal_geometry:
                self.setGeometry(self._normal_geometry)
        self.actions["mini-player"].setChecked(self._mini)
        self.actions["compact"].setChecked(self._borderless and not self._mini)
        self._apply_on_top(self.actions["always-on-top"].isChecked())

    def toggle_playlist(self) -> None:
        on = not self.sidebar.isVisible()
        if self.isFullScreen() or self._mini:
            on = False
        self.sidebar.setVisible(on)
        self.actions["playlist"].setChecked(on)
        self.cfg.set("ui.playlist_visible", on)
        self.cfg.save()

    # ================================================================ info / help
    def media_info(self) -> None:
        if self._current:
            self._media_info_for(self._current)

    def _media_info_for(self, path: str) -> None:
        from flicker.toolsui.dialogs import MediaInfoDialog
        d = MediaInfoDialog(path, self)
        d.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        d.show()

    def show_shortcuts(self) -> None:
        d = QDialog(self)
        d.setWindowTitle(self.tr("Keyboard Shortcuts"))
        d.resize(520, 600)
        t = QTableWidget(0, 2, d)
        t.setHorizontalHeaderLabels([self.tr("Action"), self.tr("Keys")])
        t.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        t.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        for a in [*self.actions.values(), *self.plugin_bridge.shortcut_actions()]:
            keys = ", ".join(s.toString(QKeySequence.SequenceFormat.NativeText)
                             for s in a.shortcuts())
            if keys:
                r = t.rowCount()
                t.insertRow(r)
                t.setItem(r, 0, QTableWidgetItem(a.text().replace("&", "")))
                t.setItem(r, 1, QTableWidgetItem(keys))
        lay = QVBoxLayout(d)
        lay.addWidget(t)
        lay.addWidget(QLabel(self.tr("Mouse: double-click = fullscreen, wheel = volume, "
                                     "right-click = menu.")))
        d.show()

    def show_about(self) -> None:
        from flicker.app.about import AboutDialog

        def gather() -> dict:
            return {"player_versions": self.player.versions() if self.player else {},
                    "hwdec": self.player.hwdec_in_use() if self.player and self._current
                    else "",
                    "theme": self.themes.current.id if self.themes.current else "",
                    "plugins": {pid: st.get("state", "off")
                                for pid, st in self.plugins.status.items()}}
        AboutDialog(self, gather).exec()

    def _launch_tool(self, action: str) -> None:
        from flicker.shell.menu import helper_command
        files = [self._current] if self._current and Path(self._current).is_file() else []
        if action == "clip" and files and self.player:          # in-player tools
            from flicker.app import clip_dialog
            clip_dialog.make_clip(self, files[0], self._ab, self._position, self._duration,
                                  self.player)
            return
        if action == "cast" and files and self.player:
            from flicker.app import cast_dialog
            cast_dialog.show(self, files[0], self._position, self.player)
            return
        try:
            subprocess.Popen(helper_command() + [action] + files)
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, self.tr("Couldn't start Flicker Tools: {0}")
                                .format(e))

    # ================================================================ engine slots
    def _set_controls_enabled(self, on: bool) -> None:
        for w in (self.btn_stop, self.seek):
            w.setEnabled(on)

    def _on_file_loaded(self, path: str) -> None:
        if not getattr(self, "_first_load_marked", False):
            self._first_load_marked = True
            mark("file loaded")             # startup timing (see --debug / flicker.log)
        self._current = path
        # Until mpv reports a position, the old file's position would still be here.
        self._position = float(getattr(self, "_resumed_at", 0) or 0.0)
        # mpv's first pause report can arrive before our signal connections exist, so
        # sync with the real state here (play/pause icon and what plugins see).
        self._paused = self.player.is_paused()
        self.btn_play.setIcon(self.themes.icon("play" if self._paused else "pause"))
        self.seek.media_path = path
        local = not pl.is_url(path) and Path(path).is_file()
        for act in self._file_actions:
            act.setEnabled(local)   # tools need a local file, not a stream
        self.stack.setCurrentWidget(self.video)
        self._set_controls_enabled(True)
        self._update_title()
        i = self.pl.current
        title = self.pl.items[i].title if 0 <= i < len(self.pl.items) else ""
        self.history.touch(path, title)
        if getattr(self, "_resumed_at", 0):
            key = self.actions["restart"].shortcut().toString(
                QKeySequence.SequenceFormat.NativeText)
            self.player.show_osd(self.tr("Resumed at {0}").format(format_time(self._resumed_at))
                                 + (f"  ({key}: " + self.tr("start over") + ")" if key else ""),
                                 3500)
            self._resumed_at = 0
        self._update_media_controls(path)
        # Re-apply per-session view settings to the new file.
        p, v = self.player, self._view
        if v["aspect"]:
            p.set_aspect(v["aspect"])
        if v["crop"]:
            QTimer.singleShot(200, lambda: p.set_crop(v["crop"]))
        if any(v["eq"].values()):
            p.set_video_eq(**v["eq"])
        p.set_loop_file(self.pl.loop == pl.Loop.FILE)
        self._now_tags = {}
        self._plugin_event("file_loaded")
        # mpv's pause flag may not change between files, so report the start here.
        self._started_current = not self._paused
        if self._started_current:
            self._plugin_event("playback_started")
            self._pos_events.start()

    def _update_media_controls(self, path: str) -> None:
        """Read title/artist/cover (off the UI thread) for plugins and the Windows media
        flyout."""
        media_on = self.media is not None and self.cfg.get("general.media_keys", True)
        is_video = any(t.type == "video" and not t.album_art for t in self._tracks)
        fallback = self.pl.items[self.pl.current].display if 0 <= self.pl.current < len(
            self.pl.items) else Path(path).name

        def read():
            if pl.is_url(path):
                return {}
            from flicker.tools import tags
            t = tags.read(path)
            return {"title": t.fields.get("title", ""), "artist": t.fields.get("artist", ""),
                    "album": t.fields.get("album", ""), "cover": t.cover}

        def done(info) -> None:
            info = info if isinstance(info, dict) else {}
            if path != self._current:
                return
            self._now_tags = {k: info.get(k, "") for k in ("title", "artist", "album")}
            if self.plugins.running:
                self.plugins.send({"t": "state", "data": self._plugin_state()})
            if not media_on:
                return
            self.media.update("paused" if self.player.is_paused() else "playing",
                              title=info.get("title") or fallback,
                              artist=info.get("artist", ""), album=info.get("album", ""),
                              video=is_video, cover=info.get("cover"))
        from flicker.toolsui.common import run_in_thread
        run_in_thread(read, done)

    def _on_pause(self, paused: bool) -> None:
        was = self._paused
        self._paused = paused
        self.btn_play.setIcon(self.themes.icon("play" if paused else "pause"))
        if self._current and was != paused:
            if not paused and not self._started_current:
                self._started_current = True
                self._plugin_event("playback_started")
            else:
                self._plugin_event("paused" if paused else "resumed")
        if paused:
            self._pos_events.stop()
        else:
            self._pos_events.start()
        if self.media is not None and self._current:
            self._update_media_controls(self._current)

    def _on_title(self, title: str) -> None:
        i = self.pl.current
        if 0 <= i < len(self.pl.items) and title:
            item = self.pl.items[i]
            name = Path(item.path).name if not pl.is_url(item.path) else item.path
            if title != name and not item.title:
                item.title = title
                self.panel.update_item(i)
        self._update_title()

    def _update_title(self) -> None:
        i = self.pl.current
        name = self.pl.items[i].display if 0 <= i < len(self.pl.items) else ""
        self.setWindowTitle(f"{name} - {APP_NAME}" if name else APP_NAME)

    def _on_idle(self, idle: bool) -> None:
        if idle:
            self._remember_position()
            self.stack.setCurrentWidget(self.empty)
            self.empty.set_recent(self.history.recent(int(self.cfg.get("general.recent_count", 15))))
            self.setWindowTitle(APP_NAME)
            self._set_controls_enabled(False)
            if getattr(self, "media", None):
                self.media.update("stopped")
            if self._current:
                self._plugin_event("stopped")
            self._pos_events.stop()
            self._current = ""
            self.seek.media_path = ""
            self._on_duration(0)
            self._on_position(0)

    def _on_ended(self) -> None:
        if self._current:
            self._plugin_event("ended")
            self.history.finished(self._current)   # watched to the end: don't resume
            self._duration = 0                     # (stop _remember_position re-saving it)
        if self.pl.loop != pl.Loop.FILE and self.cfg.get("playback.autoplay_next", True):
            QTimer.singleShot(0, lambda: self.play_next(manual=False))

    def _on_error(self, msg: str) -> None:
        # Skip broken items in a playlist instead of stopping on a dialog.
        if len(self.pl.items) > 1 and self.pl.next_index() is not None:
            self.player.show_osd(msg, 3000)
            QTimer.singleShot(1500, lambda: self.play_next(manual=False))
        else:
            QMessageBox.warning(self, APP_NAME, msg)

    def _on_tracks(self, tracks: list) -> None:
        self._tracks = tracks

    def _on_chapters(self, chapters: list) -> None:
        self._chapters = chapters
        self.seek.set_chapters([c.time for c in chapters])

    def _on_position(self, seconds: float) -> None:
        self._position = seconds
        self.seek.set_position(seconds)
        self._update_time()

    def _on_duration(self, seconds: float) -> None:
        self._duration = seconds
        self.seek.set_duration(seconds)
        i = self.pl.current
        if seconds and 0 <= i < len(self.pl.items) and not self.pl.items[i].duration:
            self.pl.items[i].duration = seconds
            self.panel.update_item(i)
        self._update_time()

    def _update_time(self) -> None:
        self.time_label.setText(f"{format_time(self._position)} / {format_time(self._duration)}")
        if self._duration > 0:
            self.elapsed_label.setText(format_time(self._position))
            self.remaining_label.setText(
                "-" + format_time(max(0.0, self._duration - self._position)))
        else:
            self.elapsed_label.setText(format_time(self._position) if self._current else "--:--")
            self.remaining_label.setText("--:--")

    def _on_volume(self, value: float) -> None:
        self.volume.blockSignals(True)  # avoid echoing the value back to the engine
        self.volume.setValue(int(round(value)))
        self.volume.blockSignals(False)
        self.volume.setToolTip(f"{int(round(value))}%")

    def _on_mute(self, muted: bool) -> None:
        self._muted = muted
        self.btn_mute.setIcon(self.themes.icon("muted" if muted else "volume"))
        self.actions["mute"].setChecked(muted)
        self.cfg.set("playback.muted", muted)
        self._save_soon()

    def _on_speed(self, speed: float) -> None:
        self._speed = speed
        self.speed_label.setText("" if abs(speed - 1) < 1e-6 else f"{speed:g}x")
        if "speed-menu" in self.control_widgets:
            self.control_widgets["speed-menu"].setText(f"{speed:g}x")
        for a in self._speed_group.actions():
            a.setChecked(abs(a.data() - speed) < 1e-6)
        if self.player and self._current:
            self.player.show_osd(self.tr("Speed {0:g}x").format(speed))

    # ================================================================ persistence
    def _save_soon(self) -> None:
        if not hasattr(self, "_save_timer"):
            self._save_timer = QTimer(self, singleShot=True, interval=800,
                                      timeout=self.cfg.save)
        self._save_timer.start()

    def _save_playlist_state(self) -> None:
        pass   # session playlist restore arrives with resume support (Phase 6)

    # ================================================================ Qt events
    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        paths = [u.toLocalFile() if u.isLocalFile() else u.toString()
                 for u in event.mimeData().urls()]
        if paths:
            # Ctrl+drop appends instead of replacing what's playing.
            append = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            self.open_paths(paths, play=not append)

    def closeEvent(self, event) -> None:
        if self.isFullScreen():
            self._exit_fullscreen()
        if self._mini:
            self.toggle_mini()
        if self.cfg.get("general.remember_window", True):
            self.cfg.set("ui.window", bytes(self.saveGeometry().toHex()).decode())
        self._remember_position()
        self.history.save()
        self.cfg.save()
        if getattr(self, "media", None):
            self.media.update("stopped")
        self._plugin_event("app_close")
        self.plugins.stop(grace=1.5)        # lets plugins save; never waits longer
        if self._instance:
            server, lock = self._instance
            server.stop()
            lock.release()
            self._instance = None
        if self.player:
            self.player.shutdown()
        self.fs_bar.close()
        super().closeEvent(event)
