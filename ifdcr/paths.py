"""Where bundled resources and user data live (works from source and from the .exe)."""
from __future__ import annotations

import sys
from pathlib import Path


def resource_dir() -> Path:
    """Folder holding bundled read-only files (locales)."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "ifdcr"
    return Path(__file__).resolve().parent


def data_dir() -> Path:
    """Folder for results/logs: next to the .exe, or the project root from source.
    Falls back to Documents/IFDCR when that folder is not writable."""
    base = Path(sys.executable).parent if getattr(sys, "frozen", False) \
        else Path(__file__).resolve().parent.parent
    try:
        probe = base / ".ifdcr_write_test"
        probe.write_text("x")
        probe.unlink()
        return base
    except OSError:
        alt = Path.home() / "Documents" / "IFDCR"
        alt.mkdir(parents=True, exist_ok=True)
        return alt


def logs_dir() -> Path:
    p = data_dir() / "logs"
    p.mkdir(parents=True, exist_ok=True)
    return p
