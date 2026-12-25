"""Unified Direct File Engine adapter coordinating aria2c RPC and HttpRangeEngine fallback."""

from __future__ import annotations

from core.aria2_engine import Aria2RpcEngine, Aria2RpcError, DirectTransferSnapshot
from core.http_range_engine import HttpRangeEngine
from core.models import DownloadTask, EngineType
from db.repository import DownloadRepository
from utils.binaries import BinaryManager


class DirectDownloadController:
    """Routes direct file tasks to aria2c JSON-RPC when available, or HttpRangeEngine fallback."""

    def __init__(
        self,
        *,
        repository: DownloadRepository | None = None,
        binary_manager: BinaryManager | None = None,
        force_fallback: bool = False,
    ) -> None:
        self._binary_manager = binary_manager or BinaryManager()
        self._aria2 = Aria2RpcEngine(binary_manager=self._binary_manager)
        self._http_range = HttpRangeEngine(repository=repository)
        self._force_fallback = force_fallback

    @property
    def aria2_available(self) -> bool:
        if self._force_fallback:
            return False
        return self._aria2.resolve_aria2c_binary() is not None

    def preferred_engine_type(self) -> EngineType:
        return EngineType.ARIA2 if self.aria2_available else EngineType.HTTP_RANGE

    async def start(self) -> None:
        if self.aria2_available:
            try:
                await self._aria2.start()
            except Aria2RpcError:
                self._force_fallback = True

    async def shutdown(self) -> None:
        await self._aria2.shutdown()
        await self._http_range.shutdown()

    def _select_backend(self, task: DownloadTask) -> Aria2RpcEngine | HttpRangeEngine:
        if task.engine_type == EngineType.TORRENT:
            if not self.aria2_available:
                raise Aria2RpcError(
                    "BitTorrent / Magnet downloads require aria2c. Verify aria2c in Settings → Engines."
                )
            return self._aria2
        if task.engine_type == EngineType.HTTP_RANGE or not self.aria2_available:
            task.engine_type = EngineType.HTTP_RANGE
            return self._http_range
        task.engine_type = EngineType.ARIA2
        return self._aria2

    async def start_download(self, task: DownloadTask) -> str:
        backend = self._select_backend(task)
        if backend is self._aria2:
            try:
                return await self._aria2.start_download(task)
            except Aria2RpcError:
                if task.engine_type == EngineType.TORRENT:
                    raise
                self._force_fallback = True
                task.engine_type = EngineType.HTTP_RANGE
                return await self._http_range.start_download(task)
        return await self._http_range.start_download(task)

    async def pause_download(self, task: DownloadTask) -> None:
        if task.engine_type in {EngineType.ARIA2, EngineType.TORRENT} and not self._force_fallback:
            await self._aria2.pause_download(task)
        else:
            await self._http_range.pause_download(task)

    async def resume_download(self, task: DownloadTask) -> str:
        return await self.start_download(task)

    async def cancel_download(self, task: DownloadTask, *, delete_partial: bool = True) -> None:
        if task.engine_type in {EngineType.ARIA2, EngineType.TORRENT}:
            await self._aria2.cancel_download(task, delete_partial=delete_partial)
        else:
            await self._http_range.cancel_download(task, delete_partial=delete_partial)

    async def set_global_speed_limit(self, kbps: int) -> None:
        await self._aria2.set_global_speed_limit(kbps)
        await self._http_range.set_global_speed_limit(kbps)

    async def set_task_speed_limit(self, task: DownloadTask, kbps: int) -> None:
        task.speed_limit_kbps = kbps
        if task.engine_type in {EngineType.ARIA2, EngineType.TORRENT}:
            await self._aria2.set_task_speed_limit(task, kbps)
        else:
            await self._http_range.set_task_speed_limit(task, kbps)

    async def get_snapshot(self, task: DownloadTask) -> DirectTransferSnapshot:
        if task.engine_type in {EngineType.ARIA2, EngineType.TORRENT} and not self._force_fallback:
            return await self._aria2.get_snapshot(task)
        return await self._http_range.get_snapshot(task)
