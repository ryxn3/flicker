"""Hide (or bring back) the "Ask Copilot" / "Ask M365 Copilot" entries in Explorer's
right-click menu.

Windows skips any shell extension whose CLSID is listed under
``HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Shell Extensions\\Blocked``. That is a
per-user, fully reversible switch: nothing is uninstalled and no admin rights are needed.
We only ever add or remove the values *we* wrote (recorded in HKCU\\Software\\Flicker), so
entries blocked by the user or another tool are never touched.

Explorer reads the list when it starts, so the change shows after Explorer restarts (or
after signing out and in).
"""
from __future__ import annotations

import re
import subprocess
import sys

if sys.platform == "win32":
    import winreg

BLOCKED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Shell Extensions\Blocked"
STATE_KEY = r"Software\Flicker"
STATE_VALUE = "HiddenCopilotMenus"

# Handlers known to add Copilot entries to the menu. More are found by scanning the
# installed app packages (see find_copilot_handlers), since the IDs differ per app.
KNOWN = {
    "{CB3B0003-8088-4EDE-8769-8B354AB2FF8C}": "Ask Copilot (Copilot app)",
    "{DB6BACB1-FC31-4B28-9C53-7240A4F98404}": "Ask M365 Copilot (Microsoft 365 app)",
}

_SCAN = r"""
$ErrorActionPreference = 'SilentlyContinue'
Get-AppxPackage | ForEach-Object {
  $m = Join-Path $_.InstallLocation 'AppxManifest.xml'
  if (Test-Path $m) {
    Select-String -Path $m -Pattern '<desktop\d*:Verb[^>]*Id="([^"]*Copilot[^"]*)"[^>]*Clsid="([0-9A-Fa-f-]{36})"' |
      ForEach-Object { foreach ($x in $_.Matches) { "$($x.Groups[2].Value)`t$($x.Groups[1].Value)`t$($_.Filename)" } }
  }
} | Sort-Object -Unique
"""


def find_copilot_handlers() -> dict[str, str]:
    """{"{CLSID}": description} for every Copilot menu handler we know of or can find
    in installed app packages (takes a second or two: run it off the UI thread)."""
    found = dict(KNOWN)
    if sys.platform != "win32":
        return found
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _SCAN],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for line in r.stdout.splitlines():
            clsid, _, verb = line.strip().partition("\t")
            if re.fullmatch(r"[0-9A-Fa-f-]{36}", clsid):
                key = "{" + clsid.upper() + "}"
                found.setdefault(key, re.sub(r"(?<!^)(?=[A-Z][a-z])", " ",
                                             verb.partition("\t")[0]) or "Copilot")
    except (OSError, subprocess.SubprocessError):
        pass
    return found


def _recorded() -> list[str]:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STATE_KEY) as k:
            return list(winreg.QueryValueEx(k, STATE_VALUE)[0])
    except OSError:
        return []


def _record(clsids: list[str]) -> None:
    if clsids:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, STATE_KEY) as k:
            winreg.SetValueEx(k, STATE_VALUE, 0, winreg.REG_MULTI_SZ, sorted(set(clsids)))
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STATE_KEY, 0,
                                winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, STATE_VALUE)
        except OSError:
            pass


def _blocked() -> set[str]:
    out: set[str] = set()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, BLOCKED_KEY) as k:
            i = 0
            while True:
                try:
                    out.add(winreg.EnumValue(k, i)[0].upper())
                except OSError:
                    break
                i += 1
    except OSError:
        pass
    return out


def is_hidden() -> bool:
    """True if every known Copilot handler is blocked for this user."""
    if sys.platform != "win32":
        return False
    if _recorded():
        return True
    blocked = _blocked()
    return all(c.upper() in blocked for c in KNOWN)


def hide(handlers: dict[str, str] | None = None) -> list[str]:
    """Block the Copilot handlers for this user. Returns the CLSIDs we newly blocked."""
    handlers = handlers or find_copilot_handlers()
    already = _blocked()
    ours = _recorded()
    added: list[str] = []
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, BLOCKED_KEY) as k:
        for clsid, name in handlers.items():
            if clsid.upper() in already:
                continue                  # blocked already (by the user or by us): leave it
            winreg.SetValueEx(k, clsid, 0, winreg.REG_SZ, f"{name} - hidden by Flicker")
            added.append(clsid)
    _record(ours + added)
    return added


def show() -> list[str]:
    """Unblock only the entries Flicker blocked. Returns the CLSIDs removed."""
    removed: list[str] = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, BLOCKED_KEY, 0,
                            winreg.KEY_SET_VALUE) as k:
            for clsid in _recorded():
                try:
                    winreg.DeleteValue(k, clsid)
                    removed.append(clsid)
                except OSError:
                    pass
    except OSError:
        pass
    _record([])
    return removed


def restart_explorer() -> None:
    """Restart Explorer so it re-reads the blocked list (open folder windows close)."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(["taskkill", "/f", "/im", "explorer.exe"], stdin=subprocess.DEVNULL,
                   capture_output=True,
                   creationflags=flags)
    subprocess.Popen(["explorer.exe"], creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
