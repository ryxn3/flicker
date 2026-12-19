"""Photo editor model and renderer (Pillow), plus AI image upscaling.

:func:`render` applies a :class:`PhotoEdit` to an image. The editor calls it on a small
preview copy as you drag sliders, and on the full image when you save, so the preview
matches the result (AI upscaling only happens on save; it takes seconds to minutes).

Order: orientation -> rotate/flip -> straighten -> crop -> AI upscale -> light -> colour
-> effects (sharpen, blur, vignette, grain) -> resize.
"""
from __future__ import annotations

import math
import os
import shutil
import tempfile
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from flicker.tools import ai
from flicker.tools.errors import ToolError

# Slider ranges are -100..100 unless noted (0 = unchanged), like most photo editors.
ADJUSTMENTS = (
    # key, label, group, min, max
    ("exposure", "Exposure", "Light", -300, 300),           # hundredths of a stop
    ("contrast", "Contrast", "Light", -100, 100),
    ("highlights", "Highlights", "Light", -100, 100),
    ("shadows", "Shadows", "Light", -100, 100),
    ("whites", "Whites", "Light", -100, 100),
    ("blacks", "Blacks", "Light", -100, 100),
    ("temperature", "Temperature", "Color", -100, 100),
    ("tint", "Tint", "Color", -100, 100),
    ("vibrance", "Vibrance", "Color", -100, 100),
    ("saturation", "Saturation", "Color", -100, 100),
    ("hue", "Hue", "Color", -180, 180),
    ("sharpen", "Sharpen", "Effects", 0, 100),
    ("blur", "Blur", "Effects", 0, 100),
    ("vignette", "Vignette", "Effects", -100, 100),
    ("grain", "Grain", "Effects", 0, 100),
)

FILTERS: dict[str, dict] = {
    "Original": {},
    "Vivid": {"contrast": 20, "vibrance": 40, "saturation": 10},
    "Warm": {"temperature": 35, "vibrance": 10},
    "Cool": {"temperature": -35, "tint": -5},
    "Black & white": {"saturation": -100, "contrast": 25},
    "Noir": {"saturation": -100, "contrast": 55, "blacks": -30, "vignette": 45, "grain": 20},
    "Sepia": {"saturation": -100, "temperature": 0, "sepia": 1},
    "Fade": {"contrast": -30, "blacks": 35, "saturation": -15},
    "Matte": {"contrast": -15, "blacks": 25, "highlights": -20, "temperature": 10},
    "Punch": {"contrast": 35, "saturation": 20, "shadows": 15, "vignette": 20},
}


@dataclass
class PhotoEdit:
    exposure: int = 0
    contrast: int = 0
    highlights: int = 0
    shadows: int = 0
    whites: int = 0
    blacks: int = 0
    temperature: int = 0
    tint: int = 0
    vibrance: int = 0
    saturation: int = 0
    hue: int = 0
    sharpen: int = 0
    blur: int = 0
    vignette: int = 0
    grain: int = 0
    sepia: int = 0                  # 0/1 (set by the Sepia filter)
    rotate: int = 0                 # 0/90/180/270 clockwise
    flip_h: bool = False
    flip_v: bool = False
    straighten: float = 0.0         # degrees, -45..45
    crop: tuple[float, float, float, float] | None = None   # x, y, w, h as fractions
    upscale: int = 0                # AI factor (0 = off)
    upscale_model: str = "photo"
    upscale_denoise: str = "conservative"   # Real-CUGAN clean-up (anime model)
    resize_long: int = 0            # plain resize: longest side in px (0 = keep)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "PhotoEdit":
        names = {f.name for f in fields(cls)}
        d = {k: v for k, v in d.items() if k in names}
        if d.get("crop"):
            d["crop"] = tuple(d["crop"])
        return cls(**d)

    def is_default(self) -> bool:
        return self == PhotoEdit()

    def tone_is_default(self) -> bool:
        keys = [a[0] for a in ADJUSTMENTS] + ["sepia"]
        return all(getattr(self, k) == 0 for k in keys)


