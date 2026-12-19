"""Download the native runtime dependencies Flicker needs on Windows.

Fetches into ``vendor/``:
  * libmpv-2.dll   (playback engine) from github.com/zhongfly/mpv-winbuild
  * ffmpeg/ffprobe (conversion tools, GPL shared build) from github.com/BtbN/FFmpeg-Builds
  * AI tools (GPU via Vulkan), only the parts Flicker uses:
      - Real-ESRGAN ncnn (upscaling)            github.com/xinntao/Real-ESRGAN   BSD-3
      - RIFE ncnn (frame interpolation, for rendered motion blur)
                                                github.com/nihui/rife-ncnn-vulkan MIT
      - Real-CUGAN ncnn (anime upscaling)       github.com/nihui/realcugan-ncnn-vulkan MIT
      - Anime4K v4 shaders (fast anime upscaling through FFmpeg's libplacebo)
                                                github.com/bloc97/Anime4K         MIT
    (Real-CUGAN and Anime4K are the anime engines Video2X uses; we take them from their
    own MIT-licensed projects.)

Uses curl.exe and tar.exe, which ship with Windows 10/11 (tar can unpack the .7z,
including the BCJ2 filter that pure-Python 7z readers don't support).

Usage:  python scripts/setup_deps.py [--force]
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / "vendor"

MPV_RELEASES = "https://api.github.com/repos/zhongfly/mpv-winbuild/releases/latest"
# Plain x86_64 build (not "-v3"), so it runs on any 64-bit CPU.
MPV_ASSET = re.compile(r"^mpv-dev-x86_64-\d{8}-git-[0-9a-f]+\.7z$")
FFMPEG_URL = ("https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
              "ffmpeg-master-latest-win64-gpl-shared.zip")
REALESRGAN_URL = ("https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/"
                  "realesrgan-ncnn-vulkan-20220424-windows.zip")
RIFE_URL = ("https://github.com/nihui/rife-ncnn-vulkan/releases/download/20221029/"
            "rife-ncnn-vulkan-20221029-windows.zip")
RIFE_MODEL = "rife-v4.6"          # newest model in that release; fast and good at motion
REALCUGAN_URL = ("https://github.com/nihui/realcugan-ncnn-vulkan/releases/download/20220728/"
                 "realcugan-ncnn-vulkan-20220728-windows.zip")
REALCUGAN_MODELS = ("models-se", "models-pro")
ANIME4K_URL = "https://github.com/bloc97/Anime4K/releases/download/v4.0.1/Anime4K_v4.0.zip"
# The release zip has no licence file; take it from the same tag.
ANIME4K_LICENSE_URL = "https://raw.githubusercontent.com/bloc97/Anime4K/v4.0.1/LICENSE"
# whisper.cpp (MIT): speech-to-text for AI subtitles. The OpenBLAS CPU build; the models
# are downloaded by Flicker itself when the feature is turned on.
WHISPER_URL = ("https://github.com/ggml-org/whisper.cpp/releases/download/b5907/"
               "whisper-blas-bin-x64.zip")
WHISPER_LICENSE_URL = "https://raw.githubusercontent.com/ggml-org/whisper.cpp/master/LICENSE"
CURL = ["curl.exe", "-fL", "--retry", "8", "--retry-all-errors", "--retry-delay", "2",
        "-A", "flicker-setup"]


def _fetch(url: str, dest: Path | None = None) -> bytes:
    """Download ``url`` to ``dest`` (with a progress bar), or return the body."""
    print(f"  downloading {url}")
    if dest is None:
        return subprocess.run(CURL + ["-sS", url], check=True, capture_output=True).stdout
    # -C - resumes a partial file if a retry happens mid-download.
    subprocess.run(CURL + ["-#", "-C", "-", "-o", str(dest), url], check=True)
    return b""


def _extract(archive: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    subprocess.run(["tar.exe", "-xf", str(archive), "-C", str(dest)], check=True)


def setup_mpv(tmp: Path) -> None:
    release = json.loads(_fetch(MPV_RELEASES))
    asset = next(a for a in release["assets"] if MPV_ASSET.match(a["name"]))
    archive = tmp / asset["name"]
    _fetch(asset["browser_download_url"], archive)
    _extract(archive, tmp / "mpv")

    target = VENDOR / "mpv"
    target.mkdir(parents=True, exist_ok=True)
    shutil.copy2(next((tmp / "mpv").rglob("libmpv-2.dll")), target / "libmpv-2.dll")
    (target / "VERSION.txt").write_text(asset["name"] + "\n")
    print(f"  libmpv -> {target}")


def setup_ffmpeg(tmp: Path) -> None:
    archive = tmp / "ffmpeg.zip"
    _fetch(FFMPEG_URL, archive)
    _extract(archive, tmp / "ffmpeg")

    target = VENDOR / "ffmpeg"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(next((tmp / "ffmpeg").rglob("ffmpeg.exe")).parent, target / "bin")
    lic = next((tmp / "ffmpeg").rglob("LICENSE.txt"), None)
    if lic:
        shutil.copy2(lic, target / "LICENSE.txt")
    print(f"  ffmpeg -> {target}")


def _tool_dir(name: str) -> Path:
    dest = VENDOR / "ai" / name
    if dest.exists():
        shutil.rmtree(dest)          # only this tool's folder; the others stay
    dest.mkdir(parents=True)
    return dest


def _copy_program(exe: Path, dest: Path) -> None:
    for f in exe.parent.iterdir():
        if f.suffix.lower() in (".exe", ".dll") and not f.name.lower().endswith("d.dll"):
            shutil.copy2(f, dest / f.name)      # (skips the debug runtime vcomp140d.dll)


def setup_realesrgan(tmp: Path) -> None:
    """Real-ESRGAN: the program, its runtime DLLs and all its models (~40 MB)."""
    archive = tmp / "realesrgan.zip"
    _fetch(REALESRGAN_URL, archive)
    _extract(archive, tmp / "realesrgan")
    exe = next((tmp / "realesrgan").rglob("realesrgan-ncnn-vulkan.exe"))
    dest = _tool_dir("realesrgan")
    _copy_program(exe, dest)
    shutil.copytree(exe.parent / "models", dest / "models")
    (dest / "VERSION.txt").write_text(REALESRGAN_URL.rsplit("/", 1)[1] + "\n")


def setup_rife(tmp: Path) -> None:
    """RIFE: the program and one model (the release zip has every model version, 411 MB)."""
    archive = tmp / "rife.zip"
    _fetch(RIFE_URL, archive)
    _extract(archive, tmp / "rife")
    exe = next((tmp / "rife").rglob("rife-ncnn-vulkan.exe"))
    dest = _tool_dir("rife")
    _copy_program(exe, dest)
    shutil.copytree(exe.parent / RIFE_MODEL, dest / RIFE_MODEL)
    (dest / "VERSION.txt").write_text(RIFE_URL.rsplit("/", 1)[1] + f"  model {RIFE_MODEL}\n")


def setup_realcugan(tmp: Path) -> None:
    """Real-CUGAN: the program and the model sets Flicker uses."""
    archive = tmp / "realcugan.zip"
    _fetch(REALCUGAN_URL, archive)
    _extract(archive, tmp / "realcugan")
    exe = next((tmp / "realcugan").rglob("realcugan-ncnn-vulkan.exe"))
    dest = _tool_dir("realcugan")
    _copy_program(exe, dest)
    for models in REALCUGAN_MODELS:
        shutil.copytree(exe.parent / models, dest / models)
    lic = next((tmp / "realcugan").rglob("LICENSE*"), None)
    if lic:
        shutil.copy2(lic, dest / "LICENSE.txt")
    (dest / "VERSION.txt").write_text(REALCUGAN_URL.rsplit("/", 1)[1] + "\n")


def setup_anime4k(tmp: Path) -> None:
    """Anime4K v4: the GLSL shader files (Flicker combines them per mode at run time)."""
    archive = tmp / "anime4k.zip"
    _fetch(ANIME4K_URL, archive)
    _extract(archive, tmp / "anime4k")
    dest = _tool_dir("anime4k")
    for f in (tmp / "anime4k").rglob("*.glsl"):
        shutil.copy2(f, dest / f.name)
    _fetch(ANIME4K_LICENSE_URL, dest / "LICENSE.txt")
    (dest / "VERSION.txt").write_text(ANIME4K_URL.rsplit("/", 1)[1] + "\n")


def setup_whisper(tmp: Path) -> None:
    """whisper.cpp: whisper-cli.exe and its DLLs."""
    archive = tmp / "whisper.zip"
    _fetch(WHISPER_URL, archive)
    _extract(archive, tmp / "whisper")
    exe = next((tmp / "whisper").rglob("whisper-cli.exe"))
    dest = _tool_dir("whisper")
    _copy_program(exe, dest)
    for f in dest.iterdir():     # only whisper-cli and the libraries it loads
        if (f.suffix.lower() == ".exe" and f.name != "whisper-cli.exe") or \
                f.name.lower() in ("sdl2.dll", "llama.dll", "parakeet.dll"):
            f.unlink()
    _fetch(WHISPER_LICENSE_URL, dest / "LICENSE.txt")
    (dest / "VERSION.txt").write_text(WHISPER_URL.rsplit("/", 2)[1] + "\n")


AI_TOOLS = (   # (name, file that shows it is installed, setup function)
    ("Real-ESRGAN", Path("realesrgan/realesrgan-ncnn-vulkan.exe"), setup_realesrgan),
    ("RIFE", Path("rife/rife-ncnn-vulkan.exe"), setup_rife),
    ("Real-CUGAN", Path("realcugan/realcugan-ncnn-vulkan.exe"), setup_realcugan),
    ("Anime4K", Path("anime4k/VERSION.txt"), setup_anime4k),
    ("whisper.cpp", Path("whisper/whisper-cli.exe"), setup_whisper),
)


def main() -> int:
    if sys.platform != "win32":
        print("On Linux/macOS install mpv and ffmpeg with your package manager instead "
              "(see README.md).")
        return 0
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="re-download even if present")
    args = ap.parse_args()

    # Antivirus scanners often keep a just-downloaded archive open, so cleanup may fail.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        tmp = Path(t)
        if args.force or not (VENDOR / "mpv" / "libmpv-2.dll").exists():
            print("[1/2] libmpv")
            setup_mpv(tmp)
        else:
            print("[1/2] libmpv already present")
        if args.force or not (VENDOR / "ffmpeg" / "bin" / "ffmpeg.exe").exists():
            print("[2/2] FFmpeg")
            setup_ffmpeg(tmp)
        else:
            print("[2/2] FFmpeg already present")
        for name, marker, setup in AI_TOOLS:
            if args.force or not (VENDOR / "ai" / marker).exists():
                print(f"[AI] {name}")
                setup(tmp)
            else:
                print(f"[AI] {name} already present")
    print("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
