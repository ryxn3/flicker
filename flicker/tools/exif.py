"""Photo metadata: view EXIF/IPTC/XMP, edit common fields, remove GPS, rotate by flag.

JPEG and PNG are edited *losslessly*: only the metadata segment (JPEG APP1 "Exif",
PNG eXIf chunk) is rewritten; the compressed pixels are copied byte for byte. Other
formats are re-saved by Pillow (TIFF stays lossless; WebP/AVIF/HEIC at quality 95).
"""
from __future__ import annotations

import io
import os
import re
import struct
import zlib
from pathlib import Path

from flicker.tools.errors import ToolError

EXIF_IFD, GPS_IFD = 0x8769, 0x8825
ORIENTATION, DATE_ORIGINAL = 0x0112, 0x9003
DESCRIPTION, ARTIST, COPYRIGHT = 0x010E, 0x013B, 0x8298
XP_TITLE, XP_AUTHOR = 0x9C9B, 0x9C9D
# Camera identification removed by "privacy clean" (location is removed too).
CAMERA_TAGS = {0x010F, 0x0110, 0x0131, 0xA430, 0xA431, 0xA433, 0xA434, 0xA435}
CAMERA_EXIF_TAGS = {0x927C, 0xA420, 0xA430, 0xA431, 0xA433, 0xA434, 0xA435}

EDITABLE = ("title", "description", "author", "copyright", "date_taken")
LABELS = {"title": "Title", "description": "Description", "author": "Author",
          "copyright": "Copyright", "date_taken": "Date taken"}
LOSSLESS_EXTS = {".jpg", ".jpeg", ".jfif", ".png"}


def _open(path: str):
    from flicker.tools.images import _open as open_image
    return open_image(path)


def _xp_decode(v) -> str:
    if isinstance(v, tuple):
        v = bytes(v)
    if isinstance(v, bytes):
        return v.decode("utf-16-le", "replace").rstrip("\x00")
    return str(v)


def _xp_encode(s: str) -> bytes:
    return s.encode("utf-16-le") + b"\x00\x00"


def _text(v) -> str:
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace").rstrip("\x00")
    return str(v).rstrip("\x00")


# =========================================================================== reading
def read(path: str) -> dict:
    """{"fields": {editable...}, "sections": {"EXIF": {...}, "GPS": {...}, ...},
        "has_gps": bool, "orientation": int}"""
    from PIL import ExifTags, IptcImagePlugin
    img = _open(path)
    exif = img.getexif()
    sub = exif.get_ifd(EXIF_IFD)
    gps = exif.get_ifd(GPS_IFD)
    fields = {
        "title": _xp_decode(exif.get(XP_TITLE, b"")),
        "description": _text(exif.get(DESCRIPTION, "")),
        "author": _text(exif.get(ARTIST, "")) or _xp_decode(exif.get(XP_AUTHOR, b"")),
        "copyright": _text(exif.get(COPYRIGHT, "")),
        "date_taken": _text(sub.get(DATE_ORIGINAL, "")),
    }
    sections: dict[str, dict[str, str]] = {"Image": {
        "Format": str(img.format), "Dimensions": f"{img.width} x {img.height}",
        "Mode": img.mode}}
    main = {ExifTags.TAGS.get(k, hex(k)): _short(v) for k, v in exif.items()
            if k not in (EXIF_IFD, GPS_IFD)}
    main.update({ExifTags.TAGS.get(k, hex(k)): _short(v) for k, v in sub.items()})
    if main:
        sections["EXIF"] = main
    if gps:
        sections["GPS (location)"] = {ExifTags.GPSTAGS.get(k, hex(k)): _short(v)
                                      for k, v in gps.items()}
        lat, lon = gps_coords(gps)
        if lat is not None:
            sections["GPS (location)"]["Position"] = f"{lat:.6f}, {lon:.6f}"
    try:
        iptc = IptcImagePlugin.getiptcinfo(img) or {}
        if iptc:
            sections["IPTC"] = {f"{a}:{b}": _short(v) for (a, b), v in iptc.items()}
    except (SyntaxError, OSError, TypeError):
        pass
    xmp = img.info.get("xmp") or img.info.get("XML:com.adobe.xmp")
    if xmp:
        sections["XMP"] = {"Raw": _text(xmp)[:4000]}
    return {"fields": fields, "sections": sections, "has_gps": bool(gps),
            "orientation": int(exif.get(ORIENTATION, 1) or 1)}


def _short(v) -> str:
    if isinstance(v, bytes):
        return f"<{len(v)} bytes>" if len(v) > 64 or not v.isascii() else _text(v)
    s = str(v)
    return s if len(s) < 200 else s[:200] + "..."


