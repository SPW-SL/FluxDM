"""Pure-Python async HTTP Range segmented download engine with SQLite chunk persistence."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from core.aria2_engine import DirectTransferSnapshot
from core.models import DownloadStatus, DownloadTask, SegmentInfo
from core.router import DEFAULT_USER_AGENT
from db.repository import DownloadRepository

MIN_SEGMENT_SIZE_BYTES = 256 * 1024  # 256 KiB minimum per segment
READ_CHUNK_BYTES = 64 * 1024


class AsyncSpeedLimiter:
    """Token-bucket rate limiter supporting live KB/s adjustments."""

    def __init__(self, limit_kbps: int = 0) -> None:
        self._limit_bps: float = max(0.0, float(limit_kbps) * 1024.0)
        self._tokens: float = self._limit_bps
        self._last_refill: float = time.monotonic()
        self._lock = asyncio.Lock()

    def set_limit_kbps(self, limit_kbps: int) -> None:
        self._limit_bps = max(0.0, float(limit_kbps) * 1024.0)
        self._tokens = min(self._tokens, self._limit_bps)

    async def throttle(self, num_bytes: int) -> None:
        if self._limit_bps <= 0 or num_bytes <= 0:
            return
        async with self._lock:
            now = time.monotonic()
            elapsed = max(0.0, now - self._last_refill)
            self._last_refill = now
            self._tokens = min(self._limit_bps, self._tokens + elapsed * self._limit_bps)

            if self._tokens >= num_bytes:
                self._tokens -= num_bytes
                return

            deficit = num_bytes - self._tokens
            wait_seconds = deficit / self._limit_bps
            self._tokens = 0.0

        if wait_seconds > 0:
            await asyncio.sleep(wait_seconds)


@dataclass
class _ActiveRangeState:
    task: DownloadTask
    part_path: Path
    stop_reason: str | None = None  # "paused" | "canceled"
    runner_task: asyncio.Task[None] | None = None
    limiter: AsyncSpeedLimiter = field(default_factory=AsyncSpeedLimiter)
    active_connections: int = 0
    speed_bps: float = 0.0
    error_message: str | None = None
    last_bytes: int = 0
    last_ts: float = field(default_factory=time.monotonic)


def compute_byte_segments(total_bytes: int, connections: int) -> list[SegmentInfo]:
    """Partition [0, total_bytes - 1] across 1..16 byte ranges."""
    if total_bytes <= 0:
        return [SegmentInfo(0, 0, 0, 0, "pending")]

    max_by_size = max(1, total_bytes // MIN_SEGMENT_SIZE_BYTES)
    count = max(1, min(16, int(connections), max_by_size))
    base_size = total_bytes // count
    segments: list[SegmentInfo] = []

    for idx in range(count):
        start = idx * base_size
        end = (total_bytes - 1) if idx == count - 1 else ((idx + 1) * base_size - 1)
        segments.append(
            SegmentInfo(
                segment_index=idx,
                start_byte=start,
                end_byte=end,
                downloaded_bytes=0,
                status="pending",
            )
        )
    return segments


class HttpRangeEngine:
    """Fallback pure-Python multi-connection segmented downloader using httpx + asyncio."""

    def __init__(self, repository: DownloadRepository | None = None) -> None:
        self._repo = repository
        self._states: dict[str, _ActiveRangeState] = {}
        self._global_limiter = AsyncSpeedLimiter(0)

    async def start(self) -> None:
        return

    async def shutdown(self) -> None:
        for task_id in list(self._states):
            state = self._states.get(task_id)
            if state and state.runner_task and not state.runner_task.done():
                state.stop_reason = "paused"
                state.runner_task.cancel()
                try:
                    await state.runner_task
                except asyncio.CancelledError:
                    pass
        self._states.clear()

    async def set_global_speed_limit(self, kbps: int) -> None:
        self._global_limiter.set_limit_kbps(kbps)

    async def set_task_speed_limit(self, task: DownloadTask, kbps: int) -> None:
        task.speed_limit_kbps = kbps
        state = self._states.get(task.id)
        if state:
            state.limiter.set_limit_kbps(kbps)

    async def start_download(self, task: DownloadTask) -> str:
        existing = self._states.get(task.id)
        if existing and existing.runner_task and not existing.runner_task.done():
            return task.id

        task.save_dir.mkdir(parents=True, exist_ok=True)
        part_path = Path(f"{task.target_path}.part")

        state = _ActiveRangeState(
            task=task,
            part_path=part_path,
            limiter=AsyncSpeedLimiter(task.speed_limit_kbps),
            last_bytes=task.downloaded_bytes,
            last_ts=time.monotonic(),
        )
        task.status = DownloadStatus.DOWNLOADING
        if self._repo:
            self._repo.upsert_download(task)
        self._states[task.id] = state
        state.runner_task = asyncio.create_task(self._run_download(state))
        return task.id

    async def pause_download(self, task: DownloadTask) -> None:
        state = self._states.get(task.id)
        if state and state.runner_task and not state.runner_task.done():
            state.stop_reason = "paused"
            state.runner_task.cancel()
            try:
                await state.runner_task
            except asyncio.CancelledError:
                pass
        task.status = DownloadStatus.PAUSED
        if self._repo:
            self._repo.update_progress(
                task.id,
                downloaded_bytes=task.downloaded_bytes,
                total_bytes=task.total_bytes,
                status=DownloadStatus.PAUSED,
            )
            if task.segments:
                self._repo.save_segments(task.id, task.segments)

    async def resume_download(self, task: DownloadTask) -> str:
        if self._repo and not task.segments:
            task.segments = self._repo.get_segments(task.id)
        return await self.start_download(task)

    async def cancel_download(self, task: DownloadTask, *, delete_partial: bool = True) -> None:
        state = self._states.pop(task.id, None)
        if state and state.runner_task and not state.runner_task.done():
            state.stop_reason = "canceled"
            state.runner_task.cancel()
            try:
                await state.runner_task
            except asyncio.CancelledError:
                pass

        task.status = DownloadStatus.CANCELED
        if delete_partial:
            Path(f"{task.target_path}.part").unlink(missing_ok=True)
            if task.status != DownloadStatus.COMPLETED:
                task.target_path.unlink(missing_ok=True)

    async def get_snapshot(self, task: DownloadTask) -> DirectTransferSnapshot:
        state = self._states.get(task.id)
        if state is None:
            return DirectTransferSnapshot(
                task_id=task.id,
                status=task.status,
                total_bytes=task.total_bytes,
                downloaded_bytes=task.downloaded_bytes,
                speed_bps=0.0,
                eta_seconds=None,
                active_connections=0,
                segments=list(task.segments),
                error_message=task.error_message,
            )

        now = time.monotonic()
        dt = now - state.last_ts
        if dt >= 0.25:
            delta_bytes = max(0, task.downloaded_bytes - state.last_bytes)
            inst_speed = delta_bytes / dt
            state.speed_bps = (
                inst_speed if state.speed_bps <= 0 else (0.65 * inst_speed + 0.35 * state.speed_bps)
            )
            state.last_bytes = task.downloaded_bytes
            state.last_ts = now

        if task.status != DownloadStatus.DOWNLOADING:
            state.speed_bps = 0.0

        eta: int | None = None
        if state.speed_bps > 0 and task.total_bytes > task.downloaded_bytes:
            eta = int((task.total_bytes - task.downloaded_bytes) / state.speed_bps)

        return DirectTransferSnapshot(
            task_id=task.id,
            status=task.status,
            total_bytes=task.total_bytes,
            downloaded_bytes=task.downloaded_bytes,
            speed_bps=state.speed_bps,
            eta_seconds=eta,
            active_connections=state.active_connections,
            segments=[
                SegmentInfo(
                    s.segment_index,
                    s.start_byte,
                    s.end_byte,
                    s.downloaded_bytes,
                    s.status,
                )
                for s in task.segments
            ],
            error_message=state.error_message,
        )

    async def wait_for_completion(self, task_id: str) -> None:
        """Helper used by tests and queue runners to await underlying transfer task."""
        state = self._states.get(task_id)
        if state and state.runner_task:
            await state.runner_task

    async def _run_download(self, state: _ActiveRangeState) -> None:
        task = state.task
        url = task.final_url or task.url
        file_lock = asyncio.Lock()

        try:
            async with httpx.AsyncClient(
                follow_redirects=True,
                timeout=30.0,
                headers={"User-Agent": DEFAULT_USER_AGENT},
            ) as client:
                # Probe size and Range capability if not yet populated
                if task.total_bytes <= 0:
                    async with client.stream("GET", url, headers={"Range": "bytes=0-0"}) as probe:
                        probe.raise_for_status()
                        url = str(probe.url)
                        task.final_url = url
                        cr = probe.headers.get("content-range", "")
                        if "/" in cr and cr.rsplit("/", 1)[-1].isdigit():
                            task.total_bytes = int(cr.rsplit("/", 1)[-1])
                            task.accept_ranges = True
                        elif probe.headers.get("content-length", "").isdigit():
                            task.total_bytes = int(probe.headers["content-length"])
                            task.accept_ranges = (
                                probe.status_code == 206
                                or probe.headers.get("accept-ranges", "").lower() == "bytes"
                            )

                use_segmented = task.accept_ranges and task.total_bytes > 0 and task.connections > 1
                if not use_segmented:
                    await self._download_single_stream(client, state, url)
                else:
                    if (
                        not task.segments
                        or not state.part_path.exists()
                        or sum(s.length for s in task.segments) != task.total_bytes
                    ):
                        task.segments = compute_byte_segments(task.total_bytes, task.connections)
                        with state.part_path.open("wb") as fh:
                            fh.truncate(task.total_bytes)

                    task.downloaded_bytes = sum(s.downloaded_bytes for s in task.segments)
                    if self._repo:
                        self._repo.upsert_download(task)

                    with state.part_path.open("r+b") as fh:
                        workers = [
                            asyncio.create_task(
                                self._download_segment(client, state, url, seg, fh, file_lock)
                            )
                            for seg in task.segments
                            if seg.downloaded_bytes < seg.length
                        ]
                        if workers:
                            await asyncio.gather(*workers)

                state.part_path.replace(task.target_path)
                task.downloaded_bytes = (
                    task.total_bytes if task.total_bytes > 0 else task.target_path.stat().st_size
                )
                task.total_bytes = task.downloaded_bytes
                task.status = DownloadStatus.COMPLETED
                state.active_connections = 0
                if self._repo:
                    if task.segments:
                        self._repo.save_segments(task.id, task.segments)
                    self._repo.update_progress(
                        task.id,
                        downloaded_bytes=task.downloaded_bytes,
                        total_bytes=task.total_bytes,
                        status=DownloadStatus.COMPLETED,
                    )

        except asyncio.CancelledError:
            state.active_connections = 0
            if state.stop_reason == "paused":
                for seg in task.segments:
                    if seg.status == "downloading":
                        seg.status = "paused"
                task.status = DownloadStatus.PAUSED
            elif state.stop_reason == "canceled":
                task.status = DownloadStatus.CANCELED
            if self._repo and state.stop_reason == "paused":
                if task.segments:
                    self._repo.save_segments(task.id, task.segments)
                self._repo.update_progress(
                    task.id,
                    downloaded_bytes=task.downloaded_bytes,
                    total_bytes=task.total_bytes,
                    status=DownloadStatus.PAUSED,
                )
            raise
        except Exception as exc:  # noqa: BLE001
            state.active_connections = 0
            state.error_message = str(exc)
            task.error_message = str(exc)
            task.status = DownloadStatus.FAILED
            if self._repo:
                self._repo.update_progress(
                    task.id,
                    downloaded_bytes=task.downloaded_bytes,
                    total_bytes=task.total_bytes,
                    status=DownloadStatus.FAILED,
                    error_message=str(exc),
                )

    async def _download_segment(
        self,
        client: httpx.AsyncClient,
        state: _ActiveRangeState,
        url: str,
        segment: SegmentInfo,
        fh: object,
        file_lock: asyncio.Lock,
    ) -> None:
        task = state.task
        cursor = segment.start_byte + segment.downloaded_bytes
        if cursor > segment.end_byte:
            segment.status = "completed"
            return

        segment.status = "downloading"
        state.active_connections += 1
        bytes_since_persist = 0
        last_persist_ts = time.monotonic()
        try:
            headers = {"Range": f"bytes={cursor}-{segment.end_byte}"}
            async with client.stream("GET", url, headers=headers) as resp:
                resp.raise_for_status()
                if resp.status_code != 206 and segment.start_byte > 0:
                    raise RuntimeError(
                        f"Origin ignored HTTP Range header (returned HTTP {resp.status_code})"
                    )
                async for chunk in resp.aiter_bytes(chunk_size=READ_CHUNK_BYTES):
                    if not chunk:
                        continue
                    remaining = (segment.end_byte - cursor) + 1
                    if remaining <= 0:
                        break
                    slice_bytes = chunk[:remaining]

                    await self._global_limiter.throttle(len(slice_bytes))
                    await state.limiter.throttle(len(slice_bytes))

                    async with file_lock:
                        fh.seek(cursor)  # type: ignore[attr-defined]
                        fh.write(slice_bytes)  # type: ignore[attr-defined]

                    n = len(slice_bytes)
                    cursor += n
                    segment.downloaded_bytes += n
                    task.downloaded_bytes = sum(s.downloaded_bytes for s in task.segments)
                    bytes_since_persist += n

                    now_ts = time.monotonic()
                    if (
                        self._repo
                        and bytes_since_persist >= 512 * 1024
                        and (now_ts - last_persist_ts) >= 1.0
                    ):
                        bytes_since_persist = 0
                        last_persist_ts = now_ts
                        self._repo.update_segment_progress(
                            task.id,
                            segment.segment_index,
                            segment.downloaded_bytes,
                            "downloading",
                        )

            segment.status = "completed"
            if self._repo:
                self._repo.update_segment_progress(
                    task.id,
                    segment.segment_index,
                    segment.downloaded_bytes,
                    "completed",
                )
        finally:
            state.active_connections = max(0, state.active_connections - 1)

    async def _download_single_stream(
        self,
        client: httpx.AsyncClient,
        state: _ActiveRangeState,
        url: str,
    ) -> None:
        task = state.task
        existing_size = (
            state.part_path.stat().st_size if (state.part_path.exists() and task.accept_ranges) else 0
        )
        headers: dict[str, str] = {}
        mode = "wb"
        if existing_size > 0 and task.accept_ranges:
            headers["Range"] = f"bytes={existing_size}-"
            mode = "ab"

        state.active_connections = 1
        try:
            async with client.stream("GET", url, headers=headers) as resp:
                resp.raise_for_status()
                if resp.status_code == 200:
                    existing_size = 0
                    mode = "wb"
                    if resp.headers.get("content-length", "").isdigit():
                        task.total_bytes = int(resp.headers["content-length"])
                task.downloaded_bytes = existing_size
                task.segments = [
                    SegmentInfo(
                        0,
                        0,
                        max(0, task.total_bytes - 1),
                        existing_size,
                        "downloading",
                    )
                ]
                with state.part_path.open(mode) as fh:
                    async for chunk in resp.aiter_bytes(chunk_size=READ_CHUNK_BYTES):
                        if not chunk:
                            continue
                        await self._global_limiter.throttle(len(chunk))
                        await state.limiter.throttle(len(chunk))
                        fh.write(chunk)
                        task.downloaded_bytes += len(chunk)
                        task.segments[0].downloaded_bytes = task.downloaded_bytes

                task.segments[0].end_byte = max(0, task.downloaded_bytes - 1)
                task.segments[0].status = "completed"
        finally:
            state.active_connections = 0
