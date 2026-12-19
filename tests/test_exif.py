"""Photo metadata: lossless edits, location removal, orientation maths."""
import pytest
from PIL import Image, ImageOps

from flicker.tools import exif


def _photo(path, gps=True):
    img = Image.new("RGB", (40, 20), (255, 0, 0))
    img.paste((0, 0, 255), (0, 0, 10, 10))   # asymmetric so rotations are distinguishable
    e = Image.Exif()
    e[0x010F], e[0x0110] = "CamMaker", "CamModel"
    if gps:
        g = e.get_ifd(exif.GPS_IFD)
        g[1], g[2], g[3], g[4] = "N", (51.0, 30.0, 0.0), "W", (0.0, 7.0, 0.0)
    img.save(path, exif=e.tobytes(), quality=95)
    return path


def test_read_gps_position(tmp_path):
    info = exif.read(str(_photo(tmp_path / "p.jpg")))
    assert info["has_gps"]
    assert info["sections"]["GPS (location)"]["Position"] == "51.500000, -0.116667"


def test_lossless_edit_keeps_pixels(tmp_path):
    p = _photo(tmp_path / "p.jpg")
    raw_before = p.read_bytes()
    scan_before = raw_before[raw_before.index(b"\xff\xda"):]
    assert exif.write(str(p), {"title": "Tïtle", "author": "Me", "copyright": "(c) Me",
                               "date_taken": "2024:05:01 10:00:00"})
    f = exif.read(str(p))["fields"]
    assert f == {"title": "Tïtle", "description": "", "author": "Me", "copyright": "(c) Me",
                 "date_taken": "2024:05:01 10:00:00"}
    raw_after = p.read_bytes()
    assert raw_after[raw_after.index(b"\xff\xda"):] == scan_before   # compressed data identical


def test_bad_date_rejected(tmp_path):
    from flicker.tools.errors import ToolError
    with pytest.raises(ToolError):
        exif.write(str(_photo(tmp_path / "p.jpg")), {"date_taken": "yesterday"})


def test_remove_location_and_privacy_clean(tmp_path):
    p = _photo(tmp_path / "p.jpg")
    exif.write(str(p), {"title": "Keep"})
    exif.clean(str(p), str(tmp_path / "loc.jpg"), camera=False)
    loc = exif.read(str(tmp_path / "loc.jpg"))
    assert not loc["has_gps"] and loc["sections"]["EXIF"]["Make"] == "CamMaker"
    assert loc["fields"]["title"] == "Keep"
    exif.clean(str(p), str(tmp_path / "priv.jpg"), camera=True)
    priv = exif.read(str(tmp_path / "priv.jpg"))
    assert not priv["has_gps"] and "Make" not in priv["sections"].get("EXIF", {})


def test_png_lossless(tmp_path):
    p = tmp_path / "p.png"
    Image.new("RGBA", (8, 8), (1, 2, 3, 4)).save(p)
    assert exif.write(str(p), {"author": "A"})
    assert exif.read(str(p))["fields"]["author"] == "A"
    assert Image.open(p).getpixel((0, 0)) == (1, 2, 3, 4)


PIL_OPS = {"rotate-right": Image.Transpose.ROTATE_270, "rotate-left": Image.Transpose.ROTATE_90,
           "rotate-180": Image.Transpose.ROTATE_180, "flip-h": Image.Transpose.FLIP_LEFT_RIGHT,
           "flip-v": Image.Transpose.FLIP_TOP_BOTTOM}


@pytest.mark.parametrize("start", range(1, 9))
@pytest.mark.parametrize("op", list(PIL_OPS))
def test_orientation_composition_matches_pillow(tmp_path, start, op):
    """For every starting orientation, flag-rotation looks the same as rotating pixels."""
    src = Image.new("RGB", (6, 4))
    src.putdata([(x * 40, y * 60, (x + y) * 20) for y in range(4) for x in range(6)])
    e = Image.Exif()
    e[exif.ORIENTATION] = start
    p = tmp_path / "o.png"                     # PNG: lossless, so pixels compare exactly
    src.save(p, exif=e.tobytes())
    shown_before = ImageOps.exif_transpose(Image.open(p))
    e[exif.ORIENTATION] = exif.compose(start, op)
    src.save(p, exif=e.tobytes())
    shown_after = ImageOps.exif_transpose(Image.open(p))
    assert shown_after.tobytes() == shown_before.transpose(PIL_OPS[op]).tobytes()
