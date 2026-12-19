"""AI tools on the GPU (Vulkan): upscaling (Real-ESRGAN, Real-CUGAN, Anime4K) and RIFE
frame interpolation.

Real-ESRGAN, Real-CUGAN and RIFE are small standalone programs bundled in ``vendor/ai``
(see scripts/setup_deps.py). They work on folders of PNG frames;
:mod:`flicker.tools.framepipe` streams video through them in chunks so a long video never
needs all its frames on disk at once. Anime4K is a set of GPU shaders that FFmpeg runs
itself (its libplacebo filter), so it needs no frame round trip at all and is by far the
fastest. Real-CUGAN and Anime4K are the anime engines Video2X uses
(github.com/k4yt3x/video2x); we take them from their own MIT-licensed projects.

Upscaling 2x-16x:
  * Real-ESRGAN models work at 4x: 2x/3x/4x = one 4x pass, then a high-quality downscale
    to the exact size; 6x-16x = 4x, resize to (factor / 4), then another 4x pass. The
    "Animation video (fast)" model has native 2x/3x/4x versions and uses them directly.
  * Real-CUGAN has native 2x/3x/4x models with a choice of denoise strength; 6x-16x are
    two exact passes (2x3, 2x4, 3x4, 4x4), the smaller one first.
  * Anime4K goes up to 4x (beyond that it is ordinary scaling) and video only.
"""
from __future__ import annotations

import logging
import math
import re
import subprocess
import sys
import threading
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from flicker.paths import vendor_dir
from flicker.tools.ffbin import NO_WINDOW

log = logging.getLogger(__name__)

FACTORS = (2, 3, 4, 6, 8, 12, 16)

# Biggest output we'll make. Images: 400 megapixels and 65,000 px per side (JPEG's limit;
# PNG/TIFF go further, but nothing can open bigger files comfortably). Video: 8K, the most
# H.264/HEVC/AV1 encoders and players accept.
MAX_IMAGE_PIXELS = 400_000_000
MAX_IMAGE_SIDE = 65_000
MAX_VIDEO_W, MAX_VIDEO_H = 8192, 4352


@dataclass(frozen=True)
class Model:
    key: str
    label: str
    file: str                   # model name for -n (the 4x one for multi-scale models)
    native: tuple[int, ...]     # native scales
    help: str
    engine: str = "realesrgan"  # realesrgan | realcugan | anime4k
    images: bool = True         # offered for photos (Shutter)
    max_factor: int = 16
    speed: float = 0.25         # rough seconds per 1080p output frame (time estimates)

    def name_for(self, scale: int) -> str:
        return self.file.replace("-x4", f"-x{scale}") if scale != 4 else self.file


MODELS: dict[str, Model] = {m.key: m for m in (
    Model("photo", "Photos and real video (best quality)", "realesrgan-x4plus", (4,),
          "Real-ESRGAN x4plus: restores detail and removes blur, noise and compression "
          "artifacts. The slowest and the best for camera footage and photos."),
    Model("cugan", "Anime and drawings (best)", "", (2, 3, 4),
          "Real-CUGAN, made for anime: clean flat colours and crisp lines without halos. "
          "Upscales 2x and 3x about four times faster than the Real-ESRGAN anime model. "
          "Choose how much compression noise to clean up.",
          engine="realcugan", speed=0.07),
    Model("anime", "Anime, Real-ESRGAN look", "realesrgan-x4plus-anime", (4,),
          "Real-ESRGAN tuned for anime: very smooth, slightly thinner lines; can leave a "
          "faint halo along outlines at 2x and 3x.", speed=0.25),
    Model("fast", "Animation video (fast)", "realesr-animevideov3-x4", (2, 3, 4),
          "A small, faster model made for animated video. Use it for long cartoons/anime; "
          "for camera footage the Photos model looks much better.", speed=0.04),
    Model("anime4k", "Anime video (fastest, Anime4K)", "", (2, 3, 4),
          "Anime4K shaders run inside the encoder on your GPU: many times faster than the "
          "AI models, great for whole episodes from clean sources. It doesn't remove heavy "
          "compression blocks the way Real-CUGAN does. Video only, up to 4x.",
          engine="anime4k", images=False, max_factor=4, speed=0.004),
)}

