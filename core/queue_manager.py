"""Central download QueueManager coordinating concurrency, engines, speed limits, and recovery."""

from __future__ import annotations

import asyncio
import shutil
import uuid
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path

from core.categorizer import Categorizer
from core.direct_engine import DirectDownloadController
from core.models import (
    AppSettings,
    DownloadStatus,
    DownloadTask,
    EngineType,
    MediaOptions,
    ProbeResult,
    RouteTarget,
    SegmentInfo,
)
from core.router import SmartURLRouter, guess_filename_from_url, sanitize_filename
from core.torrent_utils import is_magnet_uri, is_torrent_file_path, resolve_local_torrent_path
from core.ytdlp_engine import YtDlpEngine
from db.repository import DownloadRepository
from utils.binaries import BinaryManager
from utils.paths import get_data_dir, get_default_downloads_dir


def _deduplicate_filename(directory: Path, file_name: str, reserved_paths: set[Path]) -> str:
    """Return a non-colliding filename (e.g. 'file (1).zip') if target already exists."""
    candidate = directory / file_name
    if not candidate.exists() and candidate not in reserved_paths:
        return file_name

    lower = file_name.lower()
    if lower.endswith(".tar.gz"):
        stem, suffix = file_name[:-7], file_name[-7:]
    elif lower.endswith(".tar.xz"):
        stem, suffix = file_name[:-7], file_name[-7:]
    else:
        p = Path(file_name)
        stem = p.stem or "download"
        suffix = p.suffix

    for counter in range(1, 1000):
        alt_name = f"{stem} ({counter}){suffix}"
        alt_path = directory / alt_name
        if not alt_path.exists() and alt_path not in reserved_paths:
            return alt_name
    return file_name


def _clone_task(task: DownloadTask) -> DownloadTask:
    """Create a thread-safe detached snapshot copy of a DownloadTask for UI signals."""
    return DownloadTask(
        id=task.id,
        url=task.url,
        final_url=task.final_url,
        file_name=task.file_name,
        save_dir=Path(task.save_dir),
        category=task.category,
        engine_type=task.engine_type,
        status=task.status,
        total_bytes=task.total_bytes,
        downloaded_bytes=task.downloaded_bytes,
        speed_bps=task.speed_bps,
        eta_seconds=task.eta_seconds,
        connections=task.connections,
        active_connections=task.active_connections,
        speed_limit_kbps=task.speed_limit_kbps,
        accept_ranges=task.accept_ranges,
        etag=task.etag,
        last_modified=task.last_modified,
        aria2_gid=task.aria2_gid,
        media_options=deepcopy(task.media_options),
        checksum_sha256=task.checksum_sha256,
        error_message=task.error_message,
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
        created_at=task.created_at,
        updated_at=task.updated_at,
        completed_at=task.completed_at,
    )


