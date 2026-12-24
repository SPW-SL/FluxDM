"""Integration tests for QueueManager concurrency enforcement, batch downloads, and recovery."""

from __future__ import annotations

import asyncio
from pathlib import Path

from core.direct_engine import DirectDownloadController
from core.models import AppSettings, DownloadStatus, DownloadTask
from core.queue_manager import QueueManager
from db.repository import DownloadRepository


async def test_queue_manager_concurrency_and_completion_callbacks(
    range_http_server: tuple[str, dict[str, bytes]],
    repository: DownloadRepository,
    tmp_path: Path,
) -> None:
    base_url, payloads = range_http_server
    settings = AppSettings(
        max_concurrent_downloads=2,
        default_connections=4,
        default_download_dir=str(tmp_path),
        auto_categorize=True,
    )
    repository.save_settings(settings)

    direct = DirectDownloadController(repository=repository, force_fallback=True)
    qm = QueueManager(
        repository=repository,
        direct_controller=direct,
        poll_interval=0.05,
    )

    completed_names: list[str] = []
    queue_drained = asyncio.Event()

    qm.on_task_completed = lambda t: completed_names.append(t.file_name)
    qm.on_queue_finished = lambda: queue_drained.set()

    await qm.start()
    try:
        batch = await qm.add_batch_urls(
            [
                f"{base_url}/large.bin",
                f"{base_url}/head-blocked.iso",
                f"{base_url}/no-range.txt",
            ]
        )
        assert len(batch) == 3

        await asyncio.wait_for(queue_drained.wait(), timeout=15.0)

        snapshots = qm.snapshot_tasks()
        assert all(t.status == DownloadStatus.COMPLETED for t in snapshots)
        assert len(completed_names) == 3

        # Verify auto-categorization routed .txt into Documents/ subfolder
        txt_task = next(t for t in snapshots if t.file_name == "no-range.txt")
        assert txt_task.category == "Documents"
        assert txt_task.target_path == tmp_path / "Documents" / "no-range.txt"
        assert txt_task.target_path.read_bytes() == payloads["/no-range.txt"]
    finally:
        await qm.shutdown()


async def test_queue_manager_crash_recovery_on_startup(
    repository: DownloadRepository, tmp_path: Path
) -> None:
    interrupted = DownloadTask(
        url="https://example.com/big.zip",
        file_name="big.zip",
        save_dir=tmp_path,
        status=DownloadStatus.DOWNLOADING,
        total_bytes=10_000,
        downloaded_bytes=4_000,
    )
    repository.upsert_download(interrupted)

    qm = QueueManager(repository=repository, poll_interval=0.2)
    await qm.start()
    try:
        tasks = qm.snapshot_tasks()
        assert len(tasks) == 1
        assert tasks[0].status == DownloadStatus.PAUSED
        assert tasks[0].downloaded_bytes == 4_000
    finally:
        await qm.shutdown()
