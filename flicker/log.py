"""Logging to a rotating file in the config folder, plus startup timing."""
from __future__ import annotations

import logging
import logging.handlers
import os
import time

from flicker.paths import config_dir

# Captured as early as possible (this module is imported first by main).
_T0 = time.perf_counter()
log = logging.getLogger("flicker")


def setup_logging(debug: bool = False) -> None:
    level = logging.DEBUG if debug or os.environ.get("FLICKER_DEBUG") else logging.INFO
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    fh = logging.handlers.RotatingFileHandler(
        config_dir() / "flicker.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    fh.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(level)
    root.addHandler(fh)
    if level == logging.DEBUG:
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)


def mark(label: str) -> None:
    """Log milliseconds since process start; used to measure startup time."""
    log.debug("perf %-24s %7.1f ms", label, (time.perf_counter() - _T0) * 1000)
