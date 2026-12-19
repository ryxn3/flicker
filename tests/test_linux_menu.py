"""Linux right-click menus (Nautilus scripts, Dolphin service menus, Nemo actions)."""
from pathlib import Path

import pytest

from flicker.shell import linux_menu as L


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("APPIMAGE", "/opt/My Apps/Flicker.AppImage")
    return tmp_path


def test_install_writes_every_file_manager(home):
    L.install()
    script = home / "nautilus" / "scripts" / "Flicker" / "Convert to" / "MP4"
    assert script.read_text("utf-8").splitlines()[-1] == \
        "exec '/opt/My Apps/Flicker.AppImage' --tools convert mp4 \"$@\""
    dolphin = (home / "kio" / "servicemenus" / "flicker.desktop").read_text("utf-8")
    assert "X-KDE-Submenu=Flicker" in dolphin and "MimeType=video/*;audio/*" in dolphin
    assert "Name=Convert to › MP4" in dolphin
    shutter = (home / "kio" / "servicemenus" / "shutter.desktop").read_text("utf-8")
    assert "MimeType=image/*;" in shutter and "--shutter remove-background %F" in shutter
    assert list((home / "nemo" / "actions").glob("flicker-*.nemo_action"))
    reel = (home / "applications" / "reel-appimage.desktop").read_text("utf-8")
    assert 'Exec="/opt/My Apps/Flicker.AppImage" --reel %F' in reel
    assert L.exec_quote('a"b$c') == '"a\\"b\\$c"'
    assert L.is_installed()


def test_uninstall_removes_only_ours(home):
    L.install()
    mine = home / "nautilus" / "scripts" / "Other"
    mine.mkdir(parents=True)
    (mine / "keep.sh").write_text("#!/bin/sh\n")
    foreign = home / "kio" / "servicemenus" / "someone-else.desktop"
    foreign.write_text("[Desktop Entry]\n")
    L.uninstall()
    assert not L.is_installed()
    assert (mine / "keep.sh").exists() and foreign.exists()
    left = [p for p in home.rglob("*") if p.is_file() and p not in (mine / "keep.sh", foreign)]
    assert left == []


def test_every_leaf_is_a_known_action():
    from flicker.shell.helper import ACTIONS
    from flicker.shell.menu import build_menu
    for _, leaf in L._leaves(build_menu()):
        assert leaf.args[0] in ACTIONS
    from shutter import main as shutter_main
    from shutter.menu import build_menu as shutter_menu
    for _, leaf in L._leaves(shutter_menu()):
        assert leaf.args[0] in shutter_main.ACTIONS
