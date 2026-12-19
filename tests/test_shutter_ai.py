"""Shutter: duplicate finder, plus the AI photo tools when their models are present."""
import os

import pytest
from PIL import Image, ImageEnhance

from shutter import duplicates as D


def picture(seed: int, size=(320, 240)) -> Image.Image:
    import random
    r = random.Random(seed)
    im = Image.new("RGB", size)
    px = im.load()
    blobs = [(r.randrange(size[0]), r.randrange(size[1]), r.randrange(30, 120),
              tuple(r.randrange(256) for _ in range(3))) for _ in range(6)]
    for y in range(size[1]):
        for x in range(size[0]):
            c = [40, 40, 40]
            for bx, by, rad, col in blobs:
                if (x - bx) ** 2 + (y - by) ** 2 < rad * rad:
                    c = list(col)
            px[x, y] = tuple(c)
    return im


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    d = tmp_path_factory.mktemp("dups")
    a = picture(1)
    a.save(d / "a.png")
    (d / "sub").mkdir()
    (d / "sub" / "a_copy.png").write_bytes((d / "a.png").read_bytes())
    a.resize((160, 120)).save(d / "a_small.jpg", quality=70)
    ImageEnhance.Brightness(a).enhance(1.08).save(d / "a_bright.jpg")
    picture(2).save(d / "b.png")
    a.transpose(Image.Transpose.FLIP_LEFT_RIGHT).save(d / "a_mirror.png")
    (d / "notes.txt").write_text("not a photo")
    return d


def names(g):
    return sorted(os.path.basename(p.path) for p in g.photos)


def test_finds_files_in_subfolders(folder):
    files = D.photo_files(str(folder))
    assert len(files) == 6 and not any(f.endswith(".txt") for f in files)
    assert len(D.photo_files(str(folder), recursive=False)) == 5


def test_exact_mode_only_groups_identical_files(folder):
    groups = D.group(D.scan(D.photo_files(str(folder))), D.STRICTNESS["exact"])
    assert [names(g) for g in groups] == [["a.png", "a_copy.png"]]


def test_same_picture_mode_catches_resized_and_resaved(folder):
    groups = D.group(D.scan(D.photo_files(str(folder))), D.STRICTNESS["very"])
    assert [names(g) for g in groups] == [["a.png", "a_bright.jpg", "a_copy.png", "a_small.jpg"]]
    g = groups[0]
    assert g.keep.width == 320                    # the full-size copy is the one kept
    assert g.photos[0] is g.keep


def test_size_and_dimensions_are_real(folder):
    ph = D.fingerprint(str(folder / "a_small.jpg"))
    assert (ph.width, ph.height) == (160, 120) and ph.size > 0


def test_unreadable_files_are_skipped(tmp_path):
    bad = tmp_path / "broken.jpg"
    bad.write_bytes(b"not really a jpeg")
    assert D.fingerprint(str(bad)) is None


def test_grouping_many_photos_is_fast():
    import random
    import time
    r = random.Random(3)
    photos = [D.Photo(str(i), 1, 1, 1, 0, r.getrandbits(64)) for i in range(20000)]
    t = time.time()
    D.group(photos, D.STRICTNESS["similar"])
    assert time.time() - t < 5


# ------------------------------------------------------------------- AI (models needed)
# The tests get an empty settings folder; use the real models folder (read at import,
# before that happens) so nothing is downloaded during a test run.
from shutter import ai_photo as _ai  # noqa: E402
REAL_MODELS = _ai.models_dir()


def _have(key):
    return (REAL_MODELS / _ai.MODELS[key].file).is_file()


@pytest.fixture
def real_models(monkeypatch):
    monkeypatch.setattr(_ai, "models_dir", lambda: REAL_MODELS)


needs_models = pytest.mark.skipif(
    os.environ.get("CI", "").lower() == "true" or not all(
        _have(k) for k in ("background", "gfpgan", "faces")),
    reason="needs the downloaded photo AI models")


@needs_models
def test_remove_background_gives_transparent_edges(real_models):
    from shutter import ai_photo
    im = Image.new("RGB", (400, 300), (230, 230, 230))
    from PIL import ImageDraw
    ImageDraw.Draw(im).ellipse((120, 60, 280, 240), fill=(200, 30, 30))
    out = ai_photo.remove_background(im)
    assert out.mode == "RGBA" and out.size == im.size
    a = out.getchannel("A")
    assert a.getpixel((5, 5)) < 40 and a.getpixel((200, 150)) > 200


@needs_models
def test_restore_without_faces_returns_same_size(real_models):
    from shutter import ai_photo
    im = picture(5)
    out, n = ai_photo.restore_faces(im)
    assert n == 0 and out.size == im.size


def test_model_pins_are_complete():
    from shutter import ai_photo
    for m in ai_photo.MODELS.values():
        assert len(m.sha256) == 64 and m.url.startswith("https://github.com/")
