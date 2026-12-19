"""Optional player extras: updates, subtitle sync maths, clips, casting."""
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import pytest

from flicker import cast, updates
from flicker.settings import DEFAULTS
from flicker.tools import clip, subtitles as S

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "test.mp4"


# --------------------------------------------------------------------------- settings
def test_every_extra_is_off_by_default():
    ex = DEFAULTS["extras"]
    for key in ("live_upscale", "ai_subtitles", "auto_update", "smooth_motion",
                "resume_prompt"):
        assert ex[key] is False, key


# --------------------------------------------------------------------------- updates
@pytest.mark.parametrize("new,old,expect", [
    ("0.2.0", "0.1.0", True), ("v0.1.1", "0.1.0", True), ("0.1.0", "0.1.0", False),
    ("0.1", "0.1.0", False), ("0.10.0", "0.9.9", True), ("1.0.0-beta", "0.9", True),
    ("0.0.9", "0.1.0", False)])
def test_version_compare(new, old, expect):
    assert updates.is_newer(new, old) is expect


def test_release_picks_the_installer_and_digest():
    data = {"tag_name": "v0.2.0", "html_url": "https://github.com/ryxn3/flicker/releases/v0.2.0",
            "assets": [
                {"name": "Flicker-web-setup.exe", "size": 1,
                 "browser_download_url": "https://github.com/ryxn3/flicker/releases/download/v0.2.0/Flicker-web-setup.exe"},
                {"name": "Flicker-0.2.0-setup.exe", "size": 123, "digest": "sha256:ABC",
                 "browser_download_url": "https://github.com/ryxn3/flicker/releases/download/v0.2.0/Flicker-0.2.0-setup.exe"}]}
    rel = updates.release_from_json(data)
    assert rel.version == "0.2.0" and rel.installer_name == "Flicker-0.2.0-setup.exe"
    assert rel.size == 123 and rel.sha256 == "abc"


def test_release_ignores_downloads_from_elsewhere():
    data = {"tag_name": "v9", "assets": [{"name": "Flicker-9-setup.exe",
                                          "browser_download_url": "https://evil.example/x.exe"}]}
    assert updates.release_from_json(data).installer_url == ""


def test_skipped_version_is_not_offered(monkeypatch):
    rel = updates.Release("0.2.0", "", "")
    monkeypatch.setattr(updates, "latest", lambda timeout=10: rel)
    assert updates.check("0.1.0", skip="0.2.0") is None
    assert updates.check("0.1.0") is rel
    assert updates.check("0.2.0") is None


# --------------------------------------------------------------------------- subtitles
SRT = """1
00:00:01,000 --> 00:00:02,500
Hello

2
00:01:00,250 --> 00:01:03,000
<i>World</i>
"""


def test_retime_keeps_text_and_shifts_times():
    out = S.retime(SRT, 1.5)
    assert "00:00:02,500 --> 00:00:04,000" in out and "<i>World</i>" in out
    assert "00:01:01,750 --> 00:01:04,500" in out
    assert S.retime(SRT, -5).startswith("1\n00:00:00,000 --> 00:00:00,000")   # clamped at 0


def test_retime_ass_and_vtt():
    ass = "Dialogue: 0,0:00:01.00,0:00:02.50,Default,,0,0,0,,Hi\n"
    assert S.retime(ass, 1) == "Dialogue: 0,0:00:02.00,0:00:03.50,Default,,0,0,0,,Hi\n"
    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHi\n"
    assert "00:00:03.000 --> 00:00:04.000" in S.retime(vtt, 2)
    assert S.cues(vtt) == [(1.0, 2.0)]


def _synthetic(shift: float, scale: float = 1.0):
    rng = np.random.default_rng(3)
    t, cs = 2.0, []
    while t < 300:
        d = rng.uniform(1, 4)
        cs.append((t, t + d))
        t += d + rng.uniform(0.5, 5)
    n = int(310 / S.FRAME)
    speech = S._cue_signal(cs, n, 1.0)
    noisy = np.clip(speech + (rng.random(n) < 0.03), 0, 1)        # a little noise
    moved = [((a - shift) / scale, (b - shift) / scale) for a, b in cs]
    return noisy, moved


@pytest.mark.parametrize("shift,scale", [(0, 1), (3.7, 1), (-12.4, 1), (2.0, 25 / 23.976),
                                         (-1.0, 23.976 / 25)])
