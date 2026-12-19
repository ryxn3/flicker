"""Settings file handling and keyboard shortcut defaults/conversion."""
import json

import pytest

from flicker.app import shortcuts
from flicker.settings import DEFAULTS, Settings


def test_defaults_and_dotted_access(tmp_path):
    s = Settings(tmp_path / "settings.json")
    assert s.get("playback.volume") == DEFAULTS["playback"]["volume"]
    s.set("playback.volume", 140)
    s.set("new.section.key", "x")
    s.save()
    again = Settings(tmp_path / "settings.json")
    assert again.get("playback.volume") == 140 and again.get("new.section.key") == "x"
    assert again.get("missing.key", "fallback") == "fallback"


def test_old_file_gets_new_defaults(tmp_path):
    (tmp_path / "settings.json").write_text(json.dumps({"playback": {"volume": 30}}), "utf-8")
    s = Settings(tmp_path / "settings.json")
    assert s.get("playback.volume") == 30
    assert s.get("playback.seek_short") == DEFAULTS["playback"]["seek_short"]


def test_broken_file_is_set_aside(tmp_path):
    (tmp_path / "settings.json").write_text("{ not json", "utf-8")
    s = Settings(tmp_path / "settings.json")
    assert s.get("playback.volume") == 100
    assert (tmp_path / "settings.broken.json").exists()


def test_default_shortcuts_have_no_conflicts():
    assert shortcuts.conflicts(shortcuts.DEFAULTS) == {}


def test_vlc_like_defaults():
    d = shortcuts.DEFAULTS
    assert "Space" in d["play-pause"] and "F" in d["fullscreen"]
    assert d["seek-fwd"] == ["Right"] and "Up" in d["volume-up"]


def test_overrides_replace_and_detect_conflicts():
    m = shortcuts.effective({"fullscreen": ["Ctrl+Return"], "bogus": ["X"], "mute": "bad"})
    assert m["fullscreen"] == ["Ctrl+Return"] and "bogus" not in m
    assert m["mute"] == shortcuts.DEFAULTS["mute"]          # invalid override ignored
    clash = shortcuts.effective({"stop": ["Space"]})
    assert "space" in shortcuts.conflicts(clash)


@pytest.mark.parametrize("qt,mpv", [
    ("Space", "SPACE"), ("F", "f"), ("Shift+E", "E"), ("Ctrl+O", "Ctrl+o"),
    ("Ctrl+Shift+S", "Ctrl+S"), ("Alt+=", "Alt+="), ("Alt+-", "Alt+-"), (",", ","),
    ("[", "["), ("Shift+Right", "Shift+RIGHT"), ("Escape", "ESC"), ("F11", "F11"),
    ("Toggle Media Play/Pause", "PLAYPAUSE"), ("Ctrl++", "Ctrl++"), ("Ctrl+K, Ctrl+C", None),
])
def test_mpv_key_names(qt, mpv):
    assert shortcuts.mpv_key(qt) == mpv


def test_every_default_converts():
    for action, seqs in shortcuts.DEFAULTS.items():
        for s in seqs:
            assert shortcuts.mpv_key(s), (action, s)
