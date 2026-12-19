"""Open With registration (in a throwaway registry branch) and the single-exe entry point."""
import subprocess
import sys
import uuid

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows registry")


@pytest.fixture()
def branch():
    """A unique HKCU branch standing in for Software\\Classes and Software."""
    import winreg
    from flicker.shell.classic import _delete_tree
    base = rf"Software\FlickerTest-{uuid.uuid4().hex[:8]}"
    yield rf"{base}\Classes", base
    _delete_tree(winreg.HKEY_CURRENT_USER, base)


def _exists(path):
    import winreg
    try:
        winreg.OpenKey(winreg.HKEY_CURRENT_USER, path).Close()
        return True
    except OSError:
        return False


def test_register_and_unregister_open_with(branch, monkeypatch):
    import winreg
    from flicker.shell import assoc
    monkeypatch.setattr(assoc, "_notify_shell", lambda: None)
    classes, root = branch
    assoc.install(classes, root)
    assert assoc.is_installed(classes)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{classes}\.mkv\OpenWithProgids") as k:
        winreg.QueryValueEx(k, assoc.PROGID)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                        rf"{classes}\{assoc.PROGID}\shell\open\command") as k:
        cmd = winreg.QueryValueEx(k, "")[0]
    assert cmd.endswith('"%1"')
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{root}\RegisteredApplications") as k:
        assert winreg.QueryValueEx(k, "Flicker")[0].endswith("Capabilities")
    # A default someone else set must survive (we only add OpenWithProgids).
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{classes}\.mp4") as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "VLC.mp4")
    assoc.uninstall(classes, root)
    assert not assoc.is_installed(classes)
    assert not _exists(rf"{classes}\.mkv")               # nothing left behind
    assert not _exists(rf"{root}\Flicker")
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{classes}\.mp4") as k:
        assert winreg.QueryValueEx(k, "")[0] == "VLC.mp4"


@pytest.mark.parametrize("args,expect", [
    (["--version"], "Flicker 0."),
    (["--help"], "--register-app"),
    (["formats"], "Video:"),
])
def test_single_exe_roles(args, expect):
    r = subprocess.run([sys.executable, "-m", "flicker", *args], capture_output=True,
                       text=True, timeout=60)
    assert r.returncode == 0 and expect in r.stdout
