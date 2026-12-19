"""Build the Linux release (run on Linux; GitHub Actions does it on ubuntu-24.04).

    python scripts/build_linux.py            # everything
    python scripts/build_linux.py --no-exe   # reuse the last Nuitka compile

Steps:
  1. flicker binary with Nuitka           -> build/nuitka-linux/Flicker.dist/
  2. assemble build/linux/flicker/        (binary + assets + plugins + docs)
  3. .deb  (uses the system's libmpv and FFmpeg: apt pulls them in)
                                          -> build/flicker_<version>_amd64.deb
  4. AppImage (carries its own libmpv and FFmpeg, runs on most distributions)
                                          -> build/Flicker-<version>-x86_64.AppImage

One binary is the player, the CLI, the right-click helper (--tools), Shutter (--shutter)
and Reel (--reel). The GPU AI tools (Real-ESRGAN, Real-CUGAN, RIFE, whisper.cpp) are
Windows-only for now; the photo AI tools (background removal, photo restore) work.
"""
from __future__ import annotations

import argparse
import os
import shutil
import stat
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from flicker import __version__  # noqa: E402
from flicker.shell.linux_menu import APPS, ICONS, desktop_entry  # noqa: E402

BUILD = ROOT / "build"
NUITKA_OUT = BUILD / "nuitka-linux"
DIST = BUILD / "linux" / "flicker"
DOCS = ("LICENSE", "README.md", "THEMES.md", "PLUGINS.md", "PLUGIN_AUTHORING_FOR_AI.md",
        "TOOLS.md", "SHUTTER.md", "REEL.md", "THIRD-PARTY-NOTICES.md")
LINUXDEPLOY = ("https://github.com/linuxdeploy/linuxdeploy/releases/download/"
               "1-alpha-20250213-2/linuxdeploy-x86_64.AppImage")
APPIMAGETOOL = ("https://github.com/AppImage/appimagetool/releases/download/"
                "1.9.0/appimagetool-x86_64.AppImage")


def run(cmd: list[str], **kw) -> None:
    print(">", " ".join(map(str, cmd)), flush=True)
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def step_nuitka() -> Path:
    from build import PLUGIN_STDLIB
    cmd = [sys.executable, "-m", "nuitka", "--standalone", "--assume-yes-for-downloads",
           "--enable-plugin=pyside6", "--output-filename=flicker", f"--output-dir={NUITKA_OUT}",
           "--include-package=flicker", "--include-package-data=flicker.themes",
           "--include-package=shutter", "--include-package=reel",
           "--include-module=mpv", "--include-package=mutagen", "--include-package=PIL",
           "--include-package=pillow_heif", "--include-module=send2trash",
           "--include-package=pychromecast", "--include-package=zeroconf",
           "--nofollow-import-to=pytest", "--nofollow-import-to=tests",
           "--nofollow-import-to=winrt", "--noinclude-qt-translations",
           "--include-qt-plugins=" + ",".join(_qt_plugins())]
    cmd += [f"--include-module={m}" for m in PLUGIN_STDLIB]
    cmd.append(ROOT / "packaging" / "Flicker.py")
    run(cmd)
    return NUITKA_OUT / "Flicker.dist"


def _qt_plugins() -> list[str]:
    """Qt plugin folders to ship: X11 and Wayland windows, image formats, desktop themes
    (only those this PySide6 has, since Nuitka stops at unknown names)."""
    import PySide6
    have = {p.name for p in (Path(PySide6.__file__).parent / "Qt" / "plugins").iterdir()}
    wanted = ["imageformats", "iconengines", "platforms", "platformthemes", "styles",
              "xcbglintegrations", "egldeviceintegrations", "platforminputcontexts",
              "wayland-shell-integration", "wayland-decoration-client",
              "wayland-graphics-integration-client"]
    return [w for w in wanted if w in have]


def step_assemble(nuitka_dist: Path) -> None:
    if DIST.exists():
        shutil.rmtree(DIST)
    shutil.copytree(nuitka_dist, DIST, symlinks=True)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.ico", "*.icns")
    shutil.copytree(ROOT / "assets", DIST / "assets", ignore=ignore)
    shutil.copytree(ROOT / "plugins", DIST / "plugins", ignore=ignore)
    for doc in DOCS:
        if (ROOT / doc).exists():
            shutil.copy2(ROOT / doc, DIST / doc)
    print(f"assembled {DIST}  ({_size(DIST) / 2**20:.0f} MB)")


def _write(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)


def _launchers(bin_dir: Path, target: str) -> None:
    for name, flag in (("flicker", ""), ("shutter", " --shutter"), ("reel", " --reel")):
        _write(bin_dir / name, f'#!/bin/sh\nexec {target}{flag} "$@"\n', 0o755)


def _desktop_files(apps_dir: Path, icons_root: Path, exec_cmd: str) -> None:
    for key, name, comment, args, cats, mime in APPS:
        _write(apps_dir / f"{key}.desktop",
               desktop_entry(key, name, comment, args, cats, mime, exec_cmd, key))
        for size in (48, 128, 256, 512):
            src = ROOT / ICONS[key].replace("256", f"{size:03d}" if key != "flicker" else
                                            str(size))
            if src.is_file():
                d = icons_root / f"{size}x{size}" / "apps"
                d.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, d / f"{key}.png")