class QueueManager:
    """Manages active & queued downloads across Direct (aria2c/HTTP Range) and yt-dlp engines."""

    def __init__(
        self,
        *,
        repository: DownloadRepository,
        binary_manager: BinaryManager | None = None,
        direct_controller: DirectDownloadController | None = None,
        ytdlp_engine: YtDlpEngine | None = None,
        router: SmartURLRouter | None = None,
        poll_interval: float = 0.35,
    ) -> None:
        self._repo = repository
        self._binary_manager = binary_manager or BinaryManager()
        self._direct = direct_controller or DirectDownloadController(
            repository=repository,
            binary_manager=self._binary_manager,
        )
        self._settings: AppSettings = self._repo.get_settings()
        self._ytdlp = ytdlp_engine or YtDlpEngine(
            repository=repository,
            binary_manager=self._binary_manager,
            settings_provider=lambda: self._settings,
        )
        self._router = router or SmartURLRouter(
            media_inspector=self._ytdlp.extract_metadata_async
        )
        self._categorizer = Categorizer(self._repo.get_categories())

        self._tasks: dict[str, DownloadTask] = {}
        self._task_order: list[str] = []
        self._dispatched_ids: set[str] = set()
        self._poll_interval = poll_interval
        self._poll_task: asyncio.Task[None] | None = None
        self._running = False
        self._had_active_work = False
        self._lock = asyncio.Lock()

        # Event callbacks (invoked on the asyncio loop thread)
        self.on_tasks_updated: Callable[[list[DownloadTask]], None] | None = None
        self.on_task_completed: Callable[[DownloadTask], None] | None = None
        self.on_queue_finished: Callable[[], None] | None = None
        self.schedule_gate: Callable[[], bool] | None = None

    @property
    def settings(self) -> AppSettings:
        return self._settings

    @property
    def router(self) -> SmartURLRouter:
        return self._router

    @property
    def categorizer(self) -> Categorizer:
        return self._categorizer

    async def start(self) -> None:
        """Load persisted downloads, recover interrupted transfers, and start polling loop."""
        if self._running:
            return
        self._repo.recover_interrupted_downloads()
        self._settings = self._repo.get_settings()
        self._categorizer.update_rules(self._repo.get_categories())

        persisted = self._repo.list_downloads()
        self._tasks.clear()
        self._task_order.clear()
        for task in persisted:
            self._tasks[task.id] = task
            self._task_order.append(task.id)

        effective_limit = (
            self._settings.global_speed_limit_kbps if self._settings.speed_limit_enabled else 0
        )
        await self._direct.set_global_speed_limit(effective_limit)
        await self._ytdlp.set_global_speed_limit(effective_limit)

        self._running = True
        self._emit_tasks_updated()
        await self._dispatch_queued()
        self._poll_task = asyncio.create_task(self._poll_loop())

    async def shutdown(self) -> None:
        """Stop polling loop, persist active progress as paused, and stop child engines."""
        self._running = False
        if self._poll_task and not self._poll_task.done():
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
        self._poll_task = None

        async with self._lock:
            for task in self._tasks.values():
                if task.status == DownloadStatus.DOWNLOADING:
                    if task.engine_type == EngineType.YTDLP:
                        await self._ytdlp.pause_download(task)
                    else:
                        await self._direct.pause_download(task)
                    task.status = DownloadStatus.PAUSED
                    task.speed_bps = 0.0
                    self._repo.upsert_download(task)

        await self._direct.shutdown()
        await self._ytdlp.shutdown()

    def snapshot_tasks(self) -> list[DownloadTask]:
        return [_clone_task(self._tasks[tid]) for tid in self._task_order if tid in self._tasks]

    async def inspect_url(
        self,
        url: str,
        *,
        override_route: RouteTarget | None = None,
    ) -> ProbeResult:
        return await self._router.inspect_url(url, override_route=override_route)

    async def add_download(
        self,
        *,
        url: str,
        file_name: str | None = None,
        save_dir: Path | None = None,
        route: RouteTarget = RouteTarget.DIRECT,
        connections: int | None = None,
        speed_limit_kbps: int = 0,
        total_bytes: int = 0,
        accept_ranges: bool = False,
        media_options: MediaOptions | None = None,
        explicit_category: str | None = None,
        start_immediately: bool = True,
    ) -> DownloadTask:
        """Create, categorize, persist, and queue a new HTTP, Media, or BitTorrent task."""
        cleaned_url = url.strip()
        task_id = str(uuid.uuid4())

        if is_magnet_uri(cleaned_url) or is_torrent_file_path(cleaned_url):
            route = RouteTarget.TORRENT

        # Persist local .torrent file inside app data so pause/resume survives source deletion
        effective_url = cleaned_url
        if is_torrent_file_path(cleaned_url):
            src_torrent = resolve_local_torrent_path(cleaned_url)
            torrents_dir = get_data_dir(ensure_exists=True) / "torrents"
            torrents_dir.mkdir(parents=True, exist_ok=True)
            managed_copy = torrents_dir / f"{task_id}.torrent"
            if src_torrent != managed_copy:
                shutil.copy2(src_torrent, managed_copy)
            effective_url = managed_copy.as_uri()

        resolved_name = sanitize_filename(
            file_name or guess_filename_from_url(cleaned_url),
            fallback="torrent-download" if route == RouteTarget.TORRENT else "download.bin",
        )
        if route == RouteTarget.MEDIA and media_options is not None:
            ext = (
                media_options.audio_format.lower()
                if media_options.audio_only
                else media_options.container.lower()
            )
            stem = Path(resolved_name).stem or "video"
            resolved_name = sanitize_filename(f"{stem}.{ext}")

        base_dir = (
            Path(save_dir)
            if save_dir is not None
            else Path(
                self._settings.default_download_dir
                or str(get_default_downloads_dir(ensure_exists=True))
            )
        )
        if save_dir is not None:
            category = explicit_category or self._categorizer.categorize_filename(resolved_name)
            final_dir = base_dir
        else:
            category, final_dir = self._categorizer.resolve_save_dir(
                base_dir,
                resolved_name,
                auto_categorize=self._settings.auto_categorize,
                explicit_category=explicit_category,
            )

        if route == RouteTarget.TORRENT:
            engine_type = EngineType.TORRENT
        elif route == RouteTarget.MEDIA:
            engine_type = EngineType.YTDLP
        else:
            engine_type = self._direct.preferred_engine_type()

        conns = connections if connections is not None else self._settings.default_connections

        async with self._lock:
            if route != RouteTarget.TORRENT:
                reserved = {t.target_path for t in self._tasks.values()}
                resolved_name = _deduplicate_filename(final_dir, resolved_name, reserved)

            task = DownloadTask(
                id=task_id,
                url=effective_url,
                final_url=effective_url,
                file_name=resolved_name,
                save_dir=final_dir,
                category=category,
                engine_type=engine_type,
                status=DownloadStatus.QUEUED if start_immediately else DownloadStatus.PAUSED,
                total_bytes=max(0, int(total_bytes)),
                connections=conns,
                speed_limit_kbps=max(0, int(speed_limit_kbps)),
                accept_ranges=accept_ranges,
                media_options=media_options,
            )
            self._repo.upsert_download(task)
            self._tasks[task.id] = task
            self._task_order.insert(0, task.id)

        self._emit_tasks_updated()
        if start_immediately:
            await self._dispatch_queued()
        return _clone_task(task)

    async def add_batch_urls(
        self,
        urls: list[str],
        *,
        save_dir: Path | None = None,
        connections: int | None = None,
    ) -> list[DownloadTask]:
        """Probe and enqueue a batch of HTTP/HTTPS or magnet:? URLs concurrently."""
        cleaned = [
            u.strip()
            for u in urls
            if u.strip().startswith(("http://", "https://")) or is_magnet_uri(u)
        ]
        created: list[DownloadTask] = []
        sem = asyncio.Semaphore(4)

        async def _probe_one(u: str) -> ProbeResult | None:
            async with sem:
                try:
                    return await self._router.inspect_url(u)
                except Exception:  # noqa: BLE001
                    return None

        probes = await asyncio.gather(*(_probe_one(u) for u in cleaned))
        for raw_url, probe in zip(cleaned, probes, strict=False):
            if probe is not None:
                t = await self.add_download(
                    url=raw_url,
                    file_name=probe.suggested_filename,
                    save_dir=save_dir,
                    route=probe.route,
                    connections=connections,
                    total_bytes=probe.total_bytes or 0,
                    accept_ranges=probe.accept_ranges,
                    media_options=MediaOptions() if probe.route == RouteTarget.MEDIA else None,
                )
            else:
                fallback_route = (
                    RouteTarget.TORRENT if is_magnet_uri(raw_url) else RouteTarget.DIRECT
                )
                t = await self.add_download(
                    url=raw_url,
                    save_dir=save_dir,
                    route=fallback_route,
                    connections=connections,
                )
            created.append(t)
        return created

    async def pause_task(self, task_id: str) -> None:
        async with self._lock:
            task = self._tasks.get(task_id)
            if task is None or task.status in {
                DownloadStatus.COMPLETED,
                DownloadStatus.PAUSED,
            }:
                self._dispatched_ids.discard(task_id)
                return
            if task_id in self._dispatched_ids or task.status == DownloadStatus.DOWNLOADING:
                if task.engine_type == EngineType.YTDLP:
                    await self._ytdlp.pause_download(task)
                else:
                    await self._direct.pause_download(task)
            self._dispatched_ids.discard(task_id)
            task.status = DownloadStatus.PAUSED
            task.speed_bps = 0.0
            task.eta_seconds = None
            task.active_connections = 0
            self._repo.update_progress(
                task.id,
                downloaded_bytes=task.downloaded_bytes,
                total_bytes=task.total_bytes,
                status=DownloadStatus.PAUSED,
            )

        self._emit_tasks_updated()
        await self._dispatch_queued()

    async def resume_task(self, task_id: str) -> None:
        async with self._lock:
            task = self._tasks.get(task_id)
            if task is None or task.status == DownloadStatus.COMPLETED or task_id in self._dispatched_ids:
                return
            task.status = DownloadStatus.QUEUED
            task.error_message = None
            self._repo.update_progress(task.id, status=DownloadStatus.QUEUED, error_message="")

        self._emit_tasks_updated()
        await self._dispatch_queued()

    async def pause_all(self) -> None:
        ids = [
            t.id
            for t in self._tasks.values()
            if t.id in self._dispatched_ids
            or t.status in {DownloadStatus.DOWNLOADING, DownloadStatus.QUEUED}
        ]
        for tid in ids:
            await self.pause_task(tid)

    async def resume_all(self) -> None:
        ids = [
            t.id
            for t in self._tasks.values()
            if t.status in {DownloadStatus.PAUSED, DownloadStatus.FAILED}
        ]
        for tid in ids:
            await self.resume_task(tid)

    async def remove_task(self, task_id: str, *, delete_file: bool = False) -> None:
        async with self._lock:
            self._dispatched_ids.discard(task_id)
            task = self._tasks.pop(task_id, None)
            if task_id in self._task_order:
                self._task_order.remove(task_id)
            if task is not None:
                if task.engine_type == EngineType.YTDLP:
                    await self._ytdlp.cancel_download(task, delete_partial=True)
                else:
                    await self._direct.cancel_download(task, delete_partial=True)
                if delete_file:
                    if task.target_path.is_dir():
                        shutil.rmtree(task.target_path, ignore_errors=True)
                    else:
                        task.target_path.unlink(missing_ok=True)
                managed_torrent = get_data_dir(ensure_exists=False) / "torrents" / f"{task_id}.torrent"
                managed_torrent.unlink(missing_ok=True)
                self._repo.delete_download(task_id)

        self._emit_tasks_updated()
        await self._dispatch_queued()

    async def set_global_speed_limit(self, *, enabled: bool, kbps: int) -> None:
        self._settings.speed_limit_enabled = enabled
        if kbps >= 0:
            self._settings.global_speed_limit_kbps = int(kbps)
        self._repo.save_settings(self._settings)

        effective = self._settings.global_speed_limit_kbps if enabled else 0
        await self._direct.set_global_speed_limit(effective)
        await self._ytdlp.set_global_speed_limit(effective)

    async def set_task_speed_limit(self, task_id: str, kbps: int) -> None:
        async with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return
            task.speed_limit_kbps = max(0, int(kbps))
            self._repo.upsert_download(task)
            if task.engine_type != EngineType.YTDLP:
                await self._direct.set_task_speed_limit(task, task.speed_limit_kbps)
        self._emit_tasks_updated()

    async def reload_settings_and_categories(self) -> None:
        self._settings = self._repo.get_settings()
        self._categorizer.update_rules(self._repo.get_categories())
        effective = (
            self._settings.global_speed_limit_kbps if self._settings.speed_limit_enabled else 0
        )
        await self._direct.set_global_speed_limit(effective)
        await self._ytdlp.set_global_speed_limit(effective)
        await self._dispatch_queued()

    async def _dispatch_queued(self) -> None:
        """Promote queued tasks up to max_concurrent_downloads when schedule allows."""
        if self.schedule_gate is not None and not self.schedule_gate():
            return

        async with self._lock:
            active_count = len(self._dispatched_ids)
            available_slots = max(0, self._settings.max_concurrent_downloads - active_count)
            if available_slots <= 0:
                return

            # FIFO: oldest queued tasks start first (tail of _task_order)
            queued_candidates = [
                self._tasks[tid]
                for tid in reversed(self._task_order)
                if tid in self._tasks
                and tid not in self._dispatched_ids
                and self._tasks[tid].status == DownloadStatus.QUEUED
            ]

            for task in queued_candidates[:available_slots]:
                task.status = DownloadStatus.DOWNLOADING
                self._dispatched_ids.add(task.id)
                self._had_active_work = True
                try:
                    if task.engine_type == EngineType.YTDLP:
                        await self._ytdlp.start_download(task)
                    else:
                        await self._direct.start_download(task)
                    self._repo.upsert_download(task)
                except Exception as exc:  # noqa: BLE001
                    self._dispatched_ids.discard(task.id)
                    task.status = DownloadStatus.FAILED
                    task.error_message = str(exc)
                    self._repo.update_progress(
                        task.id, status=DownloadStatus.FAILED, error_message=str(exc)
                    )

        self._emit_tasks_updated()

    async def _poll_loop(self) -> None:
        while self._running:
            await asyncio.sleep(self._poll_interval)
            await self.poll_once()

    async def poll_once(self) -> None:
        """Refresh active task snapshots, persist completions, and dispatch waiting tasks."""
        if self.schedule_gate is not None and not self.schedule_gate():
            active_ids = list(self._dispatched_ids)
            for tid in active_ids:
                await self.pause_task(tid)
                async with self._lock:
                    if tid in self._tasks:
                        self._tasks[tid].status = DownloadStatus.QUEUED
                        self._repo.update_progress(tid, status=DownloadStatus.QUEUED)
            if active_ids:
                self._emit_tasks_updated()
            return

        newly_completed: list[DownloadTask] = []
        slot_freed = False
        changed = False

        async with self._lock:
            for tid in list(self._dispatched_ids):
                task = self._tasks.get(tid)
                if task is None:
                    self._dispatched_ids.discard(tid)
                    slot_freed = True
                    continue

                before_sig = (
                    task.status,
                    task.downloaded_bytes,
                    task.total_bytes,
                    int(task.speed_bps) // 256,
                    task.eta_seconds,
                    task.active_connections,
                    task.file_name,
                    task.error_message,
                    len(task.segments),
                    tuple(s.downloaded_bytes // 16384 for s in task.segments),
                )

                if task.engine_type == EngineType.YTDLP:
                    snap = await self._ytdlp.get_snapshot(task)
                else:
                    snap = await self._direct.get_snapshot(task)

                task.status = snap.status
                if snap.total_bytes > 0:
                    task.total_bytes = snap.total_bytes
                task.downloaded_bytes = snap.downloaded_bytes
                task.speed_bps = snap.speed_bps
                task.eta_seconds = snap.eta_seconds
                task.active_connections = snap.active_connections
                if snap.segments:
                    task.segments = snap.segments
                if snap.aria2_gid:
                    task.aria2_gid = snap.aria2_gid
                if snap.resolved_name and task.engine_type == EngineType.TORRENT:
                    if snap.resolved_name != task.file_name:
                        task.file_name = snap.resolved_name
                        self._repo.upsert_download(task)
                if snap.error_message:
                    task.error_message = snap.error_message

                if task.status != DownloadStatus.DOWNLOADING:
                    self._dispatched_ids.discard(tid)
                    task.speed_bps = 0.0
                    task.active_connections = 0
                    slot_freed = True
                    self._repo.upsert_download(task)
                    if task.status == DownloadStatus.COMPLETED:
                        newly_completed.append(_clone_task(task))

                after_sig = (
                    task.status,
                    task.downloaded_bytes,
                    task.total_bytes,
                    int(task.speed_bps) // 256,
                    task.eta_seconds,
                    task.active_connections,
                    task.file_name,
                    task.error_message,
                    len(task.segments),
                    tuple(s.downloaded_bytes // 16384 for s in task.segments),
                )
                if after_sig != before_sig:
                    changed = True

        if slot_freed:
            await self._dispatch_queued()

        if changed or newly_completed:
            self._emit_tasks_updated()

        for comp in newly_completed:
            if self.on_task_completed is not None:
                self.on_task_completed(comp)

        remaining_work = bool(self._dispatched_ids) or any(
            t.status in {DownloadStatus.DOWNLOADING, DownloadStatus.QUEUED}
            for t in self._tasks.values()
        )
        if self._had_active_work and not remaining_work:
            self._had_active_work = False
            if self.on_queue_finished is not None:
                self.on_queue_finished()

    def _emit_tasks_updated(self) -> None:
        if self.on_tasks_updated is not None:
            self.on_tasks_updated(self.snapshot_tasks())
