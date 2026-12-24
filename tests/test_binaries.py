"""Unit tests for BinaryManager cross-platform binary resolution and version checks."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

from utils.binaries import BinaryManager, binary_filename


def test_binary_filename_platform_suffix() -> None:
    assert binary_filename("aria2c", platform_name="win32") == "aria2c.exe"
    assert binary_filename("aria2c.exe", platform_name="win32") == "aria2c.exe"
    assert binary_filename("aria2c", platform_name="linux") == "aria2c"


def test_binary_manager_detects_installed_system_and_local_binaries(tmp_path: Path) -> None:
    local_bin = tmp_path / "local_bin"
    local_bin.mkdir()

    if sys.platform == "win32":
        fake_aria = local_bin / "aria2c.exe"
        fake_aria.write_bytes(b"MZ-stub")
        mgr = BinaryManager(local_bin_dir=local_bin, bundled_bin_dir=None, platform_name="win32")
        statuses = mgr.check_and_update_engines(allow_network=False)
        assert statuses["aria2c"].available is True
        assert statuses["aria2c"].source == "local_bin"
        assert statuses["aria2c"].path == fake_aria
    else:
        fake_aria = local_bin / "aria2c"
        fake_aria.write_text(
            "#!/usr/bin/env bash\necho 'aria2 version 1.37.0-custom'\n", encoding="utf-8"
        )
        os.chmod(fake_aria, os.stat(fake_aria).st_mode | stat.S_IXUSR)
        mgr = BinaryManager(local_bin_dir=local_bin, bundled_bin_dir=None, platform_name="linux")
        statuses = mgr.check_and_update_engines(allow_network=False)
        assert statuses["aria2c"].available is True
        assert statuses["aria2c"].source == "local_bin"
        assert statuses["aria2c"].path == fake_aria
        assert "1.37.0-custom" in (statuses["aria2c"].version or "")

    assert statuses["yt-dlp"].available is True
    assert statuses["ffmpeg"].available is True
