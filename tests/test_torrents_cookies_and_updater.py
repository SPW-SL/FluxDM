"""Unit and integration tests for BitTorrent, Media Cookie Manager, Deduplication, and Self-Updater."""

from __future__ import annotations

import hashlib
import shutil
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from core.aria2_engine import Aria2RpcEngine
from core.cookie_manager import (
    clear_managed_cookies,
    cookie_store_summary,
    read_netscape_cookies,
    resolve_ytdlp_cookie_options,
    save_extension_cookies,
)
from core.models import AppSettings, DownloadTask, EngineType, RouteTarget
from core.queue_manager import _deduplicate_filename
from core.router import SmartURLRouter
from core.torrent_utils import (
    bencode_encode,
    is_magnet_uri,
    is_torrent_file_path,
    parse_magnet_uri,
    parse_torrent_bytes,
    parse_torrent_file,
)
from core.updater import (
    ReleaseAsset,
    UpdateCheckResult,
    UpdateError,
    detect_install_mode,
    download_and_verify_update,
    is_newer_version,
    parse_semver,
    parse_sha256sums,
    select_asset_for_mode,
)
from core.ytdlp_engine import MediaExtractionError, YtDlpEngine


def _make_sample_torrent_bytes(*, multi_file: bool = False) -> tuple[bytes, str]:
    if multi_file:
        info: dict[bytes, Any] = {
            b"name": b"FluxDM-Pack",
            b"piece length": 16384,
            b"pieces": b"\x11" * 20,
            b"files": [
                {b"length": 4096, b"path": [b"docs", b"readme.txt"]},
                {b"length": 8192, b"path": [b"bin", b"tool.bin"]},
            ],
        }
    else:
        info = {
            b"name": b"ubuntu-24.04-live.iso",
            b"length": 1048576,
            b"piece length": 262144,
            b"pieces": b"\x22" * 80,
        }
    expected_hash = hashlib.sha1(bencode_encode(info)).hexdigest()
    torrent = {
        b"announce": b"http://127.0.0.1:65530/announce",
        b"announce-list": [[b"http://127.0.0.1:65530/announce"]],
        b"info": info,
    }
    return bencode_encode(torrent), expected_hash


def test_bencode_torrent_and_magnet_parsing(tmp_path: Path) -> None:
    single_bytes, expected_hash = _make_sample_torrent_bytes(multi_file=False)
    torrent_path = tmp_path / "sample.torrent"
    torrent_path.write_bytes(single_bytes)

    assert is_torrent_file_path(torrent_path)
    assert is_torrent_file_path(torrent_path.as_uri())

    meta = parse_torrent_file(torrent_path)
    assert meta.name == "ubuntu-24.04-live.iso"
    assert meta.info_hash == expected_hash
    assert meta.total_bytes == 1048576
    assert meta.is_multi_file is False
    assert meta.file_count == 1
    assert "http://127.0.0.1:65530/announce" in meta.trackers

    multi_bytes, multi_hash = _make_sample_torrent_bytes(multi_file=True)
    multi_meta = parse_torrent_bytes(multi_bytes)
    assert multi_meta.is_multi_file is True
    assert multi_meta.info_hash == multi_hash
    assert multi_meta.file_count == 2
    assert multi_meta.total_bytes == 12288

    magnet = (
        "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567"
        "&dn=Arch%20Linux%202026.12&xl=943718400&tr=udp%3A%2F%2Ftracker.example.org%3A1337"
    )
    assert is_magnet_uri(magnet)
    m_meta = parse_magnet_uri(magnet)
    assert m_meta.is_magnet is True
    assert m_meta.name == "Arch Linux 2026.12"
    assert m_meta.total_bytes == 943718400
    assert m_meta.info_hash == "0123456789abcdef0123456789abcdef01234567"
    assert m_meta.trackers == ["udp://tracker.example.org:1337"]


async def test_router_routes_magnet_and_local_torrent_file(tmp_path: Path) -> None:
    router = SmartURLRouter()
    magnet = "magnet:?xt=urn:btih:abcdef0123456789abcdef0123456789abcdef01&dn=Fedora-Workstation.iso"
    res_mag = await router.inspect_url(magnet)
    assert res_mag.route == RouteTarget.TORRENT
    assert res_mag.suggested_filename == "Fedora-Workstation.iso"

    t_bytes, _ = _make_sample_torrent_bytes(multi_file=False)
    t_file = tmp_path / "ubuntu.torrent"
    t_file.write_bytes(t_bytes)

    res_tor = await router.inspect_url(str(t_file))
    assert res_tor.route == RouteTarget.TORRENT
    assert res_tor.suggested_filename == "ubuntu-24.04-live.iso"
    assert res_tor.total_bytes == 1048576


