"""Turn "convert this file to X" into concrete FFmpeg arguments.

Everything here is pure (MediaInfo in, argument lists out), so the remux-vs-re-encode
logic and the target-size maths are unit tested without running FFmpeg.

Argument lists contain two placeholders that the job runner substitutes:
``{out}`` (a temporary output path next to the final one) and ``{passlog}``.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from flicker.tools.encoders import AUDIO as AUDIO_ENCODERS
from flicker.tools.encoders import EncoderCaps
from flicker.tools.errors import ToolError
from flicker.tools.formats import AUDIO, IMAGE, VIDEO, Target, can_copy
from flicker.tools.probe import MediaInfo, Stream

OUT, PASSLOG = "{out}", "{passlog}"
NULL_OUT = "NUL" if os.name == "nt" else "/dev/null"

QUALITIES = ("smallest", "balanced", "best")
TEXT_SUBS = {"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text"}

# Per-encoder quality arguments for (smallest, balanced, best).
_VIDEO_Q: dict[str, tuple[list[str], list[str], list[str]]] = {
    "libx264": (["-crf", "28"], ["-crf", "23"], ["-crf", "18"]),
    "libx265": (["-crf", "30"], ["-crf", "26"], ["-crf", "21"]),
    "libsvtav1": (["-crf", "40"], ["-crf", "32"], ["-crf", "26"]),
    "libvpx-vp9": (["-crf", "40", "-b:v", "0"], ["-crf", "33", "-b:v", "0"],
                   ["-crf", "28", "-b:v", "0"]),
    "libvpx": (["-crf", "30", "-b:v", "1M"], ["-crf", "20", "-b:v", "2M"],
               ["-crf", "10", "-b:v", "4M"]),
    "mpeg4": (["-q:v", "8"], ["-q:v", "4"], ["-q:v", "2"]),
    "wmv2": (["-q:v", "8"], ["-q:v", "4"], ["-q:v", "2"]),
    "mjpeg": (["-q:v", "8"], ["-q:v", "4"], ["-q:v", "2"]),
    "prores_ks": (["-profile:v", "0"], ["-profile:v", "2"], ["-profile:v", "3"]),
}
_HW_Q = {  # constant-quality modes of each hardware family
    "nvenc": lambda q: ["-rc", "vbr", "-cq", str(q), "-b:v", "0", "-preset", "p5"],
    "qsv": lambda q: ["-global_quality", str(q), "-preset", "medium"],
    "amf": lambda q: ["-rc", "cqp", "-qp_i", str(q), "-qp_p", str(q), "-qp_b", str(q),
                      "-quality", "balanced"],
    "videotoolbox": lambda q: ["-q:v", str(q)],
}
_HW_Q_VALUES = {"nvenc": (31, 25, 20), "qsv": (30, 24, 19), "amf": (30, 24, 19),
                "videotoolbox": (45, 60, 75)}
_SPEED = {"libx264": ["-preset", "medium"], "libx265": ["-preset", "medium"],
          "libsvtav1": ["-preset", "8"],
          "libvpx-vp9": ["-row-mt", "1", "-deadline", "good", "-cpu-used", "4"]}

_AUDIO_Q: dict[str, tuple[list[str], list[str], list[str]]] = {
    "aac": (["-b:a", "128k"], ["-b:a", "192k"], ["-b:a", "256k"]),
    "libmp3lame": (["-q:a", "5"], ["-q:a", "2"], ["-q:a", "0"]),
    "libopus": (["-b:a", "96k"], ["-b:a", "128k"], ["-b:a", "160k"]),
    "libvorbis": (["-q:a", "3"], ["-q:a", "5"], ["-q:a", "7"]),
    "wmav2": (["-b:a", "128k"], ["-b:a", "192k"], ["-b:a", "256k"]),
    "ac3": (["-b:a", "256k"], ["-b:a", "384k"], ["-b:a", "448k"]),
}
_OPUS_RATES = {48000, 24000, 16000, 12000, 8000}


@dataclass
class ConvertOptions:
    quality: str = "balanced"           # smallest | balanced | best
    crf: int | None = None              # advanced: overrides quality (forces re-encode)
    video_bitrate: str | None = None    # advanced, e.g. "4M" (forces re-encode)
    audio_bitrate: str | None = None    # e.g. "192k"
    height: int | None = None           # downscale to this height (never upscales)
    fps: float | None = None
    sample_rate: int | None = None
    video_codec: str | None = None      # override target default ("hevc", "av1", ...)
    audio_codec: str | None = None
    force_reencode: bool = False
    hw: bool = True                     # allow hardware encoders
    image_quality: int | None = None    # 1-100 for lossy image formats
    out_dir: str | None = None
    replace: bool = False               # move original to Recycle Bin
    extra_vf: str | None = None         # internal: extra video filter (forces re-encode)
    extra_af: str | None = None         # internal: extra audio filter (forces re-encode)

    def q(self) -> int:
        if self.quality not in QUALITIES:
            raise ToolError(f"Quality must be one of: {', '.join(QUALITIES)}.")
        return QUALITIES.index(self.quality)

    def forces_video_encode(self) -> bool:
        return bool(self.force_reencode or self.crf is not None or self.video_bitrate
                    or self.height or self.fps or self.video_codec or self.extra_vf)

    def forces_audio_encode(self) -> bool:
        return bool(self.force_reencode or self.audio_bitrate or self.sample_rate
                    or self.audio_codec or self.extra_af)


@dataclass
class Plan:
    # ffmpeg args per pass (without global flags). A pass may instead be a function
    # ``f(previous_pass_stderr) -> args`` when it depends on what the previous pass
    # measured (e.g. two-pass loudness normalization).
    passes: list
    ext: str                            # output extension
    remuxed: bool = False               # True when no audio/video was re-encoded
    hw_encoder: str | None = None       # hardware encoder used (to retry in software)
    notes: list[str] = field(default_factory=list)
    suffix: str = "converted"           # "name (suffix).ext"
    output_is_dir: bool = False
    skip_reason: str = ""               # non-empty: nothing to do (e.g. already small)
    files: dict[str, str] = field(default_factory=dict)  # helper files to write first
    duration: float = 0.0               # seconds of media processed (for progress)


# --------------------------------------------------------------------------- helpers
def _hw_family(encoder: str) -> str | None:
    for fam in _HW_Q:
        if encoder.endswith("_" + fam):
            return fam
    return None


def video_quality_args(encoder: str, opts: ConvertOptions) -> list[str]:
    if opts.video_bitrate:
        return ["-b:v", opts.video_bitrate]
    fam = _hw_family(encoder)
    if fam:
        q = _HW_Q_VALUES[fam][opts.q()] if opts.crf is None else opts.crf
        return _HW_Q[fam](q)
    if opts.crf is not None and encoder in ("libx264", "libx265", "libsvtav1", "libvpx-vp9"):
        extra = ["-b:v", "0"] if encoder == "libvpx-vp9" else []
        return ["-crf", str(opts.crf), *extra]
    return list(_VIDEO_Q.get(encoder, ([], [], []))[opts.q()])


def _video_filters(s: Stream, opts: ConvertOptions) -> list[str]:
    vf = []
    if opts.extra_vf:
        vf.append(opts.extra_vf)
    if opts.height and s.height and opts.height < s.height:
        vf.append(f"scale=-2:{opts.height}")
    if opts.fps:
        vf.append(f"fps={opts.fps:g}")
    return vf


def _pix_fmt(encoder: str) -> list[str]:
    # 8-bit 4:2:0 plays everywhere; 10-bit/4:4:4 sources would otherwise fail on many
    # hardware encoders or produce files phones/browsers can't play.
    if encoder.endswith("_qsv"):
        return ["-pix_fmt", "nv12"]
    if encoder in ("libx264", "h264_nvenc", "h264_amf", "libx265", "hevc_nvenc", "hevc_amf",
                   "libvpx-vp9", "libvpx", "libsvtav1", "mpeg4", "wmv2", "h264_videotoolbox"):
        return ["-pix_fmt", "yuv420p"]
    return []


def _audio_codec_for(target: Target, opts: ConvertOptions, s: Stream) -> str:
    codec = opts.audio_codec or target.audio_codec
    hi_res = s.sample_fmt in ("s32", "s32p")
    if codec == "pcm_s16le" and hi_res:
        codec = "pcm_s24le"
    if codec == "pcm_s16be" and hi_res:
        codec = "pcm_s24be"
    return codec


def _audio_encode_args(i: int, codec: str, s: Stream, opts: ConvertOptions) -> list[str]:
    enc = AUDIO_ENCODERS.get(codec)
    if not enc:
        raise ToolError(f"Flicker can't encode audio as '{codec}'.")
    args = [f"-c:a:{i}", enc]
    if opts.audio_bitrate and enc not in ("flac", "alac") and not enc.startswith("pcm"):
        args += [f"-b:a:{i}", opts.audio_bitrate]
    else:
        args += [a.replace("-b:a", f"-b:a:{i}").replace("-q:a", f"-q:a:{i}")
                 for a in _AUDIO_Q.get(enc, ([], [], []))[opts.q()]]
    rate = opts.sample_rate
    if enc == "libopus" and (rate or s.sample_rate) not in _OPUS_RATES:
        rate = 48000
    if enc in ("libmp3lame", "wmav2") and (rate or s.sample_rate) > 48000:
        rate = 48000
    if opts.extra_af:
        args += [f"-filter:a:{i}", opts.extra_af]
        # loudnorm etc. resample to 192 kHz internally; keep the source rate.
        rate = rate or s.sample_rate or 48000
        if enc == "libopus" and rate not in _OPUS_RATES:
            rate = 48000
        if enc in ("libmp3lame", "wmav2"):
            rate = min(rate, 48000)
    if rate:
        args += [f"-ar:a:{i}", str(rate)]
    if enc in ("libmp3lame", "wmav2") and s.channels > 2:
        args += [f"-ac:a:{i}", "2"]  # these codecs are stereo-only
    return args


# --------------------------------------------------------------------------- convert
def build_convert(info: MediaInfo, target: Target, opts: ConvertOptions,
                  caps: EncoderCaps) -> Plan:
    if target.kind == IMAGE:
        raise ToolError("Image targets are handled by the image converter.")
    if target.kind == "gif":
        return build_gif(info, opts)
    if target.kind == VIDEO and not info.video:
        raise ToolError(f"This file has no video, so it can't become {target.label}. "
                        "Try an audio format instead.")
    if target.kind == AUDIO and not info.audio:
        raise ToolError("This file has no audio track to convert.")

    args = ["-i", info.path]
    codec_args: list[str] = []
    notes: list[str] = []
    out_v = out_a = out_s = 0     # per-type output stream counters
    reencoded = False
    hw_used = None
    single_audio = target.key in ("avi", "flv", "wmv") or target.kind == AUDIO

    # ---- video
    if target.kind == VIDEO:
        video_streams = info.video if target.key == "mkv" else info.video[:1]
        for s in video_streams:
            args += ["-map", f"0:{s.index}"]
            if can_copy(target.video_copy, s.codec) and not opts.forces_video_encode():
                codec_args += [f"-c:v:{out_v}", "copy"]
            else:
                codec = opts.video_codec or target.video_codec
                enc = caps.video_encoder(codec, opts.hw)
                if _hw_family(enc):
                    hw_used = enc
                codec_args += [f"-c:v:{out_v}", enc, *_SPEED.get(enc, []),
                               *video_quality_args(enc, opts), *_pix_fmt(enc)]
                vf = _video_filters(s, opts)
                if vf:
                    codec_args += [f"-filter:v:{out_v}", ",".join(vf)]
                reencoded = True
            out_v += 1

    # ---- audio
    for s in (info.audio[:1] if single_audio else info.audio):
        args += ["-map", f"0:{s.index}"]
        if can_copy(target.audio_copy, s.codec) and not opts.forces_audio_encode():
            codec_args += [f"-c:a:{out_a}", "copy"]
        else:
            codec = _audio_codec_for(target, opts, s)
            codec_args += _audio_encode_args(out_a, codec, s, opts)
            reencoded = True
        out_a += 1
    if len(info.audio) > 1 and single_audio:
        notes.append(f"{target.label} holds one audio track; kept the first of "
                     f"{len(info.audio)}.")

    # ---- subtitles (video targets only)
    subs = [s for s in info.streams if s.type == "subtitle"]
    if subs and target.kind == VIDEO:
        dropped = 0
        for s in subs:
            if target.subtitles == "copy":
                args += ["-map", f"0:{s.index}"]
                codec_args += [f"-c:s:{out_s}", "copy"]
            elif target.subtitles in ("mov_text", "webvtt") and s.codec in TEXT_SUBS:
                args += ["-map", f"0:{s.index}"]
                codec_args += [f"-c:s:{out_s}", target.subtitles]
            else:
                dropped += 1
                continue
            out_s += 1
        if dropped:
            notes.append(f"{dropped} subtitle track(s) can't be stored in {target.label} "
                         "and were left out.")

    # ---- cover art (album art / video thumbnail)
    if info.covers and target.cover_art:
        s = info.covers[0]
        if s.codec in ("mjpeg", "png"):
            args += ["-map", f"0:{s.index}"]
            codec_args += [f"-c:v:{out_v}", "copy", f"-disposition:v:{out_v}", "attached_pic"]
            out_v += 1

    # ---- fonts and other attachments (Matroska only)
    if target.key == "mkv":
        for s in info.streams:
            if s.type == "attachment":
                args += ["-map", f"0:{s.index}"]
        codec_args += ["-c:t", "copy"]

    args += codec_args
    args += ["-map_metadata", "0", "-map_chapters", "0" if target.chapters else "-1"]
    if target.muxer == "mp4":
        args += ["-movflags", "+faststart"]  # lets web players start before full download
    args += ["-f", target.muxer, OUT]

    if target.kind == AUDIO and info.video:
        notes.insert(0, "Extracted the audio track.")
    return Plan([args], target.ext, remuxed=not reencoded, hw_encoder=hw_used, notes=notes)


def build_gif(info: MediaInfo, opts: ConvertOptions) -> Plan:
    if not info.video:
        raise ToolError("This file has no video to turn into a GIF.")
    width, fps = ((480, 10), (640, 15), (960, 20))[opts.q()]
    fps = opts.fps or fps
    scale = f"scale=-2:{opts.height}" if opts.height else f"scale='min({width},iw)':-2"
    # Two-step palette: GIF only has 256 colours, so build an optimal palette per clip.
    vf = (f"[0:{info.video[0].index}]fps={fps:g},{scale}:flags=lanczos,split[a][b];"
          "[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=5[g]")
    args = ["-i", info.path, "-filter_complex", vf, "-map", "[g]", "-loop", "0",
            "-f", "gif", OUT]
    notes = []
    if info.duration > 30:
        notes.append("GIFs of long videos get very large; consider trimming first.")
    return Plan([args], ".gif", notes=notes)


# --------------------------------------------------------------------------- compress
AUDIO_LADDER = (128, 96, 64, 48, 32)
MIN_VIDEO_KBPS = 50
OVERHEAD = 0.97  # leave ~3% for container overhead and rate-control error


def target_bitrates(target_bytes: int, duration: float, has_audio: bool,
                    has_video: bool = True) -> tuple[int, int]:
    """Split a size budget into (video_kbps, audio_kbps) for a two-pass encode."""
    if duration <= 0:
        raise ToolError("The file's duration is unknown, so a target size can't be calculated.")
    total = target_bytes * 8 / duration / 1000 * OVERHEAD
    if not has_video:
        return 0, int(max(8, min(320, total)))
    audio = 0
    if has_audio:
        # Spend at most ~15% of the budget on audio, but never less than 32 kbps.
        audio = next((a for a in AUDIO_LADDER if a <= total * 0.15), AUDIO_LADDER[-1])
    video = total - audio
    if video < MIN_VIDEO_KBPS:
        need = min_size_bytes(duration, has_audio)
        raise ToolError(f"That size is too small for a {duration:.0f}-second video. "
                        f"It needs at least {need / 1e6:.1f} MB.")
    return int(video), int(audio)


def min_size_bytes(duration: float, has_audio: bool) -> int:
    kbps = MIN_VIDEO_KBPS + (AUDIO_LADDER[-1] if has_audio else 0)
    return int(kbps * 1000 / 8 * duration / OVERHEAD) + 1


def height_for_bitrate(video_kbps: int, src_height: int) -> int | None:
    """Lower the resolution when the bitrate is too small to look good at full size."""
    for min_kbps, h in ((1800, 1080), (900, 720), (450, 480), (0, 360)):
        if video_kbps >= min_kbps:
            return h if src_height > h else None
    return None


def build_compress(info: MediaInfo, target_bytes: int) -> Plan:
    if info.size and info.size <= target_bytes:
        return Plan([], "", skip_reason="Already smaller than the target size.")
    has_video, has_audio = bool(info.video), bool(info.audio)
    if not has_video:
        _, akbps = target_bitrates(target_bytes, info.duration, True, has_video=False)
        args = ["-i", info.path, "-map", f"0:{info.audio[0].index}", "-c:a", "aac",
                "-b:a", f"{akbps}k", "-map_metadata", "0", "-f", "ipod", OUT]
        return Plan([args], ".m4a", suffix="compressed")

    vkbps, akbps = target_bitrates(target_bytes, info.duration, has_audio)
    v = info.video[0]
    vf = []
    h = height_for_bitrate(vkbps, v.height)
    if h:
        vf = ["-vf", f"scale=-2:{h}"]
    common = ["-i", info.path, "-map", f"0:{v.index}", *vf, "-c:v", "libx264",
              "-preset", "medium", "-b:v", f"{vkbps}k", "-pix_fmt", "yuv420p",
              "-passlogfile", PASSLOG]
    pass1 = [*common, "-pass:v", "1", "-an", "-f", "null", NULL_OUT]
    pass2 = [*common, "-pass:v", "2"]  # ":v" - audio must not look for a pass log
    if has_audio:
        pass2 += ["-map", f"0:{info.audio[0].index}", "-c:a", "aac", "-b:a", f"{akbps}k"]
        if info.audio[0].channels > 2:
            pass2 += ["-ac", "2"]
    pass2 += ["-map_metadata", "0", "-movflags", "+faststart", "-f", "mp4", OUT]
    notes = [f"Video {vkbps} kbps" + (f", audio {akbps} kbps" if has_audio else "")
             + (f", scaled to {h}p" if h else "") + "."]
    return Plan([pass1, pass2], ".mp4", suffix="compressed", notes=notes)


# --------------------------------------------------------------------------- misc tools
def build_strip_metadata(info: MediaInfo) -> Plan:
    """Lossless copy without tags, chapters, cover art or encoder signatures."""
    args = ["-i", info.path]
    for s in info.streams:
        if s.type in ("video", "audio", "subtitle") and not s.is_cover:
            args += ["-map", f"0:{s.index}"]
    args += ["-c", "copy", "-map_metadata", "-1", "-map_chapters", "-1",
             "-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact"]
    for i in range(len([s for s in info.streams if s.type in ("video", "audio", "subtitle")
                        and not s.is_cover])):
        args += [f"-metadata:s:{i}", "title=", f"-metadata:s:{i}", "handler_name="]
    args.append(OUT)
    return Plan([args], Path(info.path).suffix.lower(), remuxed=True, suffix="clean")


def build_frames(info: MediaInfo, every_seconds: float = 1.0, fmt: str = "png") -> Plan:
    """Video -> image sequence in a new folder ``name (frames)``."""
    if not info.video:
        raise ToolError("This file has no video to take frames from.")
    pattern = os.path.join(OUT, f"frame_%05d.{fmt}")
    args = ["-i", info.path, "-map", f"0:{info.video[0].index}",
            "-vf", f"fps=1/{every_seconds:g}"]
    if fmt == "jpg":
        args += ["-q:v", "2"]
    args.append(pattern)
    return Plan([args], "", suffix="frames", output_is_dir=True)


def build_slideshow(images: list[str], seconds_each: float = 3.0, width: int = 1920,
                    height: int = 1080, fps: int = 30, caps: EncoderCaps | None = None) -> Plan:
    """Images -> H.264 MP4, each image fitted (letterboxed) into width x height."""
    if not images:
        raise ToolError("No images were given.")
    lines = ["ffconcat version 1.0"]
    for img in images:
        safe = Path(img).resolve().as_posix().replace("'", "'\\''")
        lines += [f"file '{safe}'", f"duration {seconds_each:g}"]
    lines.append(f"file '{Path(images[-1]).resolve().as_posix()}'")  # concat quirk: repeat last
    enc = caps.video_encoder("h264") if caps else "libx264"
    vf = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
          f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps={fps}")
    args = ["-f", "concat", "-safe", "0", "-i", "{list}", "-vf", vf, "-c:v", enc,
            *video_quality_args(enc, ConvertOptions()), *_pix_fmt(enc),
            "-movflags", "+faststart", "-f", "mp4", OUT]
    return Plan([args], ".mp4", suffix="slideshow",
                hw_encoder=enc if _hw_family(enc) else None,
                files={"{list}": "\n".join(lines) + "\n"})


# --------------------------------------------------------------------------- phase 4 tools
def same_format_target(info: MediaInfo) -> Target:
    """The target matching the file's own format (for trim/rotate/normalize)."""
    from flicker.tools.formats import ALIASES, TARGETS, get_target
    ext = Path(info.path).suffix.lower().lstrip(".")
    key = ALIASES.get(ext, ext)
    if key in TARGETS and TARGETS[key].kind in (VIDEO, AUDIO):
        if key == "m4a" and info.audio and info.audio[0].codec == "alac":
            key = "alac"
        return TARGETS[key]
    return get_target("mkv" if info.video else "m4a")


