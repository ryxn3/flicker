import pytest

from flicker.tools.errors import friendly_error, is_hw_failure
from flicker.tools.formats import AUDIO, IMAGE, VIDEO, detect_kind, get_target, targets_for
from flicker.tools.naming import output_path, parse_size


@pytest.mark.parametrize("name,kind", [
    ("movie.MKV", VIDEO), ("clip.mp4", VIDEO), ("song.flac", AUDIO), ("a.Opus", AUDIO),
    ("photo.JPEG", IMAGE), ("pic.heic", IMAGE), ("notes.txt", None), ("noext", None),
])
def test_detect_kind(name, kind):
    assert detect_kind(name) == kind


def test_aliases_and_gif_context():
    assert get_target("jpeg").key == "jpg"
    assert get_target(".AAC").key == "m4a"
    assert get_target("gif", VIDEO).kind == "gif"       # animated GIF from video
    assert get_target("gif", IMAGE).kind == IMAGE       # plain image conversion
    with pytest.raises(ValueError):
        get_target("doc")


def test_targets_for_kinds():
    video = {t.key for t in targets_for(VIDEO)}
    assert {"mp4", "mkv", "gif", "mp3"} <= video and "png" not in video
    audio = {t.key for t in targets_for(AUDIO)}
    assert "mp4" not in audio and "flac" in audio
    assert "ico" in {t.key for t in targets_for(IMAGE)}


def test_output_path_never_overwrites(tmp_path):
    src = tmp_path / "video.mp4"
    src.touch()
    first = output_path(src, ".mov")
    assert first.name == "video (converted).mov"
    first.touch()
    assert output_path(src, ".mov").name == "video (converted 2).mov"
    assert output_path(src, ".mov", suffix="").name == "video.mov"
    assert output_path(src, ".mp4", suffix="").name == "video (2).mp4"


@pytest.mark.parametrize("text,expected", [
    ("25MB", 25_000_000), ("8 mb", 8_000_000), ("1.5GB", 1_500_000_000),
    ("700k", 700_000), ("1234", 1234),
])
def test_parse_size(text, expected):
    assert parse_size(text) == expected


@pytest.mark.parametrize("bad", ["", "abc", "-5MB", "0"])
def test_parse_size_rejects(bad):
    with pytest.raises(ValueError):
        parse_size(bad)


def test_friendly_errors():
    assert "damaged" in friendly_error("x: Invalid data found when processing input")
    assert "disk is full" in friendly_error("av_interleaved_write_frame(): No space left on device")
    assert is_hw_failure("[h264_nvenc @ 0x1] OpenEncodeSessionEx failed: no capable devices")
    assert "Details" in friendly_error("something unexpected")
