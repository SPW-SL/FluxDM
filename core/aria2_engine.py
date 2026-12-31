"""Managed aria2c JSON-RPC 2.0 daemon wrapper for multi-connection downloads."""

from __future__ import annotations

import asyncio
import base64
import os
import secrets
import shutil
import socket
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from core.models import DownloadStatus, DownloadTask, EngineType, SegmentInfo
from core.router import sanitize_filename
from core.torrent_utils import (
    is_magnet_uri,
    is_torrent_file_path,
    resolve_local_torrent_path,
)
from utils.binaries import BinaryManager
from utils.paths import get_cache_dir
from utils.subprocesses import build_subprocess_kwargs


class Aria2RpcError(RuntimeError):
    """Raised when aria2c JSON-RPC returns an error or daemon fails to start."""


@dataclass(slots=True)
class DirectTransferSnapshot:
    """Normalized live status snapshot returned by aria2c (HTTP/BitTorrent) or HttpRangeEngine."""

    task_id: str
    status: DownloadStatus
    total_bytes: int
    downloaded_bytes: int
    speed_bps: float
    eta_seconds: int | None
    active_connections: int
    segments: list[SegmentInfo] = field(default_factory=list)
    aria2_gid: str | None = None
    error_message: str | None = None
    resolved_name: str | None = None
    seeders: int = 0


