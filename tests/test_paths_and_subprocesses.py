"""Unit tests for cross-platform paths, subprocess flags, and auto-categorizer."""

from __future__ import annotations

from pathlib import Path

from core.categorizer import Categorizer
from core.models import CategoryRule
from utils.paths import (
    get_cache_dir,
    get_config_dir,
    get_data_dir,
    get_db_path,
    get_default_downloads_dir,
    get_local_bin_dir,
)
from utils.subprocesses import WINDOWS_CREATE_NO_WINDOW, build_subprocess_kwargs


def test_paths_use_pathlib_and_create_directories(isolated_fluxdm_home: Path) -> None:
    cfg = get_config_dir()
    data = get_data_dir()
    cache = get_cache_dir()
    local_bin = get_local_bin_dir()
    downloads = get_default_downloads_dir()
    db_path = get_db_path()

    for directory in (cfg, data, cache, local_bin, downloads):
        assert isinstance(directory, Path)
        assert directory.is_dir()
        assert isolated_fluxdm_home in directory.parents

    assert db_path == data / "downloads.db"


def test_subprocess_flags_cross_platform() -> None:
    win_kwargs = build_subprocess_kwargs(platform_name="win32", new_process_group=True)
    assert "creationflags" in win_kwargs
    assert win_kwargs["creationflags"] & WINDOWS_CREATE_NO_WINDOW
    assert "start_new_session" not in win_kwargs

    linux_kwargs = build_subprocess_kwargs(platform_name="linux", new_process_group=True)
    assert "creationflags" not in linux_kwargs
    assert linux_kwargs.get("start_new_session") is True


def test_categorizer_extension_routing_and_custom_rules(tmp_path: Path) -> None:
    cat = Categorizer()
    assert cat.categorize_filename("movie_1080p.MKV") == "Videos"
    assert cat.categorize_filename("podcast.mp3") == "Music"
    assert cat.categorize_filename("invoice.pdf") == "Documents"
    assert cat.categorize_filename("backup.tar.gz") == "Compressed"
    assert cat.categorize_filename("FluxDM-x86_64.AppImage") == "Programs"
    assert cat.categorize_filename("installer.exe") == "Programs"
    assert cat.categorize_filename("dataset.parquet") == "Other"

    category, save_dir = cat.resolve_save_dir(tmp_path, "song.flac", auto_categorize=True)
    assert category == "Music"
    assert save_dir == tmp_path / "Music"

    category_flat, flat_dir = cat.resolve_save_dir(tmp_path, "song.flac", auto_categorize=False)
    assert category_flat == "Music"
    assert flat_dir == tmp_path

    # Custom user rule editable via Settings
    cat.update_rules([CategoryRule("Data", "Datasets", ["parquet", ".arrow"])])
    assert cat.categorize_filename("train.parquet") == "Data"
