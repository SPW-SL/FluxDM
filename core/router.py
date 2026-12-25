"""Smart URL Router: inspects URLs asynchronously to route between Direct and Media engines."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from pathlib import PurePosixPath
from urllib.parse import unquote, urlparse

import httpx

from core.models import MediaMetadata, ProbeResult, RouteTarget
from core.torrent_utils import (
    BencodeError,
    TorrentMetadata,
    is_magnet_uri,
    is_torrent_file_path,
    parse_magnet_uri,
    parse_torrent_bytes,
    parse_torrent_file,
    resolve_local_torrent_path,
)

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

TORRENT_CONTENT_TYPES = {
    "application/x-bittorrent",
    "application/bittorrent",
}

STREAM_MANIFEST_CONTENT_TYPES = {
    "application/vnd.apple.mpegurl",
    "application/x-mpegurl",
    "audio/mpegurl",
    "audio/x-mpegurl",
    "application/dash+xml",
}

HTML_CONTENT_TYPES = {
    "text/html",
    "application/xhtml+xml",
}

MANIFEST_EXTENSIONS = {".m3u8", ".mpd"}

DIRECT_FILE_EXTENSIONS = {
    ".zip",
    ".rar",
    ".7z",
    ".tar",
    ".gz",
    ".bz2",
    ".xz",
    ".zst",
    ".tgz",
    ".iso",
    ".img",
    ".exe",
    ".msi",
    ".appimage",
    ".deb",
    ".rpm",
    ".dmg",
    ".apk",
    ".pdf",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".ppt",
    ".pptx",
    ".epub",
    ".csv",
    ".txt",
    ".mp4",
    ".mkv",
    ".webm",
    ".avi",
    ".mov",
    ".mp3",
    ".m4a",
    ".flac",
    ".wav",
    ".ogg",
    ".opus",
    ".bin",
}

INVALID_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

MediaInspectorFn = Callable[[str], MediaMetadata | Awaitable[MediaMetadata]]


def sanitize_filename(name: str, fallback: str = "download.bin") -> str:
    """Sanitize a filename so it is safe on both Windows (NTFS) and Linux."""
    cleaned = unquote(name).strip().strip(". ")
    cleaned = PurePosixPath(cleaned.replace("\\", "/")).name
    cleaned = INVALID_FILENAME_CHARS_RE.sub("_", cleaned).strip(". ")
    if not cleaned or cleaned in {".", ".."}:
        return fallback
    # Guard Windows reserved device names (CON, PRN, AUX, NUL, COM1..9, LPT1..9)
    stem = cleaned.split(".", 1)[0].upper()
    if stem in {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }:
        cleaned = f"_{cleaned}"
    return cleaned[:220]


def parse_content_disposition_filename(header_value: str | None) -> str | None:
    """Extract filename from RFC 5987 (filename*=) or standard Content-Disposition headers."""
    if not header_value:
        return None

    rfc5987 = re.search(r"filename\*\s*=\s*([^']*)''([^;]+)", header_value, flags=re.IGNORECASE)
    if rfc5987:
        encoding = (rfc5987.group(1) or "utf-8").strip() or "utf-8"
        raw_val = rfc5987.group(2).strip().strip('"')
        try:
            decoded = unquote(raw_val, encoding=encoding, errors="replace")
            return sanitize_filename(decoded)
        except LookupError:
            return sanitize_filename(unquote(raw_val))

    quoted = re.search(r'filename\s*=\s*"([^"]+)"', header_value, flags=re.IGNORECASE)
    if quoted:
        return sanitize_filename(quoted.group(1))

    unquoted = re.search(r"filename\s*=\s*([^;\s]+)", header_value, flags=re.IGNORECASE)
    if unquoted:
        return sanitize_filename(unquoted.group(1).strip("'\""))

    return None


def guess_filename_from_url(url: str, content_type: str = "") -> str:
    """Derive a clean filename from URL path and Content-Type when no disposition header exists."""
    parsed = urlparse(url)
    raw_name = PurePosixPath(unquote(parsed.path)).name
    if raw_name and "." in raw_name:
        return sanitize_filename(raw_name)

    base = sanitize_filename(raw_name or parsed.netloc or "download", fallback="download")
    mime = content_type.split(";", 1)[0].strip().lower()
    mime_ext_map = {
        "application/pdf": ".pdf",
        "application/zip": ".zip",
        "video/mp4": ".mp4",
        "video/x-matroska": ".mkv",
        "audio/mpeg": ".mp3",
        "audio/mp4": ".m4a",
        "text/plain": ".txt",
        "text/html": ".html",
    }
    ext = mime_ext_map.get(mime, ".bin" if "." not in base else "")
    return sanitize_filename(f"{base}{ext}")


def _parse_total_bytes(headers: httpx.Headers, status_code: int) -> int | None:
    """Parse total file length from Content-Range (for 206 responses) or Content-Length."""
    content_range = headers.get("content-range")
    if content_range:
        match = re.search(r"/(\d+)\s*$", content_range)
        if match:
            return int(match.group(1))

    content_length = headers.get("content-length")
    if content_length and content_length.isdigit() and status_code != 206:
        return int(content_length)
    return None


class SmartURLRouter:
    """Inspects URLs via async HEAD / Range GET and delegates media pages to yt-dlp."""

    def __init__(
        self,
        *,
        media_inspector: MediaInspectorFn | None = None,
        timeout: float = 15.0,
    ) -> None:
        self._media_inspector = media_inspector
        self._timeout = timeout

    def set_media_inspector(self, inspector: MediaInspectorFn | None) -> None:
        self._media_inspector = inspector

    async def inspect_url(
        self,
        url: str,
        *,
        override_route: RouteTarget | None = None,
    ) -> ProbeResult:
        """Inspect a pasted URL, magnet URI, or local .torrent file and route appropriately."""
        cleaned_url = url.strip()

        # 1. BitTorrent magnet:? URI
        if is_magnet_uri(cleaned_url):
            t_meta = parse_magnet_uri(cleaned_url)
            return ProbeResult(
                url=cleaned_url,
                final_url=cleaned_url,
                route=RouteTarget.TORRENT,
                suggested_filename=sanitize_filename(t_meta.name, fallback="magnet-download"),
                content_type="application/x-magnet",
                total_bytes=t_meta.total_bytes or None,
                accept_ranges=True,
                torrent_metadata=t_meta,
            )

        # 2. Local .torrent file on disk (or file:///*.torrent)
        if is_torrent_file_path(cleaned_url):
            local_path = resolve_local_torrent_path(cleaned_url)
            t_meta = await asyncio.to_thread(parse_torrent_file, local_path)
            uri_str = local_path.as_uri()
            return ProbeResult(
                url=uri_str,
                final_url=uri_str,
                route=RouteTarget.TORRENT,
                suggested_filename=sanitize_filename(t_meta.name, fallback=local_path.stem),
                content_type="application/x-bittorrent",
                total_bytes=t_meta.total_bytes or None,
                accept_ranges=True,
                torrent_metadata=t_meta,
            )

        parsed = urlparse(cleaned_url)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"Unsupported or invalid URL / magnet link: {cleaned_url!r}")

        path_ext = PurePosixPath(unquote(parsed.path)).suffix.lower()

        final_url = cleaned_url
        content_type = ""
        disposition: str | None = None
        total_bytes: int | None = None
        accept_ranges = False
        etag: str | None = None
        last_modified: str | None = None
        torrent_meta: TorrentMetadata | None = None

        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=self._timeout,
            headers={"User-Agent": DEFAULT_USER_AGENT},
        ) as client:
            need_range_fallback = False
            try:
                head_resp = await client.head(cleaned_url)
                if head_resp.status_code >= 400 or (
                    "content-type" not in head_resp.headers
                    and "content-length" not in head_resp.headers
                ):
                    need_range_fallback = True
                else:
                    final_url = str(head_resp.url)
                    content_type = head_resp.headers.get("content-type", "")
                    disposition = head_resp.headers.get("content-disposition")
                    total_bytes = _parse_total_bytes(head_resp.headers, head_resp.status_code)
                    accept_ranges = (
                        head_resp.headers.get("accept-ranges", "").lower() == "bytes"
                    )
                    etag = head_resp.headers.get("etag")
                    last_modified = head_resp.headers.get("last-modified")
            except httpx.HTTPError:
                need_range_fallback = True

            if need_range_fallback:
                try:
                    async with client.stream(
                        "GET",
                        cleaned_url,
                        headers={"Range": "bytes=0-0"},
                    ) as get_resp:
                        final_url = str(get_resp.url)
                        content_type = get_resp.headers.get("content-type", content_type)
                        disposition = get_resp.headers.get("content-disposition") or disposition
                        total_bytes = _parse_total_bytes(get_resp.headers, get_resp.status_code)
                        accept_ranges = (
                            get_resp.status_code == 206
                            or get_resp.headers.get("accept-ranges", "").lower() == "bytes"
                        )
                        etag = get_resp.headers.get("etag") or etag
                        last_modified = get_resp.headers.get("last-modified") or last_modified
                except httpx.HTTPError:
                    # Some video hosts block generic HTTP clients; allow media fallback if not forced direct
                    if override_route == RouteTarget.DIRECT:
                        raise

            final_ext = PurePosixPath(unquote(urlparse(final_url).path)).suffix.lower() or path_ext
            mime = content_type.split(";", 1)[0].strip().lower()
            disp_name = parse_content_disposition_filename(disposition) or ""

            if override_route is not None:
                detected_route = override_route
            elif (
                final_ext == ".torrent"
                or mime in TORRENT_CONTENT_TYPES
                or disp_name.lower().endswith(".torrent")
            ):
                detected_route = RouteTarget.TORRENT
            else:
                detected_route = self._classify_route(
                    mime=mime,
                    disposition=disposition,
                    ext=final_ext,
                )

            if detected_route == RouteTarget.TORRENT and (total_bytes is None or total_bytes <= 8 * 1024 * 1024):
                try:
                    t_resp = await client.get(final_url)
                    if t_resp.status_code < 400 and t_resp.content:
                        torrent_meta = parse_torrent_bytes(t_resp.content)
                        total_bytes = torrent_meta.total_bytes or total_bytes
                except (httpx.HTTPError, BencodeError):
                    pass

        suggested_filename = (
            parse_content_disposition_filename(disposition)
            or guess_filename_from_url(final_url, content_type)
        )
        if torrent_meta and torrent_meta.name:
            suggested_filename = sanitize_filename(torrent_meta.name, fallback=suggested_filename)

        media_meta: MediaMetadata | None = None
        if detected_route == RouteTarget.MEDIA and self._media_inspector is not None:
            result = self._media_inspector(cleaned_url)
            if asyncio.iscoroutine(result) or isinstance(result, Awaitable):
                media_meta = await result  # type: ignore[assignment]
            else:
                media_meta = result  # type: ignore[assignment]
            if media_meta and media_meta.title:
                suggested_filename = sanitize_filename(f"{media_meta.title}.mp4")

        return ProbeResult(
            url=cleaned_url,
            final_url=final_url,
            route=detected_route,
            suggested_filename=suggested_filename,
            content_type=mime,
            total_bytes=total_bytes,
            accept_ranges=accept_ranges,
            etag=etag,
            last_modified=last_modified,
            media_metadata=media_meta,
            torrent_metadata=torrent_meta,
        )

    @staticmethod
    def _classify_route(*, mime: str, disposition: str | None, ext: str) -> RouteTarget:
        if ext == ".torrent" or mime in TORRENT_CONTENT_TYPES:
            return RouteTarget.TORRENT

        if ext in MANIFEST_EXTENSIONS or mime in STREAM_MANIFEST_CONTENT_TYPES:
            return RouteTarget.MEDIA

        if disposition and "attachment" in disposition.lower():
            return RouteTarget.DIRECT

        if mime in HTML_CONTENT_TYPES:
            return RouteTarget.MEDIA

        if ext in DIRECT_FILE_EXTENSIONS:
            return RouteTarget.DIRECT

        if mime.startswith(("application/", "video/", "audio/", "image/", "text/plain")):
            return RouteTarget.DIRECT

        # When Content-Type was unreachable/empty and extension is non-file, treat as media page
        if not mime and not ext:
            return RouteTarget.MEDIA

        return RouteTarget.DIRECT
