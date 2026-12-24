"""OS-safe cross-platform Sleep and Shutdown actions when the download queue finishes."""

from __future__ import annotations

import subprocess
import sys

from core.models import PostQueueAction
from utils.subprocesses import build_subprocess_kwargs


def build_power_command(
    action: PostQueueAction | str,
    *,
    platform_name: str | None = None,
) -> list[str] | None:
    """Return the native Windows or Linux command list for Sleep / Shutdown, or None."""
    resolved_action = (
        action if isinstance(action, PostQueueAction) else PostQueueAction(str(action))
    )
    if resolved_action in {PostQueueAction.NONE, PostQueueAction.NOTIFY}:
        return None

    active_platform = platform_name or sys.platform
    if resolved_action == PostQueueAction.SLEEP:
        if active_platform == "win32":
            return ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"]
        return ["systemctl", "suspend"]

    if resolved_action == PostQueueAction.SHUTDOWN:
        if active_platform == "win32":
            return ["shutdown", "/s", "/t", "30", "/c", "FluxDM: Download queue finished."]
        return ["systemctl", "poweroff"]

    return None


def execute_post_queue_action(
    action: PostQueueAction | str,
    *,
    dry_run: bool = False,
    platform_name: str | None = None,
) -> tuple[bool, list[str] | None]:
    """Execute Sleep or Shutdown safely across Windows and Linux."""
    cmd = build_power_command(action, platform_name=platform_name)
    if cmd is None:
        return True, None
    if dry_run:
        return True, cmd

    active_platform = platform_name or sys.platform
    try:
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **build_subprocess_kwargs(platform_name=active_platform),
        )
        return True, cmd
    except OSError:
        return False, cmd
