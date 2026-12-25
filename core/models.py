"""Domain models, enums, and serialization helpers for FluxDM."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(UTC).isoformat(timespec="seconds")


class DownloadStatus(StrEnum):
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELED = "canceled"


class EngineType(StrEnum):
    ARIA2 = "aria2"
    HTTP_RANGE = "http_range"
    YTDLP = "ytdlp"
    TORRENT = "torrent"


class RouteTarget(StrEnum):
    DIRECT = "direct"
    MEDIA = "media"
    TORRENT = "torrent"


class PostQueueAction(StrEnum):
    NONE = "none"
    NOTIFY = "notify"
    SLEEP = "sleep"
    SHUTDOWN = "shutdown"


@dataclass(slots=True)
class SegmentInfo:
    """Represents a byte-range segment of a multi-connection download."""

    segment_index: int
    start_byte: int
    end_byte: int
    downloaded_bytes: int = 0
    status: str = "pending"

    @property
    def length(self) -> int:
        if self.end_byte < self.start_byte:
            return 0
        return (self.end_byte - self.start_byte) + 1

    @property
    def progress_ratio(self) -> float:
        total = self.length
        if total <= 0:
            return 1.0 if self.status == "completed" else 0.0
        return min(1.0, max(0.0, self.downloaded_bytes / total))


@dataclass(slots=True)
class MediaOptions:
    """User-selected options for a yt-dlp video/audio/playlist download."""

    format_id: str = "best"
    resolution: str = "best"
    container: str = "mp4"
    audio_only: bool = False
    audio_format: str = "mp3"
    embed_subtitles: bool = False
    subtitle_langs: list[str] = field(default_factory=lambda: ["en"])
    playlist_index: int | None = None
    playlist_title: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> MediaOptions | None:
        if not data:
            return None
        valid_keys = {f for f in cls.__dataclass_fields__}
        filtered = {k: v for k, v in data.items() if k in valid_keys}
        return cls(**filtered)


@dataclass(slots=True)
class MediaFormatChoice:
    """Normalized format option extracted from yt-dlp metadata."""

    format_id: str
    label: str
    resolution: str
    height: int | None = None
    ext: str = "mp4"
    filesize_approx: int | None = None
    vcodec: str = "none"
    acodec: str = "none"
    fps: float | None = None


@dataclass(slots=True)
class PlaylistEntryInfo:
    """A single selectable item inside a media playlist."""

    index: int
    entry_id: str
    title: str
    url: str
    duration: int | None = None


@dataclass(slots=True)
class MediaMetadata:
    """Normalized video or playlist metadata inspected via yt-dlp."""

    url: str
    title: str
    thumbnail_url: str | None = None
    duration: int | None = None
    uploader: str | None = None
    is_playlist: bool = False
    formats: list[MediaFormatChoice] = field(default_factory=list)
    available_resolutions: list[str] = field(default_factory=list)
    subtitle_langs: list[str] = field(default_factory=list)
    playlist_entries: list[PlaylistEntryInfo] = field(default_factory=list)


@dataclass(slots=True)
class ProbeResult:
    """Result returned by SmartURLRouter after inspecting a URL."""

    url: str
    final_url: str
    route: RouteTarget
    suggested_filename: str
    content_type: str = ""
    total_bytes: int | None = None
    accept_ranges: bool = False
    etag: str | None = None
    last_modified: str | None = None
    media_metadata: MediaMetadata | None = None
    torrent_metadata: Any | None = None


@dataclass(slots=True)
class CategoryRule:
    """Extension-based auto-categorization rule."""

    name: str
    subfolder_name: str
    extensions: list[str]


@dataclass(slots=True)
class DownloadTask:
    """Persistent and live runtime state for a single download task."""

    url: str
    file_name: str
    save_dir: Path
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    final_url: str = ""
    category: str = "Other"
    engine_type: EngineType = EngineType.ARIA2
    status: DownloadStatus = DownloadStatus.QUEUED
    total_bytes: int = 0
    downloaded_bytes: int = 0
    speed_bps: float = 0.0
    eta_seconds: int | None = None
    connections: int = 8
    active_connections: int = 0
    speed_limit_kbps: int = 0
    accept_ranges: bool = False
    etag: str | None = None
    last_modified: str | None = None
    aria2_gid: str | None = None
    media_options: MediaOptions | None = None
    checksum_sha256: str | None = None
    error_message: str | None = None
    segments: list[SegmentInfo] = field(default_factory=list)
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    completed_at: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.save_dir, str):
            self.save_dir = Path(self.save_dir)
        if not self.final_url:
            self.final_url = self.url
        self.connections = max(1, min(16, int(self.connections)))

    @property
    def target_path(self) -> Path:
        return self.save_dir / self.file_name

    @property
    def progress_percent(self) -> float:
        if self.status == DownloadStatus.COMPLETED:
            return 100.0
        if self.total_bytes <= 0:
            return 0.0
        return min(100.0, max(0.0, (self.downloaded_bytes / self.total_bytes) * 100.0))


@dataclass(slots=True)
class AppSettings:
    """User-configurable application preferences stored in SQLite."""

    max_concurrent_downloads: int = 3
    default_connections: int = 8
    global_speed_limit_kbps: int = 0
    speed_limit_enabled: bool = False
    default_download_dir: str = ""
    auto_categorize: bool = True
    clipboard_monitor: bool = False
    minimize_to_tray: bool = True
    notify_on_complete: bool = True
    theme: str = "system"
    schedule_enabled: bool = False
    schedule_start_time: str = "01:00"
    schedule_stop_time: str = "07:00"
    post_queue_action: str = PostQueueAction.NONE.value
    browser_integration_enabled: bool = True
    browser_bridge_port: int = 16888
    cookie_source: str = "auto"  # none | auto | file | browser
    cookie_browser: str = "firefox"  # firefox | edge | chrome | brave | chromium
    cookie_file_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AppSettings:
        valid_keys = {f for f in cls.__dataclass_fields__}
        filtered = {k: v for k, v in data.items() if k in valid_keys}
        instance = cls(**filtered)
        instance.max_concurrent_downloads = max(1, min(16, int(instance.max_concurrent_downloads)))
        instance.default_connections = max(1, min(16, int(instance.default_connections)))
        instance.global_speed_limit_kbps = max(0, int(instance.global_speed_limit_kbps))
        instance.browser_bridge_port = max(1024, min(65535, int(instance.browser_bridge_port)))
        if instance.cookie_source not in {"none", "auto", "file", "browser"}:
            instance.cookie_source = "auto"
        if instance.cookie_browser not in {"firefox", "edge", "chrome", "brave", "chromium"}:
            instance.cookie_browser = "firefox"
        return instance
