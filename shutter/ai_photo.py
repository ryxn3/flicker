"""AI photo tools in Shutter, run on this PC (GPU through DirectML on Windows):

* remove_background(): IS-Net (DIS) foreground segmentation -> PNG with transparency.
* restore_faces():     finds faces (YuNet), repairs each with GFPGAN 1.4 and blends it
                       back. Good for blurry, low-resolution or old scanned portraits.
                       It rebuilds faces; it doesn't remove scratches or tears.

The models (170-325 MB each) download into %APPDATA%/Flicker/models the first time a tool
is used, and are checked against the SHA-256 pinned below.
"""
from __future__ import annotations

import hashlib
import os
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PIL import Image

Progress = Callable[[float, str], None]


class PhotoAIError(Exception):
    pass


@dataclass(frozen=True)
class OnnxModel:
    file: str
    url: str
    sha256: str
    size_mb: int
    source: str


MODELS = {
    "background": OnnxModel(
        "isnet-general-use.onnx",
        "https://github.com/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx",
        "60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a", 170,
        "IS-Net (DIS), via rembg"),
    "gfpgan": OnnxModel(
        "gfpgan_1.4.onnx",
        "https://github.com/facefusion/facefusion-assets/releases/download/models-3.0.0/"
        "gfpgan_1.4.onnx",
        "accc4757b26bdb89b32b4d3500d4f79c9dff97c1dd7c7104bf9dcb95e3311385", 325,
        "GFPGAN 1.4 (Tencent ARC), ONNX conversion by FaceFusion"),
    "faces": OnnxModel(
        "face_detection_yunet_2023mar.onnx",
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/"
        "face_detection_yunet_2023mar.onnx",
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4", 1,
        "YuNet (OpenCV Zoo)"),
}


def models_dir() -> Path:
    from flicker.paths import config_dir
    d = config_dir() / "models"
    d.mkdir(exist_ok=True)
    return d


def model_file(key: str, progress: Progress | None = None,
               cancelled: Callable[[], bool] = lambda: False) -> Path:
    m = MODELS[key]
    dest = models_dir() / m.file
    if dest.is_file():
        return dest
    part = dest.with_suffix(".part")
    sha = hashlib.sha256()
    try:
        req = urllib.request.Request(m.url, headers={"User-Agent": "Shutter"})
        with urllib.request.urlopen(req, timeout=30) as r, open(part, "wb") as f:
            total = int(r.headers.get("Content-Length") or m.size_mb << 20)
            done = 0
            while chunk := r.read(1 << 20):
                if cancelled():
                    raise PhotoAIError("Cancelled.")
                f.write(chunk)
                sha.update(chunk)
                done += len(chunk)
                if progress:
                    progress(min(done / total, 1.0),
                             f"Downloading the AI model ({done >> 20} of {total >> 20} MB)")
        if sha.hexdigest() != m.sha256:
            raise PhotoAIError("The downloaded AI model is damaged. Please try again.")
        os.replace(part, dest)
    except OSError as e:
        raise PhotoAIError(f"Couldn't download the AI model: {e}") from e
    finally:
        part.unlink(missing_ok=True)
    return dest


_sessions: dict[str, object] = {}
_lock = threading.Lock()


def session(key: str, progress: Progress | None = None):
    """An ONNX Runtime session, on the GPU (DirectML) when there is one."""
    import onnxruntime as ort
    with _lock:
        if key not in _sessions:
            path = model_file(key, progress)
            wanted = ["DmlExecutionProvider", "CUDAExecutionProvider", "CPUExecutionProvider"]
            providers = [p for p in wanted if p in ort.get_available_providers()]
            opts = ort.SessionOptions()
            opts.log_severity_level = 3
            try:
                _sessions[key] = ort.InferenceSession(str(path), opts, providers=providers)
            except Exception:                                # noqa: BLE001 - GPU problem
                _sessions[key] = ort.InferenceSession(str(path), opts,
                                                      providers=["CPUExecutionProvider"])
        return _sessions[key]


def providers_in_use() -> list[str]:
    return sorted({p for s in _sessions.values() for p in s.get_providers()})


