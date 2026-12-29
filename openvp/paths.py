"""Frozen-safe path resolution for both source and PyInstaller .exe builds."""

from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def get_bundle_dir() -> Path:
    """Directory containing bundled read-only assets (static HTML, etc.)."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent.parent


def get_app_dir() -> Path:
    """Writable directory next to OpenVP-Studio.exe (or repo root in dev)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_static_dir() -> Path:
    bundled = get_bundle_dir() / "openvp" / "static"
    if bundled.exists():
        return bundled
    return Path(__file__).resolve().parent / "static"


def get_data_dir() -> Path:
    d = get_app_dir() / "data"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_recordings_dir() -> Path:
    d = get_app_dir() / "recordings"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_logs_dir() -> Path:
    d = get_app_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d
