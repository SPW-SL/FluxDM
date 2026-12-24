"""Download official static engine binaries (aria2c, ffmpeg, yt-dlp) into ./bin for release packaging."""

from __future__ import annotations

import argparse
import os
import shutil
import stat
import sys
import tempfile
import zipfile
from pathlib import Path

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = PROJECT_ROOT / "bin"

WIN_ARIA2_ZIP = (
    "https://github.com/aria2/aria2/releases/download/release-1.37.0/"
    "aria2-1.37.0-win-64bit-build1.zip"
)
WIN_FFMPEG_ZIP = (
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
    "ffmpeg-master-latest-win64-gpl.zip"
)
WIN_YTDLP_EXE = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
LINUX_YTDLP_BIN = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_linux"


def _download_file(url: str, dest: Path) -> None:
    print(f"[fetch_binaries] Downloading {url} -> {dest.name}")
    with httpx.Client(follow_redirects=True, timeout=120.0) as client:
        with client.stream("GET", url) as resp:
            resp.raise_for_status()
            with dest.open("wb") as fh:
                for chunk in resp.iter_bytes(chunk_size=262144):
                    fh.write(chunk)


def _extract_named_binaries(zip_path: Path, target_names: set[str], out_dir: Path) -> None:
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            base_name = Path(member.filename).name
            if base_name.lower() in {n.lower() for n in target_names}:
                dest = out_dir / base_name
                print(f"[fetch_binaries] Extracting {base_name} ({member.file_size} bytes)")
                with zf.open(member, "r") as src, dest.open("wb") as dst:
                    shutil.copyfileobj(src, dst)


def fetch_windows_binaries(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)

        aria_zip = tmp_dir / "aria2.zip"
        _download_file(WIN_ARIA2_ZIP, aria_zip)
        _extract_named_binaries(aria_zip, {"aria2c.exe"}, out_dir)

        ff_zip = tmp_dir / "ffmpeg.zip"
        _download_file(WIN_FFMPEG_ZIP, ff_zip)
        _extract_named_binaries(ff_zip, {"ffmpeg.exe", "ffprobe.exe"}, out_dir)

    _download_file(WIN_YTDLP_EXE, out_dir / "yt-dlp.exe")

    for expected in ("aria2c.exe", "ffmpeg.exe", "ffprobe.exe", "yt-dlp.exe"):
        path = out_dir / expected
        if not path.is_file() or path.stat().st_size == 0:
            raise RuntimeError(f"Failed to stage required Windows binary: {path}")
        print(f"[fetch_binaries] Ready: {path} ({path.stat().st_size:,} bytes)")


def fetch_linux_binaries(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    yt_dest = out_dir / "yt-dlp"
    _download_file(LINUX_YTDLP_BIN, yt_dest)
    mode = os.stat(yt_dest).st_mode
    os.chmod(yt_dest, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print(f"[fetch_binaries] Ready: {yt_dest} ({yt_dest.stat().st_size:,} bytes)")


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch static engine binaries into ./bin")
    parser.add_argument(
        "--platform",
        choices=("win32", "linux"),
        default="win32" if sys.platform == "win32" else "linux",
    )
    args = parser.parse_args()

    if args.platform == "win32":
        fetch_windows_binaries(BIN_DIR)
    else:
        fetch_linux_binaries(BIN_DIR)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
