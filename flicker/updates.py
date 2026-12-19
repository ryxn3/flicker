"""Optional update check (Settings -> Extras -> "Check for updates").

Once a day at start-up Flicker asks GitHub for the newest release of REPO. If it is newer
than this build (and not a version the user chose to skip), the user is offered:
  * Windows: download the installer (size and SHA-256 checked against GitHub), run it,
    and close Flicker so it can be replaced;
  * elsewhere: open the release page.
Nothing is downloaded without the user saying yes.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from flicker import __version__

log = logging.getLogger(__name__)

REPO = "ryxn3/flicker"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
PAGE = f"https://github.com/{REPO}/releases/latest"
CHECK_EVERY = 24 * 3600
_INSTALLER = re.compile(r"^Flicker-[0-9][^/\\]*-setup\.exe$", re.I)
_HEADERS = {"User-Agent": "Flicker-Updater", "Accept": "application/vnd.github+json"}


@dataclass
class Release:
    version: str          # "0.2.0"
    page: str             # release web page
    notes: str
    installer_url: str = ""
    installer_name: str = ""
    size: int = 0
    sha256: str = ""


def parse_version(text: str) -> tuple[int, ...]:
    """"v0.10.2" -> (0, 10, 2); anything after the numbers (e.g. "-beta") is ignored."""
    m = re.match(r"v?(\d+(?:\.\d+)*)", text.strip())
    return tuple(int(p) for p in m.group(1).split(".")) if m else ()


def is_newer(candidate: str, current: str = __version__) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def release_from_json(data: dict) -> Release:
    rel = Release(version=str(data.get("tag_name", "")).lstrip("v"),
                  page=str(data.get("html_url") or PAGE), notes=str(data.get("body") or ""))
    for a in data.get("assets") or []:
        name = str(a.get("name", ""))
        if _INSTALLER.match(name):
            url = str(a.get("browser_download_url", ""))
            if not url.startswith(f"https://github.com/{REPO}/releases/download/"):
                continue
            digest = str(a.get("digest") or "")
            rel.installer_url, rel.installer_name = url, name
            rel.size = int(a.get("size") or 0)
            rel.sha256 = digest[7:].lower() if digest.lower().startswith("sha256:") else ""
            break
    return rel


def latest(timeout: float = 10.0) -> Release:
    req = urllib.request.Request(API, headers=_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return release_from_json(json.loads(r.read().decode("utf-8")))


def check(current: str = __version__, skip: str = "") -> Release | None:
    """The newer release, or None (up to date, skipped, or GitHub unreachable)."""
    try:
        rel = latest()
    except (OSError, ValueError) as e:
        log.info("update check failed: %s", e)
        return None
    if not rel.version or rel.version == skip or not is_newer(rel.version, current):
        return None
    return rel


def download(rel: Release, progress: Callable[[int, int], None] | None = None,
             cancelled: Callable[[], bool] = lambda: False) -> Path:
    """Download the installer to a temp folder and verify it. Raises OSError on failure."""
    if not rel.installer_url:
        raise OSError("This release has no Windows installer.")
    folder = Path(tempfile.gettempdir()) / "FlickerUpdate"
    folder.mkdir(exist_ok=True)
    for old in folder.glob("Flicker-*-setup.exe"):
        try:
            old.unlink()
        except OSError:
            pass
    target = folder / rel.installer_name
    sha = hashlib.sha256()
    done = 0
    req = urllib.request.Request(rel.installer_url, headers={"User-Agent": "Flicker-Updater"})
    with urllib.request.urlopen(req, timeout=30) as r, open(target, "wb") as f:
        total = rel.size or int(r.headers.get("Content-Length") or 0)
        while chunk := r.read(1 << 20):
            if cancelled():
                f.close()
                target.unlink(missing_ok=True)
                raise OSError("Cancelled.")
            f.write(chunk)
            sha.update(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    if rel.size and done != rel.size:
        target.unlink(missing_ok=True)
        raise OSError(f"The download is incomplete ({done} of {rel.size} bytes).")
    if rel.sha256 and sha.hexdigest() != rel.sha256:
        target.unlink(missing_ok=True)
        raise OSError("The downloaded installer doesn't match the published file.")
    return target


def can_install() -> bool:
    return sys.platform == "win32"