# Real-CUGAN denoise strengths: label -> its -n level. Not every model has every level
# (see cugan_model), so unavailable ones fall back to the nearest one that exists.
DENOISE = {"conservative": -1, "none": 0, "light": 1, "medium": 2, "strong": 3}
DENOISE_LABELS = {"conservative": "Conservative (keeps detail; default)",
                  "none": "None", "light": "Light", "medium": "Medium",
                  "strong": "Strong (for blocky, noisy sources)"}


# --------------------------------------------------------------------------- locating
def _exe(tool: str) -> Path:
    return vendor_dir() / "ai" / tool / f"{tool}-ncnn-vulkan{'.exe' if sys.platform == 'win32' else ''}"


def realesrgan_exe() -> Path:
    return _exe("realesrgan")


def rife_exe() -> Path:
    return _exe("rife")


def rife_model_dir() -> Path:
    d = vendor_dir() / "ai" / "rife"
    found = sorted(p for p in d.glob("rife-v*") if p.is_dir()) if d.is_dir() else []
    return found[-1] if found else d / "rife-v4.6"


def realcugan_exe() -> Path:
    return _exe("realcugan")


def anime4k_dir() -> Path:
    return vendor_dir() / "ai" / "anime4k"


def available() -> dict[str, bool]:
    return {"upscale": realesrgan_exe().is_file(), "interpolate": rife_exe().is_file(),
            "realcugan": realcugan_exe().is_file(),
            "anime4k": (anime4k_dir() / "Anime4K_Upscale_CNN_x2_M.glsl").is_file()}


def model_available(key: str) -> bool:
    engine = MODELS[key].engine
    return available()["upscale" if engine == "realesrgan" else engine]


def require(key: str) -> None:
    """Raise AIMissing if the engine behind model ``key`` isn't installed."""
    if not model_available(key):
        raise AIMissing({"realesrgan": "upscaling", "realcugan": "Real-CUGAN anime upscaling",
                         "anime4k": "Anime4K"}[MODELS[key].engine])


class AIMissing(RuntimeError):
    def __init__(self, what: str) -> None:
        super().__init__(f"The AI {what} tool isn't installed. Reinstall Flicker, or when "
                         "running from source run 'python scripts/setup_deps.py'.")


