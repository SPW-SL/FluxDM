"""Unit and integration tests for BrowserBridgeServer CSRF protection, API routes, and extension packaging."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import httpx

from core.browser_bridge import BrowserBridgeServer, CaughtDownloadRequest
from scripts.package_extension import build_extension_archives


async def test_browser_bridge_csrf_protection_and_extension_handoff() -> None:
    caught_requests: list[CaughtDownloadRequest] = []
    caught_batches: list[list[str]] = []

    async def on_dl(req: CaughtDownloadRequest) -> dict[str, object]:
        caught_requests.append(req)
        return {"accepted": True, "file_name": req.file_name or "auto.bin"}

    async def on_batch(urls: list[str], referrer: str | None) -> dict[str, object]:
        del referrer
        caught_batches.append(urls)
        return {"accepted": True, "queued_count": len(urls)}

    server = BrowserBridgeServer(
        on_download_caught=on_dl,
        on_batch_caught=on_batch,
        status_provider=lambda: {"active_downloads": 2, "speed_bps": 10485760.0},
        port=0,
    )
    bound_port = await server.start(0)
    base_url = f"http://127.0.0.1:{bound_port}"

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            # 1. Hostile web page Origin must be rejected (HTTP 403) even with custom header
            evil_resp = await client.post(
                f"{base_url}/api/v1/downloads",
                headers={
                    "Origin": "https://malicious.example.com",
                    "X-FluxDM-Client": "browser-extension",
                },
                json={"url": "https://cdn.example.org/payload.exe"},
            )
            assert evil_resp.status_code == 403
            assert len(caught_requests) == 0

            # 2. CORS preflight for chrome-extension:// origin succeeds (204)
            opt_resp = await client.options(
                f"{base_url}/api/v1/downloads",
                headers={"Origin": "chrome-extension://abcdefghijklmnopabcdef"},
            )
            assert opt_resp.status_code == 204
            assert (
                opt_resp.headers.get("access-control-allow-origin")
                == "chrome-extension://abcdefghijklmnopabcdef"
            )

            # 3. Ping endpoint returns live status to extension
            ping_resp = await client.get(
                f"{base_url}/api/v1/ping",
                headers={"Origin": "chrome-extension://abcdefghijklmnopabcdef"},
            )
            assert ping_resp.status_code == 200
            ping_data = ping_resp.json()
            assert ping_data["status"] == "ok"
            assert ping_data["active_downloads"] == 2

            # 4. Single download handoff from Chrome extension
            dl_resp = await client.post(
                f"{base_url}/api/v1/downloads",
                headers={"Origin": "chrome-extension://abcdefghijklmnopabcdef"},
                json={
                    "url": "https://releases.example.org/installer-x64.exe",
                    "filename": "installer-x64.exe",
                    "referrer": "https://releases.example.org/",
                    "file_size": 52428800,
                    "interactive": False,
                },
            )
            assert dl_resp.status_code == 202
            assert len(caught_requests) == 1
            assert caught_requests[0].file_name == "installer-x64.exe"
            assert caught_requests[0].file_size == 52428800

            # 5. Batch links (including magnet:?) handoff from Firefox moz-extension:// origin
            batch_resp = await client.post(
                f"{base_url}/api/v1/batch",
                headers={"Origin": "moz-extension://12345678-90ab-cdef"},
                json={
                    "urls": [
                        "https://mirror.example.org/part1.zip",
                        "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=Arch",
                    ]
                },
            )
            assert batch_resp.status_code == 202
            assert batch_resp.json()["queued_count"] == 2
            assert len(caught_batches) == 1

            # 6. Cookie sync endpoint from extension popup
            cookie_resp = await client.post(
                f"{base_url}/api/v1/cookies",
                headers={"Origin": "chrome-extension://abcdefghijklmnopabcdef"},
                json={
                    "cookies": [
                        {
                            "domain": ".youtube.com",
                            "hostOnly": False,
                            "path": "/",
                            "secure": True,
                            "expirationDate": 2_000_000_000,
                            "name": "SAPISID",
                            "value": "test_val",
                        }
                    ]
                },
            )
            assert cookie_resp.status_code == 200
            assert cookie_resp.json()["synced_count"] == 1
    finally:
        await server.stop()
        assert server.is_running is False


def test_extension_packager_produces_valid_chrome_and_firefox_zips(tmp_path: Path) -> None:
    chrome_zip, firefox_zip = build_extension_archives(tmp_path, tag_name="v2.2.1")
    assert chrome_zip.is_file()
    assert firefox_zip.is_file()

    with zipfile.ZipFile(chrome_zip, "r") as cz:
        names = set(cz.namelist())
        assert "manifest.json" in names
        assert "background.js" in names
        assert "popup.html" in names
        assert "icons/icon128.png" in names
        c_manifest = json.loads(cz.read("manifest.json").decode("utf-8"))
        assert c_manifest["manifest_version"] == 3
        assert c_manifest["version"] == "2.2.1"
        assert "cookies" in c_manifest["permissions"]
        assert "downloads" in c_manifest["permissions"]
        assert "http://127.0.0.1/*" in c_manifest["host_permissions"]
        assert "service_worker" in c_manifest["background"]

        bg_js = cz.read("background.js").decode("utf-8")
        assert "onDeterminingFilename" in bg_js
        assert "stopAndEraseBrowserDownload" in bg_js
        assert "extApi.downloads.pause" in bg_js
        assert "extApi.downloads.cancel" in bg_js

    with zipfile.ZipFile(firefox_zip, "r") as fz:
        f_manifest = json.loads(fz.read("manifest.json").decode("utf-8"))
        assert f_manifest["browser_specific_settings"]["gecko"]["id"] == (
            "fluxdm-extension@spw-sl.github.io"
        )
        assert f_manifest["background"] == {"scripts": ["background.js"]}


async def test_engine_bridge_nonblocking_handoff_during_slow_probe(tmp_path: Path) -> None:
    """Browser handoff must reply in <100ms even when remote URL probing takes >0.8s."""
    import asyncio
    import time

    from core.models import DownloadTask, ProbeResult, RouteTarget
    from db.repository import DownloadRepository
    from ui.workers import EngineBridge

    repo = DownloadRepository(db_path=tmp_path / "fast_bridge.db")
    bridge = EngineBridge(repository=repo, enable_browser_server=False)
    enqueued: list[str] = []

    async def slow_inspect(url: str, *, override_route: object = None) -> ProbeResult:
        del override_route
        await asyncio.sleep(0.8)
        return ProbeResult(
            url=url,
            final_url=url,
            route=RouteTarget.DIRECT,
            suggested_filename="big-sdk.zip",
            total_bytes=104_857_600,
            accept_ranges=True,
        )

    async def fake_add_download(**kwargs: object) -> DownloadTask:
        fname = str(kwargs.get("file_name") or "big-sdk.zip")
        enqueued.append(fname)
        return DownloadTask(url=str(kwargs["url"]), file_name=fname, save_dir=tmp_path)

    bridge._qm.inspect_url = slow_inspect  # type: ignore[method-assign]
    bridge._qm.add_download = fake_add_download  # type: ignore[method-assign]

    try:
        t0 = time.perf_counter()
        resp = await bridge._handle_browser_download(
            CaughtDownloadRequest(
                url="https://cdn.example.org/releases/big-sdk.zip",
                file_name=None,
                referrer="https://example.org/",
                file_size=104_857_600,
                interactive=False,
            )
        )
        elapsed = time.perf_counter() - t0
        assert resp["accepted"] is True
        assert resp["mode"] == "queued"
        # Handoff response must not wait for the 0.8s remote probe
        assert elapsed < 0.15

        # Wait for the background enqueue task to finish probing & adding
        await asyncio.sleep(0.95)
        assert enqueued == ["big-sdk.zip"]
    finally:
        repo.close()