async def test_aria2_engine_add_torrent_rpc_integration(tmp_path: Path) -> None:
    if shutil.which("aria2c") is None:
        pytest.skip("aria2c binary not installed")

    t_bytes, _ = _make_sample_torrent_bytes(multi_file=False)
    t_file = tmp_path / "test_rpc.torrent"
    t_file.write_bytes(t_bytes)

    engine = Aria2RpcEngine()
    await engine.start()
    try:
        task = DownloadTask(
            url=t_file.as_uri(),
            file_name="ubuntu-24.04-live.iso",
            save_dir=tmp_path / "downloads",
            engine_type=EngineType.TORRENT,
            connections=4,
        )
        gid = await engine.start_download(task)
        assert gid
        snap = await engine.get_snapshot(task)
        assert snap.aria2_gid == gid
        assert snap.total_bytes == 1048576
        assert snap.resolved_name == "ubuntu-24.04-live.iso"
        await engine.pause_download(task)
        await engine.cancel_download(task, delete_partial=True)
    finally:
        await engine.shutdown()


def test_duplicate_filename_deduplication(tmp_path: Path) -> None:
    (tmp_path / "report.pdf").write_bytes(b"existing")
    assert _deduplicate_filename(tmp_path, "report.pdf", set()) == "report (1).pdf"

    reserved = {tmp_path / "report (1).pdf"}
    assert _deduplicate_filename(tmp_path, "report.pdf", reserved) == "report (2).pdf"

    (tmp_path / "archive.tar.gz").write_bytes(b"tar")
    assert _deduplicate_filename(tmp_path, "archive.tar.gz", set()) == "archive (1).tar.gz"


def test_cookie_manager_netscape_persistence_and_ytdlp_bot_guidance(tmp_path: Path) -> None:
    cookie_file = tmp_path / "extension_cookies.txt"
    synced = save_extension_cookies(
        [
            {
                "domain": ".youtube.com",
                "hostOnly": False,
                "path": "/",
                "secure": True,
                "expirationDate": 2_000_000_000,
                "name": "SAPISID",
                "value": "sample_session_token",
            },
            {
                "domain": "youtube.com",
                "hostOnly": True,
                "path": "/",
                "secure": True,
                "expirationDate": 0,
                "name": "PREF",
                "value": "hl=en",
            },
        ],
        target_file=cookie_file,
    )
    assert synced == 2
    parsed = read_netscape_cookies(cookie_file)
    assert len(parsed) == 2

    settings = AppSettings(cookie_source="auto")
    opts = resolve_ytdlp_cookie_options(settings, managed_file=cookie_file)
    assert opts == {"cookiefile": str(cookie_file)}
    assert "2 cookies synced" in cookie_store_summary(settings, managed_file=cookie_file)

    # Verify YtDlpEngine passes cookiefile and formats YouTube bot error clearly
    captured_opts: list[dict[str, Any]] = []

    class FakeYDL:
        def __init__(self, ydl_opts: dict[str, Any]) -> None:
            captured_opts.append(ydl_opts)

        def __enter__(self) -> FakeYDL:
            return self

        def __exit__(self, *args: object) -> None:
            return

        def extract_info(self, url: str, download: bool = False) -> dict[str, Any]:
            del url, download
            raise RuntimeError("ERROR: [youtube] abc: Sign in to confirm you’re not a bot.")

    custom_settings = AppSettings(cookie_source="file", cookie_file_path=str(cookie_file))
    yt_engine = YtDlpEngine(
        ydl_factory=FakeYDL,
        settings_provider=lambda: custom_settings,
    )
    with pytest.raises(MediaExtractionError) as exc_info:
        yt_engine.extract_metadata("https://www.youtube.com/watch?v=abc")

    assert captured_opts[0].get("cookiefile") == str(cookie_file)
    assert "Sync Media Cookies" in str(exc_info.value)

    clear_managed_cookies(cookie_file)
    assert not cookie_file.exists()


