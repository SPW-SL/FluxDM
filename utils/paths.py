"""Cross-platform path resolution using pathlib.Path and platformdirs only."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import platformdirs

APP_NAME = "FluxDM"
APP_AUTHOR = "FluxDM"


def _override_root() -> Path | None:
    """Optional base directory override for isolated unit/integration tests."""
    env_dir = os.environ.get("FLUXDM_HOME")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return None


def get_config_dir(*, ensure_exists: bool = True) -> Path:
    root = _override_root()
    path = (root / "config") if root else Path(platformdirs.user_config_dir(APP_NAME, APP_AUTHOR))
    if ensure_exists:
        path.mkdir(parents=True, exist_ok=True)
    return path


def get_data_dir(*, ensure_exists: bool = True) -> Path:
    root = _override_root()
    path = (root / "data") if root else Path(platformdirs.user_data_dir(APP_NAME, APP_AUTHOR))
    if ensure_exists:
        path.mkdir(parents=True, exist_ok=True)
    return path


def get_cache_dir(*, ensure_exists: bool = True) -> Path:
    root = _override_root()
    path = (root / "cache") if root else Path(platformdirs.user_cache_dir(APP_NAME, APP_AUTHOR))
    if ensure_exists:
        path.mkdir(parents=True, exist_ok=True)
    return path


def get_local_bin_dir(*, ensure_exists: bool = True) -> Path:
    """Directory inside app data where managed binaries (aria2c, yt-dlp, ffmpeg) live."""
    path = get_data_dir(ensure_exists=ensure_exists) / "bin"
    if ensure_exists:
        path.mkdir(parents=True, exist_ok=True)
    return path


def get_bundled_bin_dir() -> Path | None:
    """Return bundled bin/ folder when packaged via PyInstaller or local project bin/."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidate = Path(meipass) / "bin"
        if candidate.is_dir():
            return candidate
    if getattr(sys, "frozen", False):
        exe_bin = Path(sys.executable).resolve().parent / "bin"
        if exe_bin.is_dir():
            return exe_bin
    project_bin = Path(__file__).resolve().parent.parent / "bin"
    if project_bin.is_dir():
        return project_bin
    return None


def get_asset_path(filename: str) -> Path | None:
    """Locate a bundled asset (e.g. fluxdm.png / fluxdm.ico) in source or frozen builds."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "assets" / filename
        if bundled.is_file():
            return bundled
    project_asset = Path(__file__).resolve().parent.parent / "assets" / filename
    if project_asset.is_file():
        return project_asset
    return None


def get_db_path() -> Path:
    """Return SQLite database path inside user data directory."""
    return get_data_dir(ensure_exists=True) / "downloads.db"


def get_default_downloads_dir(*, ensure_exists: bool = True) -> Path:
    """Return OS-native Downloads directory via platformdirs."""
    root = _override_root()
    path = (root / "Downloads") if root else Path(platformdirs.user_downloads_dir())
    if ensure_exists:
        path.mkdir(parents=True, exist_ok=True)
    return path
