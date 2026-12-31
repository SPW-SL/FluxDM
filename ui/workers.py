"""Background asyncio & QThread worker bridge keeping zero I/O on the Qt UI thread."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal

from core.browser_bridge import BrowserBridgeServer, CaughtDownloadRequest
from core.checksum import compute_file_hash
from core.models import DownloadStatus, DownloadTask, MediaOptions, RouteTarget
from core.queue_manager import QueueManager
from core.scheduler import QueueScheduler
from core.torrent_utils import is_magnet_uri
from core.updater import UpdateCheckResult, check_for_updates, download_and_verify_update
from db.repository import DownloadRepository
from utils.binaries import BinaryManager

_KEEPALIVE_WORKERS: set[QThread] = set()


def track_background_worker(worker: QThread) -> None:
    """Keep a parentless QThread referenced until finished so closing dialogs never aborts or freezes."""
    _KEEPALIVE_WORKERS.add(worker)

    def _cleanup() -> None:
        _KEEPALIVE_WORKERS.discard(worker)
        worker.deleteLater()

    worker.finished.connect(_cleanup)


def shutdown_tracked_workers(timeout_ms: int = 800) -> None:
    """Cancel and briefly await any tracked background workers during full app exit."""
    for worker in list(_KEEPALIVE_WORKERS):
        cancel_fn = getattr(worker, "cancel", None)
        if callable(cancel_fn):
            cancel_fn()
    for worker in list(_KEEPALIVE_WORKERS):
        if worker.isRunning():
            worker.wait(timeout_ms)
        _KEEPALIVE_WORKERS.discard(worker)


class UpdateCheckWorker(QThread):
    """Queries GitHub Releases off-thread to check for a newer FluxDM version."""

    check_finished = Signal(object)  # UpdateCheckResult
    check_failed = Signal(str)

    def run(self) -> None:
        try:
            result = check_for_updates()
            self.check_finished.emit(result)
        except Exception as exc:  # noqa: BLE001
            self.check_failed.emit(str(exc))


class UpdateDownloadWorker(QThread):
    """Downloads and SHA-256 verifies a FluxDM release package off-thread."""

    progress_changed = Signal(int, int)  # (downloaded_bytes, total_bytes)
    status_changed = Signal(str)
    download_ready = Signal(object)  # Path
    download_failed = Signal(str)

    def __init__(self, check_result: UpdateCheckResult, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._result = check_result
        self._canceled = threading.Event()

    def cancel(self) -> None:
        self._canceled.set()

    def run(self) -> None:
        try:
            pkg_path = download_and_verify_update(
                self._result,
                progress_callback=self.progress_changed.emit,
                status_callback=self.status_changed.emit,
                cancel_check=self._canceled.is_set,
            )
            self.download_ready.emit(pkg_path)
        except InterruptedError:
            self.download_failed.emit("Update canceled.")
        except Exception as exc:  # noqa: BLE001
            self.download_failed.emit(str(exc))


class BinaryCheckWorker(QThread):
    """Runs BinaryManager detection / update off the Qt main thread."""

    progress_message = Signal(str)
    finished_check = Signal(object)  # dict[str, BinaryStatus]

    def __init__(
        self,
        binary_manager: BinaryManager,
        *,
        allow_network: bool = False,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._mgr = binary_manager
        self._allow_network = allow_network

    def run(self) -> None:
        statuses = self._mgr.check_and_update_engines(
            allow_network=self._allow_network,
            progress_callback=self.progress_message.emit,
        )
        self.finished_check.emit(statuses)


class ChecksumWorker(QThread):
    """Computes streaming SHA-256 and MD5 digests off the Qt main thread."""

    progress_changed = Signal(int)  # 0..100
    checksum_ready = Signal(str, str)  # (sha256_hex, md5_hex)
    checksum_failed = Signal(str)

    def __init__(self, file_path: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._file_path = Path(file_path)
        self._canceled = threading.Event()

    def cancel(self) -> None:
        self._canceled.set()

    def run(self) -> None:
        try:
            def on_sha_prog(done: int, total: int) -> None:
                if total > 0:
                    self.progress_changed.emit(int((done / total) * 50))

            def on_md5_prog(done: int, total: int) -> None:
                if total > 0:
                    self.progress_changed.emit(50 + int((done / total) * 50))

            sha256_hex = compute_file_hash(
                self._file_path,
                "sha256",
                cancel_check=self._canceled.is_set,
                progress_callback=on_sha_prog,
            )
            md5_hex = compute_file_hash(
                self._file_path,
                "md5",
                cancel_check=self._canceled.is_set,
                progress_callback=on_md5_prog,
            )
            self.progress_changed.emit(100)
            self.checksum_ready.emit(sha256_hex, md5_hex)
        except InterruptedError:
            return
        except Exception as exc:  # noqa: BLE001
            self.checksum_failed.emit(str(exc))


class EngineBridge(QObject):
    """Hosts an isolated asyncio event-loop thread driving QueueManager & BrowserBridgeServer."""

    tasks_updated = Signal(object)  # list[DownloadTask]
    aggregate_speed_changed = Signal(float, int)  # (total_speed_bps, active_count)
    probe_finished = Signal(str, object, str)  # (request_id, ProbeResult | None, error_msg)
    task_completed = Signal(object)  # DownloadTask
    queue_finished = Signal()
    browser_url_caught = Signal(str)  # Interactive URL sent by browser extension
    browser_download_queued = Signal(str)  # Direct filename auto-queued by browser extension
    engine_error = Signal(str)

    def __init__(
        self,
        repository: DownloadRepository,
        *,
        binary_manager: BinaryManager | None = None,
        enable_browser_server: bool = True,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._repo = repository
        self._binary_manager = binary_manager or BinaryManager()
        self._enable_browser_server = enable_browser_server
        self._qm = QueueManager(repository=repository, binary_manager=self._binary_manager)
        self._scheduler = QueueScheduler(lambda: self._qm.settings)
        self._qm.schedule_gate = self._scheduler.is_transfer_allowed

        self._qm.on_tasks_updated = self._handle_tasks_updated
        self._qm.on_task_completed = lambda task: self.task_completed.emit(task)
        self._qm.on_queue_finished = lambda: self.queue_finished.emit()

        self._browser_server = BrowserBridgeServer(
            on_download_caught=self._handle_browser_download,
            on_batch_caught=self._handle_browser_batch,
            status_provider=self._provide_bridge_status,
            port=self._qm.settings.browser_bridge_port,
        )

        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._closed = False
        self._thread = threading.Thread(
            target=self._thread_main,
            name="FluxDM-AsyncEngineThread",
            daemon=True,
        )

    @property
    def binary_manager(self) -> BinaryManager:
        return self._binary_manager

    @property
    def browser_bridge_port(self) -> int:
        return self._browser_server.port

    def start(self) -> None:
        if not self._thread.is_alive():
            self._thread.start()
            self._ready.wait(timeout=5.0)

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(self._async_shutdown(), self._loop)
            try:
                fut.result(timeout=6.0)
            except Exception:  # noqa: BLE001
                pass
            self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread.is_alive():
            self._thread.join(timeout=3.0)

    async def _async_start(self) -> None:
        await self._qm.start()
        await self._sync_browser_server()

    async def _async_shutdown(self) -> None:
        await self._browser_server.stop()
        await self._qm.shutdown()

    async def _sync_browser_server(self) -> None:
        if not self._enable_browser_server or not self._qm.settings.browser_integration_enabled:
            await self._browser_server.stop()
            return
        try:
            await self._browser_server.start(self._qm.settings.browser_bridge_port)
        except OSError:
            # Port already bound by another running FluxDM instance; continue cleanly
            pass

    def _provide_bridge_status(self) -> dict[str, Any]:
        tasks = self._qm.snapshot_tasks()
        active = [t for t in tasks if t.status == DownloadStatus.DOWNLOADING]
        return {
            "active_downloads": len(active),
            "total_tasks": len(tasks),
            "speed_bps": sum(t.speed_bps for t in active),
        }

    async def _handle_browser_download(self, req: CaughtDownloadRequest) -> dict[str, Any]:
        if req.interactive:
            self.browser_url_caught.emit(req.url)
            return {"accepted": True, "mode": "interactive_dialog", "url": req.url}

        # Return 202 immediately (<2ms) so the browser extension cancels Chrome/Firefox's
        # native download before it writes bytes or opens a Save As dialog.
        asyncio.create_task(self._enqueue_browser_download_async(req))
        return {
            "accepted": True,
            "mode": "queued",
            "url": req.url,
            "file_name": req.file_name or "",
        }

    async def _enqueue_browser_download_async(self, req: CaughtDownloadRequest) -> None:
        """Probe and enqueue a browser-caught link asynchronously off the HTTP response path."""
        try:
            if is_magnet_uri(req.url):
                probe = await self._qm.inspect_url(req.url)
                task = await self._qm.add_download(
                    url=req.url,
                    file_name=req.file_name or probe.suggested_filename,
                    route=RouteTarget.TORRENT,
                    total_bytes=req.file_size or (probe.total_bytes or 0),
                    accept_ranges=True,
                )
                self.browser_download_queued.emit(task.file_name)
                return

            probe = await self._qm.inspect_url(req.url)
            if probe.route == RouteTarget.MEDIA and not req.file_name:
                self.browser_url_caught.emit(req.url)
                return

            route = RouteTarget.TORRENT if probe.route == RouteTarget.TORRENT else RouteTarget.DIRECT
            task = await self._qm.add_download(
                url=probe.final_url or req.url,
                file_name=req.file_name or probe.suggested_filename,
                route=route,
                total_bytes=req.file_size or (probe.total_bytes or 0),
                accept_ranges=probe.accept_ranges,
            )
        except Exception:  # noqa: BLE001
            fallback_route = RouteTarget.TORRENT if is_magnet_uri(req.url) else RouteTarget.DIRECT
            task = await self._qm.add_download(
                url=req.url,
                file_name=req.file_name,
                route=fallback_route,
                total_bytes=req.file_size,
            )

        self.browser_download_queued.emit(task.file_name)

    async def _handle_browser_batch(
        self, urls: list[str], referrer: str | None
    ) -> dict[str, Any]:
        del referrer
        created = await self._qm.add_batch_urls(urls)
        if created:
            self.browser_download_queued.emit(f"{len(created)} batch links")
        return {"accepted": True, "queued_count": len(created)}

    def _thread_main(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._async_start())
        self._ready.set()
        self._loop.run_forever()
        pending = asyncio.all_tasks(self._loop)
        for t in pending:
            t.cancel()
        if pending:
            self._loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        self._loop.close()

    def _submit(self, coro: Any) -> None:
        if self._closed or not self._loop.is_running():
            return

        def _done_callback(fut: Any) -> None:
            try:
                fut.result()
            except asyncio.CancelledError:
                pass
            except Exception as exc:  # noqa: BLE001
                self.engine_error.emit(str(exc))

        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        future.add_done_callback(_done_callback)

    def _handle_tasks_updated(self, tasks: list[DownloadTask]) -> None:
        total_speed = sum(
            t.speed_bps for t in tasks if t.status == DownloadStatus.DOWNLOADING
        )
        active_cnt = sum(1 for t in tasks if t.status == DownloadStatus.DOWNLOADING)
        self.tasks_updated.emit(tasks)
        self.aggregate_speed_changed.emit(total_speed, active_cnt)

    # ------------------------------------------------------------------
    # Non-blocking Commands Callable from Qt UI Thread
    # ------------------------------------------------------------------

    def inspect_url(
        self,
        request_id: str,
        url: str,
        override_route: RouteTarget | None = None,
    ) -> None:
        async def _job() -> None:
            try:
                res = await self._qm.inspect_url(url, override_route=override_route)
                self.probe_finished.emit(request_id, res, "")
            except Exception as exc:  # noqa: BLE001
                self.probe_finished.emit(request_id, None, str(exc))

        self._submit(_job())

    def add_download(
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
    ) -> None:
        self._submit(
            self._qm.add_download(
                url=url,
                file_name=file_name,
                save_dir=save_dir,
                route=route,
                connections=connections,
                speed_limit_kbps=speed_limit_kbps,
                total_bytes=total_bytes,
                accept_ranges=accept_ranges,
                media_options=media_options,
            )
        )

    def add_batch_urls(
        self,
        urls: list[str],
        *,
        save_dir: Path | None = None,
        connections: int | None = None,
    ) -> None:
        self._submit(
            self._qm.add_batch_urls(urls, save_dir=save_dir, connections=connections)
        )

    def pause_tasks(self, task_ids: list[str]) -> None:
        async def _job() -> None:
            for tid in task_ids:
                await self._qm.pause_task(tid)

        self._submit(_job())

    def resume_tasks(self, task_ids: list[str]) -> None:
        async def _job() -> None:
            for tid in task_ids:
                await self._qm.resume_task(tid)

        self._submit(_job())

    def pause_all(self) -> None:
        self._submit(self._qm.pause_all())

    def resume_all(self) -> None:
        self._submit(self._qm.resume_all())

    def remove_tasks(self, task_ids: list[str], *, delete_files: bool = False) -> None:
        async def _job() -> None:
            for tid in task_ids:
                await self._qm.remove_task(tid, delete_file=delete_files)

        self._submit(_job())

    def set_global_speed_limit(self, *, enabled: bool, kbps: int) -> None:
        self._submit(self._qm.set_global_speed_limit(enabled=enabled, kbps=kbps))

    def set_task_speed_limit(self, task_id: str, kbps: int) -> None:
        self._submit(self._qm.set_task_speed_limit(task_id, kbps))

    def reload_settings_and_categories(self) -> None:
        async def _job() -> None:
            await self._qm.reload_settings_and_categories()
            await self._sync_browser_server()

        self._submit(_job())
