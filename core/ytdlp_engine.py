"""Non-DRM yt-dlp + ffmpeg media metadata extractor, format mapper, and download runner."""

from __future__ import annotations

import asyncio
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yt_dlp

from core.aria2_engine import DirectTransferSnapshot
from core.cookie_manager import resolve_ytdlp_cookie_options
from core.models import (
    AppSettings,
    DownloadStatus,
    DownloadTask,
    MediaFormatChoice,
    MediaMetadata,
    MediaOptions,
    PlaylistEntryInfo,
    SegmentInfo,
)
from core.router import sanitize_filename
from db.repository import DownloadRepository
from utils.binaries import BinaryManager

DRM_KEYWORDS = (
    "drm",
    "widevine",
    "playready",
    "fairplay",
    "encrypted media",
    "paywall",
    "requires payment",
    "members-only",
)


class UnsupportedDRMError(RuntimeError):
    """Raised when a URL points to DRM-protected or paywalled content."""


class MediaExtractionError(RuntimeError):
    """Raised when yt-dlp metadata extraction or media downloading fails."""


class _TransferInterrupted(Exception):
    """Internal control-flow exception used inside yt-dlp progress_hooks."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason  # "paused" | "canceled"


class _SilentLogger:
    def debug(self, msg: str) -> None:
        return

    def warning(self, msg: str) -> None:
        return

    def error(self, msg: str) -> None:
        return


def _check_drm_dict(info: dict[str, Any]) -> None:
    """Enforce strict non-DRM policy on extracted yt-dlp info dicts."""
    if info.get("drm") or info.get("_drm"):
        raise UnsupportedDRMError(
            "This stream uses DRM protection. FluxDM supports non-DRM media only."
        )

    availability = str(info.get("availability") or "").lower()
    if availability in {"subscriber_only", "premium_only", "needs_auth"}:
        raise UnsupportedDRMError(
            f"This media requires paid/authenticated access ({availability}) and cannot be extracted."
        )

    formats = info.get("formats")
    if isinstance(formats, list) and formats:
        non_drm_formats = [
            f for f in formats if isinstance(f, dict) and not f.get("drm") and not f.get("has_drm")
        ]
        if not non_drm_formats:
            raise UnsupportedDRMError(
                "All streams for this URL are DRM-protected. FluxDM supports non-DRM media only."
            )


def _check_drm_error_message(message: str) -> None:
    lower = message.lower()
    if any(keyword in lower for keyword in DRM_KEYWORDS):
        raise UnsupportedDRMError(
            "DRM-protected or paywalled stream detected. FluxDM supports standard non-DRM media only."
        )


def _format_human_size(num_bytes: int | None) -> str:
    if not num_bytes or num_bytes <= 0:
        return ""
    mb = num_bytes / (1024 * 1024)
    if mb >= 1024:
        return f"~{mb / 1024:.2f} GB"
    return f"~{mb:.1f} MB"


def normalize_ytdlp_metadata(url: str, info: dict[str, Any]) -> MediaMetadata:
    """Convert a raw yt-dlp extract_info dictionary into a clean MediaMetadata model."""
    _check_drm_dict(info)

    is_playlist = info.get("_type") == "playlist" or isinstance(info.get("entries"), list)
    title = str(info.get("title") or "Media Download").strip()
    thumbnail = info.get("thumbnail")
    duration = int(info["duration"]) if isinstance(info.get("duration"), int | float) else None
    uploader = info.get("uploader") or info.get("channel")

    playlist_entries: list[PlaylistEntryInfo] = []
    sample_info = info

    if is_playlist:
        raw_entries = [e for e in (info.get("entries") or []) if isinstance(e, dict)]
        for idx, entry in enumerate(raw_entries, start=1):
            _check_drm_dict(entry)
            raw_entry_url = str(
                entry.get("webpage_url") or entry.get("url") or entry.get("original_url") or ""
            ).strip()
            if raw_entry_url.startswith(("http://", "https://")):
                entry_url = raw_entry_url
            else:
                ie_key = str(entry.get("ie_key") or entry.get("extractor_key") or "").lower()
                entry_id = str(entry.get("id") or raw_entry_url).strip()
                if "youtube" in ie_key and entry_id:
                    entry_url = f"https://www.youtube.com/watch?v={entry_id}"
                else:
                    entry_url = url
            entry_dur = (
                int(entry["duration"]) if isinstance(entry.get("duration"), int | float) else None
            )
            playlist_entries.append(
                PlaylistEntryInfo(
                    index=idx,
                    entry_id=str(entry.get("id") or idx),
                    title=str(entry.get("title") or f"Item {idx}"),
                    url=entry_url,
                    duration=entry_dur,
                )
            )
        if raw_entries and raw_entries[0].get("formats"):
            sample_info = raw_entries[0]

    raw_formats = [
        f
        for f in (sample_info.get("formats") or [])
        if isinstance(f, dict) and not f.get("drm") and not f.get("has_drm")
    ]

    choices: list[MediaFormatChoice] = []
    heights: set[int] = set()

    for fmt in raw_formats:
        fmt_id = str(fmt.get("format_id") or "")
        if not fmt_id:
            continue
        vcodec = str(fmt.get("vcodec") or "none")
        acodec = str(fmt.get("acodec") or "none")
        height = int(fmt["height"]) if isinstance(fmt.get("height"), int) else None
        ext = str(fmt.get("ext") or "mp4")
        size = fmt.get("filesize") or fmt.get("filesize_approx")
        size_int = int(size) if isinstance(size, int | float) else None
        fps = float(fmt["fps"]) if isinstance(fmt.get("fps"), int | float) else None

        if height and vcodec != "none":
            heights.add(height)
            res_str = f"{height}p"
            size_str = _format_human_size(size_int)
            fps_str = f" {int(fps)}fps" if fps and fps > 30 else ""
            extra = f" ({size_str})" if size_str else ""
            label = f"{res_str}{fps_str} {ext.upper()}{extra}"
        elif acodec != "none" and vcodec == "none":
            abr = fmt.get("abr")
            abr_str = f"{int(abr)}kbps" if isinstance(abr, int | float) else "audio"
            res_str = "audio"
            size_str = _format_human_size(size_int)
            extra = f" ({size_str})" if size_str else ""
            label = f"Audio {ext.upper()} {abr_str}{extra}"
        else:
            continue

        choices.append(
            MediaFormatChoice(
                format_id=fmt_id,
                label=label,
                resolution=res_str,
                height=height,
                ext=ext,
                filesize_approx=size_int,
                vcodec=vcodec,
                acodec=acodec,
                fps=fps,
            )
        )

    sorted_heights = sorted(heights, reverse=True)
    if sorted_heights:
        resolutions = ["best", *(f"{h}p" for h in sorted_heights)]
    else:
        resolutions = ["best", "1080p", "720p", "480p", "360p"]

    subs_dict = sample_info.get("subtitles") or {}
    auto_subs_dict = sample_info.get("automatic_captions") or {}
    sub_langs: list[str] = []
    if isinstance(subs_dict, dict):
        sub_langs.extend(sorted(str(k) for k in subs_dict if k != "live_chat"))
    if not sub_langs and isinstance(auto_subs_dict, dict):
        for candidate in ("en", "en-US", "en-GB"):
            if candidate in auto_subs_dict:
                sub_langs.append(candidate)

    return MediaMetadata(
        url=url,
        title=title,
        thumbnail_url=str(thumbnail) if thumbnail else None,
        duration=duration,
        uploader=str(uploader) if uploader else None,
        is_playlist=is_playlist,
        formats=choices,
        available_resolutions=resolutions,
        subtitle_langs=sub_langs,
        playlist_entries=playlist_entries,
    )


def build_format_selector(options: MediaOptions) -> str:
    """Build a yt-dlp format selector string from user MediaOptions."""
    if options.audio_only:
        if options.audio_format.lower() == "m4a":
            return "bestaudio[ext=m4a]/bestaudio/best"
        return "bestaudio/best"

    if options.format_id and options.format_id not in {"best", "auto"}:
        return f"{options.format_id}+bestaudio/best/{options.format_id}"

    res = (options.resolution or "best").strip().lower()
    height_match = re.match(r"^(\d{3,4})p$", res)
    if height_match:
        h = int(height_match.group(1))
        return f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/best"

    return "bestvideo+bestaudio/best"


@dataclass
class _ActiveMediaState:
    task: DownloadTask
    stop_event: threading.Event
    stop_reason: str | None = None
    runner_future: asyncio.Task[None] | None = None
    speed_bps: float = 0.0
    eta_seconds: int | None = None
    final_filepath: Path | None = None


class YtDlpEngine:
    """Manages non-DRM yt-dlp metadata inspection and ffmpeg-muxed downloads off-thread."""

    def __init__(
        self,
        *,
        repository: DownloadRepository | None = None,
        binary_manager: BinaryManager | None = None,
        ydl_factory: Callable[[dict[str, Any]], Any] | None = None,
        settings_provider: Callable[[], AppSettings] | None = None,
    ) -> None:
        self._repo = repository
        self._binary_manager = binary_manager or BinaryManager()
        self._ydl_factory = ydl_factory or yt_dlp.YoutubeDL
        self._settings_provider = settings_provider
        self._states: dict[str, _ActiveMediaState] = {}
        self._global_speed_limit_kbps: int = 0

    def _current_settings(self) -> AppSettings | None:
        if self._settings_provider is not None:
            return self._settings_provider()
        if self._repo is not None:
            return self._repo.get_settings()
        return None

    def _active_cookie_opts(self) -> dict[str, Any]:
        return resolve_ytdlp_cookie_options(self._current_settings())

    @staticmethod
    def _enhance_bot_or_cookie_error(raw_msg: str) -> str:
        lower = raw_msg.lower()
        if (
            "not a bot" in lower
            or "sign in to confirm" in lower
            or "cookies-from-browser" in lower
        ):
            return (
                "YouTube requested a signed-in session ('Sign in to confirm you're not a bot'). "
                "Click 'Sync Media Cookies' in the FluxDM Browser Extension popup "
                "or configure cookies in Settings → Media & Cookies, then try again."
            )
        if "could not copy chrome cookie database" in lower or "dpapi" in lower:
            return (
                "Browser locked its cookie database while open. "
                "Use the FluxDM Browser Extension's 'Sync Media Cookies' button or Firefox/cookies.txt in Settings."
            )
        return raw_msg

    def _ffmpeg_location(self) -> str | None:
        ff = self._binary_manager.detect_binary("ffmpeg")
        if ff.available and ff.path is not None:
            return str(ff.path.parent)
        return None

    def extract_metadata(self, url: str) -> MediaMetadata:
        """Synchronous metadata probe (call extract_metadata_async from async/UI callers)."""
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "extract_flat": "in_playlist",
            "logger": _SilentLogger(),
            **self._active_cookie_opts(),
        }
        ff_loc = self._ffmpeg_location()
        if ff_loc:
            opts["ffmpeg_location"] = ff_loc

        try:
            with self._ydl_factory(opts) as ydl:
                info = ydl.extract_info(url, download=False)
        except UnsupportedDRMError:
            raise
        except Exception as exc:  # noqa: BLE001
            _check_drm_error_message(str(exc))
            friendly = self._enhance_bot_or_cookie_error(str(exc))
            raise MediaExtractionError(f"Failed to inspect media URL: {friendly}") from exc

        if not isinstance(info, dict):
            raise MediaExtractionError("yt-dlp returned empty metadata for URL.")

        return normalize_ytdlp_metadata(url, info)

    async def extract_metadata_async(self, url: str) -> MediaMetadata:
        """Non-blocking async wrapper around extract_metadata."""
        return await asyncio.to_thread(self.extract_metadata, url)

    def build_ydl_options(
        self,
        task: DownloadTask,
        *,
        progress_hook: Callable[[dict[str, Any]], None] | None = None,
        postprocessor_hook: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Construct complete YoutubeDL download options including ffmpeg postprocessors."""
        media_opts = task.media_options or MediaOptions()
        stem = Path(sanitize_filename(task.file_name, fallback="video")).stem or "video"
        outtmpl = str(task.save_dir / f"{stem}.%(ext)s")

        effective_limit_kbps = task.speed_limit_kbps or self._global_speed_limit_kbps
        postprocessors: list[dict[str, Any]] = []

        if media_opts.audio_only:
            codec = "m4a" if media_opts.audio_format.lower() == "m4a" else "mp3"
            postprocessors.append(
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": codec,
                    "preferredquality": "192",
                }
            )

        if media_opts.embed_subtitles and not media_opts.audio_only:
            postprocessors.append({"key": "FFmpegEmbedSubtitle"})

        ydl_opts: dict[str, Any] = {
            "format": build_format_selector(media_opts),
            "outtmpl": outtmpl,
            "continuedl": True,
            "nopart": False,
            "quiet": True,
            "no_warnings": True,
            "concurrent_fragment_downloads": max(1, min(16, int(task.connections))),
            "logger": _SilentLogger(),
            "postprocessors": postprocessors,
            **self._active_cookie_opts(),
        }

        if not media_opts.audio_only:
            container = media_opts.container.lower()
            if container not in {"mp4", "mkv", "webm"}:
                container = "mp4"
            ydl_opts["merge_output_format"] = container

        if media_opts.embed_subtitles and not media_opts.audio_only:
            ydl_opts["writesubtitles"] = True
            ydl_opts["subtitleslangs"] = list(media_opts.subtitle_langs or ["en"])

        if media_opts.playlist_index is not None:
            ydl_opts["playlist_items"] = str(media_opts.playlist_index)
        else:
            ydl_opts["noplaylist"] = True

        if effective_limit_kbps > 0:
            ydl_opts["ratelimit"] = int(effective_limit_kbps) * 1024

        ff_loc = self._ffmpeg_location()
        if ff_loc:
            ydl_opts["ffmpeg_location"] = ff_loc

        if progress_hook is not None:
            ydl_opts["progress_hooks"] = [progress_hook]
        if postprocessor_hook is not None:
            ydl_opts["postprocessor_hooks"] = [postprocessor_hook]

        return ydl_opts

    async def start_download(self, task: DownloadTask) -> str:
        existing = self._states.get(task.id)
        if existing and existing.runner_future and not existing.runner_future.done():
            return task.id

        task.save_dir.mkdir(parents=True, exist_ok=True)
        task.status = DownloadStatus.DOWNLOADING
        if self._repo:
            self._repo.upsert_download(task)

        state = _ActiveMediaState(task=task, stop_event=threading.Event())
        self._states[task.id] = state
        state.runner_future = asyncio.create_task(self._run_media_download(state))
        return task.id

    async def pause_download(self, task: DownloadTask) -> None:
        state = self._states.get(task.id)
        if state and state.runner_future and not state.runner_future.done():
            state.stop_reason = "paused"
            state.stop_event.set()
            await state.runner_future
        task.status = DownloadStatus.PAUSED
        if self._repo:
            self._repo.update_progress(
                task.id,
                downloaded_bytes=task.downloaded_bytes,
                total_bytes=task.total_bytes,
                status=DownloadStatus.PAUSED,
            )

    async def resume_download(self, task: DownloadTask) -> str:
        return await self.start_download(task)

    async def cancel_download(self, task: DownloadTask, *, delete_partial: bool = True) -> None:
        state = self._states.pop(task.id, None)
        if state and state.runner_future and not state.runner_future.done():
            state.stop_reason = "canceled"
            state.stop_event.set()
            await state.runner_future
        task.status = DownloadStatus.CANCELED
        if delete_partial:
            stem = Path(task.file_name).stem
            for candidate in task.save_dir.glob(f"{stem}.*.part*"):
                candidate.unlink(missing_ok=True)
            for candidate in task.save_dir.glob(f"{stem}.part*"):
                candidate.unlink(missing_ok=True)

    async def set_global_speed_limit(self, kbps: int) -> None:
        self._global_speed_limit_kbps = max(0, int(kbps))

    async def shutdown(self) -> None:
        for task_id in list(self._states):
            state = self._states.get(task_id)
            if state and state.runner_future and not state.runner_future.done():
                state.stop_reason = "paused"
                state.stop_event.set()
                await state.runner_future
        self._states.clear()

    async def wait_for_completion(self, task_id: str) -> None:
        state = self._states.get(task_id)
        if state and state.runner_future:
            await state.runner_future

    async def get_snapshot(self, task: DownloadTask) -> DirectTransferSnapshot:
        state = self._states.get(task.id)
        speed = state.speed_bps if (state and task.status == DownloadStatus.DOWNLOADING) else 0.0
        eta = state.eta_seconds if (state and task.status == DownloadStatus.DOWNLOADING) else None
        seg = SegmentInfo(
            segment_index=0,
            start_byte=0,
            end_byte=max(0, task.total_bytes - 1),
            downloaded_bytes=task.downloaded_bytes,
            status="completed"
            if task.status == DownloadStatus.COMPLETED
            else ("downloading" if task.status == DownloadStatus.DOWNLOADING else "paused"),
        )
        return DirectTransferSnapshot(
            task_id=task.id,
            status=task.status,
            total_bytes=task.total_bytes,
            downloaded_bytes=task.downloaded_bytes,
            speed_bps=speed,
            eta_seconds=eta,
            active_connections=1 if task.status == DownloadStatus.DOWNLOADING else 0,
            segments=[seg] if task.total_bytes > 0 else [],
            error_message=task.error_message,
        )

    async def _run_media_download(self, state: _ActiveMediaState) -> None:
        task = state.task

        def on_progress(d: dict[str, Any]) -> None:
            if state.stop_event.is_set():
                raise _TransferInterrupted(state.stop_reason or "paused")

            st = d.get("status")
            if st == "downloading":
                dl = int(d.get("downloaded_bytes") or 0)
                tot = int(d.get("total_bytes") or d.get("total_bytes_estimate") or task.total_bytes or 0)
                spd = float(d.get("speed") or 0.0)
                eta = int(d["eta"]) if isinstance(d.get("eta"), int | float) else None

                task.downloaded_bytes = dl
                if tot > 0:
                    task.total_bytes = tot
                state.speed_bps = spd
                state.eta_seconds = eta
            elif st == "finished":
                filename = d.get("filename")
                if filename:
                    state.final_filepath = Path(str(filename))
                tot = int(d.get("total_bytes") or d.get("downloaded_bytes") or task.total_bytes or 0)
                if tot > 0:
                    task.total_bytes = tot
                    task.downloaded_bytes = tot

        def on_postprocessor(d: dict[str, Any]) -> None:
            if state.stop_event.is_set():
                raise _TransferInterrupted(state.stop_reason or "paused")
            if d.get("status") == "finished":
                info_dict = d.get("info_dict") or {}
                filepath = info_dict.get("filepath")
                if filepath:
                    state.final_filepath = Path(str(filepath))

        ydl_opts = self.build_ydl_options(
            task,
            progress_hook=on_progress,
            postprocessor_hook=on_postprocessor,
        )

        def _blocking_download() -> None:
            with self._ydl_factory(ydl_opts) as ydl:
                info = ydl.extract_info(task.url, download=False)
                if isinstance(info, dict):
                    _check_drm_dict(info)
                ydl.download([task.url])

        try:
            await asyncio.to_thread(_blocking_download)

            resolved_file = self._resolve_finished_file(task, state.final_filepath)
            if resolved_file and resolved_file.is_file():
                task.file_name = resolved_file.name
                size = resolved_file.stat().st_size
                task.total_bytes = size
                task.downloaded_bytes = size

            task.status = DownloadStatus.COMPLETED
            state.speed_bps = 0.0
            state.eta_seconds = 0
            if self._repo:
                self._repo.update_progress(
                    task.id,
                    downloaded_bytes=task.downloaded_bytes,
                    total_bytes=task.total_bytes,
                    status=DownloadStatus.COMPLETED,
                    file_name=task.file_name,
                )
        except _TransferInterrupted as intr:
            state.speed_bps = 0.0
            task.status = (
                DownloadStatus.CANCELED if intr.reason == "canceled" else DownloadStatus.PAUSED
            )
            if self._repo:
                self._repo.update_progress(
                    task.id,
                    downloaded_bytes=task.downloaded_bytes,
                    total_bytes=task.total_bytes,
                    status=task.status,
                )
        except UnsupportedDRMError as drm_err:
            state.speed_bps = 0.0
            task.error_message = str(drm_err)
            task.status = DownloadStatus.FAILED
            if self._repo:
                self._repo.update_progress(
                    task.id,
                    status=DownloadStatus.FAILED,
                    error_message=task.error_message,
                )
        except Exception as exc:  # noqa: BLE001
            state.speed_bps = 0.0
            try:
                _check_drm_error_message(str(exc))
                task.error_message = self._enhance_bot_or_cookie_error(str(exc))
            except UnsupportedDRMError as drm_err:
                task.error_message = str(drm_err)
            task.status = DownloadStatus.FAILED
            if self._repo:
                self._repo.update_progress(
                    task.id,
                    status=DownloadStatus.FAILED,
                    error_message=task.error_message,
                )

    @staticmethod
    def _resolve_finished_file(task: DownloadTask, reported_path: Path | None) -> Path | None:
        if reported_path and reported_path.is_file():
            return reported_path
        if task.target_path.is_file():
            return task.target_path

        stem = Path(sanitize_filename(task.file_name, fallback="video")).stem
        candidates = [
            p
            for p in task.save_dir.glob(f"{stem}.*")
            if p.is_file() and not p.name.endswith(".part")
        ]
        if candidates:
            candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            return candidates[0]
        return None