# ----------------------------------------------------------------------------- background
def background_mask(img: Image.Image, progress: Progress | None = None) -> Image.Image:
    """Alpha mask (L, same size): white = keep."""
    import numpy as np
    sess = session("background", progress)
    rgb = img.convert("RGB")
    x = np.asarray(rgb.resize((1024, 1024), Image.Resampling.BICUBIC), np.float32) / 255.0
    x = (x - 0.5) / 1.0                                   # IS-Net's normalisation
    x = x.transpose(2, 0, 1)[None]
    out = sess.run(None, {sess.get_inputs()[0].name: x})[0][0, 0]
    lo, hi = float(out.min()), float(out.max())
    out = (out - lo) / (hi - lo + 1e-8)
    mask = Image.fromarray((out * 255).clip(0, 255).astype(np.uint8), "L")
    return mask.resize(img.size, Image.Resampling.BICUBIC)


def remove_background(img: Image.Image, progress: Progress | None = None) -> Image.Image:
    rgba = img.convert("RGBA")
    rgba.putalpha(background_mask(img, progress))
    return rgba


# ----------------------------------------------------------------------------- faces
# Where the eyes, nose tip and mouth corners sit in GFPGAN's 512x512 training faces.
FFHQ_512 = [(192.98138, 239.94708), (318.90277, 240.19360), (256.63416, 314.01935),
            (201.26117, 371.41043), (313.08905, 371.15118)]


def find_faces(bgr, progress: Progress | None = None) -> list:
    """Five landmarks (5x2 float array) per face, largest faces first."""
    import cv2
    import numpy as np
    path = model_file("faces", progress)
    h, w = bgr.shape[:2]
    # YuNet works best on images up to ~1-2 MP; detect on a scaled copy.
    scale = min(1.0, 1600 / max(h, w))
    small = cv2.resize(bgr, (int(w * scale), int(h * scale))) if scale < 1 else bgr
    det = cv2.FaceDetectorYN.create(str(path), "", (small.shape[1], small.shape[0]), 0.7, 0.3,
                                    5000)
    _, faces = det.detect(small)
    if faces is None:
        return []
    faces = sorted(faces, key=lambda f: -f[2] * f[3])
    return [np.array(f[4:14], np.float32).reshape(5, 2) / scale for f in faces
            if min(f[2], f[3]) / scale >= 24]               # skip tiny background faces


def _restore_one(sess, bgr, landmarks):
    import cv2
    import numpy as np
    template = np.array(FFHQ_512, np.float32)
    matrix, _ = cv2.estimateAffinePartial2D(landmarks, template, method=cv2.LMEDS)
    if matrix is None:
        return bgr
    face = cv2.warpAffine(bgr, matrix, (512, 512), flags=cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_REFLECT)
    x = cv2.cvtColor(face, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    x = ((x - 0.5) / 0.5).transpose(2, 0, 1)[None]
    y = sess.run(None, {sess.get_inputs()[0].name: x})[0][0]
    y = ((y.transpose(1, 2, 0).clip(-1, 1) + 1) * 127.5).astype(np.uint8)
    restored = cv2.cvtColor(y, cv2.COLOR_RGB2BGR)
    # Paste back with a soft-edged mask so the repaired face blends into the photo.
    inv = cv2.invertAffineTransform(matrix)
    h, w = bgr.shape[:2]
    back = cv2.warpAffine(restored, inv, (w, h), flags=cv2.INTER_LINEAR)
    mask = np.zeros((512, 512), np.float32)
    cv2.rectangle(mask, (26, 26), (486, 486), 1.0, -1)
    mask = cv2.GaussianBlur(mask, (0, 0), 18)
    mask = cv2.warpAffine(mask, inv, (w, h), flags=cv2.INTER_LINEAR)[..., None]
    return (back * mask + bgr * (1 - mask)).astype(np.uint8)


def restore_faces(img: Image.Image, strength: float = 1.0,
                  progress: Progress | None = None) -> tuple[Image.Image, int]:
    """(restored image, number of faces repaired). ``strength`` 0-1 mixes with the
    original face (1 = fully the repaired face)."""
    import cv2
    import numpy as np
    sess = session("gfpgan", progress)
    rgb = np.asarray(img.convert("RGB"))
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    faces = find_faces(bgr, progress)
    out = bgr
    for i, lm in enumerate(faces):
        if progress:
            progress(0.2 + 0.7 * i / max(1, len(faces)), f"Repairing face {i + 1} of "
                                                         f"{len(faces)}")
        out = _restore_one(sess, out, lm)
    if strength < 1.0:
        out = cv2.addWeighted(out, strength, bgr, 1 - strength, 0)
    result = Image.fromarray(cv2.cvtColor(out, cv2.COLOR_BGR2RGB))
    if img.mode == "RGBA":
        result.putalpha(img.getchannel("A"))
    return result, len(faces)
