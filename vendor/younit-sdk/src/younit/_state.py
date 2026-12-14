"""Internal: per-user state directories for the SDK."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def state_dir() -> Path:
    """Return the SDK state directory, creating it if missing."""
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        base = Path(local) if local else Path.home() / "AppData" / "Local"
        path = base / "younit"
    else:
        path = Path.home() / ".younit"
    path.mkdir(parents=True, exist_ok=True)
    return path


def tmp_dir() -> Path:
    """Return the SDK temp directory inside :func:`state_dir`, creating it if missing."""
    path = state_dir() / "tmp"
    path.mkdir(parents=True, exist_ok=True)
    return path