# --------------------------------------------------------------------------- geometry
def straighten_scale(w: int, h: int, degrees: float) -> float:
    """How much of a w x h image survives rotation by ``degrees`` without empty corners
    (same aspect ratio, centred)."""
    t = math.radians(abs(degrees))
    if t == 0:
        return 1.0
    c, s = math.cos(t), math.sin(t)
    return min(w / (w * c + h * s), h / (w * s + h * c))


def geometry(img, e: PhotoEdit):
    """Rotate, flip, straighten and crop."""
    from PIL import Image
    T = Image.Transpose
    if e.rotate == 90:
        img = img.transpose(T.ROTATE_270)
    elif e.rotate == 180:
        img = img.transpose(T.ROTATE_180)
    elif e.rotate == 270:
        img = img.transpose(T.ROTATE_90)
    if e.flip_h:
        img = img.transpose(T.FLIP_LEFT_RIGHT)
    if e.flip_v:
        img = img.transpose(T.FLIP_TOP_BOTTOM)
    if e.straighten:
        w, h = img.size
        s = straighten_scale(w, h, e.straighten)
        img = img.rotate(-e.straighten, resample=Image.Resampling.BICUBIC, expand=False)
        cw, ch = w * s, h * s
        img = img.crop((round((w - cw) / 2), round((h - ch) / 2),
                        round((w + cw) / 2), round((h + ch) / 2)))
    if e.crop:
        x, y, cw, ch = e.crop
        w, h = img.size
        box = (round(x * w), round(y * h), round((x + cw) * w), round((y + ch) * h))
        box = (max(0, box[0]), max(0, box[1]), min(w, box[2]), min(h, box[3]))
        if box[2] - box[0] >= 1 and box[3] - box[1] >= 1:
            img = img.crop(box)
    return img


def output_size(w: int, h: int, e: PhotoEdit) -> tuple[int, int]:
    """Size of the saved image for a w x h original (after orientation)."""
    if e.rotate in (90, 270):
        w, h = h, w
    if e.straighten:
        s = straighten_scale(w, h, e.straighten)
        w, h = round(w * s), round(h * s)
    if e.crop:
        w, h = max(1, round(e.crop[2] * w)), max(1, round(e.crop[3] * h))
    if e.upscale:
        w, h = w * e.upscale, h * e.upscale
    if e.resize_long and max(w, h) != e.resize_long:
        s = e.resize_long / max(w, h)
        w, h = max(1, round(w * s)), max(1, round(h * s))
    return w, h


# --------------------------------------------------------------------------- tone/colour
def _clamp(v: float) -> int:
    return 0 if v < 0 else 255 if v > 255 else int(v + 0.5)


def tone_luts(e: PhotoEdit) -> list[int]:
    """768-entry LUT (R, G, B) for exposure, contrast, highlights, shadows, whites,
    blacks, temperature and tint."""
    ev = 2 ** (e.exposure / 100)
    c = e.contrast / 100
    hi, sh, wh, bl = e.highlights / 100, e.shadows / 100, e.whites / 100, e.blacks / 100
    curve = []
    for i in range(256):
        x = min(1.0, i / 255 * ev) if ev >= 1 else i / 255 * ev
        x += sh * 0.45 * 4 * x * (1 - x) ** 2           # mostly dark tones
        x += hi * 0.45 * 4 * x * x * (1 - x)             # mostly bright tones
        x += bl * 0.2 * (1 - x) ** 4
        x += wh * 0.2 * x ** 4
        x = max(0.0, min(1.0, x))
        if c:
            # S-curve around the middle (negative = flatter)
            x = x - c * 0.6 * math.sin(2 * math.pi * x) / (2 * math.pi)
        curve.append(max(0.0, min(1.0, x)))
    t, m = e.temperature / 100, e.tint / 100
    gains = (1 + 0.18 * t + 0.06 * m, 1 - 0.12 * m, 1 - 0.18 * t + 0.06 * m)
    lut: list[int] = []
    for g in gains:
        lut += [_clamp(v * 255 * g) for v in curve]
    return lut


