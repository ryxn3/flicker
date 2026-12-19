"""Remux-vs-re-encode decisions and target-size maths (no FFmpeg needed)."""
import pytest

from conftest import a, make_info, s, v
from flicker.tools.encoders import EncoderCaps
from flicker.tools.errors import ToolError
from flicker.tools.formats import get_target
from flicker.tools.plan import (ConvertOptions, build_compress, build_convert, build_gif,
                                build_strip_metadata, height_for_bitrate, min_size_bytes,
                                target_bitrates)
from flicker.tools.probe import Stream, parse_probe

SW = EncoderCaps()
NV = EncoderCaps(hw={"h264": "h264_nvenc", "hevc": "hevc_nvenc"})


def args_of(plan):
    return plan.passes[0]


def codec_for(args, spec):
    return args[args.index(spec) + 1]


def test_mp4_to_mov_is_remux():
    plan = build_convert(make_info(v(), a()), get_target("mov"), ConvertOptions(), SW)
    args = args_of(plan)
    assert plan.remuxed
    assert codec_for(args, "-c:v:0") == "copy" and codec_for(args, "-c:a:0") == "copy"
    assert args[-1] == "{out}" and codec_for(args, "-f") == "mov"


def test_mkv_to_mp4_copies_video_reencodes_dts_and_converts_text_subs():
    info = make_info(v(), a("dts"), s("ass", 2), s("hdmv_pgs_subtitle", 3))
    plan = build_convert(info, get_target("mp4"), ConvertOptions(), SW)
    args = args_of(plan)
    assert not plan.remuxed
    assert codec_for(args, "-c:v:0") == "copy"
    assert codec_for(args, "-c:a:0") == "aac"
    assert codec_for(args, "-c:s:0") == "mov_text"
    assert "0:3" not in args                      # PGS bitmap subs can't go into MP4
    assert any("subtitle" in n for n in plan.notes)


def test_webm_needs_vp9_and_opus():
    plan = build_convert(make_info(v(), a()), get_target("webm"), ConvertOptions(), NV)
    args = args_of(plan)
    assert codec_for(args, "-c:v:0") == "libvpx-vp9"
    assert codec_for(args, "-c:a:0") == "libopus"
    assert plan.hw_encoder is None


def test_hardware_encoder_used_and_can_be_disabled():
    info = make_info(v("vp9"), a())
    plan = build_convert(info, get_target("mp4", "video"), ConvertOptions(height=720), NV)
    assert plan.hw_encoder == "h264_nvenc"
    args = args_of(plan)
    assert codec_for(args, "-c:v:0") == "h264_nvenc"
    assert codec_for(args, "-filter:v:0") == "scale=-2:720"
    sw = build_convert(info, get_target("mp4"), ConvertOptions(height=720, hw=False), NV)
    assert codec_for(args_of(sw), "-c:v:0") == "libx264"


def test_never_upscales():
    plan = build_convert(make_info(v(height=480), a()), get_target("mp4"),
                         ConvertOptions(height=1080), SW)
    assert "-filter:v:0" not in args_of(plan)


def test_advanced_crf_forces_reencode():
    plan = build_convert(make_info(v(), a()), get_target("mp4"), ConvertOptions(crf=20), SW)
    args = args_of(plan)
    assert codec_for(args, "-c:v:0") == "libx264" and codec_for(args, "-crf") == "20"
    assert codec_for(args, "-c:a:0") == "copy"     # audio untouched


def test_mkv_keeps_everything():
    info = make_info(v("hevc"), a("truehd"), a("ac3", 2), s("hdmv_pgs_subtitle", 3),
                     Stream(index=4, type="attachment", codec="ttf"))
    plan = build_convert(info, get_target("mkv"), ConvertOptions(), SW)
    args = args_of(plan)
    assert plan.remuxed
    assert all(f"0:{i}" in args for i in range(5))


def test_extract_audio_from_video():
    plan = build_convert(make_info(v(), a("aac"), a("ac3", 2)), get_target("mp3"),
                         ConvertOptions(quality="best"), SW)
    args = args_of(plan)
    assert "0:0" not in args                      # no video
    assert codec_for(args, "-c:a:0") == "libmp3lame" and codec_for(args, "-q:a:0") == "0"
    assert plan.notes[0].startswith("Extracted")