@cache
def gpus() -> list[tuple[int, str]]:
    """GPUs the AI tools can use, e.g. [(0, "NVIDIA GeForce RTX 5080"), (1, "AMD ...")]."""
    exe = realesrgan_exe()
    if not exe.is_file():
        return []
    try:
        # With no arguments it prints its usage, after listing the GPUs it found.
        p = subprocess.run([str(exe), "-i", "_", "-o", "_"],
                           stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=30,
                           creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return []
    found: dict[int, str] = {}
    for line in p.stderr.decode("utf-8", "replace").splitlines():
        m = re.match(r"\[(\d+) (.+?)\]\s", line)
        if m:
            found.setdefault(int(m.group(1)), m.group(2))
    return sorted(found.items())


# --------------------------------------------------------------------------- planning
@dataclass(frozen=True)
class Pass:
    model: str          # -n model name (Real-ESRGAN) or model folder (Real-CUGAN)
    scale: int          # -s
    resize_after: float  # 0 = none; otherwise resize to this factor of the pass input
    engine: str = "realesrgan"
    noise: int = 0      # Real-CUGAN -n level


# Real-CUGAN models: folder -> {scale: levels it has}. "pro" is a later, slightly better
# training of the same network, for 2x and 3x only.
CUGAN_MODELS = {
    "models-pro": {2: (-1, 0, 3), 3: (-1, 0, 3)},
    "models-se": {2: (-1, 0, 1, 2, 3), 3: (-1, 0, 3), 4: (-1, 0, 3)},
}


def cugan_model(scale: int, noise: int) -> tuple[str, int]:
    """The (model folder, -n level) to use for a Real-CUGAN pass.

    Prefers the "pro" models. 3x and 4x have no light/medium models: light uses
    conservative (also a gentle clean-up) and medium uses strong.
    """
    if not any(scale in scales for scales in CUGAN_MODELS.values()):
        raise ValueError(f"Real-CUGAN can't upscale {scale}x in one pass")
    for level in (noise, {1: -1, 2: 3}.get(noise, -1)):
        for folder, scales in CUGAN_MODELS.items():
            if level in scales.get(scale, ()):
                return folder, level
    return "models-se", -1


# Two exact Real-CUGAN passes for the big factors (the smaller pass first: it's cheaper).
_CUGAN_SPLIT = {6: (2, 3), 8: (2, 4), 12: (3, 4), 16: (4, 4)}


def plan_passes(factor: int, model_key: str = "photo", denoise: str = "conservative") -> list[Pass]:
    """AI passes for an overall ``factor``; the caller resizes to the exact size at the end."""
    if factor not in FACTORS:
        raise ValueError(f"upscale factor must be one of {FACTORS}")
    m = MODELS[model_key]
    if m.engine == "anime4k":
        raise ValueError("Anime4K runs inside FFmpeg; use anime4k_filter()")
    if m.engine == "realcugan":
        noise = DENOISE.get(denoise, -1)
        scales = (factor,) if factor in m.native else _CUGAN_SPLIT[factor]
        passes = []
        for i, s in enumerate(scales):
            # Clean up once: the second pass sees already-clean frames, and denoising
            # again would only smear detail.
            folder, n = cugan_model(s, noise if i == 0 else min(noise, 0))
            passes.append(Pass(folder, s, 0, "realcugan", n))
        return passes
    if factor in m.native:
        return [Pass(m.name_for(factor), factor, 0)]
    if factor <= 4:
        return [Pass(m.name_for(4), 4, 0)]
    # Two passes: 4x, shrink so the second 4x lands exactly on the target.
    between = factor / 4                          # 1.5, 2, 3, 4
    return [Pass(m.name_for(4), 4, between / 4 if between < 4 else 0),
            Pass(m.name_for(4), 4, 0)]


def ai_scale(factor: int, model_key: str = "photo") -> float:
    """Size the AI passes produce, relative to the source (before the final resize)."""
    if MODELS[model_key].engine == "anime4k":
        return float(factor)
    total = 1.0
    for p in plan_passes(factor, model_key):
        total *= p.scale
        if p.resize_after:
            total *= p.resize_after
    return total


def even(n: float) -> int:
    return max(2, int(round(n / 2)) * 2)


def image_limit_reason(w: int, h: int, factor: int) -> str:
    """Why this factor is too big for a w x h image ('' if it's fine)."""
    ow, oh = w * factor, h * factor
    if max(ow, oh) > MAX_IMAGE_SIDE:
        return f"{ow:,} x {oh:,} px is wider than image formats allow"
    if ow * oh > MAX_IMAGE_PIXELS:
        return f"{ow * oh / 1e6:,.0f} megapixels is too big to save and open"
    return ""


def video_limit_reason(w: int, h: int, factor: int) -> str:
    ow, oh = even(w * factor), even(h * factor)
    if ow > MAX_VIDEO_W or oh > MAX_VIDEO_H:
        return f"{ow} x {oh} is bigger than 8K, the most video formats and players support"
    return ""


def max_factor(w: int, h: int, video: bool) -> int:
    check = video_limit_reason if video else image_limit_reason
    ok = [f for f in FACTORS if not check(w, h, f)]
    return ok[-1] if ok else 0


# --------------------------------------------------------------------------- running
# One AI run at a time: two at once just split the GPU (and its memory) between them.
_gpu_lock = threading.Lock()


def _run(cmd: list[str], job=None) -> None:
    """Run an AI tool, keeping a handle on the job so it can be paused/cancelled."""
    log.debug("run: %s", subprocess.list2cmdline(cmd))
    with _gpu_lock:
        _run_locked(cmd, job)


def _run_locked(cmd: list[str], job=None) -> None:
    if job is not None:
        job.check()
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                         stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    if job is not None:
        job.track(p)
    try:
        _, err = p.communicate()
    finally:
        if job is not None:
            job.untrack(p)
    if job is not None:
        job.check()
    if p.returncode != 0:
        tail = err.decode("utf-8", "replace").strip().splitlines()[-15:]
        from flicker.tools.errors import ToolError
        raise ToolError("The AI tool failed. Your graphics driver may need an update, or "
                        "the GPU ran out of memory (try a smaller factor).", "\n".join(tail))


def _gpu_args(gpu: int | None) -> list[str]:
    return ["-g", str(gpu)] if gpu is not None else []


def upscale_dir(src: Path, dst: Path, p: Pass, gpu: int | None = None, job=None,
                tile: int = 0) -> None:
    """Upscale every PNG in ``src`` into ``dst`` (same names)."""
    dst.mkdir(parents=True, exist_ok=True)
    if p.engine == "realcugan":
        exe = realcugan_exe()
        if not exe.is_file():
            raise AIMissing("Real-CUGAN anime upscaling")
        _run([str(exe), "-i", str(src), "-o", str(dst), "-n", str(p.noise), "-s", str(p.scale),
              "-f", "png", "-t", str(tile), "-m", str(exe.parent / p.model), *_gpu_args(gpu)],
             job)
        return
    exe = realesrgan_exe()
    if not exe.is_file():
        raise AIMissing("upscaling")
    _run([str(exe), "-i", str(src), "-o", str(dst), "-n", p.model, "-s", str(p.scale),
          "-f", "png", "-t", str(tile), "-m", str(exe.parent / "models"), *_gpu_args(gpu)],
         job)


# --------------------------------------------------------------------------- Anime4K
# Anime4K's own mode lists (md/Template/GLSL_Windows_High-end/input.conf in its repo).
# A: sharp 1080p-class sources, B: softer 720p, C: blurry 480p (C only upscales/denoises).
ANIME4K_MODES = {
    "A": ("Clamp_Highlights", "Restore_CNN_VL", "Upscale_CNN_x2_VL", "AutoDownscalePre_x2",
          "AutoDownscalePre_x4", "Upscale_CNN_x2_M"),
    "B": ("Clamp_Highlights", "Restore_CNN_Soft_VL", "Upscale_CNN_x2_VL", "AutoDownscalePre_x2",
          "AutoDownscalePre_x4", "Upscale_CNN_x2_M"),
    "C": ("Clamp_Highlights", "Upscale_Denoise_CNN_x2_VL", "AutoDownscalePre_x2",
          "AutoDownscalePre_x4", "Upscale_CNN_x2_M"),
}


def anime4k_mode(height: int) -> str:
    """The mode Anime4K recommends for a source of this height."""
    return "A" if height >= 900 else "B" if height >= 600 else "C"


def anime4k_shader(mode: str) -> Path:
    """One shader file with every stage of ``mode`` (libplacebo takes a single file)."""
    from flicker.paths import config_dir
    if mode not in ANIME4K_MODES:
        raise ValueError(f"unknown Anime4K mode {mode!r}")
    src = anime4k_dir()
    parts = []
    for name in ANIME4K_MODES[mode]:
        f = src / f"Anime4K_{name}.glsl"
        if not f.is_file():
            raise AIMissing("Anime4K")
        parts.append(f.read_text("utf-8"))
    text = "\n\n".join(parts)
    out = config_dir() / "cache" / f"anime4k-mode-{mode}.glsl"
    with _shader_lock:          # parallel jobs may build their commands at the same time
        try:
            current = out.read_text("utf-8") if out.is_file() else None
        except OSError:
            current = None
        if current != text:
            import tempfile
            out.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=out.parent, suffix=".tmp")
            with open(fd, "w", encoding="utf-8") as f:
                f.write(text)
            try:
                Path(tmp).replace(out)
            except OSError:         # another Flicker process has it open: it's identical
                Path(tmp).unlink(missing_ok=True)
    return out


