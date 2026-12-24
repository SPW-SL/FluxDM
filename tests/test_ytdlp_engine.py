"""Unit and integration tests for YtDlpEngine metadata, format mapping, DRM rejection, and ffmpeg."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from core.models import DownloadStatus, DownloadTask, EngineType, MediaOptions
from core.ytdlp_engine import (
    UnsupportedDRMError,
    YtDlpEngine,
    build_format_selector,
)
from db.repository import DownloadRepository
from utils.subprocesses import run_command_capture


class FakeYoutubeDL:
    """Deterministic mock YoutubeDL supporting metadata extraction, progress hooks, and DRM payloads."""

    def __init__(
        self,
        ydl_opts: dict[str, Any],
        *,
        info_payload: dict[str, Any],
        output_bytes: bytes = b"FAKE-MUXED-MEDIA-STREAM",
        final_ext: str = "mp4",
    ) -> None:
        self.ydl_opts = ydl_opts
        self._info = info_payload
        self._output_bytes = output_bytes
        self._final_ext = final_ext

    def __enter__(self) -> FakeYoutubeDL:
        return self

    def __exit__(self, *args: object) -> None:
        return

    def extract_info(self, url: str, download: bool = False) -> dict[str, Any]:
        return self._info

    def download(self, url_list: list[str]) -> None:
        outtmpl = str(self.ydl_opts["outtmpl"])
        out_path = Path(outtmpl.replace("%(ext)s", self._final_ext))
        out_path.parent.mkdir(parents=True, exist_ok=True)

        hooks = self.ydl_opts.get("progress_hooks") or []
        half = len(self._output_bytes) // 2
        for hook in hooks:
            hook(
                {
                    "status": "downloading",
                    "downloaded_bytes": half,
                    "total_bytes": len(self._output_bytes),
                    "speed": 512000.0,
                    "eta": 1,
                }
            )
        out_path.write_bytes(self._output_bytes)
        for hook in hooks:
            hook(
                {
                    "status": "finished",
                    "filename": str(out_path),
                    "downloaded_bytes": len(self._output_bytes),
                    "total_bytes": len(self._output_bytes),
                }
            )
        for pp_hook in self.ydl_opts.get("postprocessor_hooks") or []:
            pp_hook({"status": "finished", "info_dict": {"filepath": str(out_path)}})


def test_format_selector_builder() -> None:
    assert build_format_selector(MediaOptions(resolution="best")) == "bestvideo+bestaudio/best"
    assert (
        build_format_selector(MediaOptions(resolution="1080p"))
        == "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best"
    )
    assert (
        build_format_selector(MediaOptions(format_id="137"))
        == "137+bestaudio/best/137"
    )
    assert (
        build_format_selector(MediaOptions(audio_only=True, audio_format="mp3"))
        == "bestaudio/best"
    )
    assert (
        build_format_selector(MediaOptions(audio_only=True, audio_format="m4a"))
        == "bestaudio[ext=m4a]/bestaudio/best"
    )


async def test_ytdlp_metadata_normalization_single_and_playlist() -> None:
    single_payload = {
        "id": "vid123",
        "title": "Open Source Keynote",
        "thumbnail": "https://example.com/thumb.jpg",
        "duration": 340,
        "uploader": "Linux Foundation",
        "formats": [
            {
                "format_id": "137",
                "height": 1080,
                "ext": "mp4",
                "vcodec": "avc1",
                "acodec": "none",
                "filesize": 52_428_800,
                "fps": 60,
            },
            {
                "format_id": "136",
                "height": 720,
                "ext": "mp4",
                "vcodec": "avc1",
                "acodec": "none",
                "filesize": 20_971_520,
                "fps": 30,
            },
            {
                "format_id": "140",
                "ext": "m4a",
                "vcodec": "none",
                "acodec": "mp4a.40.2",
                "abr": 128,
            },
        ],
        "subtitles": {"en": [{}], "es": [{}]},
    }

    engine = YtDlpEngine(ydl_factory=lambda opts: FakeYoutubeDL(opts, info_payload=single_payload))
    meta = await engine.extract_metadata_async("https://example.com/watch?v=vid123")
    assert meta.title == "Open Source Keynote"
    assert meta.is_playlist is False
    assert meta.available_resolutions == ["best", "1080p", "720p"]
    assert meta.subtitle_langs == ["en", "es"]
    assert len(meta.formats) == 3

    playlist_payload = {
        "_type": "playlist",
        "title": "Python Course Playlist",
        "entries": [
            {"id": "ep1", "title": "Episode 1", "webpage_url": "https://example.com/ep1", "duration": 120},
            {"id": "ep2", "title": "Episode 2", "webpage_url": "https://example.com/ep2", "duration": 180},
        ],
    }
    pl_engine = YtDlpEngine(
        ydl_factory=lambda opts: FakeYoutubeDL(opts, info_payload=playlist_payload)
    )
    pl_meta = await pl_engine.extract_metadata_async("https://example.com/playlist?list=1")
    assert pl_meta.is_playlist is True
    assert len(pl_meta.playlist_entries) == 2
    assert pl_meta.playlist_entries[0].title == "Episode 1"


async def test_ytdlp_rejects_drm_protected_streams() -> None:
    drm_payload = {
        "id": "drm99",
        "title": "Protected Movie",
        "drm": "widevine",
    }
    engine = YtDlpEngine(ydl_factory=lambda opts: FakeYoutubeDL(opts, info_payload=drm_payload))
    with pytest.raises(UnsupportedDRMError):
        await engine.extract_metadata_async("https://example.com/drm-video")


async def test_ytdlp_options_and_download_flow(
    repository: DownloadRepository, tmp_path: Path
) -> None:
    payload = {
        "id": "talk1",
        "title": "Async Python Deep Dive",
        "formats": [{"format_id": "22", "height": 720, "ext": "mp4", "vcodec": "avc1", "acodec": "mp4a"}],
    }
    captured_opts: dict[str, Any] = {}

    def factory(opts: dict[str, Any]) -> FakeYoutubeDL:
        captured_opts.update(opts)
        return FakeYoutubeDL(opts, info_payload=payload, final_ext="mkv")

    engine = YtDlpEngine(repository=repository, ydl_factory=factory)
    task = DownloadTask(
        url="https://example.com/watch?v=talk1",
        file_name="Async Python Deep Dive.mkv",
        save_dir=tmp_path,
        engine_type=EngineType.YTDLP,
        media_options=MediaOptions(
            resolution="720p",
            container="mkv",
            embed_subtitles=True,
            subtitle_langs=["en"],
        ),
    )

    await engine.start_download(task)
    await engine.wait_for_completion(task.id)

    assert task.status == DownloadStatus.COMPLETED
    assert captured_opts["merge_output_format"] == "mkv"
    assert captured_opts["writesubtitles"] is True
    assert any(pp["key"] == "FFmpegEmbedSubtitle" for pp in captured_opts["postprocessors"])
    assert "ffmpeg_location" in captured_opts
    assert (tmp_path / "Async Python Deep Dive.mkv").is_file()


def test_ffmpeg_real_audio_video_mux_smoke(tmp_path: Path) -> None:
    """Integration check ensuring installed ffmpeg can generate and mux real video + audio into MKV."""
    from utils.binaries import BinaryManager

    ff_status = BinaryManager().detect_binary("ffmpeg")
    assert ff_status.available and ff_status.path is not None
    ffmpeg_exe = str(ff_status.path)

    video_src = tmp_path / "v.mp4"
    audio_src = tmp_path / "a.m4a"
    merged_out = tmp_path / "merged.mkv"

    v_res = run_command_capture(
        [
            ffmpeg_exe,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=160x120:d=0.3",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(video_src),
        ],
        timeout=15.0,
    )
    assert v_res.returncode == 0 and video_src.is_file()

    a_res = run_command_capture(
        [
            ffmpeg_exe,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=0.3",
            "-c:a",
            "aac",
            str(audio_src),
        ],
        timeout=15.0,
    )
    assert a_res.returncode == 0 and audio_src.is_file()

    m_res = run_command_capture(
        [
            ffmpeg_exe,
            "-y",
            "-i",
            str(video_src),
            "-i",
            str(audio_src),
            "-c",
            "copy",
            str(merged_out),
        ],
        timeout=15.0,
    )
    assert m_res.returncode == 0
    assert merged_out.is_file() and merged_out.stat().st_size > 0