def _insert_input_options(plan: Plan, before_input: list[str], after_input: list[str]) -> Plan:
    args = plan.passes[0]
    i = args.index("-i")
    args[i:i] = before_input
    j = args.index("-i") + 2
    args[j:j] = after_input
    return plan


def build_trim(info: MediaInfo, start: float, end: float, precise: bool,
               caps: EncoderCaps) -> Plan:
    """Cut [start, end]. Lossless (stream copy, starts at the keyframe before ``start``)
    or precise (re-encodes, frame-accurate)."""
    end = min(end, info.duration) if info.duration else end
    if end - start < 0.05:
        raise ToolError("The end must be after the start.")
    target = same_format_target(info)
    opts = ConvertOptions(force_reencode=precise, quality="best")
    plan = build_convert(info, target, opts, caps)
    extra = ["-avoid_negative_ts", "make_zero"] if not precise else []
    _insert_input_options(plan, ["-ss", f"{start:.3f}"], ["-t", f"{end - start:.3f}", *extra])
    plan.suffix, plan.duration = "trimmed", end - start
    plan.notes = ["Lossless cut: the start snaps to the nearest keyframe before it."
                  if not precise else "Precise cut (re-encoded)."]
    return plan


_ROTATE_VF = {"rotate-right": "transpose=1", "rotate-left": "transpose=2",
              "rotate-180": "transpose=1,transpose=1", "flip-h": "hflip", "flip-v": "vflip"}