_shader_lock = threading.Lock()


def filter_path(path: Path | str) -> str:
    """A file path written so it survives inside an FFmpeg filter argument."""
    return (str(path).replace("\\", "/").replace(":", "\\:").replace("'", "\\'"))


def player_matrix(width: int, height: int, color_space: str = "") -> str:
    """The colour matrix players use for a video: its tag, or for untagged video BT.709
    when it is HD and BT.601 when SD. Named the way FFmpeg's scale filter wants it."""
    if color_space:
        return {"smpte170m": "bt601", "bt470bg": "bt601", "bt2020nc": "bt2020",
                "bt2020c": "bt2020", "smpte240m": "smpte240m", "fcc": "fcc"}.get(
                    color_space, "bt709")
    return "bt709" if width >= 1280 or height > 576 else "bt601"


# Output tags for frames the AI pipeline converts back to video (always BT.709, which is
# also what the encoder is told to convert with), so players never have to guess.
BT709_OUT = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
             "-color_range", "tv"]


def color_tags(width: int, height: int, color_space: str = "", color_range: str = "") -> str:
    """setparams for a video's colours. Untagged video is read the way players do (BT.709
    for HD, BT.601 for SD), so libplacebo keeps the colours exactly (it otherwise guesses
    differently from how the file was made)."""
    if color_space:
        space = color_space
    else:
        space = "bt709" if width >= 1280 or height > 576 else "smpte170m"
    prim = {"bt709": "bt709", "smpte170m": "smpte170m", "bt470bg": "bt470bg",
            "bt2020nc": "bt2020", "bt2020c": "bt2020"}.get(space, "bt709")
    trc = {"bt709": "bt709", "smpte170m": "smpte170m", "bt470bg": "smpte170m",
           "bt2020nc": "bt2020-10", "bt2020c": "bt2020-10"}.get(space, "bt709")
    return (f"setparams=colorspace={space}:color_primaries={prim}:color_trc={trc}"
            f":range={color_range or 'tv'}")


