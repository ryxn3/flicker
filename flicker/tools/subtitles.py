"""AI subtitles (whisper.cpp) and automatic subtitle sync.

generate():  speech -> .srt with whisper.cpp, on this PC. The model is downloaded once,
             when the user first uses the feature, into %APPDATA%/Flicker/models.
synchronize(): shifts (and if needed stretches) an existing subtitle file so it lines up
             with the speech in the video: speech activity from the audio track is matched
             against the subtitle on/off pattern by FFT cross-correlation.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from flicker.paths import config_dir, vendor_dir
from flicker.tools.ffbin import NO_WINDOW, ffmpeg

Progress = Callable[[float, str], None]       # (0..1, status text)
Cancelled = Callable[[], bool]


class SubtitleError(Exception):
    pass


# ----------------------------------------------------------------------------- models
@dataclass(frozen=True)
class WhisperModel:
    key: str
    label: str
    file: str
    size_mb: int
    sha256: str

    @property
    def url(self) -> str:
        return f"https://huggingface.co/ggerganov/whisper.cpp/resolve/main/{self.file}"


WHISPER_MODELS = {
    "base": WhisperModel("base", "Fast (base, 148 MB)", "ggml-base.bin", 148,
                         "60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe"),
    "turbo": WhisperModel("turbo", "Accurate (large-v3-turbo, 574 MB)",
                          "ggml-large-v3-turbo-q5_0.bin", 574,
                          "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2"),
}

LANGUAGES = [("auto", "Detect automatically"), ("en", "English"), ("de", "German"),
             ("fr", "French"), ("es", "Spanish"), ("it", "Italian"), ("pt", "Portuguese"),
             ("nl", "Dutch"), ("sv", "Swedish"), ("no", "Norwegian"), ("da", "Danish"),
             ("fi", "Finnish"), ("pl", "Polish"), ("ru", "Russian"), ("uk", "Ukrainian"),
             ("tr", "Turkish"), ("ar", "Arabic"), ("hi", "Hindi"), ("ja", "Japanese"),
             ("ko", "Korean"), ("zh", "Chinese")]


def whisper_exe() -> Path:
    return vendor_dir() / "ai" / "whisper" / ("whisper-cli.exe" if sys.platform == "win32"
                                              else "whisper-cli")


def models_dir() -> Path:
    d = config_dir() / "models"
    d.mkdir(exist_ok=True)
    return d


def model_path(key: str) -> Path:
    return models_dir() / WHISPER_MODELS[key].file


def whisper_available() -> bool:
    if whisper_exe().is_file():
        return True
    from shutil import which
    return which("whisper-cli") is not None


def download_model(key: str, progress: Progress | None = None,
                   cancelled: Cancelled = lambda: False) -> Path:
    """Fetch a model once; checked against the SHA-256 pinned above."""
    m = WHISPER_MODELS[key]
    dest = model_path(key)
    if dest.is_file():
        return dest
    part = dest.with_suffix(".part")
    req = urllib.request.Request(m.url, headers={"User-Agent": "Flicker"})
    sha = hashlib.sha256()
    try:
        with urllib.request.urlopen(req, timeout=30) as r, open(part, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while chunk := r.read(1 << 20):
                if cancelled():
                    raise SubtitleError("Cancelled.")
                f.write(chunk)
                sha.update(chunk)
                done += len(chunk)
                if progress and total:
                    progress(done / total, f"Downloading the speech model ({done >> 20} of "
                                           f"{total >> 20} MB)")
        if sha.hexdigest() != m.sha256:
            raise SubtitleError("The downloaded speech model is damaged. Please try again.")
        os.replace(part, dest)
    except OSError as e:
        raise SubtitleError(f"Couldn't download the speech model: {e}") from e
    finally:
        part.unlink(missing_ok=True)
    return dest


# ----------------------------------------------------------------------------- audio
def _extract_wav(video: str, wav: Path) -> None:
    r = subprocess.run([ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-i", video,
                        "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, creationflags=NO_WINDOW)
    if r.returncode != 0 or not wav.is_file():
        raise SubtitleError("This file has no audio to listen to." if "does not contain any"
                            in r.stderr or "matches no streams" in r.stderr
                            else f"FFmpeg couldn't read the audio: {r.stderr.strip()[-300:]}")


def subtitle_path(video: str, language: str, translate: bool) -> Path:
    """Next to the video: "Movie.en.srt" ("Movie.ai.srt" when the language is detected)."""
    tag = "en" if translate else (language if language != "auto" else "ai")
    p = Path(video)
    return p.with_name(f"{p.stem}.{tag}.srt")


def generate(video: str, model: str = "turbo", language: str = "auto",
             translate: bool = False, out: Path | None = None,
             progress: Progress | None = None, cancelled: Cancelled = lambda: False) -> Path:
    """Write subtitles for ``video``; returns the .srt path."""
    if not whisper_available():
        raise SubtitleError("whisper.cpp isn't installed (run scripts/setup_deps.py).")
    exe = str(whisper_exe()) if whisper_exe().is_file() else "whisper-cli"
    mpath = download_model(model, progress, cancelled)
    out = out or subtitle_path(video, language, translate)
    with tempfile.TemporaryDirectory(prefix="flicker-subs-") as t:
        wav = Path(t) / "audio.wav"
        if progress:
            progress(0.0, "Reading the audio")
        _extract_wav(video, wav)
        base = Path(t) / "subs"
        cmd = [exe, "-m", str(mpath), "-f", str(wav), "-osrt", "-of", str(base),
               "-l", language, "-t", str(max(1, (os.cpu_count() or 4) - 1)), "-pp"]
        if translate:
            cmd.append("-tr")
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        tail: list[str] = []
        assert p.stdout is not None
        for line in p.stdout:
            if cancelled():
                p.kill()
                p.wait()
                raise SubtitleError("Cancelled.")
            m = re.search(r"progress\s*=\s*(\d+)%", line)
            if m and progress:
                progress(int(m.group(1)) / 100, "Listening and writing subtitles")
            tail = (tail + [line.rstrip()])[-8:]
        if p.wait() != 0 or not base.with_suffix(".srt").is_file():
            raise SubtitleError("Speech recognition failed:\n" + "\n".join(tail))
        text = base.with_suffix(".srt").read_text("utf-8", errors="replace")
    out.write_text(text, "utf-8")
    return out


# ----------------------------------------------------------------------------- sync
FRAME = 0.01                       # 10 ms analysis frames
_TIME = re.compile(r"(?P<h>\d{1,2}):(?P<m>\d{2}):(?P<s>\d{2})(?P<sep>[.,])(?P<f>\d{2,3})")
# Rates subtitles are commonly authored for vs. the video they end up with.
_SCALES = (1.0, 25 / 23.976, 23.976 / 25, 24 / 23.976, 23.976 / 24, 25 / 24, 24 / 25)


def _secs(m: re.Match, prefix: str = "") -> float:
    g = lambda k: m.group(prefix + k)
    return int(g("h")) * 3600 + int(g("m")) * 60 + int(g("s")) + int(g("f")) / (
        1000 if len(g("f")) == 3 else 100)


def _fmt(t: float, sep: str, digits: int, hour_digits: int = 2) -> str:
    t = max(0.0, t)
    total = round(t * (1000 if digits == 3 else 100))
    unit = 1000 if digits == 3 else 100
    frac, rest = total % unit, total // unit
    return (f"{rest // 3600:0{hour_digits}d}:{rest // 60 % 60:02d}:{rest % 60:02d}"
            f"{sep}{frac:0{digits}d}")


def cues(text: str) -> list[tuple[float, float]]:
    """(start, end) of every cue in an SRT/VTT/ASS file."""
    out = []
    for line in text.splitlines():
        if "-->" in line:                                   # SRT / VTT
            times = list(_TIME.finditer(line))
            if len(times) >= 2:
                out.append((_secs(times[0]), _secs(times[1])))
        elif line.startswith("Dialogue:"):                  # ASS / SSA
            times = list(_TIME.finditer(line))
            if len(times) >= 2:
                out.append((_secs(times[0]), _secs(times[1])))
    return out


def retime(text: str, offset: float, scale: float = 1.0) -> str:
    """Every timestamp t becomes t * scale + offset (formatting and text untouched)."""
    def fix(line: str) -> str:
        if "-->" not in line and not line.startswith("Dialogue:"):
            return line
        return _TIME.sub(lambda m: _fmt(_secs(m) * scale + offset, m.group("sep"),
                                        len(m.group("f")), len(m.group("h"))), line)
    return "".join(fix(l) for l in text.splitlines(keepends=True))


def _speech_activity(video: str):
    """1/0 per 10 ms frame: is someone (probably) talking?"""
    import numpy as np
    r = subprocess.run([ffmpeg(), "-hide_banner", "-loglevel", "error", "-i", video, "-vn",
                        "-ac", "1", "-ar", "8000", "-af", "highpass=f=200,lowpass=f=3400",
                        "-f", "s16le", "-"], stdin=subprocess.DEVNULL, capture_output=True, creationflags=NO_WINDOW)
    if r.returncode != 0 or not r.stdout:
        raise SubtitleError("Couldn't read this video's audio.")
    pcm = np.frombuffer(r.stdout, dtype=np.int16).astype(np.float32)
    n = len(pcm) // 80                                     # 80 samples = 10 ms at 8 kHz
    if n < 100:
        raise SubtitleError("The audio is too short to sync against.")
    energy = np.log10((pcm[: n * 80].reshape(n, 80) ** 2).mean(axis=1) + 1.0)
    # Speech is louder than the quiet floor of the track; the threshold adapts per file.
    lo, hi = np.percentile(energy, 10), np.percentile(energy, 90)
    return (energy > lo + 0.45 * (hi - lo)).astype(np.float32)


def _cue_signal(cs: list[tuple[float, float]], n: int, scale: float):
    import numpy as np
    sig = np.zeros(n, dtype=np.float32)
    for a, b in cs:
        i, j = int(a * scale / FRAME), int(b * scale / FRAME)
        if j > 0 and i < n:
            sig[max(0, i): min(n, j)] = 1.0
    return sig


def best_alignment(speech, cs: list[tuple[float, float]], max_shift: float = 600.0):
    """(offset seconds, scale, score) that best lines the cues up with the speech."""
    import numpy as np
    n = len(speech)
    s = speech - speech.mean()
    results = []
    size = 1 << int(np.ceil(np.log2(2 * n)))
    fs = np.fft.rfft(s, size)
    limit = min(int(max_shift / FRAME), n - 1)   # beyond n the FFT result wraps around
    for scale in _SCALES:
        sub = _cue_signal(cs, n, scale)
        if not sub.any():
            continue
        sub = sub - sub.mean()
        corr = np.fft.irfft(fs * np.conj(np.fft.rfft(sub, size)), size)
        # corr[k]: speech shifted against subs by +k frames (negative k wrap to the end).
        lags = np.concatenate([corr[: limit + 1], corr[-limit:]])
        shifts = np.concatenate([np.arange(0, limit + 1), np.arange(-limit, 0)])
        k = int(np.argmax(lags))
        score = float(lags[k]) / (np.linalg.norm(s) * np.linalg.norm(sub) + 1e-9)
        results.append((shifts[k] * FRAME, scale, score))
    if not results:
        return (0.0, 1.0, -1.0)
    best = max(results, key=lambda r: r[2])
    # Rates like 24/23.976 differ by 0.1 %, so they can win by noise alone: keep the
    # plain shift unless stretching is clearly better.
    plain = next((r for r in results if r[1] == 1.0), None)
    if plain and plain[2] >= best[2] * 0.97:
        return plain
    return best


def synchronize(video: str, subtitle: str, out: Path | None = None,
                progress: Progress | None = None) -> tuple[Path, float, float]:
    """Write a synced copy ("Movie.synced.srt"); returns (path, offset, scale)."""
    src = Path(subtitle)
    raw = src.read_bytes()
    text = raw.decode("utf-8-sig", errors="replace")
    cs = cues(text)
    if len(cs) < 5:
        raise SubtitleError("This subtitle file has too few lines to sync.")
    if progress:
        progress(0.1, "Finding speech in the audio")
    speech = _speech_activity(video)
    if progress:
        progress(0.6, "Lining up the subtitles")
    offset, scale, score = best_alignment(speech, cs)
    if score < 0.05:
        raise SubtitleError("Couldn't find a confident match between these subtitles and "
                            "the speech. Are they for this video?")
    out = out or src.with_name(f"{src.stem}.synced{src.suffix}")
    out.write_text(retime(text, offset, scale), "utf-8")
    if progress:
        progress(1.0, "Done")
    return out, offset, scale
