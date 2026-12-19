"""Build a release of Flicker for Windows.

    python scripts/build.py            # everything
    python scripts/build.py --no-exe   # skip the (slow) Nuitka compile, re-package only

Steps:
  1. libmpv + FFmpeg present? (scripts/setup_deps.py)
  2. native right-click menu DLL       (native/shell/build.cmd)
  3. Flicker.exe with Nuitka            -> build/nuitka/Flicker.dist/
  4. assemble build/dist/Flicker/       (exe + vendor + assets + plugins + menu DLL)
  5. portable zip                       -> build/Flicker-<version>-windows-portable.zip
  6. installer (if Inno Setup is found) -> build/Flicker-<version>-setup.exe

One Flicker.exe serves every role (player, CLI, right-click helper, plugin host, and, as
its copies Shutter.exe, the Shutter photo viewer, and Reel.exe, the Reel video
editor); it is
built with --windows-console-mode=attach so `Flicker convert ...` prints to the terminal it
was started from, while double-clicking shows no console window.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from flicker import __version__  # noqa: E402

BUILD = ROOT / "build"
NUITKA_OUT = BUILD / "nuitka"
DIST = BUILD / "dist" / "Flicker"

# Standard-library modules plugins commonly use. Nuitka only bundles what Flicker itself
# imports, so these are included explicitly (documented in PLUGINS.md).
PLUGIN_STDLIB = ["json", "csv", "datetime", "calendar", "random", "statistics", "math",
                 "hashlib", "hmac", "base64", "uuid", "secrets", "string", "textwrap",
                 "difflib", "urllib.request", "urllib.parse", "http.client", "ssl",
                 "socket", "email", "xml.etree.ElementTree", "html", "html.parser",
                 "sqlite3", "zipfile", "gzip", "shutil", "glob", "fnmatch", "tempfile",
                 "dataclasses", "enum", "collections", "itertools", "functools", "typing",
                 "logging", "threading", "queue", "time", "re", "pathlib", "os", "io",
                 "struct", "copy", "pprint", "decimal", "fractions"]


def run(cmd: list[str], **kw) -> None:
    print(">", subprocess.list2cmdline(cmd))
    subprocess.run(cmd, check=True, **kw)


def step_deps() -> None:
    if not (ROOT / "vendor" / "mpv" / "libmpv-2.dll").exists() or \
            not (ROOT / "vendor" / "ffmpeg" / "bin" / "ffmpeg.exe").exists():
        run([sys.executable, str(ROOT / "scripts" / "setup_deps.py")])


def step_shell_dll() -> None:
    run(["cmd", "/c", str(ROOT / "native" / "shell" / "build.cmd")])


def step_nuitka() -> Path:
    cmd = [sys.executable, "-m", "nuitka", "--standalone", "--assume-yes-for-downloads",
           "--enable-plugin=pyside6", "--windows-console-mode=attach",
           f"--windows-icon-from-ico={ROOT / 'assets' / 'icons' / 'flicker.ico'}",
           "--output-filename=Flicker.exe", f"--output-dir={NUITKA_OUT}",
           "--company-name=Flicker", "--product-name=Flicker",
           f"--file-version={__version__}", f"--product-version={__version__}",
           "--file-description=Flicker media player",
           "--include-package=flicker", "--include-package-data=flicker.themes",
           "--include-package=shutter", "--include-package=reel",
           "--include-module=mpv", "--include-package=mutagen", "--include-package=PIL",
           "--include-package=pillow_heif", "--include-module=send2trash",
           "--include-package=winrt", "--include-package=pychromecast",
           "--include-package=zeroconf", "--nofollow-import-to=pytest",
           "--nofollow-import-to=tests", "--noinclude-qt-translations",
           "--include-qt-plugins=imageformats,iconengines,platforms,styles"]
    cmd += [f"--include-module={m}" for m in PLUGIN_STDLIB]
    cmd.append(str(ROOT / "packaging" / "Flicker.py"))
    run(cmd)
    return NUITKA_OUT / "Flicker.dist"


def step_assemble(nuitka_dist: Path) -> None:
    if DIST.exists():
        shutil.rmtree(DIST)
    shutil.copytree(nuitka_dist, DIST)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "include", "*.lib", "*.a")
    shutil.copytree(ROOT / "vendor", DIST / "vendor", ignore=ignore)
    shutil.copytree(ROOT / "assets", DIST / "assets", ignore=ignore)
    shutil.copytree(ROOT / "plugins", DIST / "plugins", ignore=ignore)
    shutil.copy2(BUILD / "shell" / "FlickerShell.dll", DIST / "FlickerShell.dll")
    # Shutter (photos) ships as a copy of Flicker.exe: started as Shutter.exe it runs
    # shutter.main (see flicker/main.py), sharing the same bundled libraries.
    shutil.copy2(DIST / "Flicker.exe", DIST / "Shutter.exe")
    # Reel (timeline video editor) likewise: Reel.exe runs reel.main.
    shutil.copy2(DIST / "Flicker.exe", DIST / "Reel.exe")
    for doc in ("LICENSE", "README.md", "THEMES.md", "PLUGINS.md", "PLUGIN_AUTHORING_FOR_AI.md",
                "TOOLS.md", "SHUTTER.md", "REEL.md", "THIRD-PARTY-NOTICES.md"):
        if (ROOT / doc).exists():
            shutil.copy2(ROOT / doc, DIST / doc)
    print(f"assembled {DIST}  ({_size(DIST) / 2**20:.0f} MB)")


def step_msix() -> bool:
    """Windows 11 menu package for the *installed* layout. Returns True if signed.

    Signing needs a code-signing certificate: set FLICKER_SIGN_PFX (path to a .pfx) and
    FLICKER_SIGN_PASSWORD (CI uses repository secrets). Unsigned builds still get the
    classic right-click menu; the installer only registers a signed package."""
    from flicker.shell.modern import _sdk_tool, build_package
    msix = build_package(BUILD / "sparse-release", root=DIST, exe=DIST / "Flicker.exe",
                         dll=DIST / "FlickerShell.dll")
    shutil.copy2(msix, DIST / "Flicker-ContextMenu.msix")
    pfx, password = os.environ.get("FLICKER_SIGN_PFX"), os.environ.get("FLICKER_SIGN_PASSWORD")
    if not pfx or not Path(pfx).is_file():
        print("no signing certificate: Windows 11 menu package left unsigned "
              "(the installer will use the classic menu only)")
        return False
    run([_sdk_tool("signtool.exe"), "sign", "/q", "/fd", "SHA256", "/f", pfx,
         "/p", password or "", str(DIST / "Flicker-ContextMenu.msix")])
    return True


def step_zip() -> Path:
    out = BUILD / f"Flicker-{__version__}-windows-portable.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in sorted(DIST.rglob("*")):
            if f.is_file():
                z.write(f, Path("Flicker") / f.relative_to(DIST))
    print(f"portable zip: {out}  ({out.stat().st_size / 2**20:.0f} MB)")
    return out


def find_iscc() -> str | None:
    for p in (shutil.which("iscc"),
              Path(os.environ.get("ProgramFiles(x86)", "")) / "Inno Setup 6" / "ISCC.exe",
              Path(os.environ.get("ProgramFiles", "")) / "Inno Setup 6" / "ISCC.exe",
              Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe"):
        if p and Path(p).is_file():
            return str(p)
    return None


def step_wizard_images() -> None:
    """Installer artwork (BMP, as Inno Setup requires) made from the logo."""
    from PIL import Image
    logo = Image.open(ROOT / "assets" / "icons" / "png" / "flicker-256.png").convert("RGBA")
    small = Image.new("RGB", (138, 140), "white")
    small.paste(logo.resize((110, 110), Image.Resampling.LANCZOS), (14, 15),
                logo.resize((110, 110), Image.Resampling.LANCZOS))
    small.save(BUILD / "wizard-small.bmp")
    big = Image.new("RGB", (410, 797), (31, 31, 33))
    big.paste(logo.resize((256, 256), Image.Resampling.LANCZOS), (77, 270),
              logo.resize((256, 256), Image.Resampling.LANCZOS))
    big.save(BUILD / "wizard.bmp")


def step_installer(signed_msix: bool) -> Path | None:
    iscc = find_iscc()
    if not iscc:
        print("Inno Setup not found: skipping the installer (the portable zip is ready). "
              "Install Inno Setup 6 to build it, or let CI do it.")
        return None
    step_wizard_images()
    defines = [f"/DAppVersion={__version__}", f"/DDistDir={DIST}", f"/DBuildDir={BUILD}"]
    if signed_msix:
        defines.append("/DSignedMenuPackage=1")
    run([iscc, *defines, str(ROOT / "packaging" / "flicker.iss")])
    out = BUILD / f"Flicker-{__version__}-setup.exe"
    print(f"installer: {out}")
    return out


def _size(folder: Path) -> int:
    return sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())


def main() -> int:
    if sys.platform != "win32":
        print("This script builds the Windows release; see README.md for Linux/macOS.")
        return 1
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-exe", action="store_true", help="reuse the last Nuitka build")
    args = ap.parse_args()
    BUILD.mkdir(exist_ok=True)
    step_deps()
    step_shell_dll()
    nuitka_dist = NUITKA_OUT / "Flicker.dist"
    if not args.no_exe or not nuitka_dist.exists():
        nuitka_dist = step_nuitka()
    step_assemble(nuitka_dist)
    signed = step_msix()
    step_zip()
    step_installer(signed)
    import build_websetup                       # small downloader for the GitHub release
    print(f"web installer: {build_websetup.build()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
