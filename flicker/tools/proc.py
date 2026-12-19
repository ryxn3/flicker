"""Pause/resume a child process (used for the job queue's pause button)."""
from __future__ import annotations

import os
import signal
import subprocess
import sys


def suspend(p: subprocess.Popen) -> None:
    if sys.platform == "win32":
        _nt_call("NtSuspendProcess", p.pid)
    else:
        os.kill(p.pid, signal.SIGSTOP)


def resume(p: subprocess.Popen) -> None:
    if sys.platform == "win32":
        _nt_call("NtResumeProcess", p.pid)
    else:
        os.kill(p.pid, signal.SIGCONT)


def _nt_call(fn: str, pid: int) -> None:
    # Undocumented but stable since Windows XP; suspends every thread of the process.
    import ctypes
    PROCESS_SUSPEND_RESUME = 0x0800
    k32, ntdll = ctypes.windll.kernel32, ctypes.windll.ntdll
    handle = k32.OpenProcess(PROCESS_SUSPEND_RESUME, False, pid)
    if handle:
        try:
            getattr(ntdll, fn)(handle)
        finally:
            k32.CloseHandle(handle)