def _pick_free_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def parse_bitfield_to_segments(
    bitfield_hex: str,
    *,
    total_bytes: int,
    completed_bytes: int,
    num_segments: int = 8,
) -> list[SegmentInfo]:
    """Bucket aria2c piece bitfield hex string into N visual SegmentInfo bars."""
    bucket_count = max(1, min(16, num_segments))
    if total_bytes <= 0:
        return []

    chunk_size = max(1, total_bytes // bucket_count)
    segments: list[SegmentInfo] = []

    bits: list[int] = []
    clean_hex = (bitfield_hex or "").strip()
    if clean_hex:
        try:
            raw_bytes = bytes.fromhex(clean_hex)
            for byte in raw_bytes:
                for shift in range(7, -1, -1):
                    bits.append((byte >> shift) & 1)
        except ValueError:
            bits = []

    for idx in range(bucket_count):
        start = idx * chunk_size
        end = (total_bytes - 1) if idx == bucket_count - 1 else min(total_bytes - 1, (idx + 1) * chunk_size - 1)
        seg_len = max(0, (end - start) + 1)

        if completed_bytes >= total_bytes:
            ratio = 1.0
        elif bits:
            b_start = (idx * len(bits)) // bucket_count
            b_end = max(b_start + 1, ((idx + 1) * len(bits)) // bucket_count)
            slice_bits = bits[b_start:b_end]
            ratio = (sum(slice_bits) / len(slice_bits)) if slice_bits else 0.0
        else:
            overall = min(1.0, max(0.0, completed_bytes / total_bytes))
            ratio = overall

        seg_done = min(seg_len, int(round(seg_len * ratio)))
        seg_status = "completed" if seg_done >= seg_len and seg_len > 0 else (
            "downloading" if seg_done > 0 else "pending"
        )
        segments.append(
            SegmentInfo(
                segment_index=idx,
                start_byte=start,
                end_byte=end,
                downloaded_bytes=seg_done,
                status=seg_status,
            )
        )
    return segments


class Aria2RpcEngine:
    """Manages a local aria2c JSON-RPC 2.0 daemon and controls parallel downloads."""

    def __init__(
        self,
        *,
        binary_path: Path | None = None,
        binary_manager: BinaryManager | None = None,
    ) -> None:
        self._binary_manager = binary_manager or BinaryManager()
        self._binary_path = binary_path
        self._process: subprocess.Popen[bytes] | None = None
        self._stderr_file: Any = None
        self._stderr_log_path: Path | None = None
        self._port: int = 0
        self._secret: str = ""
        self._rpc_url: str = ""
        self._client: httpx.AsyncClient | None = None
        self._lock = asyncio.Lock()
        self._gid_to_task_id: dict[str, str] = {}
        self._task_id_to_gid: dict[str, str] = {}

    @property
    def is_running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def resolve_aria2c_binary(self) -> Path | None:
        if self._binary_path and self._binary_path.is_file():
            return self._binary_path
        status = self._binary_manager.detect_binary("aria2c")
        return status.path if status.available else None

    async def start(self) -> None:
        """Spawn the local aria2c JSON-RPC daemon if not already running."""
        async with self._lock:
            if self.is_running and self._client is not None:
                return

            exe = self.resolve_aria2c_binary()
            if exe is None:
                raise Aria2RpcError("aria2c executable was not found on PATH or local bin/")

            self._port = _pick_free_local_port()
            self._secret = secrets.token_urlsafe(24)
            self._rpc_url = f"http://127.0.0.1:{self._port}/jsonrpc"

            cmd = [
                str(exe),
                "--enable-rpc=true",
                "--rpc-listen-all=false",
                f"--rpc-listen-port={self._port}",
                f"--rpc-secret={self._secret}",
                "--no-conf=true",
                "--continue=true",
                "--allow-overwrite=true",
                "--auto-file-renaming=false",
                "--file-allocation=none",
                "--min-split-size=1M",
                "--max-concurrent-downloads=16",
                "--enable-dht=true",
                "--bt-enable-lpd=true",
                "--enable-peer-exchange=true",
                "--follow-torrent=true",
                "--seed-time=0",
                f"--stop-with-process={os.getpid()}",
                "--quiet=true",
            ]
            popen_kwargs = build_subprocess_kwargs(new_process_group=True)
            log_path = get_cache_dir(ensure_exists=True) / "aria2c_daemon.log"
            self._stderr_log_path = log_path
            self._stderr_file = log_path.open("wb")
            self._process = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=self._stderr_file,
                **popen_kwargs,
            )
            self._client = httpx.AsyncClient(timeout=8.0)

            # Wait for JSON-RPC readiness
            deadline = asyncio.get_running_loop().time() + 6.0
            last_err: Exception | None = None
            while asyncio.get_running_loop().time() < deadline:
                if self._process.poll() is not None:
                    rc = self._process.returncode
                    await self._force_kill()
                    err_txt = ""
                    if log_path.is_file():
                        err_txt = log_path.read_text(encoding="utf-8", errors="replace").strip()
                    raise Aria2RpcError(f"aria2c exited prematurely ({rc}): {err_txt}")
                try:
                    version_info = await self._rpc("aria2.getVersion")
                    if isinstance(version_info, dict) and "version" in version_info:
                        return
                except Exception as exc:  # noqa: BLE001
                    last_err = exc
                await asyncio.sleep(0.08)

            await self._force_kill()
            raise Aria2RpcError(f"Timed out waiting for aria2c JSON-RPC daemon: {last_err}")

    async def shutdown(self) -> None:
        """Gracefully stop the aria2c JSON-RPC daemon and clean up resources."""
        async with self._lock:
            if self._client is not None and self.is_running:
                try:
                    await self._rpc("aria2.forceShutdown")
                except Exception:  # noqa: BLE001
                    pass
            await self._force_kill()

    async def _force_kill(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

        proc = self._process
        self._process = None
        if proc is not None:
            if proc.poll() is None:
                try:
                    proc.wait(timeout=0.8)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    try:
                        proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=0.8)

        if self._stderr_file is not None:
            try:
                self._stderr_file.close()
            except OSError:
                pass
            self._stderr_file = None

    async def _rpc(self, method: str, params: list[Any] | None = None) -> Any:
        if self._client is None:
            raise Aria2RpcError("aria2c RPC client is not initialized")
        rpc_params: list[Any] = [f"token:{self._secret}"]
        if params:
            rpc_params.extend(params)
        payload = {
            "jsonrpc": "2.0",
            "id": "fluxdm",
            "method": method,
            "params": rpc_params,
        }
        try:
            resp = await self._client.post(self._rpc_url, json=payload)
        except httpx.HTTPError as exc:
            raise Aria2RpcError(f"{method} transport error: {exc}") from exc

        try:
            body = resp.json()
        except ValueError:
            body = None

        if isinstance(body, dict) and "error" in body:
            err = body["error"] if isinstance(body["error"], dict) else {}
            raise Aria2RpcError(f"{method} failed ({err.get('code')}): {err.get('message')}")

        if resp.status_code >= 400:
            raise Aria2RpcError(f"{method} HTTP {resp.status_code}: {resp.text[:200]}")

        if not isinstance(body, dict):
            raise Aria2RpcError(f"{method} returned invalid JSON-RPC payload")
        return body.get("result")

    @staticmethod
    def _is_torrent_task(task: DownloadTask) -> bool:
        target = task.final_url or task.url
        return (
            task.engine_type == EngineType.TORRENT
            or is_magnet_uri(target)
            or is_magnet_uri(task.url)
            or is_torrent_file_path(target)
            or is_torrent_file_path(task.url)
            or target.lower().split("?", 1)[0].endswith(".torrent")
        )

    async def start_download(self, task: DownloadTask) -> str:
        """Add or resume a direct HTTP or BitTorrent/Magnet download task in aria2c."""
        await self.start()
        task.save_dir.mkdir(parents=True, exist_ok=True)

        existing_gid = self._task_id_to_gid.get(task.id) or task.aria2_gid
        if existing_gid:
            try:
                info = await self._rpc("aria2.tellStatus", [existing_gid, ["status"]])
                if isinstance(info, dict) and info.get("status") == "paused":
                    await self._rpc("aria2.unpause", [existing_gid])
                    self._task_id_to_gid[task.id] = existing_gid
                    self._gid_to_task_id[existing_gid] = task.id
                    return existing_gid
            except Aria2RpcError:
                pass

        connections = max(1, min(16, int(task.connections)))
        if self._is_torrent_task(task):
            bt_options: dict[str, str] = {
                "dir": str(task.save_dir),
                "seed-time": "0",
                "bt-max-peers": str(max(24, connections * 4)),
                "continue": "true",
                "allow-overwrite": "true",
                "auto-file-renaming": "false",
                "follow-torrent": "true",
            }
            if task.speed_limit_kbps > 0:
                bt_options["max-download-limit"] = f"{int(task.speed_limit_kbps)}K"

            target_uri = task.final_url or task.url
            local_source = (
                target_uri
                if is_torrent_file_path(target_uri)
                else (task.url if is_torrent_file_path(task.url) else None)
            )
            if local_source is not None:
                torrent_path = resolve_local_torrent_path(local_source)
                torrent_b64 = base64.b64encode(torrent_path.read_bytes()).decode("ascii")
                gid = str(await self._rpc("aria2.addTorrent", [torrent_b64, [], bt_options]))
            else:
                gid = str(await self._rpc("aria2.addUri", [[target_uri], bt_options]))
        else:
            options: dict[str, str] = {
                "dir": str(task.save_dir),
                "out": task.file_name,
                "split": str(connections),
                "max-connection-per-server": str(connections),
                "min-split-size": "1M",
                "continue": "true",
                "allow-overwrite": "true",
                "auto-file-renaming": "false",
            }
            if task.speed_limit_kbps > 0:
                options["max-download-limit"] = f"{int(task.speed_limit_kbps)}K"

            gid = str(await self._rpc("aria2.addUri", [[task.final_url or task.url], options]))

        self._task_id_to_gid[task.id] = gid
        self._gid_to_task_id[gid] = task.id
        task.aria2_gid = gid
        return gid

    async def pause_download(self, task: DownloadTask) -> None:
        gid = self._task_id_to_gid.get(task.id) or task.aria2_gid
        if not gid or not self.is_running:
            return
        try:
            await self._rpc("aria2.forcePause", [gid])
        except Aria2RpcError:
            pass

    async def resume_download(self, task: DownloadTask) -> str:
        return await self.start_download(task)

    async def cancel_download(self, task: DownloadTask, *, delete_partial: bool = True) -> None:
        gid = self._task_id_to_gid.pop(task.id, None) or task.aria2_gid
        if gid:
            self._gid_to_task_id.pop(gid, None)
            if self.is_running:
                try:
                    await self._rpc("aria2.forceRemove", [gid])
                except Aria2RpcError:
                    pass
                try:
                    await self._rpc("aria2.removeDownloadResult", [gid])
                except Aria2RpcError:
                    pass

        if delete_partial:
            control_file = Path(f"{task.target_path}.aria2")
            control_file.unlink(missing_ok=True)
            if task.status != DownloadStatus.COMPLETED:
                if task.target_path.is_dir():
                    shutil.rmtree(task.target_path, ignore_errors=True)
                else:
                    task.target_path.unlink(missing_ok=True)

    async def set_global_speed_limit(self, kbps: int) -> None:
        if not self.is_running:
            return
        limit_val = f"{int(kbps)}K" if kbps > 0 else "0"
        await self._rpc("aria2.changeGlobalOption", [{"max-overall-download-limit": limit_val}])

    async def set_task_speed_limit(self, task: DownloadTask, kbps: int) -> None:
        gid = self._task_id_to_gid.get(task.id) or task.aria2_gid
        if not gid or not self.is_running:
            return
        limit_val = f"{int(kbps)}K" if kbps > 0 else "0"
        try:
            await self._rpc("aria2.changeOption", [gid, {"max-download-limit": limit_val}])
        except Aria2RpcError:
            pass

    async def get_snapshot(self, task: DownloadTask) -> DirectTransferSnapshot:
        """Query live transfer metrics, followedBy torrent GIDs, and visual segment bars."""
        gid = self._task_id_to_gid.get(task.id) or task.aria2_gid
        if not gid or not self.is_running:
            return DirectTransferSnapshot(
                task_id=task.id,
                status=task.status,
                total_bytes=task.total_bytes,
                downloaded_bytes=task.downloaded_bytes,
                speed_bps=0.0,
                eta_seconds=None,
                active_connections=0,
                segments=task.segments,
                aria2_gid=gid,
            )

        fields = [
            "gid",
            "status",
            "totalLength",
            "completedLength",
            "downloadSpeed",
            "connections",
            "numSeeders",
            "seeder",
            "bitfield",
            "followedBy",
            "bittorrent",
            "files",
            "errorCode",
            "errorMessage",
        ]
        info = await self._rpc("aria2.tellStatus", [gid, fields])

        # Automatically follow magnet metadata -> real torrent download GID
        followed = info.get("followedBy")
        if isinstance(followed, list) and followed:
            next_gid = str(followed[0]).strip()
            if next_gid and next_gid != gid:
                self._gid_to_task_id.pop(gid, None)
                self._task_id_to_gid[task.id] = next_gid
                self._gid_to_task_id[next_gid] = task.id
                task.aria2_gid = next_gid
                gid = next_gid
                info = await self._rpc("aria2.tellStatus", [gid, fields])

        aria_status = str(info.get("status", "waiting"))
        total_bytes = int(info.get("totalLength", 0)) or task.total_bytes
        completed_bytes = int(info.get("completedLength", 0))
        speed_bps = float(info.get("downloadSpeed", 0))
        conns = int(info.get("connections", 0))
        seeders = int(info.get("numSeeders", 0) or 0)
        is_seeder = str(info.get("seeder", "")).lower() == "true"
        bitfield = str(info.get("bitfield", ""))
        error_msg = info.get("errorMessage") or None

        resolved_name: str | None = None
        bt_info = info.get("bittorrent")
        if isinstance(bt_info, dict):
            bt_inner = bt_info.get("info")
            if isinstance(bt_inner, dict) and bt_inner.get("name"):
                resolved_name = sanitize_filename(str(bt_inner["name"]))

        status_map = {
            "active": DownloadStatus.DOWNLOADING,
            "waiting": DownloadStatus.QUEUED,
            "paused": DownloadStatus.PAUSED,
            "complete": DownloadStatus.COMPLETED,
            "error": DownloadStatus.FAILED,
            "removed": DownloadStatus.CANCELED,
        }
        mapped_status = status_map.get(aria_status, DownloadStatus.DOWNLOADING)

        if is_seeder and total_bytes > 0 and completed_bytes >= total_bytes:
            mapped_status = DownloadStatus.COMPLETED
            try:
                await self._rpc("aria2.forceRemove", [gid])
            except Aria2RpcError:
                pass

        if mapped_status == DownloadStatus.COMPLETED and total_bytes == 0 and task.target_path.is_file():
            total_bytes = task.target_path.stat().st_size
            completed_bytes = total_bytes

        eta: int | None = None
        if speed_bps > 0 and total_bytes > completed_bytes:
            eta = int((total_bytes - completed_bytes) / speed_bps)

        segments = parse_bitfield_to_segments(
            bitfield,
            total_bytes=total_bytes,
            completed_bytes=completed_bytes,
            num_segments=task.connections,
        )

        return DirectTransferSnapshot(
            task_id=task.id,
            status=mapped_status,
            total_bytes=total_bytes,
            downloaded_bytes=completed_bytes,
            speed_bps=speed_bps,
            eta_seconds=eta,
            active_connections=conns,
            segments=segments,
            aria2_gid=gid,
            error_message=error_msg if mapped_status == DownloadStatus.FAILED else None,
            resolved_name=resolved_name,
            seeders=seeders,
        )
