"""Unit tests for SHA-256/MD5 checksums, QueueScheduler, OS power commands, and build scripts."""

from __future__ import annotations

import hashlib
import subprocess
import sys
from datetime import time
from pathlib import Path

import pytest

from build_windows import build_pyinstaller_command
from core.checksum import compute_file_hash, verify_file_checksum
from core.models import AppSettings, PostQueueAction
from core.scheduler import QueueScheduler, is_within_schedule_window
from utils.power import build_power_command, execute_post_queue_action


def test_streaming_checksum_sha256_md5_and_cancel(tmp_path: Path) -> None:
    target = tmp_path / "payload.bin"
    raw = b"FluxDM-Checksum-Verification-Block-" * 4096
    target.write_bytes(raw)

    expected_sha256 = hashlib.sha256(raw).hexdigest()
    expected_md5 = hashlib.md5(raw).hexdigest()

    progress_steps: list[tuple[int, int]] = []
    sha_actual = compute_file_hash(
        target,
        "SHA-256",
        chunk_size=16384,
        progress_callback=lambda done, tot: progress_steps.append((done, tot)),
    )
    assert sha_actual == expected_sha256
    assert progress_steps and progress_steps[-1][0] == len(raw)

    ok_sha, _ = verify_file_checksum(target, f"0x{expected_sha256.upper()}", "sha256")
    assert ok_sha is True

    ok_md5, md5_actual = verify_file_checksum(target, expected_md5, "md5")
    assert ok_md5 is True
    assert md5_actual == expected_md5

    bad_ok, _ = verify_file_checksum(target, "deadbeef", "sha256")
    assert bad_ok is False

    with pytest.raises(InterruptedError):
        compute_file_hash(target, "sha256", cancel_check=lambda: True)

    with pytest.raises(ValueError):
        compute_file_hash(target, "crc32")


def test_queue_scheduler_daytime_and_overnight_windows() -> None:
    # Daytime schedule: 09:00 -> 17:00
    assert is_within_schedule_window(time(9, 0), "09:00", "17:00") is True
    assert is_within_schedule_window(time(13, 30), "09:00", "17:00") is True
    assert is_within_schedule_window(time(17, 0), "09:00", "17:00") is False
    assert is_within_schedule_window(time(3, 0), "09:00", "17:00") is False

    # Overnight schedule: 22:00 -> 06:00
    assert is_within_schedule_window(time(23, 15), "22:00", "06:00") is True
    assert is_within_schedule_window(time(2, 45), "22:00", "06:00") is True
    assert is_within_schedule_window(time(12, 0), "22:00", "06:00") is False

    settings = AppSettings(
        schedule_enabled=True,
        schedule_start_time="01:00",
        schedule_stop_time="05:00",
    )
    sched_allowed = QueueScheduler(lambda: settings, clock_fn=lambda: time(2, 30))
    assert sched_allowed.is_transfer_allowed() is True

    sched_blocked = QueueScheduler(lambda: settings, clock_fn=lambda: time(14, 0))
    assert sched_blocked.is_transfer_allowed() is False


def test_cross_platform_post_queue_power_commands() -> None:
    assert build_power_command(PostQueueAction.NONE, platform_name="win32") is None
    assert build_power_command(PostQueueAction.NOTIFY, platform_name="linux") is None

    win_sleep = build_power_command(PostQueueAction.SLEEP, platform_name="win32")
    assert win_sleep is not None and win_sleep[0] == "rundll32.exe"

    linux_sleep = build_power_command(PostQueueAction.SLEEP, platform_name="linux")
    assert linux_sleep == ["systemctl", "suspend"]

    win_shutdown = build_power_command(PostQueueAction.SHUTDOWN, platform_name="win32")
    assert win_shutdown is not None and win_shutdown[0] == "shutdown" and "/s" in win_shutdown

    linux_shutdown = build_power_command(PostQueueAction.SHUTDOWN, platform_name="linux")
    assert linux_shutdown == ["systemctl", "poweroff"]

    ok, cmd = execute_post_queue_action(
        PostQueueAction.SHUTDOWN, dry_run=True, platform_name="win32"
    )
    assert ok is True and cmd == win_shutdown


def test_packaging_scripts_windows_and_linux_dry_run() -> None:
    project_root = Path(__file__).resolve().parent.parent

    win_cmd = build_pyinstaller_command(
        project_root,
        onefile=True,
        platform_name="win32",
        python_executable="python.exe",
    )
    assert "--onefile" in win_cmd
    assert any(";ui/themes" in arg for arg in win_cmd)

    # Execute dry-run on both build_windows.py and build_linux.sh
    win_dry = subprocess.run(
        [sys.executable, str(project_root / "build_windows.py"), "--dry-run"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert win_dry.returncode == 0

    if sys.platform != "win32":
        linux_dry = subprocess.run(
            ["bash", str(project_root / "build_linux.sh"), "--dry-run"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert linux_dry.returncode == 0
