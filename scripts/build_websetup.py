"""Build the Flicker web installer (build/Flicker-web-setup.exe).

It uses the C# compiler that comes with Windows (.NET Framework 4.x), so it needs no SDK.
Source: packaging/websetup/.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "packaging" / "websetup"
OUT = ROOT / "build" / "Flicker-web-setup.exe"


def find_csc() -> Path | None:
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    for fw in ("Framework64", "Framework"):
        csc = windir / "Microsoft.NET" / fw / "v4.0.30319" / "csc.exe"
        if csc.exists():
            return csc
    return None


def build(out: Path = OUT) -> Path:
    csc = find_csc()
    if csc is None:
        raise SystemExit("csc.exe (.NET Framework 4.x) not found")
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(csc), "/nologo", "/target:winexe", "/optimize+", "/platform:anycpu",
           f"/out:{out}",
           f"/win32icon:{ROOT / 'assets' / 'icons' / 'flicker.ico'}",
           f"/win32manifest:{SRC / 'app.manifest'}",
           "/r:System.dll", "/r:System.Drawing.dll", "/r:System.Windows.Forms.dll",
           "/r:System.Web.Extensions.dll",
           str(SRC / "WebSetup.cs")]
    subprocess.run(cmd, check=True)
    return out


if __name__ == "__main__":
    path = build()
    print(f"{path} ({path.stat().st_size // 1024} KB)")
    sys.exit(0)
