"""Image conversion and privacy cleaning with Pillow (in-process, no FFmpeg)."""
from __future__ import annotations

import io
import os
import struct
from pathlib import Path

from flicker.tools.errors import ToolError
from flicker.tools.formats import Target
from flicker.tools.naming import output_path

_heif_ready = False


def _open(path: str):
    """Open any supported image, registering the HEIC/AVIF plugin on first use."""
    global _heif_ready
    from PIL import Image, UnidentifiedImageError
    if not _heif_ready:
        try:
            from pillow_heif import register_heif_opener
            register_heif_opener()
        except ImportError:
            pass
        _heif_ready = True
    try:
        img = Image.open(path)
        img.load() if not getattr(img, "is_animated", False) else None
        return img
    except FileNotFoundError:
        raise ToolError("The file doesn't exist (it may have been moved or deleted).") from None
    except (UnidentifiedImageError, OSError) as e:
        raise ToolError("This image couldn't be read. It may be damaged or an unsupported "
                        "format.", str(e)) from None


ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
_QUALITY = {"smallest": 60, "balanced": 82, "best": 95}
_PIL_FORMAT = {".png": "PNG", ".jpg": "JPEG", ".webp": "WEBP", ".avif": "AVIF",
               ".heic": "HEIF", ".bmp": "BMP", ".tiff": "TIFF", ".gif": "GIF", ".ico": "ICO"}
_NO_ALPHA = {".jpg", ".bmp"}


def _flatten(img):
    """Composite transparency onto white for formats without alpha (JPG, BMP)."""
    from PIL import Image
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.getchannel("A"))
        return bg
    return img.convert("RGB") if img.mode not in ("RGB", "L") else img


