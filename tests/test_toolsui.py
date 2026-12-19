"""Tools dialogs build and produce the right options (offscreen Qt, no windows shown)."""
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app
    # Destroy widgets while Qt is still alive; leaving them to Python's shutdown
    # garbage collection can crash the interpreter on exit.
    for w in app.topLevelWidgets():
        w.close()
        w.deleteLater()
    app.processEvents()
    app.sendPostedEvents(None, 0)


def test_convert_dialog_options_and_memory(qapp, tmp_path):
    from flicker.toolsui.dialogs import ConvertDialog
    f = tmp_path / "a.mkv"
    f.touch()
    dlg = ConvertDialog([str(f)])
    assert dlg.format.findData("mp4") >= 0 and dlg.format.findData("png") < 0
    dlg.format.setCurrentIndex(dlg.format.findData("webm"))
    dlg.quality.setValue(2)
    dlg.adv.setChecked(True)
    dlg.height.setCurrentIndex(dlg.height.findData(720))
    opts = dlg.options()
    assert dlg.target() == "webm" and opts.quality == "best" and opts.height == 720
    dlg.accept()                                     # remembers the settings
    again = ConvertDialog([str(f)])
    assert again.target() == "webm" and again.options().height == 720


def test_mixed_selection_offers_shared_targets_only(qapp, tmp_path):
    from flicker.toolsui.dialogs import ConvertDialog
    v, a = tmp_path / "v.mp4", tmp_path / "s.flac"
    v.touch(), a.touch()
    dlg = ConvertDialog([str(v), str(a)])
    keys = {dlg.format.itemData(i) for i in range(dlg.format.count())}
    assert "mp3" in keys and "mp4" not in keys


def test_compress_dialog_size(qapp, tmp_path):
    from flicker.toolsui.dialogs import CompressDialog
    f = tmp_path / "v.mp4"
    f.write_bytes(b"0" * 1000)
    dlg = CompressDialog([str(f)])
    dlg.custom_mb.setValue(12.5)                     # editing the value selects "Custom"
    assert dlg.target_bytes() == 12_500_000


def _wait(qapp, cond, timeout=10.0):
    import time
    end = time.monotonic() + timeout
    while not cond() and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.02)
    assert cond()


def test_tag_editor_batch_edit_only_touches_changed_fields(qapp, tmp_path, media_dir):
    import shutil
    from flicker.tools import tags
    from flicker.toolsui.tageditor import MediaTagEditor
    a, b = tmp_path / "a.flac", tmp_path / "b.flac"
    shutil.copy(media_dir / "tone.flac", a)
    shutil.copy(media_dir / "tone.flac", b)
    tags.write(str(a), {"title": "A"})
    tags.write(str(b), {"title": "B"})
    ed = MediaTagEditor([str(a), str(b)])
    _wait(qapp, ed.btn_save.isEnabled)
    title = ed.fields["title"].widget
    assert title.text() == "" and "multiple" in title.placeholderText()
    assert ed.fields["artist"].widget.text() == "Tester"       # shared value shown
    ed.fields["album"].widget.setText("Shared album")
    ed.fields["album"]._touch()
    ed._save()
    _wait(qapp, lambda: "Saved" in ed.status.text())
    assert tags.read(str(a)).fields["title"] == "A"             # untouched field kept
    assert tags.read(str(b)).fields["album"] == "Shared album"
    ed.close()


def test_photo_editor_loads(qapp, tmp_path):
    from PIL import Image
    from shutter.infoeditor import PhotoInfoEditor
    p = tmp_path / "p.jpg"
    Image.new("RGB", (10, 10)).save(p)
    ed = PhotoInfoEditor([str(p)])
    _wait(qapp, ed.btn_save.isEnabled)
    assert ed.tree.topLevelItemCount() >= 1
    ed.close()


def test_tools_dialogs_build(qapp, tmp_path):
    from flicker.toolsui.moretools import MergeDialog, ToolsHub
    from shutter.dialogs import ResizeDialog
    files = [str(tmp_path / n) for n in ("ep10.mp4", "ep2.mp4")]
    assert MergeDialog(files).files() == [files[1], files[0]]    # natural order
    rd = ResizeDialog(files)
    rd.percent.setValue(25)
    assert rd.values() == {"percent": 25.0}
    calls = []
    hub = ToolsHub(lambda a, p, f: calls.append((a, f)), lambda: None)
    for f in files:
        Path(f).touch()
    hub.add_files(files)
    hub._run("normalize", "")
    assert calls == [("normalize", files)]


def test_settings_dialog_edits_a_copy_until_applied(qapp, tmp_path):
    from PySide6.QtGui import QKeySequence
    from flicker.app import shortcuts
    from flicker.app.settings_dialog import SettingsDialog
    from flicker.settings import Settings
    cfg = Settings(tmp_path / "settings.json")
    labels = {a: a for a in shortcuts.DEFAULTS}
    d = SettingsDialog(cfg, labels, [("wasapi/x", "Speakers")])
    d._set("playback.seek_short", 12)
    assert cfg.get("playback.seek_short") == 5            # not applied yet
    d.sc_table.selectRow(d.sc_ids.index("mute"))
    d.sc_edit.setKeySequence(QKeySequence("Ctrl+K"))
    d._sc_change("replace")
    d.sc_table.selectRow(d.sc_ids.index("stop"))
    d.sc_edit.setKeySequence(QKeySequence("Space"))
    d._sc_change("add")
    assert "Space" in d.sc_warning.text()                 # conflict with Play/Pause shown
    d._sc_change("default")
    assert d.sc_warning.text() == ""
    applied = []
    d.applied.connect(lambda: applied.append(True))
    d.apply()
    again = Settings(tmp_path / "settings.json")
    assert again.get("playback.seek_short") == 12 and applied
    assert again.get("shortcuts") == {"mute": ["Ctrl+K"]}  # only differences are stored
    d.close()


def test_job_window_shows_rejected_jobs(qapp):
    from flicker.tools import tasks
    from flicker.toolsui.jobwindow import JobWindow
    w = JobWindow()
    w.add_jobs(tasks.convert(["missing.mp4"], "mkv"))
    item = w.tree.topLevelItem(0)
    assert "doesn't exist" in item.text(1)
    w.tray.hide()
