"""Unit tests for SQLite WAL repository CRUD, segment persistence, and crash recovery."""

from __future__ import annotations

from pathlib import Path

from core.models import (
    AppSettings,
    CategoryRule,
    DownloadStatus,
    DownloadTask,
    EngineType,
    MediaOptions,
    SegmentInfo,
)
from db.repository import DownloadRepository


def test_repository_default_seed_and_settings_roundtrip(repository: DownloadRepository) -> None:
    categories = repository.get_categories()
    names = [c.name for c in categories]
    assert names == ["Videos", "Music", "Documents", "Compressed", "Programs", "Other"]

    settings = repository.get_settings()
    assert settings.max_concurrent_downloads == 3
    assert settings.default_connections == 8
    assert settings.theme == "system"

    updated = AppSettings(
        max_concurrent_downloads=5,
        default_connections=16,
        global_speed_limit_kbps=2048,
        speed_limit_enabled=True,
        theme="dark",
        clipboard_monitor=True,
    )
    repository.save_settings(updated)
    reloaded = repository.get_settings()
    assert reloaded.max_concurrent_downloads == 5
    assert reloaded.default_connections == 16
    assert reloaded.global_speed_limit_kbps == 2048
    assert reloaded.speed_limit_enabled is True
    assert reloaded.theme == "dark"
    assert reloaded.clipboard_monitor is True


def test_repository_download_crud_segments_and_crash_recovery(
    repository: DownloadRepository, tmp_path: Path
) -> None:
    segs = [
        SegmentInfo(0, 0, 499, 500, "completed"),
        SegmentInfo(1, 500, 999, 250, "downloading"),
    ]
    task = DownloadTask(
        url="https://example.com/archive.zip",
        file_name="archive.zip",
        save_dir=tmp_path,
        category="Compressed",
        engine_type=EngineType.HTTP_RANGE,
        status=DownloadStatus.DOWNLOADING,
        total_bytes=1000,
        downloaded_bytes=750,
        connections=2,
        accept_ranges=True,
        media_options=MediaOptions(container="mkv", resolution="1080p"),
        segments=segs,
    )
    repository.upsert_download(task)

    loaded = repository.get_download(task.id)
    assert loaded is not None
    assert loaded.file_name == "archive.zip"
    assert loaded.downloaded_bytes == 750
    assert loaded.media_options is not None
    assert loaded.media_options.resolution == "1080p"
    assert len(loaded.segments) == 2
    assert loaded.segments[1].downloaded_bytes == 250

    # Simulate app restart crash recovery
    recovered = repository.recover_interrupted_downloads()
    assert task.id in recovered

    after_recovery = repository.get_download(task.id)
    assert after_recovery is not None
    assert after_recovery.status == DownloadStatus.PAUSED
    assert after_recovery.segments[1].status == "paused"

    # Update progress to completed
    repository.update_progress(
        task.id,
        downloaded_bytes=1000,
        status=DownloadStatus.COMPLETED,
        checksum_sha256="abc123",
    )
    completed = repository.get_download(task.id)
    assert completed is not None
    assert completed.status == DownloadStatus.COMPLETED
    assert completed.completed_at is not None
    assert completed.checksum_sha256 == "abc123"

    # Custom category update
    repository.save_category(CategoryRule("Compressed", "Archives", [".zip", ".7z", ".zst"]))
    cats = {c.name: c for c in repository.get_categories()}
    assert cats["Compressed"].subfolder_name == "Archives"
    assert ".zst" in cats["Compressed"].extensions

    repository.delete_download(task.id)
    assert repository.get_download(task.id) is None