def gps_coords(gps) -> tuple[float | None, float | None]:
    try:
        def deg(vals, ref):
            d, m, s = (float(x) for x in vals)
            v = d + m / 60 + s / 3600
            return -v if ref in ("S", "W") else v
        return deg(gps[2], gps.get(1, "N")), deg(gps[4], gps.get(3, "E"))
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return None, None


# =========================================================================== editing
def _apply(exif, changes: dict[str, str], remove_gps: bool, remove_camera: bool) -> None:
    for key, value in changes.items():
        if key == "title":
            exif.pop(XP_TITLE, None)
            if value:
                exif[XP_TITLE] = _xp_encode(value)
        elif key == "description":
            exif.pop(DESCRIPTION, None)
            if value:
                exif[DESCRIPTION] = value
        elif key == "author":
            exif.pop(ARTIST, None)
            exif.pop(XP_AUTHOR, None)
            if value:
                exif[ARTIST] = value
                exif[XP_AUTHOR] = _xp_encode(value)
        elif key == "copyright":
            exif.pop(COPYRIGHT, None)
            if value:
                exif[COPYRIGHT] = value
        elif key == "date_taken":
            sub = exif.get_ifd(EXIF_IFD)
            sub.pop(DATE_ORIGINAL, None)
            if value:
                if not re.fullmatch(r"\d{4}:\d\d:\d\d \d\d:\d\d:\d\d", value):
                    raise ToolError("Use the date format YYYY:MM:DD HH:MM:SS.")
                sub[DATE_ORIGINAL] = value
    if remove_gps:
        exif.get_ifd(GPS_IFD).clear()
        exif.pop(GPS_IFD, None)
    if remove_camera:
        for t in CAMERA_TAGS:
            exif.pop(t, None)
        sub = exif.get_ifd(EXIF_IFD)
        for t in CAMERA_EXIF_TAGS:
            sub.pop(t, None)


_XMP_GPS = re.compile(rb'\s(?:exif|drone-dji):GPS\w+="[^"]*"|<(?:exif|drone-dji):GPS(\w+)>.*?'
                      rb'</(?:exif|drone-dji):GPS\1>', re.S)


def _jpeg_replace_exif(data: bytes, exif_payload: bytes, strip_xmp_gps: bool) -> bytes:
    """Rewrite the APP1 Exif segment (inserting one if missing); everything else is kept."""
    if data[:2] != b"\xff\xd8":
        raise ToolError("This doesn't look like a JPEG file.")
    segs: list[bytes] = []
    i, inserted = 2, False
    new_app1 = b"\xff\xe1" + struct.pack(">H", len(exif_payload) + 2) + exif_payload
    if len(exif_payload) + 2 > 0xFFFF:
        raise ToolError("The metadata is too large for a JPEG file.")
    rest = b""
    while i < len(data):
        if data[i] != 0xFF:
            raise ToolError("The JPEG file is damaged.")
        marker = data[i + 1]
        if marker == 0xFF:
            i += 1
            continue
        if marker == 0xDA or marker in (0xD9,):
            rest = data[i:]
            break
        length = struct.unpack(">H", data[i + 2:i + 4])[0]
        seg = data[i:i + 2 + length]
        body = seg[4:]
        if marker == 0xE1 and body.startswith(b"Exif\x00\x00"):
            if not inserted:
                segs.append(new_app1)
                inserted = True
        elif marker == 0xE1 and strip_xmp_gps and body.startswith(b"http://ns.adobe.com/xap/"):
            ns, _, xml = body.partition(b"\x00")
            xml = _XMP_GPS.sub(b"", xml)
            body = ns + b"\x00" + xml
            segs.append(b"\xff\xe1" + struct.pack(">H", len(body) + 2) + body)
        else:
            if not inserted and marker not in (0xE0,):   # Exif goes right after JFIF
                segs.append(new_app1)
                inserted = True
            segs.append(seg)
        i += 2 + length
    if not inserted:
        segs.append(new_app1)
    return b"\xff\xd8" + b"".join(segs) + rest


def _png_replace_exif(data: bytes, tiff: bytes) -> bytes:
    sig = b"\x89PNG\r\n\x1a\n"
    if data[:8] != sig:
        raise ToolError("This doesn't look like a PNG file.")
    chunk = struct.pack(">I", len(tiff)) + b"eXIf" + tiff + \
        struct.pack(">I", zlib.crc32(b"eXIf" + tiff) & 0xFFFFFFFF)
    out, i, done = [sig], 8, False
    while i < len(data):
        length = struct.unpack(">I", data[i:i + 4])[0]
        ctype = data[i + 4:i + 8]
        end = i + 12 + length
        if ctype == b"eXIf":
            i = end
            continue
        if ctype == b"IDAT" and not done:   # eXIf must come before the image data
            out.append(chunk)
            done = True
        out.append(data[i:end])
        i = end
        if ctype == b"IEND":
            break
    return b"".join(out)


