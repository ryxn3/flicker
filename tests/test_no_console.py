"""The installed app has no console, so Windows can hand it an invalid stdin handle.
Any subprocess call that redirects stdout/stderr but leaves stdin alone then fails with
"[WinError 6] The handle is invalid" (seen as: motion blur -> probe -> crash)."""
import ast
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
REDIRECTS = {"capture_output", "stdout", "stderr"}


def test_every_redirecting_subprocess_call_sets_stdin():
    missing = []
    for pkg in ("flicker", "shutter", "reel"):
        for path in (ROOT / pkg).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text("utf-8"))):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and isinstance(node.func.value, ast.Name)
                        and node.func.value.id == "subprocess"
                        and node.func.attr in ("run", "Popen", "check_output")):
                    kws = {k.arg for k in node.keywords}
                    redirects = kws & REDIRECTS or node.func.attr == "check_output"
                    if redirects and not kws & {"stdin", "input"}:
                        missing.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert not missing, "add stdin=subprocess.DEVNULL to: " + ", ".join(missing)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows handle behaviour")
def test_probe_works_with_an_invalid_stdin_handle(tmp_path):
    from flicker.tools import ffbin
    try:
        ffmpeg = ffbin.ffmpeg()
    except FileNotFoundError:
        pytest.skip("FFmpeg not installed")
    clip = tmp_path / "c.mp4"
    subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc=d=1:s=64x48",
                    str(clip)], stdin=subprocess.DEVNULL, check=True)
    # A child Python whose stdin handle is garbage, like Flicker.exe started from Explorer.
    code = ("import ctypes, sys; ctypes.windll.kernel32.SetStdHandle(-10, ctypes.c_void_p(0x1234));"
            "from flicker.tools.probe import probe; print(round(probe(sys.argv[1]).duration))")
    r = subprocess.run([sys.executable, "-c", code, str(clip)], stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "1"


def test_cli_survives_redirected_output_in_a_legacy_code_page(tmp_path):
    """`Flicker.exe motion-blur ... > log.txt` printed "→" into cp1252 and crashed."""
    code = ("import io, sys; sys.stdout = io.TextIOWrapper(io.BytesIO(), encoding='cp1252');"
            "from flicker.tools.cli import safe_output; safe_output();"
            "print('clip.mp4 \u2192 motion blur'); sys.stdout.flush();"
            "sys.stderr.write(sys.stdout.buffer.getvalue().decode('cp1252'))")
    r = subprocess.run([sys.executable, "-c", code], stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr
    assert "clip.mp4 ? motion blur" in r.stderr