_ROTATE_DEG = {"rotate-right": -90, "rotate-left": 90, "rotate-180": 180}  # ffmpeg: CCW


def build_rotate(info: MediaInfo, op: str, caps: EncoderCaps) -> Plan:
    if op not in _ROTATE_VF:
        raise ToolError(f"Unknown rotation '{op}'.")
    if not info.video:
        raise ToolError("This file has no video to rotate.")
    target = same_format_target(info)
    if op in _ROTATE_DEG and target.key in ("mp4", "mov", "m4v"):
        # Lossless: only the display-rotation flag changes; every player honours it.
        angle = (info.video[0].rotation + _ROTATE_DEG[op]) % 360
        angle = angle - 360 if angle > 180 else angle
        plan = build_convert(info, target, ConvertOptions(), caps)
        _insert_input_options(plan, ["-display_rotation:v:0", str(angle)], [])
        plan.notes = ["Rotated losslessly (rotation flag)."]
    else:
        plan = build_convert(info, target, ConvertOptions(extra_vf=_ROTATE_VF[op],
                                                          quality="best"), caps)
        plan.notes = ["Re-encoded (this format can't store a rotation flag)."
                      if op in _ROTATE_DEG else "Re-encoded (flipping needs re-encoding)."]
    plan.suffix, plan.duration = "rotated", info.duration
    return plan