def color(img, e: PhotoEdit):
    from PIL import Image, ImageEnhance, ImageOps
    alpha = img.getchannel("A") if img.mode == "RGBA" else None
    rgb = img.convert("RGB")
    if any((e.exposure, e.contrast, e.highlights, e.shadows, e.whites, e.blacks,
            e.temperature, e.tint)):
        rgb = rgb.point(tone_luts(e))
    if e.vibrance or e.hue:
        h, s, v = rgb.convert("HSV").split()
        if e.hue:
            shift = round(e.hue / 360 * 256)
            h = h.point([(i + shift) % 256 for i in range(256)])
        if e.vibrance:
            k = e.vibrance / 100
            # Boost dull colours more than already-saturated ones (skin stays natural).
            s = s.point([_clamp(i + k * i * (1 - i / 255) * 1.2) for i in range(256)])
        rgb = Image.merge("HSV", (h, s, v)).convert("RGB")
    if e.saturation:
        rgb = ImageEnhance.Color(rgb).enhance(1 + e.saturation / 100)
    if e.sepia:
        rgb = ImageOps.colorize(rgb.convert("L"), (40, 26, 13), (255, 240, 205), mid=(170, 130, 90))
    if alpha is not None:
        rgb.putalpha(alpha)
    return rgb


def effects(img, e: PhotoEdit, scale: float = 1.0):
    """Sharpen, blur, vignette, grain. ``scale`` = preview size / full size, so radii
    look the same in the preview as in the saved image."""
    from PIL import Image, ImageChops, ImageFilter
    alpha = img.getchannel("A") if img.mode == "RGBA" else None
    rgb = img.convert("RGB")
    if e.sharpen:
        rgb = rgb.filter(ImageFilter.UnsharpMask(radius=max(0.6, 2.0 * scale),
                                                 percent=int(e.sharpen * 2.5), threshold=2))
    if e.blur:
        long_side = max(rgb.size) / max(scale, 1e-6)
        rgb = rgb.filter(ImageFilter.GaussianBlur(e.blur / 100 * long_side / 100 * scale))
    if e.vignette:
        w, h = rgb.size
        g = Image.radial_gradient("L").resize((w, h), Image.Resampling.BILINEAR)
        amount = abs(e.vignette) / 100
        # 0 in the middle, rising towards the corners
        mask = g.point([_clamp(255 * amount * max(0.0, (i / 255 - 0.35) / 0.65) ** 1.6)
                        for i in range(256)])
        edge = Image.new("RGB", (w, h), (0, 0, 0) if e.vignette > 0 else (255, 255, 255))
        rgb = Image.composite(edge, rgb, mask)
    if e.grain:
        w, h = rgb.size
        sigma = e.grain / 100 * 40
        noise = Image.effect_noise((w, h), sigma).convert("RGB")
        rgb = ImageChops.add(rgb, noise, scale=1.0, offset=-128)
    if alpha is not None:
        rgb.putalpha(alpha)
    return rgb


def render(img, e: PhotoEdit, scale: float = 1.0, job=None):
    """Apply every edit. AI upscaling runs only when ``job`` is given (saving)."""
    from PIL import Image
    img = geometry(img, e)
    if e.upscale and job is not None:
        img = upscale_image(img, e.upscale, e.upscale_model, job, e.upscale_denoise)
    if not e.tone_is_default():
        img = color(img, e)
        img = effects(img, e, scale)
    if e.resize_long and job is not None:
        w, h = img.size
        if max(w, h) != e.resize_long:
            s = e.resize_long / max(w, h)
            img = img.resize((max(1, round(w * s)), max(1, round(h * s))),
                             Image.Resampling.LANCZOS)
    return img


