"""Settings window. Edits a copy of the settings; OK/Apply writes them and tells the
main window to re-apply everything (no restart needed except where noted)."""
from __future__ import annotations

import copy
import os
import sys
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QHeaderView, QKeySequenceEdit, QLabel,
                               QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox,
                               QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from flicker.app import shortcuts
from flicker.paths import config_dir
from flicker.settings import DEFAULTS, Settings


class SettingsDialog(QDialog):
    applied = Signal()

    def __init__(self, cfg: Settings, action_labels: dict[str, str],
                 audio_devices: list[tuple[str, str]], history=None, parent=None,
                 plugins=None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self.history = history
        self.plugins = plugins
        self.draft = copy.deepcopy(cfg.data)
        self.labels = dict(action_labels)
        self.setWindowTitle(self.tr("Settings"))
        self.resize(680, 560)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._general(), self.tr("General"))
        self.tabs.addTab(self._playback(), self.tr("Playback"))
        self.tabs.addTab(self._video(), self.tr("Video"))
        self.tabs.addTab(self._audio(audio_devices), self.tr("Audio"))
        self.tabs.addTab(self._subtitles(), self.tr("Subtitles"))
        self.tabs.addTab(self._shortcuts(), self.tr("Shortcuts"))
        self.tabs.addTab(self._themes(), self.tr("Themes"))
        if plugins is not None:
            self.tabs.addTab(self._plugins_tab(), self.tr("Plugins"))
        if sys.platform == "win32":
            self.tabs.addTab(self._integration(), self.tr("Integration"))
        self.tabs.addTab(self._extras(), self.tr("Extras"))
        self.tabs.addTab(self._advanced(), self.tr("Advanced"))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel |
                                   QDialogButtonBox.StandardButton.Apply)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self.apply)
        lay = QVBoxLayout(self)
        lay.addWidget(self.tabs)
        lay.addWidget(buttons)

    # ------------------------------------------------------------------ helpers
    def _get(self, key: str):
        node = self.draft
        for p in key.split("."):
            node = node.get(p) if isinstance(node, dict) else None
        return node

    def _set(self, key: str, value) -> None:
        parts = key.split(".")
        node = self.draft
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        node[parts[-1]] = value

    def _check(self, key: str, text: str, note: str = "") -> QCheckBox:
        c = QCheckBox(text)
        c.setChecked(bool(self._get(key)))
        c.toggled.connect(lambda v: self._set(key, v))
        if note:
            c.setToolTip(note)
        return c

    def _spin(self, key: str, lo: int, hi: int, suffix: str = "") -> QSpinBox:
        s = QSpinBox()
        s.setRange(lo, hi)
        s.setValue(int(self._get(key) or 0))
        s.setSuffix(suffix)
        s.valueChanged.connect(lambda v: self._set(key, v))
        return s

    def _combo(self, key: str, items: list[tuple[str, object]]) -> QComboBox:
        c = QComboBox()
        for label, value in items:
            c.addItem(label, value)
        i = c.findData(self._get(key))
        c.setCurrentIndex(max(0, i))
        c.currentIndexChanged.connect(lambda _: self._set(key, c.currentData()))
        return c

    def _text(self, key: str, placeholder: str = "") -> QLineEdit:
        e = QLineEdit(str(self._get(key) or ""))
        e.setPlaceholderText(placeholder)
        e.textChanged.connect(lambda v: self._set(key, v.strip()))
        return e

    @staticmethod
    def _page(*rows) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        for r in rows:
            if isinstance(r, tuple):
                f.addRow(*r)
            else:
                f.addRow(r)
        return w

    # ------------------------------------------------------------------ tabs
    def _general(self) -> QWidget:
        clear = QPushButton(self.tr("Clear recent files and resume positions"))
        clear.clicked.connect(self._clear_history)
        lang = QComboBox()
        lang.addItem("English")
        lang.setEnabled(False)
        lang.setToolTip(self.tr("More languages can be added as translation files."))
        return self._page(
            self._check("general.single_instance", self.tr(
                "Use one window: opening a file while Flicker runs adds it there"),
                self.tr("Takes effect the next time Flicker starts.")),
            self._check("general.enqueue", self.tr(
                "...and add it to the playlist instead of playing it right away")),
            self._check("general.remember_window", self.tr("Remember window size and position")),
            self._check("ui.radial_menu", self.tr(
                "Circular right-click menu on the video"),
                self.tr("Right-click the video for a round quick menu (play/pause in the "
                        "middle, the main controls around it). \"More...\" opens the full "
                        "menu.")),
            self._check("general.media_keys", self.tr(
                "Show in Windows media controls (media keys work in the background)")),
            (self.tr("Recent files to show"), self._spin("general.recent_count", 0, 50)),
            clear,
            (self.tr("Language"), lang))

    def _playback(self) -> QWidget:
        return self._page(
            self._check("playback.resume", self.tr("Resume files where I left off")),
            self._check("playback.autoplay_next", self.tr(
                "Play the next playlist item automatically")),
            (self.tr("Short jump (arrow keys)"), self._spin("playback.seek_short", 1, 120, " s")),
            (self.tr("Long jump (Ctrl+arrows)"), self._spin("playback.seek_long", 5, 900, " s")),
            (self.tr("Loop by default"), self._combo("playback.loop", [
                (self.tr("Off"), "off"), (self.tr("Loop file"), "file"),
                (self.tr("Loop playlist"), "playlist")])))

    def _video(self) -> QWidget:
        folder = self._text("video.screenshot_dir", str(Path.home() / "Pictures" / "Flicker"))
        browse = QPushButton(self.tr("Browse..."))

        def pick() -> None:
            d = QFileDialog.getExistingDirectory(self, self.tr("Screenshot folder"),
                                                 folder.text() or folder.placeholderText())
            if d:
                folder.setText(d)
        browse.clicked.connect(pick)
        row = QHBoxLayout()
        row.addWidget(folder, 1)
        row.addWidget(browse)
        holder = QWidget()
        holder.setLayout(row)
        row.setContentsMargins(0, 0, 0, 0)
        return self._page(
            self._check("video.hwdec", self.tr(
                "Hardware decoding (GPU; falls back to software automatically)")),
            (self.tr("Deinterlace"), self._combo("video.deinterlace", [
                (self.tr("Automatic"), "auto"), (self.tr("On"), "yes"), (self.tr("Off"), "no")])),
            (self.tr("HDR video"), self._combo("video.hdr", [
                (self.tr("Tone-map to this display"), "tonemap"),
                (self.tr("Pass through to an HDR display"), "passthrough")])),
            (self.tr("Screenshot folder"), holder),
            (self.tr("Screenshot format"), self._combo("video.screenshot_format", [
                ("PNG (lossless)", "png"), ("JPG", "jpg"), ("WebP", "webp")])))

    def _audio(self, devices: list[tuple[str, str]]) -> QWidget:
        from flicker.app.dialogs import EQ_PRESETS
        dev_items = [(self.tr("System default"), "auto")] + [
            (desc or name, name) for name, desc in devices if name != "auto"]
        presets = [(n, n) for n in [*EQ_PRESETS, *(self._get("audio.eq_custom") or {})]]
        return self._page(
            (self.tr("Output device"), self._combo("audio.device", dev_items)),
            (self.tr("Equalizer preset"), self._combo("audio.eq_preset", presets)),
            self._check("audio.normalize", self.tr("Normalize volume")),
            self._check("audio.visualizer", self.tr(
                "Show a visualizer for audio files without cover art")),
            (self.tr("Preferred audio languages"), self._text(
                "audio.languages", self.tr("e.g. en,eng,de (blank = file default)"))))

    def _subtitles(self) -> QWidget:
        style = QPushButton(self.tr("Font, size, colors and position..."))
        style.clicked.connect(self._edit_sub_style)
        return self._page(
            self._check("subtitles.auto_load", self.tr(
                "Load subtitle files with matching names automatically")),
            (self.tr("Preferred subtitle languages"), self._text(
                "subtitles.languages", self.tr("e.g. en,eng (blank = file default)"))),
            (self.tr("Style"), style))

    def _edit_sub_style(self) -> None:
        from flicker.app.dialogs import SubtitleStyleDialog
        d = SubtitleStyleDialog(dict(self.draft["subtitles"]), self)
        d.style_changed.connect(lambda s: self.draft["subtitles"].update(s))
        d.exec()

    # ------------------------------------------------------------------ shortcuts
    def _shortcuts(self) -> QWidget:
        w = QWidget()
        self.sc_map = shortcuts.effective(self._get("shortcuts") or {})
        self.sc_table = QTableWidget(0, 2)
        self.sc_table.setHorizontalHeaderLabels([self.tr("Action"), self.tr("Shortcuts")])
        self.sc_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.sc_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents)
        self.sc_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.sc_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.sc_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.sc_table.verticalHeader().hide()
        self.sc_ids = [a for a in shortcuts.DEFAULTS if a in self.labels]
        # Shortcuts of running plugins: "plugin:<plugin-id>:<shortcut-id>" rows, saved
        # in plugins.shortcuts (keys without the "plugin:" prefix).
        self.sc_plugin: dict[str, list[str]] = {}
        bridge = getattr(self.plugins, "bridge", None)
        custom = self._get("plugins.shortcuts") or {}
        for key, label, default in getattr(bridge, "shortcut_list", lambda: [])():
            rid = "plugin:" + key
            self.sc_plugin[rid] = list(default)
            self.labels[rid] = label
            mine = custom.get(key)
            self.sc_map[rid] = list(mine) if isinstance(mine, list) else list(default)
            self.sc_ids.append(rid)
        self.sc_table.setRowCount(len(self.sc_ids))
        for r, a in enumerate(self.sc_ids):
            self.sc_table.setItem(r, 0, QTableWidgetItem(self.labels[a]))
            self.sc_table.setItem(r, 1, QTableWidgetItem())
        self.sc_edit = QKeySequenceEdit()
        self.sc_edit.setMaximumSequenceLength(1)
        self.sc_edit.setAccessibleName(self.tr("New shortcut"))
        b_set = QPushButton(self.tr("Replace"))
        b_add = QPushButton(self.tr("Add"))
        b_clear = QPushButton(self.tr("Remove all"))
        b_reset = QPushButton(self.tr("Default"))
        b_reset_all = QPushButton(self.tr("Reset all"))
        b_set.clicked.connect(lambda: self._sc_change("replace"))
        b_add.clicked.connect(lambda: self._sc_change("add"))
        b_clear.clicked.connect(lambda: self._sc_change("clear"))
        b_reset.clicked.connect(lambda: self._sc_change("default"))
        b_reset_all.clicked.connect(self._sc_reset_all)
        self.sc_warning = QLabel()
        self.sc_warning.setStyleSheet("color: #d9534f;")
        self.sc_warning.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(QLabel(self.tr("Press keys:")))
        row.addWidget(self.sc_edit, 1)
        for b in (b_set, b_add, b_clear, b_reset):
            row.addWidget(b)
        lay = QVBoxLayout(w)
        lay.addWidget(self.sc_table, 1)
        lay.addLayout(row)
        bottom = QHBoxLayout()
        bottom.addWidget(self.sc_warning, 1)
        bottom.addWidget(b_reset_all)
        lay.addLayout(bottom)
        self._sc_refresh()
        return w

    def _sc_refresh(self) -> None:
        clashes = shortcuts.conflicts(self.sc_map)
        bad = {a for acts in clashes.values() for a in acts}
        for r, a in enumerate(self.sc_ids):
            item = self.sc_table.item(r, 1)
            item.setText(", ".join(QKeySequence(s).toString(QKeySequence.SequenceFormat.NativeText)
                                   for s in self.sc_map.get(a, [])))
            item.setForeground(QColor("#d9534f") if a in bad else self.palette().text().color())
        self.sc_warning.setText(
            self.tr("Used twice: ") + "; ".join(
                f"{QKeySequence(k).toString(QKeySequence.SequenceFormat.NativeText)} "
                f"({', '.join(self.labels.get(a, a) for a in acts)})"
                for k, acts in clashes.items()) if clashes else "")
        overrides = {a: v for a, v in self.sc_map.items()
                     if a in shortcuts.DEFAULTS and v != shortcuts.DEFAULTS.get(a)}
        self._set("shortcuts", overrides)
        if self.sc_plugin:
            custom = dict(self._get("plugins.shortcuts") or {})
            for rid, default in self.sc_plugin.items():
                key = rid[len("plugin:"):]
                if self.sc_map.get(rid, default) != default:
                    custom[key] = list(self.sc_map[rid])
                else:
                    custom.pop(key, None)
            self._set("plugins.shortcuts", custom)

    def _sc_change(self, how: str) -> None:
        r = self.sc_table.currentRow()
        if r < 0:
            return
        a = self.sc_ids[r]
        seq = self.sc_edit.keySequence().toString(QKeySequence.SequenceFormat.PortableText)
        if how in ("replace", "add") and not seq:
            return
        if how == "replace":
            self.sc_map[a] = [seq]
        elif how == "add" and seq not in self.sc_map[a]:
            self.sc_map[a].append(seq)
        elif how == "clear":
            self.sc_map[a] = []
        elif how == "default":
            self.sc_map[a] = list(self.sc_plugin[a] if a in self.sc_plugin
                                  else shortcuts.DEFAULTS[a])
        self.sc_edit.clear()
        self._sc_refresh()

    def _sc_reset_all(self) -> None:
        self.sc_map = shortcuts.effective({})
        self.sc_map.update({rid: list(d) for rid, d in self.sc_plugin.items()})
        self._sc_refresh()

    # ------------------------------------------------------------------ themes
    def _themes(self) -> QWidget:
        from PySide6.QtWidgets import QListWidget
        from flicker.themes.manager import manager
        self.tm = manager()
        w = QWidget()
        self.theme_list = QListWidget()
        self.theme_list.setIconSize(QSize(56, 36))
        self.theme_list.setAccessibleName(self.tr("Themes"))
        self.theme_list.currentRowChanged.connect(self._theme_picked)
        self.theme_info = QLabel()
        self.theme_info.setWordWrap(True)
        self.theme_info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.follow = self._check("ui.theme_follow_system",
                                  self.tr("Follow Windows light/dark mode"))
        self.follow.toggled.connect(lambda _v: self._preview())
        self.light_combo, self.dark_combo = QComboBox(), QComboBox()
        self.light_combo.currentIndexChanged.connect(
            lambda _i: (self._set("ui.theme_light", self.light_combo.currentData()),
                        self._preview()))
        self.dark_combo.currentIndexChanged.connect(
            lambda _i: (self._set("ui.theme_dark", self.dark_combo.currentData()),
                        self._preview()))
        pair = QHBoxLayout()
        pair.addWidget(QLabel(self.tr("Light:")))
        pair.addWidget(self.light_combo, 1)
        pair.addWidget(QLabel(self.tr("Dark:")))
        pair.addWidget(self.dark_combo, 1)
        b_folder = QPushButton(self.tr("Open themes folder"))
        b_reload = QPushButton(self.tr("Reload themes"))
        b_new = QPushButton(self.tr("Create new theme..."))
        b_folder.clicked.connect(self._open_theme_folder)
        b_reload.clicked.connect(self._reload_themes)
        b_new.clicked.connect(self._new_theme)
        buttons = QHBoxLayout()
        for b in (b_folder, b_reload, b_new):
            buttons.addWidget(b)
        buttons.addStretch()
        self.theme_problems = QLabel()
        self.theme_problems.setWordWrap(True)
        self.theme_problems.setStyleSheet("color: #d9534f;")
        lay = QVBoxLayout(w)
        lay.addWidget(QLabel(self.tr("Pick a theme to preview it right away. "
                                     "Cancel goes back to the previous one.")))
        lay.addWidget(self.theme_list, 1)
        lay.addWidget(self.theme_info)
        lay.addWidget(self.follow)
        lay.addLayout(pair)
        lay.addLayout(buttons)
        lay.addWidget(self.theme_problems)
        self._fill_themes()
        return w

    def _swatch(self, t) -> "QIcon":
        from PySide6.QtGui import QIcon, QPainter, QPixmap
        pm = QPixmap(56, 36)
        pm.fill(QColor(t.color("window")))
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(6, 6, 30, 24, QColor(t.color("surface")))
        p.fillRect(10, 11, 20, 3, QColor(t.color("text")))
        p.fillRect(10, 18, 14, 3, QColor(t.color("text_muted")))
        p.setBrush(QColor(t.color("accent")))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(40, 11, 12, 12)
        p.setPen(QColor(t.color("border")))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(0, 0, 55, 35)
        p.end()
        return QIcon(pm)

    def _fill_themes(self, select: str | None = None) -> None:
        from PySide6.QtWidgets import QListWidgetItem
        ordered = sorted(self.tm.themes.values(), key=lambda t: (not t.builtin, t.name.lower()))
        self.theme_list.blockSignals(True)
        self.theme_list.clear()
        for t in ordered:
            it = QListWidgetItem(self._swatch(t), t.name + ("" if t.builtin else
                                                            self.tr("  (custom)")))
            it.setData(Qt.ItemDataRole.UserRole, t.id)
            self.theme_list.addItem(it)
        self.theme_list.blockSignals(False)
        for combo, key, want_dark in ((self.light_combo, "ui.theme_light", False),
                                      (self.dark_combo, "ui.theme_dark", True)):
            combo.blockSignals(True)
            combo.clear()
            for t in ordered:
                if t.dark == want_dark:
                    combo.addItem(t.name, t.id)
            combo.setCurrentIndex(max(0, combo.findData(self._get(key))))
            combo.blockSignals(False)
        current = select or self._get("ui.theme")
        for r in range(self.theme_list.count()):
            if self.theme_list.item(r).data(Qt.ItemDataRole.UserRole) == current:
                self.theme_list.setCurrentRow(r)
        self.theme_problems.setText("\n".join(self.tm.problems))

    def _theme_picked(self, row: int) -> None:
        if row < 0:
            return
        tid = self.theme_list.item(row).data(Qt.ItemDataRole.UserRole)
        self._set("ui.theme", tid)
        t = self.tm.get(tid)
        where = self.tr("Built in") if t.builtin else str(t.path or self.tr("from a plugin"))
        self.theme_info.setText(f"<b>{t.name}</b> &nbsp;·&nbsp; {t.data['theme']['author']}"
                                f"<br>{t.data['theme']['description']}<br><small>{where}</small>")
        if self._get("ui.theme_follow_system"):
            self.follow.setChecked(False)       # picking a theme means "use this one"
        self._preview()

    def _preview(self) -> None:
        self.tm.configure(self._get("ui.theme"), bool(self._get("ui.theme_follow_system")),
                          self._get("ui.theme_light"), self._get("ui.theme_dark"))

    def _open_theme_folder(self) -> None:
        from flicker.themes import user_dir
        from flicker.toolsui.common import show_in_explorer
        show_in_explorer(str(user_dir()))

    def _reload_themes(self) -> None:
        self.tm.reload()
        self._fill_themes()
        self._preview()

    def _new_theme(self) -> None:
        from flicker.themes import EXAMPLE_FILE, user_dir
        from flicker.toolsui.common import show_in_explorer
        n, dest = 1, user_dir() / "my-theme.toml"
        while dest.exists():
            n += 1
            dest = user_dir() / f"my-theme-{n}.toml"
        text = EXAMPLE_FILE.read_text("utf-8").replace('name = "Sunset"',
                                                        f'name = "My Theme {n}"', 1)
        dest.write_text(text, "utf-8")
        self.tm.reload()
        self._fill_themes(select=dest.stem)
        show_in_explorer(str(dest))
        QMessageBox.information(self, self.windowTitle(), self.tr(
            "Created {0}. Edit it in any text editor (every option is explained inside), "
            "then click Reload themes.").format(dest.name))

    def reject(self) -> None:
        # Undo the live preview: go back to whatever is saved.
        if hasattr(self, "tm"):
            c = self.cfg
            self.tm.configure(c.get("ui.theme"), bool(c.get("ui.theme_follow_system")),
                              c.get("ui.theme_light"), c.get("ui.theme_dark"))
        super().reject()

    # ------------------------------------------------------------------ plugins
    # Turning plugins on/off applies immediately (it isn't part of OK/Cancel), because it
    # restarts the plugin host and may need a permission prompt.
    _STATE_TEXT = {"running": "On", "starting": "Starting...", "off": "Off",
                   "error": "Error", "invalid": "Invalid", "incompatible": "Needs a newer Flicker",
                   "disabled": "Turned off (not responding)", "crashed": "Turned off (crashed)"}

    def _plugins_tab(self) -> QWidget:
        from PySide6.QtWidgets import QListWidget
        w = QWidget()
        self.pl_list = QListWidget()
        self.pl_list.setAccessibleName(self.tr("Installed plugins"))
        self.pl_list.currentRowChanged.connect(lambda _r: self._plugin_details())
        self.pl_list.itemChanged.connect(self._plugin_toggled)
        self.pl_info = QLabel()
        self.pl_info.setWordWrap(True)
        self.pl_info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.pl_info.setMinimumHeight(110)
        self.pl_info.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.pl_settings = QPushButton(self.tr("Plugin settings..."))
        self.pl_details = QPushButton(self.tr("Error details"))
        b_folder = QPushButton(self.tr("Open plugins folder"))
        b_data = QPushButton(self.tr("Open data folder"))
        b_reload = QPushButton(self.tr("Reload plugins"))
        self.pl_settings.clicked.connect(self._plugin_settings)
        self.pl_details.clicked.connect(self._plugin_error_details)
        b_folder.clicked.connect(self._open_plugin_folder)
        b_data.clicked.connect(self._open_plugin_data)
        b_reload.clicked.connect(lambda: self.plugins.restart(reset_count=True))
        row = QHBoxLayout()
        for b in (self.pl_settings, self.pl_details, b_data):
            row.addWidget(b)
        row.addStretch()
        row.addWidget(b_folder)
        row.addWidget(b_reload)
        lay = QVBoxLayout(w)
        lay.addWidget(QLabel(self.tr(
            "Plugins add features to Flicker. They run separately from the player, so a "
            "broken plugin can't freeze or crash it. Only install plugins you trust.")))
        lay.addWidget(self.pl_list, 1)
        lay.addWidget(self.pl_info)
        lay.addLayout(row)
        self.plugins.changed.connect(self._fill_plugins)
        self._fill_plugins()
        return w

    def _selected_plugin(self) -> str | None:
        it = self.pl_list.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def _fill_plugins(self) -> None:
        from PySide6.QtWidgets import QListWidgetItem
        keep = self._selected_plugin()
        self.pl_list.blockSignals(True)
        self.pl_list.clear()
        for pid, inst in sorted(self.plugins.installed.items(),
                                key=lambda kv: self.plugins.name(kv[0]).lower()):
            st = self.plugins.status.get(pid, {})
            state = self._STATE_TEXT.get(st.get("state", "off"), st.get("state", ""))
            version = f" {inst.manifest.version}" if inst.manifest else ""
            it = QListWidgetItem(f"{self.plugins.name(pid)}{version}   ({self.tr(state)})")
            it.setData(Qt.ItemDataRole.UserRole, pid)
            if inst.manifest and inst.manifest.icon:
                from PySide6.QtGui import QIcon
                it.setIcon(QIcon(str(inst.manifest.folder / inst.manifest.icon)))
            usable =inst.manifest is not None and inst.manifest.compatible()
            flags = it.flags() | Qt.ItemFlag.ItemIsUserCheckable
            if not usable:
                flags &= ~Qt.ItemFlag.ItemIsUserCheckable
            it.setFlags(flags)
            it.setCheckState(Qt.CheckState.Checked if self.plugins.is_enabled(pid) and usable
                             else Qt.CheckState.Unchecked)
            self.pl_list.addItem(it)
            if pid == keep:
                self.pl_list.setCurrentItem(it)
        self.pl_list.blockSignals(False)
        if self.pl_list.currentRow() < 0 and self.pl_list.count():
            self.pl_list.setCurrentRow(0)
        if not self.pl_list.count():
            self.pl_info.setText(self.tr("No plugins installed. Put plugin folders in the "
                                         "plugins folder, then click Reload plugins."))
        self._plugin_details()

    def _plugin_details(self) -> None:
        from html import escape
        from flicker.plugins.manifest import PERMISSIONS
        pid = self._selected_plugin()
        if not pid:
            self.pl_settings.setEnabled(False)
            self.pl_details.setEnabled(False)
            return
        inst = self.plugins.installed[pid]
        st = self.plugins.status.get(pid, {})
        m = inst.manifest
        parts = []
        if m:
            parts.append(f"<b>{escape(m.name)}</b> {escape(m.version)}"
                         + (f" &nbsp;·&nbsp; {escape(m.author)}" if m.author else ""))
            if m.description:
                parts.append(escape(m.description))
            perms = "<br>".join(f"&nbsp;• <b>{p}</b>: {escape(PERMISSIONS[p])}"
                                for p in m.permissions) or self.tr("none (the safest kind)")
            parts.append(self.tr("Permissions:") + "<br>" + perms if m.permissions else
                         self.tr("Permissions: ") + perms)
        if st.get("error"):
            parts.append(f"<span style='color:#d9534f'>{escape(st['error'])}</span>")
        parts.append(f"<small>{escape(str(inst.folder))}"
                     f"{self.tr(' (bundled example)') if inst.bundled else ''}</small>")
        self.pl_info.setText("<br>".join(parts))
        self.pl_settings.setEnabled(bool(self.plugins.pages.get(pid)))
        self.pl_details.setEnabled(bool(st.get("details")))

    def _plugin_toggled(self, item) -> None:
        from flicker.plugins.manifest import PERMISSIONS
        pid = item.data(Qt.ItemDataRole.UserRole)
        on = item.checkState() == Qt.CheckState.Checked
        approved: list[str] = []
        if on:
            need = self.plugins.needs_approval(pid)
            if need:
                text = self.tr("\"{0}\" asks for these permissions:").format(
                    self.plugins.name(pid)) + "\n\n" + "\n".join(
                    f"• {p}: {PERMISSIONS[p]}" for p in need) + "\n\n" + self.tr(
                    "Only allow this if you trust the plugin. Turn it on?")
                if QMessageBox.question(self, self.tr("Plugin permissions"), text) != \
                        QMessageBox.StandardButton.Yes:
                    self.pl_list.blockSignals(True)
                    item.setCheckState(Qt.CheckState.Unchecked)
                    self.pl_list.blockSignals(False)
                    return
                approved = need
        self.plugins.set_enabled(pid, on, approved)

    def _plugin_settings(self) -> None:
        from flicker.app.plugin_bridge import PluginSettingsDialog
        pid = self._selected_plugin()
        fields = self.plugins.pages.get(pid or "", [])
        if not fields:
            return
        d = PluginSettingsDialog(self.tr("{0} settings").format(self.plugins.name(pid)),
                                 fields, self.plugins.plugin_settings(pid), self)
        if d.exec():
            self.plugins.save_plugin_settings(pid, d.values())

    def _plugin_error_details(self) -> None:
        pid = self._selected_plugin()
        st = self.plugins.status.get(pid or "", {})
        box = QMessageBox(self)
        box.setWindowTitle(self.tr("Plugin error"))
        box.setText(st.get("error", ""))
        box.setDetailedText(st.get("details", ""))
        box.exec()

    def _open_plugin_folder(self) -> None:
        from flicker.plugins.registry import user_dir
        from flicker.toolsui.common import show_in_explorer
        show_in_explorer(str(user_dir()))

    def _open_plugin_data(self) -> None:
        from flicker.plugins.registry import data_dir
        from flicker.toolsui.common import show_in_explorer
        pid = self._selected_plugin()
        if pid:
            show_in_explorer(str(data_dir(pid)))

    # ------------------------------------------------------------------ integration
    def _integration(self) -> QWidget:
        from flicker.shell import classic
        w = QWidget()
        lay = QVBoxLayout(w)
        self.menu_status = QLabel()
        install = QPushButton(self.tr("Install / repair"))
        remove = QPushButton(self.tr("Remove"))
        install.clicked.connect(lambda: self._menu("install"))
        remove.clicked.connect(lambda: self._menu("remove"))
        row = QHBoxLayout()
        row.addWidget(install)
        row.addWidget(remove)
        row.addStretch()
        lay.addWidget(QLabel(self.tr(
            "<b>Right-click menu in File Explorer</b><br>Adds a \"Flicker\" submenu to videos "
            "and music (play, convert, compress, trim, edit info and more) and a \"Shutter\" "
            "submenu to photos. Installed for your account only; no admin rights needed.")))
        lay.addWidget(self.menu_status)
        lay.addLayout(row)
        lay.addSpacing(18)
        lay.addWidget(QLabel(self.tr(
            "<b>First page of the Windows 11 menu</b><br>Shows \"Flicker\" (videos, audio) "
            "and \"Shutter\" (photos) straight away, without \"Show more options\".")))
        self.modern_status = QLabel(self.tr("Status: checking..."))
        self.modern_status.setWordWrap(True)
        self.modern_add = QPushButton(self.tr("Add to the first page"))
        self.modern_remove = QPushButton(self.tr("Remove"))
        self.modern_add.clicked.connect(lambda: self._modern("add"))
        self.modern_remove.clicked.connect(lambda: self._modern("remove"))
        mrow = QHBoxLayout()
        mrow.addWidget(self.modern_add)
        mrow.addWidget(self.modern_remove)
        mrow.addStretch()
        lay.addWidget(self.modern_status)
        lay.addLayout(mrow)

        lay.addSpacing(18)
        lay.addWidget(QLabel(self.tr(
            "<b>Copilot in the right-click menu</b><br>Hides \"Ask Copilot\" and \"Ask M365 "
            "Copilot\" from Explorer's menu, for your account only. Nothing is uninstalled, "
            "and you can bring them back here.")))
        self.copilot_status = QLabel()
        self.copilot_status.setWordWrap(True)
        self.copilot_hide = QPushButton(self.tr("Remove Copilot from the menu"))
        self.copilot_show = QPushButton(self.tr("Bring it back"))
        self.copilot_hide.clicked.connect(lambda: self._copilot(True))
        self.copilot_show.clicked.connect(lambda: self._copilot(False))
        crow = QHBoxLayout()
        crow.addWidget(self.copilot_hide)
        crow.addWidget(self.copilot_show)
        crow.addStretch()
        lay.addWidget(self.copilot_status)
        lay.addLayout(crow)
        self._copilot_status()
        for label in w.findChildren(QLabel):    # long explanations wrap instead of widening
            label.setWordWrap(True)

        from flicker.shell import assoc
        lay.addSpacing(18)
        lay.addWidget(QLabel(self.tr(
            "<b>\"Open with\"</b><br>Lists Flicker under \"Open with\" for media files and in "
            "Windows Settings &gt; Default apps. Your current default player isn't "
            "changed.")))
        self.assoc_status = QLabel()
        a_install = QPushButton(self.tr("Add"))
        a_remove = QPushButton(self.tr("Remove"))

        def assoc_do(install: bool) -> None:
            try:
                (assoc.install if install else assoc.uninstall)()
            except OSError as e:
                QMessageBox.warning(self, self.windowTitle(), str(e))
            self.assoc_status.setText(self.tr("Status: added.") if assoc.is_installed()
                                      else self.tr("Status: not added."))
        a_install.clicked.connect(lambda: assoc_do(True))
        a_remove.clicked.connect(lambda: assoc_do(False))
        arow = QHBoxLayout()
        arow.addWidget(a_install)
        arow.addWidget(a_remove)
        arow.addStretch()
        lay.addWidget(self.assoc_status)
        lay.addLayout(arow)
        self.assoc_status.setText(self.tr("Status: added.") if assoc.is_installed()
                                  else self.tr("Status: not added."))
        lay.addStretch()
        self.menu_status.setText(self._menu_text(classic.is_installed()))
        from flicker.toolsui.common import run_in_thread
        from flicker.shell import modern
        run_in_thread(modern.is_registered, self._modern_checked)
        return w

    def _menu_text(self, installed: bool) -> str:
        return (self.tr("Status: installed (Windows 10 menu and Windows 11 \"Show more "
                        "options\").") if installed else self.tr("Status: not installed."))

    def _modern_checked(self, registered) -> None:
        on = registered is True
        self.modern_status.setText(self.tr("Status: on the first page.") if on else self.tr(
            "Status: not added (Flicker and Shutter are under \"Show more options\")."))
        self.modern_add.setText(self.tr("Repair") if on else self.tr("Add to the first page"))
        self.modern_add.setEnabled(True)
        self.modern_remove.setEnabled(on)

    def _modern(self, how: str) -> None:
        from flicker.shell import modern
        from flicker.toolsui.common import run_in_thread
        if how == "add":
            if not modern.is_registered() and QMessageBox.information(
                    self, self.windowTitle(), self.tr(
                        "Windows only shows apps on the first page of the menu if they are "
                        "signed. The first time, Windows asks you to approve trusting "
                        "Flicker's signing certificate (one admin prompt)."),
                    QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel) != \
                    QMessageBox.StandardButton.Ok:
                return
            work = modern.register
        else:
            def work():
                modern.unregister()
                return True, self.tr("Removed from the first page.")
        self.modern_add.setEnabled(False)
        self.modern_remove.setEnabled(False)
        self.modern_status.setText(self.tr("Working..."))

        def done(result) -> None:
            ok, msg = (False, str(result)) if isinstance(result, Exception) else result
            if not ok:
                QMessageBox.warning(self, self.windowTitle(), msg)
            run_in_thread(modern.is_registered, self._modern_checked)
        run_in_thread(work, done)

    def _copilot_status(self) -> None:
        from flicker.shell import copilot
        hidden = copilot.is_hidden()
        self.copilot_status.setText(self.tr("Status: Copilot is hidden from the menu.") if hidden
                                    else self.tr("Status: Copilot is in the menu."))
        self.copilot_hide.setEnabled(not hidden)
        self.copilot_show.setEnabled(hidden)

    def _copilot(self, hide: bool) -> None:
        from flicker.shell import copilot
        from flicker.toolsui.common import run_in_thread
        self.copilot_hide.setEnabled(False)
        self.copilot_show.setEnabled(False)
        self.copilot_status.setText(self.tr("Working..."))

        def done(result) -> None:
            if isinstance(result, Exception):
                QMessageBox.warning(self, self.windowTitle(), str(result))
            self._copilot_status()
            if isinstance(result, Exception):
                return
            if QMessageBox.question(self, self.windowTitle(), self.tr(
                    "Explorer picks this up when it restarts. Restart Explorer now? "
                    "(Open folder windows will close; the taskbar comes back in a moment.)")) \
                    == QMessageBox.StandardButton.Yes:
                copilot.restart_explorer()
        run_in_thread(copilot.hide if hide else copilot.show, done)

    def _menu(self, how: str) -> None:
        from flicker.shell import classic
        from flicker.shell.menu import write_menu_file
        try:
            from shutter import menu as shutter_menu   # photos: Shutter's menu
            if how == "install":
                classic.install()
                write_menu_file()
                shutter_menu.install()
            else:
                classic.uninstall()
                shutter_menu.uninstall()
        except OSError as e:
            QMessageBox.warning(self, self.windowTitle(), str(e))
        self.menu_status.setText(self._menu_text(classic.is_installed()))

    # ------------------------------------------------------------------ advanced
    def _extras(self) -> QWidget:
        """Optional features: all off until turned on here."""
        from flicker.tools import subtitles
        intro = QLabel(self.tr("Optional features. They are off unless you turn them on."))
        intro.setWordWrap(True)
        models = [(m.label, m.key) for m in subtitles.WHISPER_MODELS.values()]

        def note(text: str) -> QLabel:
            lab = QLabel(text)
            lab.setWordWrap(True)
            lab.setStyleSheet("color: palette(placeholder-text); margin-left: 22px;")
            return lab
        return self._page(
            intro,
            self._check("extras.live_upscale", self.tr("Live anime upscaling while watching")),
            note(self.tr("Anime4K sharpens anime and cartoons to your window size as they "
                         "play, on the GPU. Also in the Video menu.")),
            self._check("extras.smooth_motion", self.tr("Smooth motion")),
            note(self.tr("Plays video in step with your screen's refresh rate and blends "
                         "frames, so pans don't judder on 60-240 Hz screens. It doesn't "
                         "invent new frames (use Motion blur / Reel for that).")),
            self._check("extras.ai_subtitles", self.tr("AI subtitles (Subtitle menu)")),
            note(self.tr("Writes subtitles from the speech, and can translate to English, "
                         "on this PC. The speech model downloads the first time you use it.")),
            (self.tr("Subtitle model"), self._combo("extras.whisper_model", models)),
            self._check("extras.auto_update", self.tr("Check for updates once a day")),
            note(self.tr("Asks GitHub for a newer Flicker and offers to install it. "
                         "Nothing downloads without asking.")),
            self._check("extras.resume_prompt", self.tr(
                "Ask before resuming (\"Continue from 23:41?\")")),
            note(self.tr("Instead of jumping straight to where you stopped.")))

    def _advanced(self) -> QWidget:
        opts = QPlainTextEdit(self._get("advanced.mpv_options") or "")
        opts.setPlaceholderText("# one per line, e.g.\nvideo-sync=display-resample\n"
                                "interpolation=yes")
        opts.textChanged.connect(lambda: self._set("advanced.mpv_options", opts.toPlainText()))
        open_cfg = QPushButton(self.tr("Open settings folder"))
        open_cfg.clicked.connect(lambda: os.startfile(str(config_dir())) if sys.platform ==
                                 "win32" else None)
        open_log = QPushButton(self.tr("Open log file"))
        open_log.clicked.connect(lambda: os.startfile(str(config_dir() / "flicker.log"))
                                 if sys.platform == "win32" and
                                 (config_dir() / "flicker.log").exists() else None)
        reset = QPushButton(self.tr("Reset all settings..."))
        reset.clicked.connect(self._reset_all)
        row = QHBoxLayout()
        for b in (open_cfg, open_log, reset):
            row.addWidget(b)
        row.addStretch()
        holder = QWidget()
        holder.setLayout(row)
        row.setContentsMargins(0, 0, 0, 0)
        return self._page(
            self._check("advanced.debug_log", self.tr("Detailed (debug) logging"),
                        self.tr("Takes effect the next time Flicker starts.")),
            (QLabel(self.tr("Extra mpv options (for experts; applied on the next file):")),),
            (opts,),
            (holder,))

    def _reset_all(self) -> None:
        if QMessageBox.question(self, self.windowTitle(), self.tr(
                "Reset every setting (including shortcuts) to the defaults?")) == \
                QMessageBox.StandardButton.Yes:
            self.draft = copy.deepcopy(DEFAULTS)
            self.apply()
            self.accept()

    def _clear_history(self) -> None:
        if self.history is not None:
            self.history.clear_recent()
            self.history.save()
        self.applied.emit()

    # ------------------------------------------------------------------ apply
    def done(self, result: int) -> None:
        if self.plugins is not None:
            try:
                self.plugins.changed.disconnect(self._fill_plugins)
            except (RuntimeError, TypeError):
                pass
        super().done(result)

    def apply(self) -> None:
        # Plugin on/off and plugin settings are saved immediately by the Plugins tab;
        # keep those instead of the snapshot taken when the dialog opened.
        self.draft["plugins"] = copy.deepcopy(self.cfg.data.get("plugins", {}))
        self.cfg.data = copy.deepcopy(self.draft)
        self.cfg.save()
        self.applied.emit()

    def accept(self) -> None:
        self.apply()
        super().accept()
