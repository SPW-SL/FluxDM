"""Unit and integration tests for SmartURLRouter."""

from __future__ import annotations

import pytest

from core.models import MediaMetadata, RouteTarget
from core.router import (
    SmartURLRouter,
    parse_content_disposition_filename,
    sanitize_filename,
)


def test_content_disposition_and_filename_sanitization() -> None:
    assert (
        parse_content_disposition_filename("attachment; filename*=UTF-8''My%20Video%201080p.mp4")
        == "My Video 1080p.mp4"
    )
    assert (
        parse_content_disposition_filename('attachment; filename="../secret/archive.tar.gz"')
        == "archive.tar.gz"
    )
    assert sanitize_filename("CON.txt") == "_CON.txt"
    assert sanitize_filename('bad:name*for?win"os|.mkv') == "bad_name_for_win_os_.mkv"


async def test_router_direct_head_and_range_fallback(
    range_http_server: tuple[str, dict[str, bytes]],
) -> None:
    base_url, payloads = range_http_server
    router = SmartURLRouter()

    # Standard HEAD probe on direct file
    res_bin = await router.inspect_url(f"{base_url}/large.bin")
    assert res_bin.route == RouteTarget.DIRECT
    assert res_bin.suggested_filename == "large.bin"
    assert res_bin.total_bytes == len(payloads["/large.bin"])
    assert res_bin.accept_ranges is True

    # Server returning 405 on HEAD falls back to Range GET bytes=0-0 and parses Content-Range total
    res_iso = await router.inspect_url(f"{base_url}/head-blocked.iso")
    assert res_iso.route == RouteTarget.DIRECT
    assert res_iso.suggested_filename == "ubuntu-minimal.iso"
    assert res_iso.total_bytes == len(payloads["/head-blocked.iso"])
    assert res_iso.accept_ranges is True


async def test_router_media_pages_manifests_and_user_override(
    range_http_server: tuple[str, dict[str, bytes]],
) -> None:
    base_url, _ = range_http_server

    async def fake_inspector(url: str) -> MediaMetadata:
        return MediaMetadata(url=url, title="Demo Talk 2026", available_resolutions=["1080p", "720p"])

    router = SmartURLRouter(media_inspector=fake_inspector)

    # HTML page routes to MEDIA and invokes media_inspector
    res_html = await router.inspect_url(f"{base_url}/watch")
    assert res_html.route == RouteTarget.MEDIA
    assert res_html.media_metadata is not None
    assert res_html.media_metadata.title == "Demo Talk 2026"
    assert res_html.suggested_filename == "Demo Talk 2026.mp4"

    # HLS .m3u8 manifest routes to MEDIA
    res_hls = await router.inspect_url(f"{base_url}/live/playlist.m3u8")
    assert res_hls.route == RouteTarget.MEDIA

    # Manual user override to DIRECT skips media inspector
    res_override = await router.inspect_url(
        f"{base_url}/watch", override_route=RouteTarget.DIRECT
    )
    assert res_override.route == RouteTarget.DIRECT
    assert res_override.media_metadata is None

    with pytest.raises(ValueError):
        await router.inspect_url("ftp://unsupported.example.com/file.zip")
