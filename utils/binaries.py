"""Binary Manager: detect, verify, and update aria2c, yt-dlp, and ffmpeg."""

from __future__ import annotations

import os
import shutil
import stat
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

from utils.paths import get_bundled_bin_dir, get_local_bin_dir
from utils.subprocesses import run_command_capture

MANAGED_BINARIES = ("aria2c", "yt-dlp", "ffmpeg")

YTDLP_RELEASE_URLS = {
    "win32": "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe",
    "linux": "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_linux",
}


@dataclass(slots=True)
class BinaryStatus:
    """Inspection status of an external engine binary or Python module."""

    name: str
    available: bool
    path: Path | None = None
    source: str = "missing"  # bundled | local_bin | venv | system_path | python_module | missing
    version: str | None = None
    message: str = ""


def binary_filename(name: str, *, platform_name: str | None = None) -> str:
    """Return platform executable filename (adds .exe on Windows)."""
    active_platform = platform_name or sys.platform
    if active_platform == "win32" and not name.lower().endswith(".exe"):
        return f"{name}.exe"
    return name


class BinaryManager:
    """Resolves and updates external media/download binaries across platforms."""

    def __init__(
        self,
        *,
        local_bin_dir: Path | None = None,
        bundled_bin_dir: Path | None = None,
        platform_name: str | None = None,
    ) -> None:
        self._platform = platform_name or sys.platform
        self._local_bin_dir = local_bin_dir or get_local_bin_dir(ensure_exists=True)
        self._bundled_bin_dir = (
            bundled_bin_dir if bundled_bin_dir is not None else get_bundled_bin_dir()
        )
        self._cached_statuses: dict[str, BinaryStatus] | None = None

    @property
    def local_bin_dir(self) -> Path:
        self._local_bin_dir.mkdir(parents=True, exist_ok=True)
        return self._local_bin_dir

    def resolve_binary_path(self, name: str) -> tuple[Path | None, str]:
        """Locate binary across bundled bin/, local app bin/, active venv, and PATH."""
        exe_name = binary_filename(name, platform_name=self._platform)

        if self._bundled_bin_dir:
            candidate = self._bundled_bin_dir / exe_name
            if candidate.is_file():
                return candidate, "bundled"

        local_candidate = self.local_bin_dir / exe_name
        if local_candidate.is_file():
            return local_candidate, "local_bin"

        venv_dir = Path(sys.executable).resolve().parent
        venv_candidate = venv_dir / exe_name
        if venv_candidate.is_file():
            return venv_candidate, "venv"

        which_hit = shutil.which(exe_name) or shutil.which(name)
        if which_hit:
            return Path(which_hit).resolve(), "system_path"

        return None, "missing"

    def _query_version(self, name: str, path: Path) -> str | None:
        flag = "-version" if name in ("ffmpeg", "ffprobe") else "--version"
        try:
            proc = run_command_capture(
                [str(path), flag],
                timeout=8.0,
                platform_name=self._platform,
            )
            output = (proc.stdout or proc.stderr or "").strip()
            if output:
                first_line = output.splitlines()[0].strip()
                return first_line[:120]
        except (OSError, ValueError):
            return None
        return None

    def detect_binary(self, name: str) -> BinaryStatus:
        """Inspect availability, location, and version of a single engine."""
        path, source = self.resolve_binary_path(name)
        if path is not None:
            version = self._query_version(name, path)
            return BinaryStatus(
                name=name,
                available=True,
                path=path,
                source=source,
                version=version or "detected",
                message=f"Found via {source}: {path}",
            )

        if name == "yt-dlp":
            try:
                import yt_dlp.version  # type: ignore[import-untyped]

                ver = getattr(yt_dlp.version, "__version__", "installed")
                return BinaryStatus(
                    name=name,
                    available=True,
                    path=None,
                    source="python_module",
                    version=f"yt-dlp {ver} (Python library)",
                    message="Using embedded yt-dlp Python library",
                )
            except ImportError:
                pass

        hint = (
            "Optional (pure-Python HTTP Range engine available as fallback)"
            if name == "aria2c"
            else f"Install {name} on PATH or place in {self.local_bin_dir}"
        )
        return BinaryStatus(
            name=name,
            available=False,
            path=None,
            source="missing",
            version=None,
            message=hint,
        )

    @property
    def cached_statuses(self) -> dict[str, BinaryStatus] | None:
        return dict(self._cached_statuses) if self._cached_statuses is not None else None

    def detect_all(self, *, force_refresh: bool = False) -> dict[str, BinaryStatus]:
        """Detect status of aria2c, yt-dlp, and ffmpeg (cached after first scan unless refreshed)."""
        if self._cached_statuses is not None and not force_refresh:
            return dict(self._cached_statuses)
        result = {name: self.detect_binary(name) for name in MANAGED_BINARIES}
        self._cached_statuses = dict(result)
        return result

    def check_and_update_engines(
        self,
        *,
        allow_network: bool = True,
        progress_callback: Callable[[str], None] | None = None,
    ) -> dict[str, BinaryStatus]:
        """Check engine versions and update/download standalone yt-dlp if requested."""

        def emit(msg: str) -> None:
            if progress_callback is not None:
                progress_callback(msg)

        if not allow_network and self._cached_statuses is not None:
            emit("Engine status verified.")
            return dict(self._cached_statuses)

        emit("Scanning local bin/ and system PATH for engines...")
        statuses = self.detect_all(force_refresh=True)

        if allow_network:
            yt_status = statuses["yt-dlp"]
            if yt_status.source == "local_bin" and yt_status.path is not None:
                emit("Checking for yt-dlp standalone binary updates...")
                try:
                    run_command_capture(
                        [str(yt_status.path), "-U"],
                        timeout=30.0,
                        platform_name=self._platform,
                    )
                except OSError:
                    pass
            elif not yt_status.available:
                platform_key = "win32" if self._platform == "win32" else "linux"
                download_url = YTDLP_RELEASE_URLS.get(platform_key)
                if download_url:
                    emit("Downloading official yt-dlp standalone binary...")
                    target = self.local_bin_dir / binary_filename(
                        "yt-dlp", platform_name=self._platform
                    )
                    self._download_binary(download_url, target)

            statuses = self.detect_all(force_refresh=True)

        emit("Engine check complete.")
        return statuses

    def _download_binary(self, url: str, target_path: Path) -> bool:
        """Download a standalone binary atomically and mark executable on Linux."""
        tmp_path = target_path.with_suffix(target_path.suffix + ".part")
        try:
            with httpx.Client(follow_redirects=True, timeout=30.0) as client:
                with client.stream("GET", url) as resp:
                    resp.raise_for_status()
                    with tmp_path.open("wb") as fh:
                        for chunk in resp.iter_bytes(chunk_size=65536):
                            fh.write(chunk)
            if self._platform != "win32":
                current_mode = os.stat(tmp_path).st_mode
                os.chmod(tmp_path, current_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            tmp_path.replace(target_path)
            return True
        except (httpx.HTTPError, OSError):
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            return False