LOUDNORM = "loudnorm=I=-16:TP=-1.5:LRA=11"


def parse_loudnorm(stderr: str) -> dict:
    """Pull the JSON block loudnorm prints at the end of the measuring pass."""
    import json
    import re
    blocks = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", stderr, re.S)
    if not blocks:
        raise ToolError("Couldn't measure the loudness of this file.", stderr[-2000:])
    return json.loads(blocks[-1])


def build_normalize(info: MediaInfo, caps: EncoderCaps) -> Plan:
    """EBU R128 two-pass loudness normalization to -16 LUFS (streaming standard).
    Video is copied; only the audio is re-encoded."""
    if not info.audio:
        raise ToolError("This file has no audio to normalize.")
    target = same_format_target(info)
    measure = ["-i", info.path, "-map", f"0:{info.audio[0].index}", "-vn",
               "-af", LOUDNORM + ":print_format=json", "-f", "null", NULL_OUT]

    def second(prev_stderr: str) -> list[str]:
        m = parse_loudnorm(prev_stderr)
        af = (f"{LOUDNORM}:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
              f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:"
              f"offset={m['target_offset']}:linear=true")
        return build_convert(info, target, ConvertOptions(extra_af=af, quality="best"),
                             caps).passes[0]
    return Plan([measure, second], target.ext, suffix="normalized", duration=info.duration,
                notes=["Loudness normalized to -16 LUFS (EBU R128)."])