def test_self_updater_version_matching_and_sha256_verification(tmp_path: Path) -> None:
    assert parse_semver("v2.2.0") == (2, 2, 0)
    assert is_newer_version("v2.3.0", "2.2.0") is True
    assert is_newer_version("v2.2.0", "2.2.0") is False
    assert is_newer_version("v2.1.9", "2.2.0") is False

    fake_win_dir = tmp_path / "win_install"
    fake_win_dir.mkdir()
    (fake_win_dir / "unins000.exe").write_bytes(b"exe")
    assert (
        detect_install_mode(
            platform_name="win32",
            frozen=True,
            executable_path=fake_win_dir / "FluxDM.exe",
        )
        == "win_installer"
    )
    assert (
        detect_install_mode(
            platform_name="win32",
            frozen=True,
            executable_path=tmp_path / "FluxDM-portable.exe",
        )
        == "win_portable_exe"
    )
    assert (
        detect_install_mode(
            platform_name="linux",
            frozen=True,
            env={"APPIMAGE": "/tmp/FluxDM.AppImage"},
        )
        == "linux_appimage"
    )

    assets = [
        ReleaseAsset("FluxDM-Setup-v2.3.0-win64.exe", "http://127.0.0.1/setup.exe", 100),
        ReleaseAsset("FluxDM-v2.3.0-win64-portable.exe", "http://127.0.0.1/port.exe", 90),
        ReleaseAsset("FluxDM-v2.3.0-linux-x86_64.AppImage", "http://127.0.0.1/app.AppImage", 110),
    ]
    assert select_asset_for_mode(assets, "win_installer", platform_name="win32") == assets[0]
    assert select_asset_for_mode(assets, "win_portable_exe", platform_name="win32") == assets[1]
    assert select_asset_for_mode(assets, "linux_appimage", platform_name="linux") == assets[2]

    # Spin up ephemeral local HTTP server to test download_and_verify_update + SHA-256 validation
    pkg_bytes = b"FluxDM simulated update binary payload v2.3.0" * 64
    good_sha = hashlib.sha256(pkg_bytes).hexdigest()

    routes: dict[str, bytes] = {
        "/FluxDM-v2.3.0-linux-x86_64.AppImage": pkg_bytes,
        "/SHA256SUMS.txt": f"{good_sha}  FluxDM-v2.3.0-linux-x86_64.AppImage\n".encode("ascii"),
        "/SHA256SUMS-bad.txt": f"{'0' * 64}  FluxDM-v2.3.0-linux-x86_64.AppImage\n".encode("ascii"),
    }

    class _UpdateHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            body = routes.get(self.path)
            if body is None:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: object) -> None:
            del fmt, args

    httpd = HTTPServer(("127.0.0.1", 0), _UpdateHandler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    try:
        app_asset = ReleaseAsset(
            "FluxDM-v2.3.0-linux-x86_64.AppImage",
            f"http://127.0.0.1:{port}/FluxDM-v2.3.0-linux-x86_64.AppImage",
            len(pkg_bytes),
        )
        good_check = UpdateCheckResult(
            current_version="2.2.0",
            latest_version="2.3.0",
            tag_name="v2.3.0",
            update_available=True,
            html_url="https://github.com/SPW-SL/FluxDM/releases/tag/v2.3.0",
            assets=[app_asset],
            matched_asset=app_asset,
            sha256_asset=ReleaseAsset(
                "SHA256SUMS.txt",
                f"http://127.0.0.1:{port}/SHA256SUMS.txt",
            ),
            install_mode="linux_appimage",
        )
        out_file = download_and_verify_update(good_check, dest_dir=tmp_path / "upd_ok")
        assert out_file.is_file()
        assert out_file.read_bytes() == pkg_bytes

        # Tampered checksum must raise UpdateError and delete partial binary
        bad_check = UpdateCheckResult(
            current_version="2.2.0",
            latest_version="2.3.0",
            tag_name="v2.3.0",
            update_available=True,
            html_url="https://github.com/SPW-SL/FluxDM/releases/tag/v2.3.0",
            assets=[app_asset],
            matched_asset=app_asset,
            sha256_asset=ReleaseAsset(
                "SHA256SUMS.txt",
                f"http://127.0.0.1:{port}/SHA256SUMS-bad.txt",
            ),
            install_mode="linux_appimage",
        )
        with pytest.raises(UpdateError, match="SHA-256 verification failed"):
            download_and_verify_update(bad_check, dest_dir=tmp_path / "upd_bad")
        assert not (tmp_path / "upd_bad" / app_asset.name).exists()

        parsed_map = parse_sha256sums(f"{good_sha}  *FluxDM-Setup-v2.3.0-win64.exe")
        assert parsed_map["FluxDM-Setup-v2.3.0-win64.exe"] == good_sha
    finally:
        httpd.shutdown()
