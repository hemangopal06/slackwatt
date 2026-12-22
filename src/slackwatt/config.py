"""Paths and settings. Everything is overridable by environment variable."""

from __future__ import annotations

import os
from pathlib import Path


def data_dir() -> Path:
    """Root of the local data lake (not in git)."""
    return Path(os.environ.get("SLACKWATT_DATA", "data")).resolve()


def raw_dir() -> Path:
    return data_dir() / "raw"


def lake_dir() -> Path:
    return data_dir() / "lake"


USER_AGENT = "slackwatt/0.1 (open research project)"
