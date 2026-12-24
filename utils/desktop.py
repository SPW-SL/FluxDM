"""Cross-platform helpers to open downloaded files or reveal them in the OS file manager."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from utils.subprocesses import build_subprocess_kwargs


def open_file_natively(file_path: Path, *, platform_name: str | None = None) -> bool:
    """Open a completed file with the user's default OS application."""
    target = Path(file_path).resolve()
    if not target.exists():
        return False

    active_platform = platform_name or sys.platform
    try:
        if active_platform == "win32":
            startfile = getattr(os, "startfile", None)
            if startfile is not None:
                startfile(str(target))
                return True
            subprocess.Popen(
                ["cmd", "/c", "start", "", str(target)],
                **build_subprocess_kwargs(platform_name="win32"),
            )
            return True

        subprocess.Popen(
            ["xdg-open", str(target)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **build_subprocess_kwargs(platform_name=active_platform),
        )
        return True
    except OSError:
        return False


def reveal_in_file_manager(path: Path, *, platform_name: str | None = None) -> bool:
    """Open the containing directory (and select the file on Windows Explorer)."""
    target = Path(path).resolve()
    folder = target if target.is_dir() else target.parent
    if not folder.exists():
        return False

    active_platform = platform_name or sys.platform
    try:
        if active_platform == "win32":
            if target.is_file():
                subprocess.Popen(
                    ["explorer.exe", f"/select,{target}"],
                    **build_subprocess_kwargs(platform_name="win32"),
                )
            else:
                subprocess.Popen(
                    ["explorer.exe", str(folder)],
                    **build_subprocess_kwargs(platform_name="win32"),
                )
            return True

        subprocess.Popen(
            ["xdg-open", str(folder)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **build_subprocess_kwargs(platform_name=active_platform),
        )
        return True
    except OSError:
        return False
