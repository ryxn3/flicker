import pytest
from PIL import Image

from flicker.tools.formats import IMAGE, get_target
from flicker.tools.images import convert_image, strip_image_metadata

GPS_IFD = 0x8825


def _photo_with_exif(path):
    img = Image.new("RGB", (64, 48), (200, 50, 50))
    exif = Image.Exif()
    exif[0x010F] = "TestCam"                  # Make
    exif.get_ifd(GPS_IFD)[2] = (51.0, 30.0, 0.0)   # GPSLatitude
    img.save(path, "JPEG", exif=exif.tobytes(), quality=90)


def test_strip_jpeg_is_lossless(tmp_path):
    src = tmp_path / "photo.jpg"
    _photo_with_exif(src)
    assert Image.open(src).getexif()[0x010F] == "TestCam"
    out, notes = strip_image_metadata(str(src))
    assert out.name == "photo (clean).jpg" and "losslessly" in notes[0]
    cleaned = Image.open(out)
    assert not cleaned.getexif()
    # Pixel data identical: the entropy-coded scan was copied byte for byte.
    assert cleaned.tobytes() == Image.open(src).tobytes()


def test_strip_png_text(tmp_path):
    from PIL.PngImagePlugin import PngInfo
    src = tmp_path / "shot.png"
    meta = PngInfo()
    meta.add_text("Author", "Someone")
    Image.new("RGBA", (10, 10)).save(src, pnginfo=meta)
    assert Image.open(src).text["Author"] == "Someone"
    out, _ = strip_image_metadata(str(src))
    assert not Image.open(out).text


@pytest.mark.parametrize("fmt", ["png", "jpg", "webp", "avif", "bmp", "tiff", "gif", "heic"])
def test_convert_image_formats(tmp_path, fmt):
    src = tmp_path / "in.png"
    Image.new("RGBA", (40, 30), (10, 200, 30, 128)).save(src)
    out, _ = convert_image(str(src), get_target(fmt, IMAGE))
    assert out.exists() and out.suffix == get_target(fmt, IMAGE).ext
    if fmt == "heic":
        from pillow_heif import register_heif_opener
        register_heif_opener()
    assert Image.open(out).size == (40, 30)


def test_ico_has_multiple_sizes(tmp_path):
    src = tmp_path / "logo.png"
    Image.new("RGBA", (256, 200), (255, 160, 0, 255)).save(src)
    out, notes = convert_image(str(src), get_target("ico", IMAGE))
    sizes = Image.open(out).info["sizes"]
    assert (16, 16) in sizes and (256, 256) in sizes
    assert any("square" in n for n in notes)


def test_convert_keeps_exif(tmp_path):
    src = tmp_path / "photo.jpg"
    _photo_with_exif(src)
    out, _ = convert_image(str(src), get_target("webp", IMAGE))
    assert Image.open(out).getexif()[0x010F] == "TestCam"
