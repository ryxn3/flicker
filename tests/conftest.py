import os
import subprocess

import pytest

from flicker.tools.probe import MediaInfo, Stream


def make_info(*streams: Stream, duration: float = 60.0, size: int = 50_000_000,
              path: str = "in.mkv") -> MediaInfo:
    return MediaInfo(path=path, duration=duration, size=size, streams=list(streams))


def v(codec="h264", index=0, height=1080, **kw) -> Stream:
    return Stream(index=index, type="video", codec=codec, width=height * 16 // 9,
                  height=height, fps=30, **kw)


def a(codec="aac", index=1, channels=2, sample_rate=48000, **kw) -> Stream:
    return Stream(index=index, type="audio", codec=codec, channels=channels,
                  sample_rate=sample_rate, **kw)


def s(codec="subrip", index=2) -> Stream:
    return Stream(index=index, type="subtitle", codec=codec)


@pytest.fixture(autouse=True)
def isolated_config(tmp_path, monkeypatch):
    """Keep tests from touching the real %APPDATA%/Flicker."""
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


def _ffmpeg_or_skip() -> str:
    from flicker.tools import ffbin
    try:
        return ffbin.ffmpeg()
    except FileNotFoundError:
        pytest.skip("FFmpeg not installed (run scripts/setup_deps.py)")


@pytest.fixture(scope="session")
def media_dir(tmp_path_factory):
    """Small generated test files: an H.264/AAC MP4 with chapters-free metadata, and a FLAC."""
    ff = _ffmpeg_or_skip()
    d = tmp_path_factory.mktemp("media")
    run = lambda *args: subprocess.run([ff, "-v", "error", "-y", *args], check=True)
    run("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30", "-f", "lavfi",
        "-i", "sine=frequency=440:sample_rate=48000", "-t", "6", "-c:v", "libx264",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-metadata", "title=Test Clip",
        str(d / "clip.mp4"))
    run("-f", "lavfi", "-i", "sine=frequency=330:sample_rate=44100", "-t", "4",
        "-metadata", "artist=Tester", "-c:a", "flac", str(d / "tone.flac"))
    return d


requires_ffmpeg = pytest.mark.skipif(
    os.environ.get("FLICKER_SKIP_FFMPEG") == "1", reason="FFmpeg tests disabled")