def test_alignment_finds_the_shift(shift, scale):
    speech, moved = _synthetic(shift, scale)
    off, sc, score = S.best_alignment(speech, moved)
    assert sc == pytest.approx(scale, rel=1e-4)
    assert off == pytest.approx(shift, abs=0.05)
    assert score > 0.5


def test_subtitle_names():
    assert S.subtitle_path("C:/v/Movie.mkv", "de", False).name == "Movie.de.srt"
    assert S.subtitle_path("C:/v/Movie.mkv", "auto", False).name == "Movie.ai.srt"
    assert S.subtitle_path("C:/v/Movie.mkv", "de", True).name == "Movie.en.srt"


# --------------------------------------------------------------------------- clips
def test_clip_arguments():
    args = clip.clip_args("in.mp4", 2, 5, "out.webp", "webp", 480, 15)
    assert "libwebp_anim" in args and args[args.index("-t") + 1] == "3.000"
    gif = clip.clip_args("in.mp4", 0, 1, "out.gif", "gif", 0, 10)
    assert "paletteuse" in " ".join(gif)
    with pytest.raises(clip.ClipError):
        clip.clip_args("in.mp4", 5, 2, "x.gif")


@pytest.mark.skipif(not SAMPLE.is_file(), reason="no sample video")
@pytest.mark.parametrize("fmt", ["gif", "webp"])
def test_make_clip(tmp_path, fmt):
    out = clip.make_clip(str(SAMPLE), 1, 2.5, str(tmp_path / f"c.{fmt}"), fmt, 320, 10)
    assert out.stat().st_size > 1000


# --------------------------------------------------------------------------- casting
def test_file_server_ranges(tmp_path):
    f = tmp_path / "v.mp4"
    f.write_bytes(bytes(range(256)) * 40)
    srv = cast.FileServer(str(f), host="127.0.0.1")
    try:
        url = srv.url("127.0.0.1")
        with urllib.request.urlopen(url) as r:
            assert r.read() == f.read_bytes() and r.headers["Content-Type"] == "video/mp4"
        req = urllib.request.Request(url, headers={"Range": "bytes=10-19"})
        with urllib.request.urlopen(req) as r:
            assert r.status == 206 and r.read() == f.read_bytes()[10:20]
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(url.rsplit("/", 2)[0] + "/guess/v.mp4")
    finally:
        srv.stop()


DESC = b"""<?xml version="1.0"?>
<root xmlns="urn:schemas-upnp-org:device-1-0"><device><friendlyName>Living room TV</friendlyName>
<serviceList><service><serviceType>urn:schemas-upnp-org:service:AVTransport:1</serviceType>
<controlURL>/upnp/control/AVTransport1</controlURL></service></serviceList></device></root>"""


def test_parse_description():
    d = cast.parse_description(DESC, "http://192.168.1.50:9197/dmr")
    assert d.name == "Living room TV" and d.kind == "dlna"
    assert d.control_url == "http://192.168.1.50:9197/upnp/control/AVTransport1"


def test_dlna_session_sends_the_right_commands(tmp_path):
    calls = []

    class TV(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"])).decode()
            calls.append((self.headers["SOAPAction"].split("#")[1].strip('"'), body))
            reply = b"<RelTime>0:01:05</RelTime>"
            self.send_response(200)
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

    tv = ThreadingHTTPServer(("127.0.0.1", 0), TV)
    threading.Thread(target=tv.serve_forever, daemon=True).start()
    f = tmp_path / "Movie & Co.mp4"
    f.write_bytes(b"x" * 1000)
    dev = cast.Device("TV", "dlna", "127.0.0.1",
                      f"http://127.0.0.1:{tv.server_address[1]}/ctrl")
    s = cast.CastSession(dev, str(f))
    try:
        s.start()
        s.pause()
        s.seek(65)
        assert s.position() == 65
    finally:
        s.stop()
        tv.shutdown()
    names = [c[0] for c in calls]
    assert names == ["SetAVTransportURI", "Play", "Pause", "Seek", "GetPositionInfo", "Stop"]
    assert "Movie%20%26%20Co.mp4" in calls[0][1] and "&lt;DIDL-Lite" in calls[0][1]
    assert "<Target>0:01:05</Target>" in calls[3][1]