ANIME4K_HW = ["-init_hw_device", "vulkan=flickervk", "-filter_hw_device", "flickervk"]


def anime4k_filter(width: int, height: int, factor: int, color_space: str = "",
                   color_range: str = "", rgb_input: bool = False) -> str:
    """FFmpeg filters that upscale a ``width`` x ``height`` video ``factor``x with Anime4K.

    Needs ANIME4K_HW before the inputs. Output is yuv420p in system memory, ready for any
    encoder or further filters. ``rgb_input``: the frames are RGB (the AI frame pipeline),
    so convert them with the same colour matrix the tags then name.
    """
    if factor > MODELS["anime4k"].max_factor:
        raise ValueError("Anime4K upscales up to 4x")
    shader = filter_path(anime4k_shader(anime4k_mode(height)))
    ow, oh = even(width * factor), even(height * factor)
    if rgb_input:
        tags = color_tags(width, height, "bt709", "tv")
        to_yuv = "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"
    else:
        tags = color_tags(width, height, color_space, color_range)
        to_yuv = "format=yuv420p"
    return (f"{to_yuv},{tags},hwupload,"
            f"libplacebo=w={ow}:h={oh}:custom_shader_path='{shader}':format=yuv420p,"
            f"hwdownload,format=yuv420p")


def interpolate_dir(src: Path, dst: Path, count: int, gpu: int | None = None,
                    job=None) -> None:
    """Make ``count`` evenly spaced frames from the frames in ``src``.

    Output frame i shows time i * len(src) / count (in source frames), so with
    count = n * k, outputs i*k are the originals and the ones after the last original
    just repeat it (callers drop those).
    """
    exe = rife_exe()
    if not exe.is_file():
        raise AIMissing("frame interpolation")
    dst.mkdir(parents=True, exist_ok=True)
    _run([str(exe), "-i", str(src), "-o", str(dst), "-n", str(count),
          "-m", str(rife_model_dir()), "-f", "%08d.png", *_gpu_args(gpu)], job)


def passes_needed(factor: int) -> int:
    return max(1, math.ceil(math.log(factor, 4)))