# --------------------------------------------------------------------------- AI upscale
def upscale_image(img, factor: int, model: str = "photo", job=None,
                  denoise: str = "conservative"):
    """AI-upscale a Pillow image by exactly ``factor`` (transparency is kept)."""
    from PIL import Image
    if not ai.MODELS[model].images:
        raise ToolError(f"{ai.MODELS[model].label} is for videos; choose another model.")
    ai.require(model)
    w, h = img.size
    why = ai.image_limit_reason(w, h, factor)
    if why:
        raise ToolError(f"Can't upscale {factor}x: {why}.")
    alpha = img.getchannel("A") if img.mode in ("RGBA", "LA") else None
    work = Path(tempfile.mkdtemp(prefix="flicker-up-"))
    try:
        src = work / "in"
        src.mkdir()
        img.convert("RGB").save(src / "00000001.png", compress_level=1)
        for n, p in enumerate(ai.plan_passes(factor, model, denoise)):
            if job is not None:
                job.check()
            dst = work / f"p{n}"
            ai.upscale_dir(src, dst, p, job=job)
            if p.resize_after:
                f = dst / "00000001.png"
                with Image.open(f) as im:
                    im.load()
                    im.resize((round(im.width * p.resize_after), round(im.height * p.resize_after)),
                              Image.Resampling.LANCZOS).save(f, compress_level=1)
            src = dst
        with Image.open(src / "00000001.png") as im:
            out = im.convert("RGB")
        if out.size != (w * factor, h * factor):
            out = out.resize((w * factor, h * factor), Image.Resampling.LANCZOS)
        if alpha is not None:
            out.putalpha(alpha.resize(out.size, Image.Resampling.LANCZOS))
        return out
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --------------------------------------------------------------------------- saving
SAVE_FORMATS = {"jpg": ("JPEG", ".jpg"), "png": ("PNG", ".png"), "webp": ("WEBP", ".webp"),
                "tiff": ("TIFF", ".tiff"), "avif": ("AVIF", ".avif")}


def format_for(path: str) -> str:
    ext = Path(path).suffix.lower().lstrip(".")
    ext = {"jpeg": "jpg", "jfif": "jpg", "tif": "tiff"}.get(ext, ext)
    return ext if ext in SAVE_FORMATS else "png"


def save(img, src_path: str, out_path: str, quality: int = 92, keep_metadata: bool = True,
         original=None) -> Path:
    """Save atomically (temp file + rename), keeping EXIF/ICC unless asked not to."""
    from flicker.tools.images import _flatten
    out = Path(out_path)
    fmt_key = format_for(out_path)
    pil_fmt, _ext = SAVE_FORMATS[fmt_key]
    opts: dict = {}
    if fmt_key in ("jpg", "webp", "avif"):
        opts["quality"] = int(quality)
    if fmt_key == "jpg":
        opts["subsampling"] = 0 if quality >= 90 else 2
    if fmt_key == "png":
        opts["compress_level"] = 6
    if keep_metadata and original is not None:
        if icc := original.info.get("icc_profile"):
            opts["icc_profile"] = icc
        exif = original.getexif()
        if exif:
            exif.pop(0x0112, None)          # orientation is baked into the pixels
            opts["exif"] = exif.tobytes()
    if fmt_key == "jpg":
        img = _flatten(img)
    if max(img.size) > 16383 and fmt_key == "webp":
        raise ToolError("WebP images can't be wider or taller than 16,383 px. Save as PNG, "
                        "JPG or TIFF instead.")
    temp = out.with_name(f".{out.stem}.flicker-part{out.suffix}")
    try:
        img.save(temp, pil_fmt, **opts)
        os.replace(temp, out)
    except (OSError, ValueError) as e:
        temp.unlink(missing_ok=True)
        raise ToolError("Couldn't save the image.", str(e)) from None
    return out


def load(path: str):
    """Open with orientation applied, raising friendly errors."""
    from PIL import Image, ImageOps
    from flicker.tools.images import _open
    Image.MAX_IMAGE_PIXELS = ai.MAX_IMAGE_PIXELS * 2      # we create big ones ourselves
    img = _open(path)
    if getattr(img, "is_animated", False):
        img.seek(0)
    return img, ImageOps.exif_transpose(img).copy()
