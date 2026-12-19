"""Video editor model: what the editor's settings mean and how they render.

A :class:`VideoEdit` lists the parts of one clip to keep plus everything applied to
them (speed, crop, rotation, colour, fades, audio, motion blur, AI upscaling, output).

Rendering:
  * Without AI features it's one FFmpeg command (fast, uses the GPU encoder) run by
    the normal :class:`~flicker.tools.jobs.FFmpegJob`.
  * With motion blur or upscaling, frames stream through
    :mod:`flicker.tools.framepipe`: decode with all the FFmpeg edits applied ->
    RIFE interpolation -> blend into blurred frames -> Real-ESRGAN -> encode, with the
    edited audio muxed in.

``video_filters()`` is also what the editor's live preview shows (mpv runs the same
FFmpeg filters), so what you see is what you export.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from flicker.tools import ai, encoders
from flicker.tools.errors import ToolError
from flicker.tools.plan import OUT, ConvertOptions, Plan, _pix_fmt, video_quality_args
from flicker.tools.probe import MediaInfo

FORMATS = {   # key: (label, extension, audio codec args)
    "mp4": ("MP4", "mp4", ["-c:a", "aac", "-b:a", "192k"]),
    "mkv": ("MKV", "mkv", ["-c:a", "aac", "-b:a", "192k"]),
    "mov": ("MOV", "mov", ["-c:a", "aac", "-b:a", "192k"]),
    "webm": ("WebM", "webm", ["-c:a", "libopus", "-b:a", "160k"]),
}
CODECS = {"h264": "H.264 (plays everywhere)", "hevc": "H.265 / HEVC (smaller)",
          "av1": "AV1 (smallest, newer devices)", "vp9": "VP9 (WebM)"}
SOFTWARE = {"h264": "libx264", "hevc": "libx265", "av1": "libsvtav1", "vp9": "libvpx-vp9"}
# Decode on the GPU (NVDEC / D3D11 / Vulkan Video) when it can; FFmpeg falls back to the
# CPU by itself for formats the GPU can't decode. Frames come back to memory for filters.
HW_DECODE = ["-hwaccel", "auto"]


@dataclass
class Color:
    brightness: float = 0.0     # -0.5 .. 0.5
    contrast: float = 1.0       # 0.5 .. 2
    saturation: float = 1.0     # 0 .. 3
    gamma: float = 1.0          # 0.3 .. 3
    shadows: float = 0.0        # -1 .. 1   (lift / crush dark tones)
    highlights: float = 0.0     # -1 .. 1
    temperature: int = 6500     # Kelvin; lower = warmer look is *higher* K in ffmpeg terms
    tint: float = 0.0           # -1 (green) .. 1 (magenta)
    hue: float = 0.0            # degrees
    vibrance: float = 0.0       # -1 .. 1
    sharpen: float = 0.0        # 0 .. 2
    denoise: float = 0.0        # 0 .. 10
    lut: str = ""               # .cube file

    def is_default(self) -> bool:
        return self == Color()


@dataclass
class MotionBlur:
    enabled: bool = False
    shutter: float = 180.0      # degrees: 180 = film look, 360 = maximum
    quality: int = 8            # in-between frames made per frame (4, 8, 16, 32)
    out_fps: float = 0.0        # 0 = keep the source frame rate
    soft: bool = True           # smooth (Gaussian) trails instead of an even blend


@dataclass
class Upscale:
    factor: int = 0             # 0 = off, else one of ai.FACTORS
    model: str = "photo"        # a key of ai.MODELS
    denoise: str = "conservative"   # Real-CUGAN clean-up (a key of ai.DENOISE)


@dataclass
class VideoEdit:
    source: str
    duration: float
    width: int
    height: int
    fps: float
    has_audio: bool = True
    keep: list[tuple[float, float]] = field(default_factory=list)   # [] = everything
    speed: float = 1.0
    crop: tuple[int, int, int, int] | None = None   # x, y, w, h in source pixels
    rotate: int = 0                                 # 0/90/180/270 clockwise
    flip_h: bool = False
    flip_v: bool = False
    color: Color = field(default_factory=Color)
    fade_in: float = 0.0
    fade_out: float = 0.0
    volume: float = 1.0          # 0 = mute
    audio_fade_in: float = 0.0
    audio_fade_out: float = 0.0
    height_out: int = 0          # plain resize (no AI); 0 = keep
    blur: MotionBlur = field(default_factory=MotionBlur)
    upscale: Upscale = field(default_factory=Upscale)
    # output
    format: str = "mp4"
    codec: str = "h264"
    quality: str = "balanced"
    hw: bool = True
    color_space: str = ""        # the source's colour tags ("" = untagged)
    color_range: str = ""

    @classmethod
    def from_info(cls, info: MediaInfo) -> "VideoEdit":
        if not info.video:
            raise ToolError("This file has no video to edit.")
        v = info.video[0]
        # FFmpeg auto-rotates phone videos while decoding, so filters see the turned size.
        rot = abs(int(v.rotation or 0)) % 180
        w, h = (v.height, v.width) if rot == 90 else (v.width, v.height)
        return cls(source=info.path, duration=info.duration or 0.0, width=w or 0,
                   height=h or 0, fps=float(v.fps or 30.0), has_audio=bool(info.audio),
                   color_space=v.color_space, color_range=v.color_range)

    # ------------------------------------------------------------------ persistence
    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "VideoEdit":
        d = dict(d)
        d["color"] = Color(**{k: v for k, v in d.get("color", {}).items()
                              if k in {f.name for f in fields(Color)}})
        d["blur"] = MotionBlur(**d.get("blur", {}))
        d["upscale"] = Upscale(**d.get("upscale", {}))
        d["keep"] = [tuple(x) for x in d.get("keep", [])]
        if d.get("crop"):
            d["crop"] = tuple(d["crop"])
        return cls(**{k: v for k, v in d.items() if k in {f.name for f in fields(cls)}})

    # ------------------------------------------------------------------ geometry/time
    def segments(self) -> list[tuple[float, float]]:
        segs = [(max(0.0, a), min(self.duration, b)) for a, b in (self.keep or [(0.0, self.duration)])]
        segs = [(a, b) for a, b in segs if b - a >= 0.04]
        if not segs:
            raise ToolError("Nothing is left to export: every part of the clip was cut.")
        return segs

    def out_duration(self) -> float:
        return sum(b - a for a, b in self.segments()) / self.speed

    def frame_size(self) -> tuple[int, int]:
        """Size after crop and rotation (before resize/upscale)."""
        w, h = (self.crop[2], self.crop[3]) if self.crop else (self.width, self.height)
        if self.rotate in (90, 270):
            w, h = h, w
        return w, h

    def out_size(self) -> tuple[int, int]:
        w, h = self.frame_size()
        if self.upscale.factor:
            return ai.even(w * self.upscale.factor), ai.even(h * self.upscale.factor)
        if self.height_out and self.height_out != h:
            return ai.even(w * self.height_out / h), ai.even(self.height_out)
        return ai.even(w), ai.even(h)

    def out_fps(self) -> float:
        return self.blur.out_fps if self.blur.enabled and self.blur.out_fps else self.fps

    def uses_ai(self) -> bool:
        return self.blur.enabled or bool(self.upscale.factor)

    def anime4k(self) -> bool:
        """Upscaling with Anime4K: done by FFmpeg itself (no AI frame pipeline)."""
        m = ai.MODELS.get(self.upscale.model)
        return bool(self.upscale.factor) and m is not None and m.engine == "anime4k"

    def needs_pipeline(self) -> bool:
        """Needs the frame pipeline (RIFE / Real-ESRGAN / Real-CUGAN), not one FFmpeg run."""
        return self.blur.enabled or (bool(self.upscale.factor) and not self.anime4k())

    def anime4k_filter(self, rgb_input: bool = False) -> str:
        w, h = self.frame_size()
        return ai.anime4k_filter(ai.even(w), ai.even(h), self.upscale.factor,
                                 self.color_space, self.color_range, rgb_input)

    def validate(self) -> None:
        self.segments()
        if not 0.25 <= self.speed <= 4:
            raise ToolError("Speed must be between 0.25x and 4x.")
        if self.upscale.factor:
            w, h = self.frame_size()
            why = ai.video_limit_reason(w, h, self.upscale.factor)
            if why:
                raise ToolError(f"Can't upscale {self.upscale.factor}x: {why}.")
            m = ai.MODELS.get(self.upscale.model)
            if m is None:
                raise ToolError(f"Unknown upscaling model '{self.upscale.model}'.")
            if self.upscale.factor > m.max_factor:
                raise ToolError(f"{m.label} upscales up to {m.max_factor}x.")
            if self.upscale.denoise not in ai.DENOISE:
                raise ToolError(f"Unknown denoise strength '{self.upscale.denoise}'.")
            ai.require(self.upscale.model)
        if self.blur.enabled and not ai.available()["interpolate"]:
            raise ai.AIMissing("frame interpolation")
        if self.codec == "vp9" and self.format not in ("webm", "mkv"):
            raise ToolError("VP9 needs the WebM or MKV format.")
        if self.format == "webm" and self.codec not in ("vp9", "av1"):
            raise ToolError("WebM files need the VP9 or AV1 codec.")

    # ------------------------------------------------------------------ filters
    def video_filters(self, timeline: bool = True) -> list[str]:
        """Per-frame filters (crop, rotation, colour, fades), in order.

        ``timeline=False`` leaves out fades (they depend on the cut timeline; the live
        preview plays the source)."""
        vf: list[str] = []
        if self.crop:
            x, y, w, h = self.crop
            vf.append(f"crop={w}:{h}:{x}:{y}")
        vf += {90: ["transpose=1"], 180: ["hflip", "vflip"], 270: ["transpose=2"]}.get(
            self.rotate, [])
        if self.flip_h:
            vf.append("hflip")
        if self.flip_v:
            vf.append("vflip")
        vf += color_filters(self.color)
        if timeline:
            if self.fade_in > 0:
                vf.append(f"fade=t=in:st=0:d={self.fade_in:.3f}")
            if self.fade_out > 0:
                st = max(0.0, self.out_duration() - self.fade_out)
                vf.append(f"fade=t=out:st={st:.3f}:d={self.fade_out:.3f}")
        return vf

    def audio_filters(self) -> list[str]:
        af = []
        if self.speed != 1:
            af += atempo_chain(self.speed)
        if self.volume != 1:
            af.append(f"volume={self.volume:.3f}")
        if self.audio_fade_in > 0:
            af.append(f"afade=t=in:st=0:d={self.audio_fade_in:.3f}")
        if self.audio_fade_out > 0:
            st = max(0.0, self.out_duration() - self.audio_fade_out)
            af.append(f"afade=t=out:st={st:.3f}:d={self.audio_fade_out:.3f}")
        return af

    def graph(self, video_in: str = "0:v", audio_in: str = "0:a", video: bool = True,
              audio: bool = True, extra_vf: list[str] | None = None,
              cfr: bool = False) -> tuple[str, str, str]:
        """filter_complex text plus the output labels for video and audio ('' = none)."""
        segs = self.segments()
        audio = audio and self.has_audio and self.volume > 0
        parts: list[str] = []
        whole = len(segs) == 1 and segs[0][0] <= 0.001 and segs[0][1] >= self.duration - 0.001
        v_label = a_label = ""
        if whole:
            if video:
                parts.append(f"[{video_in}]null[vcut]")
            if audio:
                parts.append(f"[{audio_in}]anull[acut]")
        else:
            for i, (a, b) in enumerate(segs):
                if video:
                    parts.append(f"[{video_in}]trim=start={a:.4f}:end={b:.4f},"
                                 f"setpts=PTS-STARTPTS[v{i}]")
                if audio:
                    parts.append(f"[{audio_in}]atrim=start={a:.4f}:end={b:.4f},"
                                 f"asetpts=PTS-STARTPTS[a{i}]")
            n = len(segs)
            if n == 1:
                if video:
                    parts.append("[v0]null[vcut]")
                if audio:
                    parts.append("[a0]anull[acut]")
            elif video and audio:
                parts.append("".join(f"[v{i}][a{i}]" for i in range(n))
                             + f"concat=n={n}:v=1:a=1[vcut][acut]")
            elif video:
                parts.append("".join(f"[v{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[vcut]")
            else:
                parts.append("".join(f"[a{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1[acut]")
        if video:
            vf = []
            if self.speed != 1:
                vf.append(f"setpts=PTS/{self.speed:.6g}")
            if cfr:
                vf.append(f"fps={self.fps:.6g}")
            vf += self.video_filters() + (extra_vf or [])
            parts.append("[vcut]" + (",".join(vf) or "null") + "[vout]")
            v_label = "[vout]"
        if audio:
            parts.append("[acut]" + (",".join(self.audio_filters()) or "anull") + "[aout]")
            a_label = "[aout]"
        return ";".join(parts), v_label, a_label

    # ------------------------------------------------------------------ output
    def ext(self) -> str:
        """Output extension with the dot (".mp4"), like the rest of the tools use."""
        return "." + FORMATS[self.format][1]

    def video_args(self, caps: encoders.EncoderCaps, allow_hw: bool) -> tuple[list[str], str]:
        """Encoder args and the hardware encoder used ('' for software)."""
        if self.codec in ("h264", "hevc", "av1"):
            enc = caps.video_encoder(self.codec, allow_hw and self.hw)
        else:
            enc = SOFTWARE[self.codec]
        opts = ConvertOptions(quality=self.quality)
        args = ["-c:v", enc, *video_quality_args(enc, opts), *_pix_fmt(enc)]
        if enc == "libvpx-vp9":
            args += ["-row-mt", "1", "-deadline", "good", "-cpu-used", "2"]
        if self.format in ("mp4", "mov"):
            args += ["-movflags", "+faststart"]
            if enc in ("libx265", "hevc_nvenc", "hevc_qsv", "hevc_amf"):
                args += ["-tag:v", "hvc1"]       # so Apple devices/QuickTime play it
        hw = enc if enc != SOFTWARE.get(self.codec) else ""
        return args, hw

    def audio_args(self) -> list[str]:
        return list(FORMATS[self.format][2])

    def time_estimate_note(self) -> str:
        """A rough idea of how long the AI part takes (shown before rendering)."""
        if not self.uses_ai():
            return ""
        frames = self.out_duration() * self.fps
        w, h = self.frame_size()
        secs = 0.0
        if self.blur.enabled:
            secs += frames * self.blur.quality * (w * h / 2.07e6) * 0.012
        if self.upscale.factor:
            # Model speeds are seconds per 1080p output frame, measured on an RTX 5080.
            per = ai.MODELS[self.upscale.model].speed
            n_out = self.out_duration() * self.out_fps()
            ow, oh = self.out_size()
            secs += n_out * per * (ow * oh / 2.07e6)
        if secs < 90:
            return "about a minute"
        if secs < 3600:
            return f"about {math.ceil(secs / 60)} minutes"
        return f"about {secs / 3600:.1f} hours"


def atempo_chain(speed: float) -> list[str]:
    """atempo only takes 0.5-2 per filter, so chain them."""
    out = []
    s = speed
    while s > 2.0:
        out.append("atempo=2.0")
        s /= 2.0
    while s < 0.5:
        out.append("atempo=0.5")
        s /= 0.5
    out.append(f"atempo={s:.6g}")
    return out


def color_filters(c: Color) -> list[str]:
    vf = []
    if c.denoise > 0:
        vf.append(f"hqdn3d={c.denoise:.2f}:{c.denoise * 0.75:.2f}:{c.denoise * 1.5:.2f}:"
                  f"{c.denoise * 1.1:.2f}")
    if c.temperature != 6500:
        vf.append(f"colortemperature=temperature={int(c.temperature)}")
    if c.tint:
        t = max(-1.0, min(1.0, c.tint)) * 0.3
        vf.append(f"colorbalance=rm={t / 2:.3f}:gm={-t:.3f}:bm={t / 2:.3f}")
    if (c.brightness, c.contrast, c.saturation, c.gamma) != (0.0, 1.0, 1.0, 1.0):
        vf.append(f"eq=brightness={c.brightness:.3f}:contrast={c.contrast:.3f}:"
                  f"saturation={c.saturation:.3f}:gamma={c.gamma:.3f}")
    if c.shadows or c.highlights:
        s = 0.25 + 0.15 * max(-1.0, min(1.0, c.shadows))
        h = 0.75 + 0.15 * max(-1.0, min(1.0, c.highlights))
        vf.append(f"curves=master='0/0 0.25/{s:.3f} 0.75/{h:.3f} 1/1'")
    if c.hue:
        vf.append(f"hue=h={c.hue:.1f}")
    if c.vibrance:
        vf.append(f"vibrance=intensity={max(-2.0, min(2.0, c.vibrance)):.3f}")
    if c.lut and Path(c.lut).is_file():
        path = c.lut.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
        vf.append(f"lut3d=file='{path}'")
    if c.sharpen > 0:
        vf.append(f"unsharp=5:5:{c.sharpen:.2f}:5:5:0")
    return vf


# --------------------------------------------------------------------------- rendering
def build_plan(e: VideoEdit, caps: encoders.EncoderCaps, allow_hw: bool) -> Plan:
    """One FFmpeg command for edits without the AI frame pipeline (Anime4K included)."""
    e.validate()
    graph, v, a = e.graph()
    w, h = e.out_size()
    extra = []
    pre: list[str] = []
    tags: list[str] = []
    fw, fh = e.frame_size()
    if e.anime4k():
        if fw % 2 or fh % 2:
            extra.append(f"scale={ai.even(fw)}:{ai.even(fh)}")
        extra.append(e.anime4k_filter())
        pre = list(ai.ANIME4K_HW)
    elif (w, h) != (ai.even(fw), ai.even(fh)):
        # A real resize: players read untagged SD as BT.601 and HD as BT.709, so read the
        # source the way players do and write BT.709, tagged (BT709_OUT below).
        matrix = ai.player_matrix(e.width, e.height, e.color_space)
        rng = "full" if e.color_range == "pc" else "tv"
        extra = [f"scale={w}:{h}:flags=lanczos:in_color_matrix={matrix}:in_range={rng}"
                 ":out_color_matrix=bt709:out_range=tv", "format=yuv420p"]
        tags = list(ai.BT709_OUT)
    elif fw % 2 or fh % 2:
        extra = [f"scale={w}:{h}:flags=lanczos"]
    if extra:
        graph = graph.replace("[vout]", "[vpre]", 1) + f";[vpre]{','.join(extra)}[vout]"
    vargs, hw = e.video_args(caps, allow_hw)
    # (A retry in software after a GPU failure decodes on the CPU too.)
    args = [*pre, *(HW_DECODE if e.hw and allow_hw else []), "-i", e.source,
            "-filter_complex", graph, "-map", v]
    if a:
        args += ["-map", a, *e.audio_args()]
    args += [*vargs, *tags, "-map_metadata", "0", "-map_chapters", "-1", OUT]
    notes = ["Exported."]
    if e.anime4k():
        notes.append(f"Upscaled {e.upscale.factor}x with Anime4K (mode "
                     f"{ai.anime4k_mode(ai.even(fh))})")
    return Plan(passes=[args], ext=e.ext(), suffix="edited", hw_encoder=hw or None,
                duration=e.out_duration(), notes=notes)


def render_job(e: VideoEdit, out_path: str | None = None, title: str = ""):
    """The job that exports ``e`` (FFmpeg-only or the AI frame pipeline)."""
    from flicker.tools import tasks
    from flicker.tools.jobs import FFmpegJob
    e.validate()
    name = Path(e.source).name
    if not e.needs_pipeline():
        def build(allow_hw: bool) -> Plan:
            return build_plan(e, tasks.caps(), allow_hw)
        return FFmpegJob(title or f"Export {name}", e.source, build, out_path=out_path)
    from flicker.tools.framepipe import PipelineJob
    return PipelineJob(title or f"Render {name}", e.source,
                       lambda job: render_ai(job, e, out_path))


def render_ai(job, e: VideoEdit, out_path: str | None) -> None:
    from flicker.tools import framepipe as fp
    from flicker.tools import tasks
    from flicker.tools.naming import output_path
    import os

    final = Path(out_path) if out_path else output_path(e.source, e.ext(), None, "edited")
    temp = final.with_name(f".{final.stem}.flicker-part{final.suffix}")
    caps = tasks.caps()
    fw, fh = e.frame_size()
    out_w, out_h = e.out_size()
    out_fps = e.out_fps()

    # 1. decode with every FFmpeg edit applied, at a constant frame rate
    # Convert to RGB with the matrix players use for this video (its tag, or BT.709 for
    # untagged HD / BT.601 for SD); FFmpeg alone would assume BT.601 for everything.
    matrix = ai.player_matrix(e.width, e.height, e.color_space)
    rng = "full" if e.color_range == "pc" else "tv"
    graph, v, _a = e.graph(audio=False, cfr=True,
                           extra_vf=["pad=ceil(iw/2)*2:ceil(ih/2)*2",
                                     f"scale=in_color_matrix={matrix}:in_range={rng}",
                                     "format=rgb24"])
    frames = fp.prefetch(fp.decode(job, [*(HW_DECODE if e.hw else []), "-i", e.source,
                                         "-filter_complex", graph, "-map", v]), 48)
    rate = e.fps
    notes = []
    # 2. rendered motion blur
    if e.blur.enabled:
        k = int(e.blur.quality)
        frames = fp.interpolate(job, frames, k, fp.chunk_size(fw, fh) // 2 + 8)
        vf = fp.blur_filter(rate * k, k, e.blur.shutter, out_fps, e.fps, e.blur.soft)
        if e.upscale.factor:
            frames = fp.ffmpeg_filter(job, frames, rate * k, vf)
            rate = out_fps
            blend_vf = []
        else:
            blend_vf = [vf]
        notes.append(f"Motion blur: {e.blur.shutter:g}° shutter, {k}x in-between frames")
    else:
        blend_vf = []
    # 3. AI upscaling (Anime4K instead runs in the encoder, step 4)
    pre_input: list[str] = []
    if e.upscale.factor and not e.anime4k():
        scale = ai.ai_scale(e.upscale.factor, e.upscale.model)
        frames = fp.upscale(job, frames, e.upscale.factor, e.upscale.model,
                            fp.chunk_size(int(fw * scale), int(fh * scale)),
                            denoise=e.upscale.denoise)
        notes.append(f"Upscaled {e.upscale.factor}x with AI "
                     f"({ai.MODELS[e.upscale.model].label.split(' (')[0]})")
    # 4. encode + audio
    if e.anime4k():
        vf = blend_vf + [e.anime4k_filter(rgb_input=True)]
        pre_input = list(ai.ANIME4K_HW)
        notes.append(f"Upscaled {e.upscale.factor}x with Anime4K")
    else:
        # Back to YUV with BT.709, tagged as such below (BT709_OUT), so it plays right.
        vf = blend_vf + [f"scale={out_w}:{out_h}:flags=lanczos:out_color_matrix=bt709"
                         ":out_range=tv", "format=yuv420p"]
    graph_a, _v, a_label = e.graph(video_in="1:v", audio_in="1:a", video=False)
    fc = f"[0:v]{','.join(vf)}[venc]"
    maps = ["[venc]"]
    extra_inputs: list[str] = []
    out_args = []
    if a_label:
        extra_inputs = ["-i", e.source]
        fc += ";" + graph_a
        maps.append(a_label)
        out_args += e.audio_args()
    total = max(1, int(e.out_duration() * (e.fps * e.blur.quality if blend_vf else rate)))

    def attempt(allow_hw: bool) -> None:
        vargs, hw = e.video_args(caps, allow_hw)
        fp.encode(job, frames, rate * (e.blur.quality if blend_vf else 1), temp,
                  [*out_args, *vargs, *ai.BT709_OUT, "-r", f"{out_fps:.6g}", "-shortest"],
                  extra_inputs, fc, maps, total, pre_input)
        if hw:
            notes.append(f"Encoded on the GPU ({hw})")

    try:
        attempt(True)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    os.replace(temp, final)
    job.output = str(final)
    job.notes = notes
    job.message = "Rendered" + (f": {notes[0]}" if notes else "")