def test_audio_cover_art_is_kept():
    cover = Stream(index=1, type="video", codec="mjpeg", is_cover=True)
    info = make_info(a("flac", 0, sample_rate=96000, sample_fmt="s32"), cover)
    mp3 = args_of(build_convert(info, get_target("mp3"), ConvertOptions(), SW))
    assert "attached_pic" in mp3 and codec_for(mp3, "-ar:a:0") == "48000"
    wav = args_of(build_convert(info, get_target("wav"), ConvertOptions(), SW))
    assert codec_for(wav, "-c:a:0") == "pcm_s24le"     # keeps 24-bit depth
    assert "attached_pic" not in wav                   # WAV can't hold cover art


def test_opus_resamples_44k():
    info = make_info(a("flac", 0, sample_rate=44100))
    args = args_of(build_convert(info, get_target("opus"), ConvertOptions(), SW))
    assert codec_for(args, "-ar:a:0") == "48000"


def test_wrong_kind_raises():
    with pytest.raises(ToolError):
        build_convert(make_info(a()), get_target("mp4"), ConvertOptions(), SW)
    with pytest.raises(ToolError):
        build_convert(make_info(v()), get_target("mp3"), ConvertOptions(), SW)


def test_gif_uses_palette():
    plan = build_gif(make_info(v(), a()), ConvertOptions())
    fc = codec_for(args_of(plan), "-filter_complex")
    assert "palettegen" in fc and "paletteuse" in fc and plan.ext == ".gif"


# ----------------------------------------------------------------- target size
def test_target_bitrates_fit_the_budget():
    duration = 120
    video, audio = target_bitrates(25_000_000, duration, has_audio=True)
    total_bytes = (video + audio) * 1000 / 8 * duration
    assert total_bytes <= 25_000_000 * 0.98
    assert total_bytes >= 25_000_000 * 0.9         # don't waste the budget
    assert audio == 128


def test_target_bitrates_small_budget_shrinks_audio():
    video, audio = target_bitrates(8_000_000, 300, has_audio=True)
    assert audio < 128 and video >= 50


def test_target_too_small():
    with pytest.raises(ToolError) as e:
        target_bitrates(1_000_000, 600, has_audio=True)
    assert "at least" in str(e.value)
    assert min_size_bytes(600, True) > 1_000_000


def test_height_for_bitrate():
    assert height_for_bitrate(5000, 1080) is None
    assert height_for_bitrate(1000, 2160) == 720
    assert height_for_bitrate(300, 1080) == 360
    assert height_for_bitrate(300, 360) is None


def test_compress_two_pass_and_skip():
    plan = build_compress(make_info(v(), a(), duration=100, size=90_000_000), 25_000_000)
    assert len(plan.passes) == 2
    assert "-pass:v" in plan.passes[0] and codec_for(plan.passes[1], "-pass:v") == "2"
    assert plan.passes[0][-1] in ("NUL", "/dev/null")
    small = build_compress(make_info(v(), a(), size=1_000_000), 25_000_000)
    assert small.skip_reason


def test_strip_metadata_drops_cover():
    cover = Stream(index=2, type="video", codec="png", is_cover=True)
    args = args_of(build_strip_metadata(make_info(v(), a(), cover, path="x.mp4")))
    assert "0:2" not in args and codec_for(args, "-map_metadata") == "-1"


# ----------------------------------------------------------------- probe parsing
def test_parse_probe():
    data = {
        "format": {"format_name": "mov,mp4", "duration": "12.5", "size": "1000",
                   "bit_rate": "640", "tags": {"TITLE": "Hello"}},
        "streams": [
            {"index": 0, "codec_type": "video", "codec_name": "h264", "width": 1920,
             "height": 1080, "avg_frame_rate": "30000/1001", "pix_fmt": "yuv420p"},
            {"index": 1, "codec_type": "audio", "codec_name": "aac", "channels": 6,
             "sample_rate": "48000", "tags": {"language": "eng"}},
            {"index": 2, "codec_type": "video", "codec_name": "mjpeg",
             "disposition": {"attached_pic": 1}},
        ],
        "chapters": [{}, {}],
    }
    info = parse_probe("x.mp4", data)
    assert info.duration == 12.5 and info.tags["title"] == "Hello" and info.chapters == 2
    assert abs(info.video[0].fps - 29.97) < 0.01
    assert info.audio[0].language == "eng" and info.audio[0].channels == 6
    assert len(info.video) == 1 and len(info.covers) == 1 and info.kind == "video"
