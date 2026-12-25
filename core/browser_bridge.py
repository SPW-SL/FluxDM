"""Local loopback HTTP bridge (127.0.0.1:16888) receiving caught links from the FluxDM Web Extension."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any
from urllib.parse import urlparse

from core.cookie_manager import save_extension_cookies
from core.torrent_utils import is_magnet_uri
from core.version import __version__

DEFAULT_BRIDGE_PORT = 16888
APP_BRIDGE_VERSION = __version__
MAX_BODY_BYTES = 512 * 1024  # 512 KiB cap supporting batch links & cookie sync

ALLOWED_EXTENSION_SCHEMES = ("chrome-extension://", "moz-extension://", "safari-web-extension://")


@dataclass(slots=True)
class CaughtDownloadRequest:
    """Normalized link payload caught by the browser extension."""

    url: str
    file_name: str | None = None
    referrer: str | None = None
    user_agent: str | None = None
    file_size: int = 0
    interactive: bool = False
    synced_cookies: int = 0


def is_trusted_extension_request(headers: dict[str, str]) -> bool:
    """Guard against CSRF from arbitrary web pages visiting 127.0.0.1.

    Accepts requests originating from browser extension schemes (chrome-extension://,
    moz-extension://) OR native/CLI clients sending X-FluxDM-Client: browser-extension
    without a hostile web Origin header.
    """
    origin = headers.get("origin", "").strip().lower()
    client_tag = headers.get("x-fluxdm-client", "").strip().lower()

    if origin:
        return origin.startswith(ALLOWED_EXTENSION_SCHEMES)

    return client_tag == "browser-extension"


class BrowserBridgeServer:
    """Lightweight async HTTP/1.1 JSON server bound strictly to 127.0.0.1."""

    def __init__(
        self,
        *,
        on_download_caught: Callable[[CaughtDownloadRequest], Awaitable[dict[str, Any]]],
        on_batch_caught: Callable[[list[str], str | None], Awaitable[dict[str, Any]]],
        status_provider: Callable[[], dict[str, Any]],
        port: int = DEFAULT_BRIDGE_PORT,
    ) -> None:
        self._on_download = on_download_caught
        self._on_batch = on_batch_caught
        self._status_provider = status_provider
        self._port = port
        self._server: asyncio.Server | None = None

    @property
    def port(self) -> int:
        return self._port

    @property
    def is_running(self) -> bool:
        return self._server is not None and self._server.is_serving()

    async def start(self, port: int | None = None) -> int:
        """Start listening on 127.0.0.1:<port> (supports port=0 ephemeral binding in tests)."""
        target_port = self._port if port is None else int(port)
        if self.is_running and target_port == self._port:
            return self._port

        await self.stop()
        self._server = await asyncio.start_server(
            self._handle_client,
            host="127.0.0.1",
            port=target_port,
        )
        sockets = self._server.sockets or []
        if sockets:
            self._port = int(sockets[0].getsockname()[1])
        else:
            self._port = target_port
        return self._port

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            request_line_bytes = await asyncio.wait_for(reader.readline(), timeout=5.0)
            if not request_line_bytes:
                return
            request_line = request_line_bytes.decode("latin-1", errors="replace").strip()
            parts = request_line.split(" ")
            if len(parts) < 2:
                await self._send_json(writer, HTTPStatus.BAD_REQUEST, {"error": "Malformed request"})
                return

            method = parts[0].upper()
            path = parts[1].split("?", 1)[0]

            headers: dict[str, str] = {}
            while True:
                line_bytes = await asyncio.wait_for(reader.readline(), timeout=5.0)
                if not line_bytes or line_bytes in (b"\r\n", b"\n"):
                    break
                decoded = line_bytes.decode("latin-1", errors="replace").strip()
                if ":" in decoded:
                    k, v = decoded.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            origin = headers.get("origin", "")
            cors_origin = origin if origin.lower().startswith(ALLOWED_EXTENSION_SCHEMES) else ""

            if method == "OPTIONS":
                if not cors_origin:
                    await self._send_json(
                        writer,
                        HTTPStatus.FORBIDDEN,
                        {"error": "Untrusted CORS origin"},
                    )
                    return
                await self._send_empty_cors(writer, cors_origin)
                return

            if not is_trusted_extension_request(headers):
                await self._send_json(
                    writer,
                    HTTPStatus.FORBIDDEN,
                    {"error": "Forbidden: requests accepted from FluxDM browser extension only."},
                )
                return

            content_len = int(headers.get("content-length", "0") or "0")
            if content_len > MAX_BODY_BYTES:
                await self._send_json(
                    writer,
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                    {"error": "Payload too large"},
                    cors_origin=cors_origin,
                )
                return

            body_bytes = (
                await asyncio.wait_for(reader.readexactly(content_len), timeout=5.0)
                if content_len > 0
                else b""
            )

            if method == "GET" and path == "/api/v1/ping":
                info = {
                    "status": "ok",
                    "app": "FluxDM",
                    "version": APP_BRIDGE_VERSION,
                    **self._status_provider(),
                }
                await self._send_json(writer, HTTPStatus.OK, info, cors_origin=cors_origin)
                return

            if method == "POST" and path == "/api/v1/cookies":
                payload = json.loads(body_bytes.decode("utf-8")) if body_bytes else {}
                raw_cookies = payload.get("cookies")
                if not isinstance(raw_cookies, list):
                    await self._send_json(
                        writer,
                        HTTPStatus.BAD_REQUEST,
                        {"error": "'cookies' array required"},
                        cors_origin=cors_origin,
                    )
                    return
                synced = save_extension_cookies(raw_cookies)
                await self._send_json(
                    writer,
                    HTTPStatus.OK,
                    {"status": "ok", "synced_count": synced},
                    cors_origin=cors_origin,
                )
                return

            if method == "POST" and path == "/api/v1/downloads":
                payload = json.loads(body_bytes.decode("utf-8")) if body_bytes else {}
                raw_url = str(payload.get("url") or "").strip()
                parsed = urlparse(raw_url)
                valid_http = parsed.scheme.lower() in {"http", "https"} and bool(parsed.netloc)
                if not (valid_http or is_magnet_uri(raw_url)):
                    await self._send_json(
                        writer,
                        HTTPStatus.BAD_REQUEST,
                        {"error": "Valid http://, https://, or magnet:? URL required"},
                        cors_origin=cors_origin,
                    )
                    return

                synced_count = 0
                raw_cookies = payload.get("cookies")
                if isinstance(raw_cookies, list) and raw_cookies:
                    synced_count = save_extension_cookies(raw_cookies)

                req = CaughtDownloadRequest(
                    url=raw_url,
                    file_name=(str(payload["filename"]).strip() or None)
                    if payload.get("filename")
                    else None,
                    referrer=str(payload["referrer"]).strip() if payload.get("referrer") else None,
                    user_agent=str(payload["user_agent"]).strip()
                    if payload.get("user_agent")
                    else None,
                    file_size=max(0, int(payload.get("file_size") or 0)),
                    interactive=bool(payload.get("interactive", False)),
                    synced_cookies=synced_count,
                )
                result = await self._on_download(req)
                await self._send_json(writer, HTTPStatus.ACCEPTED, result, cors_origin=cors_origin)
                return

            if method == "POST" and path == "/api/v1/batch":
                payload = json.loads(body_bytes.decode("utf-8")) if body_bytes else {}
                raw_urls = payload.get("urls")
                if not isinstance(raw_urls, list) or not raw_urls:
                    await self._send_json(
                        writer,
                        HTTPStatus.BAD_REQUEST,
                        {"error": "Non-empty 'urls' array required"},
                        cors_origin=cors_origin,
                    )
                    return
                valid_urls = [
                    str(u).strip()
                    for u in raw_urls
                    if isinstance(u, str)
                    and (
                        str(u).strip().startswith(("http://", "https://"))
                        or is_magnet_uri(str(u).strip())
                    )
                ]
                if not valid_urls:
                    await self._send_json(
                        writer,
                        HTTPStatus.BAD_REQUEST,
                        {"error": "No valid HTTP/HTTPS or magnet:? URLs in batch"},
                        cors_origin=cors_origin,
                    )
                    return
                ref = str(payload["referrer"]).strip() if payload.get("referrer") else None
                result = await self._on_batch(valid_urls, ref)
                await self._send_json(writer, HTTPStatus.ACCEPTED, result, cors_origin=cors_origin)
                return

            await self._send_json(
                writer,
                HTTPStatus.NOT_FOUND,
                {"error": f"Unknown endpoint: {method} {path}"},
                cors_origin=cors_origin,
            )
        except json.JSONDecodeError:
            await self._send_json(writer, HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON body"})
        except TimeoutError:
            return
        except Exception as exc:  # noqa: BLE001
            await self._send_json(
                writer,
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": str(exc)},
            )
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:  # noqa: BLE001
                pass

    @staticmethod
    async def _send_empty_cors(writer: asyncio.StreamWriter, cors_origin: str) -> None:
        resp = (
            "HTTP/1.1 204 No Content\r\n"
            f"Access-Control-Allow-Origin: {cors_origin}\r\n"
            "Access-Control-Allow-Methods: GET, POST, OPTIONS\r\n"
            "Access-Control-Allow-Headers: Content-Type, X-FluxDM-Client\r\n"
            "Access-Control-Max-Age: 86400\r\n"
            "Content-Length: 0\r\n"
            "Connection: close\r\n\r\n"
        )
        writer.write(resp.encode("latin-1"))
        await writer.drain()

    @staticmethod
    async def _send_json(
        writer: asyncio.StreamWriter,
        status: HTTPStatus,
        payload: dict[str, Any],
        *,
        cors_origin: str = "",
    ) -> None:
        body = json.dumps(payload).encode("utf-8")
        cors_headers = ""
        if cors_origin:
            cors_headers = (
                f"Access-Control-Allow-Origin: {cors_origin}\r\n"
                "Access-Control-Allow-Headers: Content-Type, X-FluxDM-Client\r\n"
            )
        header = (
            f"HTTP/1.1 {status.value} {status.phrase}\r\n"
            "Content-Type: application/json; charset=utf-8\r\n"
            f"Content-Length: {len(body)}\r\n"
            f"{cors_headers}"
            "Connection: close\r\n\r\n"
        )
        writer.write(header.encode("latin-1") + body)
        await writer.drain()