def step_deb() -> Path:
    root = BUILD / "deb" / "flicker"
    if root.parent.exists():
        shutil.rmtree(root.parent)
    shutil.copytree(DIST, root / "opt" / "flicker", symlinks=True)
    _launchers(root / "usr" / "bin", "/opt/flicker/flicker")
    _desktop_files(root / "usr" / "share" / "applications",
                   root / "usr" / "share" / "icons" / "hicolor", "/opt/flicker/flicker")
    # The .desktop entries for Shutter/Reel pass --shutter/--reel themselves (see APPS).
    size_kb = _size(root) // 1024
    _write(root / "DEBIAN" / "control", "\n".join([
        "Package: flicker", f"Version: {__version__}", "Section: video", "Priority: optional",
        "Architecture: amd64", f"Installed-Size: {size_kb}",
        "Depends: libmpv2 | libmpv1, ffmpeg, libegl1, libgl1, libxkbcommon0, libfontconfig1,"
        " libdbus-1-3, libxcb-cursor0",
        "Maintainer: Flicker <https://github.com/ryxn3/flicker>",
        "Homepage: https://github.com/ryxn3/flicker",
        "Description: Media player, converter, photo viewer and video editor",
        " Flicker plays almost any video or music file and converts, compresses, trims and",
        " edits them. Includes Shutter (photos) and Reel (timeline video editor).", ""]))
    _write(root / "DEBIAN" / "postinst", "#!/bin/sh\nset -e\n"
           "command -v update-desktop-database >/dev/null && update-desktop-database -q || true\n"
           "command -v gtk-update-icon-cache >/dev/null && "
           "gtk-update-icon-cache -q -t /usr/share/icons/hicolor || true\n", 0o755)
    out = BUILD / f"flicker_{__version__}_amd64.deb"
    run(["dpkg-deb", "--build", "--root-owner-group", "-Zxz", root, out])
    print(f"deb: {out}  ({out.stat().st_size / 2**20:.0f} MB)")
    return out


def _tool(url: str) -> Path:
    dest = BUILD / "tools" / url.rsplit("/", 1)[1]
    if not dest.is_file():
        dest.parent.mkdir(parents=True, exist_ok=True)
        print(f"downloading {url}")
        urllib.request.urlretrieve(url, dest)
        dest.chmod(dest.stat().st_mode | stat.S_IEXEC)
    return dest


def _find_lib(name: str) -> Path:
    out = subprocess.run(["ldconfig", "-p"], capture_output=True, text=True).stdout
    for line in out.splitlines():
        if line.strip().startswith(name) and "x86-64" in line:
            return Path(line.split("=>")[-1].strip())
    raise SystemExit(f"{name} not found: install libmpv-dev")


def step_appimage() -> Path:
    appdir = BUILD / "AppDir"
    if appdir.exists():
        shutil.rmtree(appdir)
    # libmpv and FFmpeg go in with their libraries (linuxdeploy copies the dependencies
    # and skips the base system ones every distribution has, like glibc and the GPU
    # drivers). Done before Flicker itself is copied in, so linuxdeploy leaves
    # Nuitka's files alone.
    env = dict(os.environ, APPIMAGE_EXTRACT_AND_RUN="1", NO_STRIP="1")
    run([_tool(LINUXDEPLOY), "--appdir", appdir, "--library", _find_lib("libmpv.so"),
         "--executable", shutil.which("ffmpeg"), "--executable", shutil.which("ffprobe")],
        env=env)
    app = appdir / "usr" / "lib" / "flicker"
    shutil.copytree(DIST, app, symlinks=True)
    # Put them where Flicker looks: vendor/mpv (libmpv) and vendor/ffmpeg/bin.
    (app / "vendor" / "mpv").mkdir(parents=True, exist_ok=True)
    (app / "vendor" / "ffmpeg" / "bin").mkdir(parents=True, exist_ok=True)
    mpv = next((appdir / "usr" / "lib").glob("libmpv.so*"))
    (app / "vendor" / "mpv" / mpv.name).symlink_to(Path("../../..") / mpv.name)
    for exe in ("ffmpeg", "ffprobe"):
        (app / "vendor" / "ffmpeg" / "bin" / exe).symlink_to(Path("../../../../../bin") / exe)
    _write(appdir / "AppRun", '#!/bin/sh\nHERE="$(dirname "$(readlink -f "$0")")"\n'
           'exec "$HERE/usr/lib/flicker/flicker" "$@"\n', 0o755)
    _desktop_files(appdir / "usr" / "share" / "applications",
                   appdir / "usr" / "share" / "icons" / "hicolor", "flicker")
    shutil.copy2(appdir / "usr" / "share" / "applications" / "flicker.desktop",
                 appdir / "flicker.desktop")
    shutil.copy2(ROOT / ICONS["flicker"], appdir / "flicker.png")
    out = BUILD / f"Flicker-{__version__}-x86_64.AppImage"
    run([_tool(APPIMAGETOOL), "--no-appstream", appdir, out],
        env=dict(env, ARCH="x86_64"))
    print(f"AppImage: {out}  ({out.stat().st_size / 2**20:.0f} MB)")
    return out


def _size(folder: Path) -> int:
    return sum(f.stat().st_size for f in folder.rglob("*") if f.is_file() and not f.is_symlink())


def main() -> int:
    if not sys.platform.startswith("linux"):
        print("This script builds the Linux release; run it on Linux (CI does).")
        return 1
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-exe", action="store_true", help="reuse the last Nuitka build")
    ap.add_argument("--skip", nargs="*", default=[], choices=["deb", "appimage"])
    args = ap.parse_args()
    BUILD.mkdir(exist_ok=True)
    nuitka_dist = NUITKA_OUT / "Flicker.dist"
    if not args.no_exe or not nuitka_dist.exists():
        nuitka_dist = step_nuitka()
    step_assemble(nuitka_dist)
    if "deb" not in args.skip:
        step_deb()
    if "appimage" not in args.skip:
        step_appimage()
    return 0


if __name__ == "__main__":
    sys.exit(main())