def save_exif(src: str, dest: str, exif, strip_xmp_gps: bool = False) -> bool:
    """Write ``exif`` into a copy of ``src`` at ``dest`` (may equal src). Returns True if
    lossless; False if the image had to be re-saved."""
    ext = Path(src).suffix.lower()
    payload = exif.tobytes()                       # starts with b"Exif\0\0"
    if not payload.startswith(b"Exif\x00\x00"):
        payload = b"Exif\x00\x00" + payload
    tmp = Path(dest).with_name(f".{Path(dest).stem}.flicker-part{Path(dest).suffix}")
    try:
        if ext in (".jpg", ".jpeg", ".jfif"):
            tmp.write_bytes(_jpeg_replace_exif(Path(src).read_bytes(), payload, strip_xmp_gps))
            lossless = True
        elif ext == ".png":
            tmp.write_bytes(_png_replace_exif(Path(src).read_bytes(), payload[6:]))
            lossless = True
        else:
            from flicker.tools.images import _PIL_FORMAT
            img = _open(src)
            fmt = _PIL_FORMAT.get(ext if ext != ".tif" else ".tiff")
            if not fmt:
                raise ToolError(f"Editing metadata of {ext} files isn't supported.")
            kw = {"exif": payload[6:] if fmt in ("PNG",) else payload}
            if fmt in ("WEBP", "AVIF", "HEIF"):
                kw["quality"] = 95
            if icc := img.info.get("icc_profile"):
                kw["icc_profile"] = icc
            img.save(tmp, fmt, **kw)
            lossless = fmt == "TIFF"
        os.replace(tmp, dest)
        return lossless
    finally:
        tmp.unlink(missing_ok=True)


def write(path: str, changes: dict[str, str], remove_gps: bool = False,
          dest: str | None = None) -> bool:
    """Edit fields in place (or into ``dest``). Returns True if done losslessly."""
    img = _open(path)
    exif = img.getexif()
    _apply(exif, {k: v.strip() for k, v in changes.items() if k in EDITABLE}, remove_gps, False)
    img.close()
    return save_exif(path, dest or path, exif, strip_xmp_gps=remove_gps)


def clean(path: str, dest: str, camera: bool = True) -> bool:
    """Remove location (and, with ``camera``, camera/lens/serial info) into ``dest``."""
    img = _open(path)
    exif = img.getexif()
    _apply(exif, {}, remove_gps=True, remove_camera=camera)
    img.close()
    return save_exif(path, dest, exif, strip_xmp_gps=True)


# =========================================================================== orientation
# EXIF orientation -> 2x2 matrix mapping stored pixels to displayed pixels (x right, y down).
_ORIENT = {1: (1, 0, 0, 1), 2: (-1, 0, 0, 1), 3: (-1, 0, 0, -1), 4: (1, 0, 0, -1),
           5: (0, 1, 1, 0), 6: (0, -1, 1, 0), 7: (0, -1, -1, 0), 8: (0, 1, -1, 0)}
_FROM_MATRIX = {v: k for k, v in _ORIENT.items()}
OPS = {"rotate-right": (0, -1, 1, 0), "rotate-left": (0, 1, -1, 0), "rotate-180": (-1, 0, 0, -1),
       "flip-h": (-1, 0, 0, 1), "flip-v": (1, 0, 0, -1)}
OP_LABELS = {"rotate-right": "Rotate 90° right", "rotate-left": "Rotate 90° left",
             "rotate-180": "Rotate 180°", "flip-h": "Flip horizontally",
             "flip-v": "Flip vertically"}


def _mul(a, b):
    return (a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3],
            a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3])


def compose(orientation: int, op: str) -> int:
    """New EXIF orientation after applying ``op`` to how the image currently looks."""
    return _FROM_MATRIX[_mul(OPS[op], _ORIENT.get(orientation, _ORIENT[1]))]


def rotate_by_flag(src: str, dest: str, op: str) -> None:
    """Lossless rotate/flip for JPEG: only the orientation tag changes."""
    img = _open(src)
    exif = img.getexif()
    exif[ORIENTATION] = compose(int(exif.get(ORIENTATION, 1) or 1), op)
    img.close()
    save_exif(src, dest, exif)


def to_bytes(img) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()
