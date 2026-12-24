"""Shared pytest fixtures: isolated platformdirs environment, SQLite repo, and Range HTTP server."""

from __future__ import annotations

import os
import re
import threading
from collections.abc import Iterator
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from db.repository import DownloadRepository

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(autouse=True)
def isolated_fluxdm_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redirect all platformdirs app folders to an isolated pytest tmp_path."""
    app_home = tmp_path / "fluxdm_home"
    app_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("FLUXDM_HOME", str(app_home))
    return app_home


@pytest.fixture
def repository(tmp_path: Path) -> DownloadRepository:
    """Return a clean initialized DownloadRepository backed by a temporary SQLite file."""
    return DownloadRepository(db_path=tmp_path / "test_downloads.db")


class RangeTestRequestHandler(BaseHTTPRequestHandler):
    """Local HTTP server supporting HEAD, HTTP Range (206), Content-Disposition, and HTML pages."""

    routes: dict[str, dict[str, object]] = {}

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        # Silence noisy HTTP access logs during test runs
        return

    def _lookup(self) -> dict[str, object] | None:
        clean_path = self.path.split("?", 1)[0]
        return self.routes.get(clean_path)

    def do_HEAD(self) -> None:  # noqa: N802
        route = self._lookup()
        if route is None:
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        if route.get("disallow_head"):
            self.send_error(HTTPStatus.METHOD_NOT_ALLOWED)
            return

        data = route["body"]
        assert isinstance(data, bytes)
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", str(route.get("content_type", "application/octet-stream")))
        self.send_header("Content-Length", str(len(data)))
        if route.get("accept_ranges", True):
            self.send_header("Accept-Ranges", "bytes")
        if route.get("disposition"):
            self.send_header("Content-Disposition", str(route["disposition"]))
        self.send_header("ETag", '"fluxdm-test-etag"')
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        route = self._lookup()
        if route is None:
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        data = route["body"]
        assert isinstance(data, bytes)
        content_type = str(route.get("content_type", "application/octet-stream"))
        accept_ranges = bool(route.get("accept_ranges", True))
        range_header = self.headers.get("Range")

        if accept_ranges and range_header:
            match = re.match(r"bytes=(\d+)-(\d*)", range_header.strip())
            if match:
                start = int(match.group(1))
                end = int(match.group(2)) if match.group(2) else len(data) - 1
                end = min(end, len(data) - 1)
                if start >= len(data) or start > end:
                    self.send_error(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    return
                chunk = data[start : end + 1]
                self.send_response(HTTPStatus.PARTIAL_CONTENT)
                self.send_header("Content-Type", content_type)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
                self.send_header("Content-Length", str(len(chunk)))
                if route.get("disposition"):
                    self.send_header("Content-Disposition", str(route["disposition"]))
                self.send_header("ETag", '"fluxdm-test-etag"')
                self.end_headers()
                self.wfile.write(chunk)
                return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        if accept_ranges:
            self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(len(data)))
        if route.get("disposition"):
            self.send_header("Content-Disposition", str(route["disposition"]))
        self.send_header("ETag", '"fluxdm-test-etag"')
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def range_http_server() -> Iterator[tuple[str, dict[str, bytes]]]:
    """Start an ephemeral local HTTP server supporting multi-connection Range requests."""
    payload_2mb = (b"FLUXDM-SEGMENT-VERIFY-0123456789ABCDEF\n" * 55000)[: 2 * 1024 * 1024]
    small_zip = b"PK\x03\x04FAKEZIPARCHIVEPAYLOAD" * 512
    html_page = (
        b"<!DOCTYPE html><html><head><title>Sample Video Page</title></head>"
        b"<body><video src='stream.mp4'></video></body></html>"
    )
    hls_manifest = b"#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:10.0,\nchunk0.ts\n"

    class Handler(RangeTestRequestHandler):
        routes = {
            "/large.bin": {
                "body": payload_2mb,
                "content_type": "application/octet-stream",
                "accept_ranges": True,
            },
            "/head-blocked.iso": {
                "body": small_zip,
                "content_type": "application/x-iso9660-image",
                "accept_ranges": True,
                "disallow_head": True,
                "disposition": 'attachment; filename="ubuntu-minimal.iso"',
            },
            "/no-range.txt": {
                "body": b"Hello single stream world!\n" * 200,
                "content_type": "text/plain",
                "accept_ranges": False,
            },
            "/watch": {
                "body": html_page,
                "content_type": "text/html; charset=utf-8",
                "accept_ranges": False,
            },
            "/live/playlist.m3u8": {
                "body": hls_manifest,
                "content_type": "application/vnd.apple.mpegurl",
                "accept_ranges": False,
            },
        }

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    host, port = server.server_address
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    base_url = f"http://{host}:{port}"
    payloads = {
        "/large.bin": payload_2mb,
        "/head-blocked.iso": small_zip,
        "/no-range.txt": b"Hello single stream world!\n" * 200,
    }
    try:
        yield base_url, payloads
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3.0)
