"""Timeline -> FFmpeg filtergraph.

:func:`build_graph` turns a time window of the project into FFmpeg inputs plus one
``filter_complex`` graph:

* video: a black canvas, then every visible clip overlaid bottom track to top. Each clip
  is decoded from a seeked input (``-ss``/``-t``), retimed (speed), conformed to the
  project frame rate, padded if the source runs short, transformed (crop, flip, scale to
  fit, rotation, position), colour-corrected, given its opacity, fades and transition,
  and shifted to its place in the window (``setpts``). Titles are drawn with
  ``drawtext`` on a transparent layer.
* audio: every audible clip is retimed, faded, delayed to its position and mixed
  (``amix``, no normalisation) over a silent bed of exactly the window's length.

The same function renders exports (whole timeline or the In/Out range) and the program
viewer's preview chunks (a few seconds each, at a small size), so the preview shows
what the export will contain.

Transitions are centred on the cut: the incoming clip starts half the transition early
and the outgoing clip runs half late (using source beyond its In/Out points; when the
source has no more frames, the first/last frame is held).
"""
from __future__ import annotations

import math
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from flicker.tools import edit as E, encoders
from flicker.tools.errors import ToolError
from flicker.tools.plan import OUT, Plan
from reel.model import Clip, Project, Track, fps_rational

RATE = 48000


@dataclass
class Graph:
    inputs: list[str]                    # ffmpeg input arguments
    filter: str                          # filter_complex text
    video: str = "[vout]"
    audio: str = "[aout]"
    duration: float = 0.0                # seconds
    frames: int = 0
    files: dict[str, str] = field(default_factory=dict)   # path -> text to write first

    def write_files(self) -> None:
        for path, text in self.files.items():
            Path(path).write_text(text, "utf-8")


# --------------------------------------------------------------------------- helpers
def even(v: float) -> int:
    return max(2, int(round(v / 2)) * 2)


def _f(v: float) -> str:
    """Compact float for filter text."""
    s = f"{v:.6f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


def escape_path(path: str) -> str:
    """A file path as a quoted filter option value (as lut3d uses in flicker.tools.edit)."""
    p = str(path).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    return f"'{p}'"


def ff_color(hex_color: str, alpha: float = 1.0) -> str:
    h = (hex_color or "#ffffff").lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    if len(h) != 6 or any(ch not in "0123456789abcdefABCDEF" for ch in h):
        h = "ffffff"
    return f"0x{h.upper()}@{_f(max(0.0, min(1.0, alpha)))}"


_font_cache: dict[tuple[str, bool], str] = {}


