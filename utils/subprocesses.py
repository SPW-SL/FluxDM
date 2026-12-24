"""OS-safe subprocess creation flags and execution helpers (Windows & Linux)."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Sequence
from typing import Any

WINDOWS_CREATE_NO_WINDOW = 0x08000000
WINDOWS_CREATE_NEW_PROCESS_GROUP = 0x00000200


def build_subprocess_kwargs(
    *,
    platform_name: str | None = None,
    new_process_group: bool = False,
) -> dict[str, Any]:
    """Return platform-appropriate kwargs for subprocess.Popen / subprocess.run.

    Ensures CREATE_NO_WINDOW is passed exclusively on Windows so background
    binaries (aria2c, ffmpeg, yt-dlp) never spawn flashing console windows.
    """
    active_platform = platform_name or sys.platform
    kwargs: dict[str, Any] = {}

    if active_platform == "win32":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", WINDOWS_CREATE_NO_WINDOW)
        if new_process_group:
            flags |= getattr(
                subprocess,
                "CREATE_NEW_PROCESS_GROUP",
                WINDOWS_CREATE_NEW_PROCESS_GROUP,
            )
        kwargs["creationflags"] = flags
    else:
        if new_process_group:
            kwargs["start_new_session"] = True

    return kwargs


def run_command_capture(
    args: Sequence[str],
    *,
    timeout: float = 15.0,
    platform_name: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run an external command safely without opening a console window on Windows."""
    kwargs = build_subprocess_kwargs(platform_name=platform_name)
    return subprocess.run(
        list(args),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
        **kwargs,
    )