def convert_image(src: str, target: Target, quality: str = "balanced",
                  image_quality: int | None = None, out_dir: str | None = None,
                  keep_metadata: bool = True, max_size: tuple[int, int] | None = None,
                  suffix: str = "converted") -> tuple[Path, list[str]]:
    """Convert one image; returns (output path, notes). Writes via a temp file."""
    img = _open(src)
    ext = target.ext
    fmt = _PIL_FORMAT[ext]
    q = image_quality or _QUALITY.get(quality, 82)
    notes: list[str] = []
    save: dict = {}
    animated = getattr(img, "is_animated", False) and ext in (".gif", ".webp", ".avif")
    if getattr(img, "is_animated", False) and not animated:
        notes.append("Only the first frame was kept (this format can't animate).")

    if keep_metadata:
        if exif := img.info.get("exif"):
            if ext in (".jpg", ".webp", ".png", ".avif", ".heic", ".tiff"):
                save["exif"] = exif
        if icc := img.info.get("icc_profile"):
            save["icc_profile"] = icc  # keeps colours correct (e.g. Display P3 photos)

    if not animated:
        img = img.copy() if img.mode != "P" else img.convert("RGBA")
        if max_size:
            from PIL import Image
            img.thumbnail(max_size, Image.Resampling.LANCZOS)
        if ext in _NO_ALPHA:
            img = _flatten(img)
        elif ext == ".gif":
            img = img.convert("P", palette=1, colors=256)  # adaptive palette
        elif img.mode in ("I;16", "I", "F") and ext != ".tiff":
            img = img.convert("RGB")

    if ext in (".jpg", ".webp", ".avif", ".heic"):
        save["quality"] = q
    if ext == ".jpg":
        save.update(optimize=True, progressive=True)
    if ext == ".png":
        save["optimize"] = quality != "best" and img.width * img.height < 4_000_000
    if ext == ".webp":
        save["method"] = 4
    if ext == ".ico":
        w, h = img.size
        save["sizes"] = [s for s in ICO_SIZES if s[0] <= max(w, h)] or [(16, 16)]
        if w != h:
            notes.append("The image isn't square, so the icon is padded.")
            from PIL import Image
            side = max(w, h)
            sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
            sq.paste(img.convert("RGBA"), ((side - w) // 2, (side - h) // 2))
            img = sq
    if animated:
        save.update(save_all=True, loop=img.info.get("loop", 0),
                    duration=img.info.get("duration", 100))

    final = output_path(src, ext, out_dir, suffix)
    temp = final.with_name(f".{final.stem}.flicker-part{final.suffix}")
    try:
        img.save(temp, fmt, **save)
        os.replace(temp, final)
    except (OSError, ValueError, KeyError) as e:
        temp.unlink(missing_ok=True)
        raise ToolError(f"Couldn't save as {target.label}.", str(e)) from None
    return final, notes


# --------------------------------------------------------------------------- resize / rotate
RESIZE_PRESETS = {"3840 px (4K)": 3840, "1920 px (Full HD)": 1920, "1280 px": 1280,
                  "800 px": 800, "400 px": 400}


def resize_image(src: str, percent: float | None = None, max_w: int | None = None,
                 max_h: int | None = None, out_dir: str | None = None) -> tuple[Path, list[str]]:
    """Scale by ``percent`` or to fit inside ``max_w`` x ``max_h`` (never upscales)."""
    from PIL import Image, ImageOps
    img = _open(src)
    animated = getattr(img, "is_animated", False)
    if not animated:
        img = ImageOps.exif_transpose(img)      # bake rotation in, so the size is right
    w, h = img.size
    if percent:
        scale = percent / 100
    else:
        scale = min((max_w or w) / w, (max_h or h) / h)
    notes = []
    if scale >= 1:
        scale = 1
        notes.append("Already smaller than that; kept the original size.")
    size = (max(1, round(w * scale)), max(1, round(h * scale)))
    ext = Path(src).suffix.lower()
    ext = {".jpeg": ".jpg", ".jfif": ".jpg", ".tif": ".tiff"}.get(ext, ext)
    if ext not in _PIL_FORMAT:
        ext = ".png"
    final = output_path(src, ext, out_dir, "resized")
    temp = final.with_name(f".{final.stem}.flicker-part{final.suffix}")
    save: dict = {}
    if ext in (".jpg", ".webp", ".avif", ".heic"):
        save["quality"] = 90
    if icc := img.info.get("icc_profile"):
        save["icc_profile"] = icc
    exif = img.getexif()
    if exif:
        exif.pop(0x0112, None)                  # orientation is now baked in
        if ext in (".jpg", ".webp", ".png", ".tiff", ".avif", ".heic"):
            save["exif"] = exif.tobytes()
    try:
        if animated:
            from PIL import ImageSequence
            frames = [f.convert("RGBA").resize(size, Image.Resampling.LANCZOS)
                      for f in ImageSequence.Iterator(img)]
            frames[0].save(temp, _PIL_FORMAT[ext], save_all=True, append_images=frames[1:],
                           loop=img.info.get("loop", 0), duration=img.info.get("duration", 100))
        else:
            out = img.resize(size, Image.Resampling.LANCZOS) if scale < 1 else img
            if ext in _NO_ALPHA:
                out = _flatten(out)
            out.save(temp, _PIL_FORMAT[ext], **save)
        os.replace(temp, final)
    except (OSError, ValueError) as e:
        temp.unlink(missing_ok=True)
        raise ToolError("Couldn't save the resized image.", str(e)) from None
    return final, notes


def rotate_image(src: str, op: str, out_dir: str | None = None) -> tuple[Path, list[str]]:
    """JPEG: lossless (orientation flag). Others: pixels are transformed and re-saved."""
    from PIL import Image, ImageOps
    from flicker.tools import exif as exif_mod
    ext = Path(src).suffix.lower()
    out_ext = {".jpeg": ".jpg", ".jfif": ".jpg", ".tif": ".tiff"}.get(ext, ext)
    final = output_path(src, out_ext, out_dir, "rotated")
    if ext in (".jpg", ".jpeg", ".jfif"):
        exif_mod.rotate_by_flag(src, str(final), op)
        return final, ["Rotated losslessly (orientation flag)."]
    tr = {"rotate-right": Image.Transpose.ROTATE_270, "rotate-left": Image.Transpose.ROTATE_90,
          "rotate-180": Image.Transpose.ROTATE_180, "flip-h": Image.Transpose.FLIP_LEFT_RIGHT,
          "flip-v": Image.Transpose.FLIP_TOP_BOTTOM}[op]
    img = ImageOps.exif_transpose(_open(src)).transpose(tr)
    save: dict = {}
    if out_ext in (".webp", ".avif", ".heic"):
        save["quality"] = 95
    if icc := img.info.get("icc_profile"):
        save["icc_profile"] = icc
    temp = final.with_name(f".{final.stem}.flicker-part{final.suffix}")
    img.save(temp, _PIL_FORMAT.get(out_ext, "PNG"), **save)
    os.replace(temp, final)
    lossless = out_ext in (".png", ".bmp", ".tiff", ".gif")
    return final, ["Rotated." if lossless else "Rotated (re-saved at high quality)."]


# --------------------------------------------------------------------------- privacy clean
# JPEG APPn segments that carry metadata. APP0 (JFIF) and APP2 (ICC colour profile) and
# APP14 (Adobe colour transform) are kept because removing them changes how the image looks.
_JPEG_DROP = {0xE1, 0xED, 0xFE} | set(range(0xE3, 0xED)) | {0xEF}
_PNG_DROP = {b"tEXt", b"zTXt", b"iTXt", b"eXIf", b"tIME"}


def strip_jpeg(data: bytes) -> bytes:
    """Remove EXIF/XMP/IPTC/comments from a JPEG without re-encoding the pixels."""
    if data[:2] != b"\xff\xd8":
        raise ToolError("This doesn't look like a JPEG file.")
    out = io.BytesIO()
    out.write(b"\xff\xd8")
    i = 2
    while i < len(data):
        if data[i] != 0xFF:
            raise ToolError("The JPEG file is damaged.")
        marker = data[i + 1]
        if marker == 0xFF:          # fill byte
            i += 1
            continue
        if marker == 0xDA:          # start of scan: the rest is image data
            out.write(data[i:])
            break
        length = struct.unpack(">H", data[i + 2:i + 4])[0]
        if marker not in _JPEG_DROP:
            out.write(data[i:i + 2 + length])
        i += 2 + length
    return out.getvalue()


def strip_png(data: bytes) -> bytes:
    """Remove text/EXIF/time chunks from a PNG without touching the pixels."""
    sig = b"\x89PNG\r\n\x1a\n"
    if data[:8] != sig:
        raise ToolError("This doesn't look like a PNG file.")
    out = io.BytesIO()
    out.write(sig)
    i = 8
    while i < len(data):
        length = struct.unpack(">I", data[i:i + 4])[0]
        ctype = data[i + 4:i + 8]
        end = i + 12 + length
        if ctype not in _PNG_DROP:
            out.write(data[i:end])
        i = end
        if ctype == b"IEND":
            break
    return out.getvalue()


def strip_image_metadata(src: str, out_dir: str | None = None) -> tuple[Path, list[str]]:
    """Privacy clean: JPEG/PNG losslessly, other formats via a high-quality re-save."""
    p = Path(src)
    ext = p.suffix.lower()
    final = output_path(src, ".jpg" if ext in (".jpeg", ".jfif") else ext, out_dir, "clean")
    if ext in (".jpg", ".jpeg", ".jfif", ".png"):
        try:
            data = p.read_bytes()
        except FileNotFoundError:
            raise ToolError("The file doesn't exist (it may have been moved or deleted).") \
                from None
        cleaned = strip_png(data) if ext == ".png" else strip_jpeg(data)
        final.write_bytes(cleaned)
        return final, ["Removed metadata losslessly."]
    from flicker.tools.formats import IMAGE, Target as T
    target = T(ext.lstrip("."), ext.upper().lstrip("."), IMAGE, ext)
    if ext not in _PIL_FORMAT:
        raise ToolError(f"Removing metadata from {ext} files isn't supported.")
    out, _ = convert_image(src, target, quality="best", out_dir=out_dir,
                           keep_metadata=False, suffix="clean")
    return out, ["Re-saved at high quality without metadata."]