def font_file(family: str, bold: bool = False) -> str:
    """A font file for ``family`` (Windows registry lookup; Arial as the fallback)."""
    key = (family.lower(), bold)
    if key in _font_cache:
        return _font_cache[key]
    found = ""
    if sys.platform == "win32":
        import winreg
        fonts_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        want = [f"{family} Bold".lower()] if bold else []
        want.append(family.lower())
        entries: dict[str, str] = {}
        for root, sub in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"),
                          (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts")):
            try:
                with winreg.OpenKey(root, sub) as k:
                    i = 0
                    while True:
                        try:
                            name, value, _ = winreg.EnumValue(k, i)
                        except OSError:
                            break
                        i += 1
                        label = name.split(" (")[0].strip().lower()
                        entries.setdefault(label, value)
            except OSError:
                pass
        for w in want:
            if w in entries:
                v = entries[w]
                p = Path(v) if os.path.isabs(v) else fonts_dir / v
                if p.is_file():
                    found = str(p)
                    break
        if not found:
            for name in (("arialbd.ttf", "arial.ttf") if bold else ("arial.ttf",)):
                if (fonts_dir / name).is_file():
                    found = str(fonts_dir / name)
                    break
    _font_cache[key] = found
    return found


def atempo(speed: float) -> list[str]:
    return E.atempo_chain(speed) if abs(speed - 1) > 1e-6 else []


# --------------------------------------------------------------------------- layout
def handles(track: Track, clip: Clip) -> tuple[int, int]:
    """(frames before start, frames after end) the clip must cover for transitions."""
    pre = post = 0
    t = clip.transition
    if t is not None and t.kind != "dip" and track.previous(clip) is not None:
        pre = t.frames // 2
    nxt = track.following(clip)
    if nxt is not None and nxt.transition is not None and nxt.transition.kind != "dip":
        post = nxt.transition.frames - nxt.transition.frames // 2
    return pre, post


def fit_size(project: Project, src_w: int, src_h: int, zoom: float, k: float) -> tuple[int, int]:
    """Size of a clip scaled to fit the canvas, times ``zoom``, at output scale ``k``."""
    if src_w <= 0 or src_h <= 0:
        src_w, src_h = project.width, project.height
    fit = min(project.width / src_w, project.height / src_h) * max(0.01, zoom)
    return even(src_w * fit * k), even(src_h * fit * k)


def visible_tracks(project: Project, kind: str) -> list[Track]:
    return [t for t in project.track_list(kind) if project.audible(t)]


# --------------------------------------------------------------------------- graph
class _Builder:
    def __init__(self, project: Project, a: int, b: int, w: int, h: int, workdir: str) -> None:
        self.p = project
        self.a, self.b = a, b
        self.w, self.h = w, h
        self.k = w / project.width
        self.fps = project.fps
        self.rate = fps_rational(project.fps)
        self.workdir = workdir
        self.inputs: list[str] = []
        self.parts: list[str] = []
        self.files: dict[str, str] = {}
        self.n_inputs = 0
        self.n_labels = 0

    def label(self, prefix: str) -> str:
        self.n_labels += 1
        return f"{prefix}{self.n_labels}"

    def add_input(self, args: list[str]) -> int:
        self.inputs += args
        self.n_inputs += 1
        return self.n_inputs - 1

    def sec(self, frames: float) -> float:
        return frames / self.fps

    # ------------------------------------------------------------------ video
    def video_layer(self, track: Track, clip: Clip) -> tuple[str, str] | None:
        """(label, overlay options) for one clip, or None if outside the window."""
        p = self.p
        pre, post = handles(track, clip)
        es, ee = clip.start - pre, clip.end + post
        vs, ve = max(es, self.a), min(ee, self.b)
        if ve <= vs:
            return None
        n = ve - vs
        dur = self.sec(n)
        chain: list[str] = []
        overlay_xy = ("(main_w-overlay_w)/2", "(main_h-overlay_h)/2")
        if clip.kind == "title":
            src = self.title_source(clip, dur)
            head = src
        else:
            m = p.media_for(clip)
            if m is None:
                return None
            seek = clip.src_in + self.sec(vs - clip.start) * clip.speed
            hold_start = 0.0
            if seek < 0:
                hold_start = -seek / clip.speed
                seek = 0.0
            if m.still:
                idx = self.add_input(["-loop", "1", "-framerate", self.rate,
                                      "-t", _f(dur + 1), "-i", m.path])
            else:
                idx = self.add_input(["-ss", _f(seek), "-t", _f(dur * clip.speed + 0.5),
                                      "-i", m.path])
            head = f"[{idx}:v]"
            if abs(clip.speed - 1) > 1e-6:
                chain.append(f"setpts=(PTS-STARTPTS)/{_f(clip.speed)}")
            else:
                chain.append("setpts=PTS-STARTPTS")
            chain.append(f"fps={self.rate}")
            if hold_start > 0:
                chain.append(f"tpad=start_mode=clone:start_duration={_f(hold_start)}")
            chain += [f"tpad=stop_mode=clone:stop_duration={_f(dur + 0.1)}",
                      f"trim=end_frame={n}", "setpts=PTS-STARTPTS"]
            tr = clip.transform
            cw = max(2, m.width - tr.crop_left - tr.crop_right)
            ch = max(2, m.height - tr.crop_top - tr.crop_bottom)
            if tr.crop_left or tr.crop_right or tr.crop_top or tr.crop_bottom:
                chain.append(f"crop={cw}:{ch}:{tr.crop_left}:{tr.crop_top}")
            if tr.flip_h:
                chain.append("hflip")
            if tr.flip_v:
                chain.append("vflip")
            chain += E.color_filters(clip.color)
            sw, sh = fit_size(p, cw, ch, tr.zoom, self.k)
            chain.append(f"scale={sw}:{sh}:flags=bicubic,setsar=1")
            chain.append("format=yuva420p")
            if tr.rotation % 360:
                rad = tr.rotation * math.pi / 180
                chain.append(f"rotate=a={_f(rad)}:c=none:ow=rotw({_f(rad)}):oh=roth({_f(rad)})")
            overlay_xy = (f"(main_w-overlay_w)/2+{_f(tr.x * self.k)}",
                          f"(main_h-overlay_h)/2+{_f(tr.y * self.k)}")
        if clip.opacity < 0.999:
            chain.append(f"lut=a=val*{_f(max(0.0, clip.opacity))}")
        # fades/transitions in clip-local time (0 = start of the pre-handle)
        chain.append(f"setpts=PTS-STARTPTS+{_f(self.sec(vs - es))}/TB")
        local_start, local_end = self.sec(pre), self.sec(pre + clip.length)
        if clip.fade_in > 0:
            chain.append(f"fade=t=in:st={_f(local_start)}:d={_f(clip.fade_in)}:alpha=1")
        if clip.fade_out > 0:
            chain.append(f"fade=t=out:st={_f(max(0.0, local_end - clip.fade_out))}:"
                         f"d={_f(clip.fade_out)}:alpha=1")
        t = clip.transition if track.previous(clip) is not None else None
        slide = ""
        if t is not None:
            d = self.sec(t.frames)
            if t.kind == "dissolve":
                chain.append(f"fade=t=in:st=0:d={_f(d)}:alpha=1")
            elif t.kind == "dip":
                chain.append(f"fade=t=in:st=0:d={_f(self.sec(t.frames - t.frames // 2))}")
            elif t.kind in ("wipe_left", "wipe_right"):
                cond = (f"lt(X,W*clip(T/{_f(d)},0,1))" if t.kind == "wipe_left"
                        else f"gt(X,W*(1-clip(T/{_f(d)},0,1)))")
                chain.append(f"geq=lum='lum(X,Y)':cb='cb(X,Y)':cr='cr(X,Y)':"
                             f"a='if({cond},alpha(X,Y),0)':enable='lt(t,{_f(d)})'")
            elif t.kind in ("slide_left", "slide_right"):
                t0 = self.sec(es - self.a)
                sign = "" if t.kind == "slide_left" else "-"
                slide = f"+{sign}main_w*(1-clip((t-{_f(t0)})/{_f(d)},0,1))"
        nxt = track.following(clip)
        if nxt is not None and nxt.transition is not None and nxt.transition.kind == "dip":
            dd = self.sec(nxt.transition.frames // 2)
            if dd > 0:
                chain.append(f"fade=t=out:st={_f(max(0.0, local_end - dd))}:d={_f(dd)}")
        chain.append(f"setpts=PTS-STARTPTS+{_f(self.sec(vs - self.a))}/TB")
        out = self.label("c")
        self.parts.append(f"{head}{','.join(chain)}[{out}]")
        x, y = overlay_xy
        if clip.kind == "title":
            x, y = "0", "0"
        return out, f"x={x}{slide}:y={y}"

    def title_source(self, clip: Clip, dur: float) -> str:
        """A transparent canvas with the title drawn on it (as a filter chain head)."""
        t = clip.title
        idx = len(self.files)
        text_path = os.path.join(self.workdir, f"title{clip.id}_{idx}.txt")
        self.files[text_path] = t.text
        bg = ff_color(t.background, 1.0) if t.background else "black@0"
        opts = [f"textfile={escape_path(text_path)}", "expansion=none", "text_align=C",
                f"fontsize={max(4, round(t.size * self.k))}",
                f"fontcolor={ff_color(t.color)}",
                f"x=(w-text_w)*{_f(t.x)}", f"y=(h-text_h)*{_f(t.y)}"]
        font = font_file(t.font, t.bold)
        if font:
            opts.insert(0, f"fontfile={escape_path(font)}")
        else:
            opts.insert(0, f"font='{t.font}'")
        if t.outline > 0:
            opts += [f"borderw={max(1, round(t.outline * self.k))}",
                     f"bordercolor={ff_color(t.outline_color)}"]
        if t.box:
            opts += ["box=1", f"boxcolor={ff_color(t.box_color, t.box_opacity)}",
                     f"boxborderw={max(2, round(t.size * 0.25 * self.k))}"]
        return (f"color=c={bg}:s={self.w}x{self.h}:r={self.rate}:d={_f(dur + 0.1)},"
                f"format=rgba,drawtext={':'.join(opts)},format=yuva420p,")

    # ------------------------------------------------------------------ audio
    def audio_layer(self, track: Track, clip: Clip) -> str | None:
        p = self.p
        m = p.media_for(clip)
        if m is None or not m.has_audio or m.still:
            return None
        pre, post = handles(track, clip)
        es, ee = clip.start - pre, clip.end + post
        vs, ve = max(es, self.a), min(ee, self.b)
        if ve <= vs:
            return None
        dur = self.sec(ve - vs)
        seek = clip.src_in + self.sec(vs - clip.start) * clip.speed
        hold = 0.0
        if seek < 0:
            hold, seek = -seek / clip.speed, 0.0
        idx = self.add_input(["-ss", _f(seek), "-t", _f(dur * clip.speed + 0.5), "-i", m.path])
        n_samples = round(dur * RATE)
        chain = ["asetpts=PTS-STARTPTS",
                 f"aformat=sample_fmts=fltp:sample_rates={RATE}:channel_layouts=stereo",
                 *atempo(clip.speed)]
        if hold > 0:
            chain.append(f"adelay=delays={round(hold * RATE)}S:all=1")
        chain += [f"apad=whole_len={n_samples}", f"atrim=end_sample={n_samples}",
                  f"asetpts=PTS-STARTPTS+{_f(self.sec(vs - es))}/TB"]
        if abs(clip.volume_db) > 1e-3:
            chain.append(f"volume={_f(clip.volume_db)}dB")
        local_start, local_end = self.sec(pre), self.sec(pre + clip.length)
        if clip.fade_in > 0:
            chain.append(f"afade=t=in:st={_f(local_start)}:d={_f(clip.fade_in)}")
        if clip.fade_out > 0:
            chain.append(f"afade=t=out:st={_f(max(0.0, local_end - clip.fade_out))}:"
                         f"d={_f(clip.fade_out)}")
        if clip.transition is not None and track.previous(clip) is not None:
            chain.append(f"afade=t=in:st=0:d={_f(self.sec(clip.transition.frames))}:curve=qsin")
        nxt = track.following(clip)
        if nxt is not None and nxt.transition is not None:
            d = self.sec(nxt.transition.frames)
            chain.append(f"afade=t=out:st={_f(max(0.0, self.sec(ee - es) - d))}:d={_f(d)}:curve=qsin")
        chain.append("asetpts=PTS-STARTPTS")
        delay = round(self.sec(vs - self.a) * RATE)
        if delay > 0:
            chain.append(f"adelay=delays={delay}S:all=1")
        out = self.label("s")
        self.parts.append(f"[{idx}:a]{','.join(chain)}[{out}]")
        return out

    # ------------------------------------------------------------------ whole
    def build(self, video: bool, audio: bool) -> Graph:
        n = self.b - self.a
        dur = self.sec(n)
        v_label = a_label = ""
        if video:
            self.parts.append(f"color=c=black:s={self.w}x{self.h}:r={self.rate}:d={_f(dur + 0.1)},"
                              "format=yuv420p,setsar=1[base]")
            cur = "base"
            for track in visible_tracks(self.p, "video"):
                for clip in track.clips:
                    if not clip.enabled:
                        continue
                    layer = self.video_layer(track, clip)
                    if layer is None:
                        continue
                    lab, pos = layer
                    nxt = self.label("v")
                    self.parts.append(f"[{cur}][{lab}]overlay={pos}:eof_action=pass:"
                                      f"format=auto[{nxt}]")
                    cur = nxt
            self.parts.append(f"[{cur}]trim=end_frame={n},setpts=PTS-STARTPTS,"
                              "format=yuv420p[vout]")
            v_label = "[vout]"
        if audio:
            n_samples = round(dur * RATE)
            self.parts.append(f"anullsrc=r={RATE}:cl=stereo,atrim=end_sample={n_samples}[bed]")
            layers = []
            for track in visible_tracks(self.p, "audio"):
                for clip in track.clips:
                    if clip.enabled:
                        lab = self.audio_layer(track, clip)
                        if lab:
                            layers.append(lab)
            if layers:
                ins = "".join(f"[{x}]" for x in ["bed", *layers])
                self.parts.append(f"{ins}amix=inputs={len(layers) + 1}:normalize=0:"
                                  f"duration=first:dropout_transition=0,"
                                  f"atrim=end_sample={n_samples},asetpts=PTS-STARTPTS[aout]")
            else:
                self.parts.append("[bed]anull[aout]")
            a_label = "[aout]"
        return Graph(inputs=self.inputs, filter=";\n".join(self.parts), video=v_label,
                     audio=a_label, duration=dur, frames=n, files=self.files)


def render_range(project: Project, use_marks: bool = False) -> tuple[int, int]:
    """Frames to render: the whole timeline, or In..Out when asked and set."""
    end = project.duration()
    a, b = 0, end
    if use_marks:
        if project.mark_in is not None:
            a = project.mark_in
        if project.mark_out is not None:
            b = project.mark_out + 1
    a, b = max(0, a), min(max(b, 0), max(end, b))
    if b <= a:
        raise ToolError("There is nothing to export: the timeline (or the In/Out range) is empty.")
    return a, b


def build_graph(project: Project, a: int, b: int, width: int | None = None,
                height: int | None = None, workdir: str = ".", video: bool = True,
                audio: bool = True) -> Graph:
    """Graph rendering frames [a, b) at ``width`` x ``height`` (default: project size)."""
    if b <= a:
        raise ToolError("Nothing to render.")
    w = even(width or project.width)
    h = even(height or project.height)
    return _Builder(project, a, b, w, h, workdir).build(video, audio)


def preview_size(project: Project, height: int = 360) -> tuple[int, int]:
    h = min(height, project.height)
    return even(project.width * h / project.height), even(h)


# --------------------------------------------------------------------------- export
@dataclass
class ExportOptions:
    format: str = "mp4"
    codec: str = "h264"
    quality: str = "balanced"          # smallest | balanced | best
    hw: bool = True
    height: int = 0                    # 0 = project size
    use_marks: bool = False

    def validate(self) -> None:
        if self.format not in E.FORMATS:
            raise ToolError(f"Unknown format {self.format}.")
        if self.codec == "vp9" and self.format not in ("webm", "mkv"):
            raise ToolError("VP9 needs the WebM or MKV format.")
        if self.format == "webm" and self.codec not in ("vp9", "av1"):
            raise ToolError("WebM files need the VP9 or AV1 codec.")

    def ext(self) -> str:
        return "." + E.FORMATS[self.format][1]

    def size(self, project: Project) -> tuple[int, int]:
        if not self.height or self.height == project.height:
            return even(project.width), even(project.height)
        return even(project.width * self.height / project.height), even(self.height)


def _video_args(opts: ExportOptions, caps: encoders.EncoderCaps, allow_hw: bool):
    dummy = E.VideoEdit(source="", duration=0, width=0, height=0, fps=0, format=opts.format,
                        codec=opts.codec, quality=opts.quality, hw=opts.hw)
    return dummy.video_args(caps, allow_hw)


def export_plan(project: Project, opts: ExportOptions, caps: encoders.EncoderCaps,
                allow_hw: bool, workdir: str) -> Plan:
    """One FFmpeg pass rendering the timeline to ``OUT``."""
    opts.validate()
    missing = project.missing_media()
    used = {c.media for c in project.clips()}
    missing = [m for m in missing if m.id in used]
    if missing:
        raise ToolError("Some media is offline: " + ", ".join(m.name for m in missing[:5]))
    a, b = render_range(project, opts.use_marks)
    w, h = opts.size(project)
    g = build_graph(project, a, b, w, h, workdir)
    g.write_files()
    script = os.path.join(workdir, "graph.txt")
    Path(script).write_text(g.filter, "utf-8")
    vargs, hw = _video_args(opts, caps, allow_hw)
    args = [*g.inputs, "-/filter_complex", script, "-map", g.video, "-map", g.audio,
            *E.FORMATS[opts.format][2], *vargs, "-r", fps_rational(project.fps),
            "-metadata", f"title={project.name}", OUT]
    return Plan(passes=[args], ext=opts.ext(), suffix="export", hw_encoder=hw or None,
                duration=g.duration, notes=[f"{w}x{h}, {g.duration:.1f} s"])


def export_job(project: Project, opts: ExportOptions, out_path: str):
    """A job for the shared job queue (GPU encoder with software fallback)."""
    from flicker.tools import tasks
    from flicker.tools.jobs import FFmpegJob

    snapshot = project.copy()
    opts.validate()
    render_range(snapshot, opts.use_marks)

    class RenderJob(FFmpegJob):
        def execute(self) -> None:
            work = tempfile.mkdtemp(prefix="reel-render-")
            self._build = lambda allow_hw: export_plan(snapshot, opts, tasks.caps(),
                                                       allow_hw, work)
            try:
                super().execute()
            finally:
                shutil.rmtree(work, ignore_errors=True)

    name = snapshot.name or Path(out_path).stem
    return RenderJob(f"Export {name}", snapshot.path or out_path, lambda hw: None,
                     out_path=out_path)


def preview_args(project: Project, a: int, b: int, out: str, workdir: str,
                 height: int = 360) -> tuple[list[str], Graph]:
    """FFmpeg arguments for one preview chunk (fast H.264 + PCM in Matroska)."""
    w, h = preview_size(project, height)
    g = build_graph(project, a, b, w, h, workdir)
    script = os.path.join(workdir, f"graph-{Path(out).stem}.txt")
    g.files[script] = g.filter
    args = ["-hide_banner", "-nostdin", "-v", "error", "-y", *g.inputs,
            "-/filter_complex", script, "-map", g.video, "-map", g.audio,
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26", "-g", "12",
            "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", "-r", fps_rational(project.fps), out]
    return args, g


__all__ = ["Graph", "build_graph", "render_range", "ExportOptions", "export_plan",
           "export_job", "preview_args", "preview_size"]