def _signature(info: MediaInfo) -> tuple:
    v = info.video[0] if info.video else None
    a = info.audio[0] if info.audio else None
    return (Path(info.path).suffix.lower(),
            (v.codec, v.width, v.height, v.pix_fmt) if v else None,
            (a.codec, a.sample_rate, a.channels) if a else None)


def build_merge(infos: list[MediaInfo], caps: EncoderCaps) -> Plan:
    """Join files in order. Lossless (concat demuxer) when they share format, codecs and
    resolution; otherwise re-encode everything to match the first file."""
    if len(infos) < 2:
        raise ToolError("Pick at least two files to merge.")
    total = sum(i.duration for i in infos)
    has_video = any(i.video for i in infos)
    if has_video and not all(i.video for i in infos):
        raise ToolError("Can't merge videos with audio-only files.")
    if len({_signature(i) for i in infos}) == 1:
        lines = ["ffconcat version 1.0"] + [
            "file '" + Path(i.path).resolve().as_posix().replace("'", "'\\''") + "'"
            for i in infos]
        args = ["-f", "concat", "-safe", "0", "-i", "{list}", "-map", "0:v?", "-map", "0:a?",
                "-c", "copy", OUT]
        return Plan([args], Path(infos[0].path).suffix.lower(), remuxed=True, suffix="merged",
                    duration=total, files={"{list}": "\n".join(lines) + "\n"},
                    notes=["Merged losslessly (no re-encoding)."])

    args: list[str] = []
    chains: list[str] = []
    labels: list[str] = []
    n_inputs = len(infos)
    for i in infos:
        args += ["-i", i.path]
    first = infos[0]
    if has_video:
        v0 = first.video[0]
        w, h = v0.width - v0.width % 2, v0.height - v0.height % 2
        fps = round(v0.fps or 30, 3)
        silent = 0
        for k, info in enumerate(infos):
            chains.append(f"[{k}:v:0]scale={w}:{h}:force_original_aspect_ratio=decrease,"
                          f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps},"
                          f"format=yuv420p[v{k}]")
            if info.audio:
                chains.append(f"[{k}:a:0]aresample=48000,aformat=channel_layouts=stereo[a{k}]")
                labels.append(f"[v{k}][a{k}]")
            else:  # silent filler so every segment has audio
                idx = n_inputs + silent
                args += ["-f", "lavfi", "-t", f"{info.duration:.3f}",
                         "-i", "anullsrc=r=48000:cl=stereo"]
                chains.append(f"[{idx}:a]anull[a{k}]")
                labels.append(f"[v{k}][a{k}]")
                silent += 1
        chains.append("".join(labels) + f"concat=n={len(infos)}:v=1:a=1[v][a]")
        enc = caps.video_encoder("h264")
        ext = Path(first.path).suffix.lower()
        ext = ext if ext in (".mp4", ".mkv", ".mov") else ".mp4"
        args += ["-filter_complex", ";".join(chains), "-map", "[v]", "-map", "[a]",
                 "-c:v", enc, *_SPEED.get(enc, []),
                 *video_quality_args(enc, ConvertOptions(quality="best")), *_pix_fmt(enc),
                 "-c:a", "aac", "-b:a", "192k", OUT]
        return Plan([args], ext, suffix="merged", duration=total,
                    hw_encoder=enc if _hw_family(enc) else None,
                    notes=["Re-encoded to match the first file (formats differed)."])

    for k, _ in enumerate(infos):
        chains.append(f"[{k}:a:0]aresample=48000,aformat=channel_layouts=stereo[a{k}]")
        labels.append(f"[a{k}]")
    chains.append("".join(labels) + f"concat=n={len(infos)}:v=0:a=1[a]")
    target = same_format_target(first)
    enc_args = _audio_encode_args(0, _audio_codec_for(target, ConvertOptions(), first.audio[0]),
                                  first.audio[0], ConvertOptions(quality="best"))
    args += ["-filter_complex", ";".join(chains), "-map", "[a]", *enc_args,
             "-f", target.muxer, OUT]
    return Plan([args], target.ext, suffix="merged", duration=total,
                notes=["Re-encoded (formats differed)."])


def build_contact_sheet(info: MediaInfo, cols: int = 4, rows: int = 4,
                        width: int = 1600) -> Plan:
    """One JPG with cols x rows evenly spaced thumbnails."""
    if not info.video or info.duration <= 0:
        raise ToolError("This file has no video to take thumbnails from.")
    n = cols * rows
    tile_w = width // cols
    vf = (f"fps={n}/{info.duration:.3f},scale={tile_w}:-2,"
          f"tile={cols}x{rows}:padding=4:margin=4:color=black")
    args = ["-i", info.path, "-map", f"0:{info.video[0].index}", "-vf", vf,
            "-frames:v", "1", "-q:v", "3", "-update", "1", OUT]
    return Plan([args], ".jpg", suffix="thumbnails", duration=info.duration)
