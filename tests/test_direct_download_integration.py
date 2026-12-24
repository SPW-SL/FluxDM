"""Integration tests for Aria2RpcEngine, HttpRangeEngine, and DirectDownloadController."""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

from core.aria2_engine import Aria2RpcEngine, parse_bitfield_to_segments
from core.direct_engine import DirectDownloadController
from core.http_range_engine import HttpRangeEngine
from core.models import DownloadStatus, DownloadTask, EngineType
from db.repository import DownloadRepository


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_parse_bitfield_to_segments() -> None:
    segs = parse_bitfield_to_segments("f0", total_bytes=1000, completed_bytes=500, num_segments=4)
    assert len(segs) == 4
    assert segs[0].status == "completed"
    assert segs[1].status == "completed"
    assert segs[2].downloaded_bytes == 0
    assert segs[3].downloaded_bytes == 0


async def test_aria2_rpc_engine_parallel_download_and_clean_shutdown(
    range_http_server: tuple[str, dict[str, bytes]],
    tmp_path: Path,
) -> None:
    base_url, payloads = range_http_server
    expected = payloads["/large.bin"]

    engine = Aria2RpcEngine()
    assert engine.resolve_aria2c_binary() is not None

    task = DownloadTask(
        url=f"{base_url}/large.bin",
        file_name="aria2_large.bin",
        save_dir=tmp_path,
        engine_type=EngineType.ARIA2,
        connections=8,
        total_bytes=len(expected),
        accept_ranges=True,
    )

    try:
        gid = await engine.start_download(task)
        assert gid
        assert engine.is_running is True
        await engine.set_global_speed_limit(0)

        deadline = asyncio.get_running_loop().time() + 15.0
        snapshot = await engine.get_snapshot(task)
        while snapshot.status not in {DownloadStatus.COMPLETED, DownloadStatus.FAILED}:
            assert asyncio.get_running_loop().time() < deadline, "aria2c download timed out"
            await asyncio.sleep(0.08)
            snapshot = await engine.get_snapshot(task)

        assert snapshot.status == DownloadStatus.COMPLETED
        assert len(snapshot.segments) == 8
        assert task.target_path.is_file()
        assert _sha256(task.target_path.read_bytes()) == _sha256(expected)
    finally:
        await engine.shutdown()
        assert engine.is_running is False


async def test_http_range_engine_segmented_pause_resume_and_single_stream(
    range_http_server: tuple[str, dict[str, bytes]],
    repository: DownloadRepository,
    tmp_path: Path,
) -> None:
    base_url, payloads = range_http_server
    expected_large = payloads["/large.bin"]

    engine = HttpRangeEngine(repository=repository)
    task = DownloadTask(
        url=f"{base_url}/large.bin",
        file_name="range_large.bin",
        save_dir=tmp_path,
        engine_type=EngineType.HTTP_RANGE,
        connections=6,
        total_bytes=len(expected_large),
        accept_ranges=True,
        speed_limit_kbps=1536,  # Throttle slightly so pause catches active transfer cleanly
    )
    repository.upsert_download(task)

    await engine.start_download(task)
    await asyncio.sleep(0.15)
    await engine.pause_download(task)
    assert task.status == DownloadStatus.PAUSED

    saved = repository.get_download(task.id)
    assert saved is not None
    assert saved.status == DownloadStatus.PAUSED

    # Remove speed limit and resume to completion
    await engine.set_task_speed_limit(task, 0)
    await engine.resume_download(task)
    await engine.wait_for_completion(task.id)

    assert task.status == DownloadStatus.COMPLETED
    assert task.target_path.is_file()
    assert _sha256(task.target_path.read_bytes()) == _sha256(expected_large)

    # Also verify non-range server fallback
    expected_txt = payloads["/no-range.txt"]
    single_task = DownloadTask(
        url=f"{base_url}/no-range.txt",
        file_name="no_range.txt",
        save_dir=tmp_path,
        engine_type=EngineType.HTTP_RANGE,
        connections=4,
    )
    await engine.start_download(single_task)
    await engine.wait_for_completion(single_task.id)
    assert single_task.status == DownloadStatus.COMPLETED
    assert single_task.target_path.read_bytes() == expected_txt
    await engine.shutdown()


async def test_direct_download_controller_fallback_mode(
    range_http_server: tuple[str, dict[str, bytes]],
    repository: DownloadRepository,
    tmp_path: Path,
) -> None:
    base_url, payloads = range_http_server
    expected = payloads["/head-blocked.iso"]

    controller = DirectDownloadController(repository=repository, force_fallback=True)
    assert controller.preferred_engine_type() == EngineType.HTTP_RANGE

    task = DownloadTask(
        url=f"{base_url}/head-blocked.iso",
        file_name="ubuntu-minimal.iso",
        save_dir=tmp_path,
        connections=4,
    )
    await controller.start_download(task)

    deadline = asyncio.get_running_loop().time() + 10.0
    snap = await controller.get_snapshot(task)
    while snap.status not in {DownloadStatus.COMPLETED, DownloadStatus.FAILED}:
        assert asyncio.get_running_loop().time() < deadline
        await asyncio.sleep(0.05)
        snap = await controller.get_snapshot(task)

    assert snap.status == DownloadStatus.COMPLETED
    assert task.target_path.read_bytes() == expected
    await controller.shutdown()
