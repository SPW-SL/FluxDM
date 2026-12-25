"""In-app GitHub Releases update checker, SHA-256 verifier, and zero-wizard silent self-installer."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from core.version import (
    GITHUB_LATEST_RELEASE_API,
    GITHUB_RELEASES_URL,
    GITHUB_REPO_URL,
    __version__,
)
from utils.paths import get_cache_dir
from utils.subprocesses import build_subprocess_kwargs, run_command_capture

UPDATER_USER_AGENT = f"FluxDM-Updater/{__version__} (+{GITHUB_REPO_URL})"


class UpdateError(RuntimeError):
    """Raised when checking, downloading, verifying, or applying an update fails."""


@dataclass(slots=True)
class ReleaseAsset:
    """Single downloadable asset attached to a GitHub Release."""

    name: str
    download_url: str
    size_bytes: int = 0


@dataclass(slots=True)
class UpdateCheckResult:
    """Normalized comparison between running FluxDM version and latest GitHub Release."""

    current_version: str
    latest_version: str
    tag_name: str
    update_available: bool
    html_url: str
    published_at: str = ""
    release_notes: str = ""
    assets: list[ReleaseAsset] = field(default_factory=list)
    matched_asset: ReleaseAsset | None = None
    sha256_asset: ReleaseAsset | None = None
    install_mode: str = "python_source"


def parse_semver(version_str: str) -> tuple[int, int, int]:
    """Parse 'v2.2.0' or '2.1.0-rc1' into a comparable (major, minor, patch) tuple."""
    cleaned = (version_str or "").strip().lstrip("vV")
    core_part = cleaned.split("-", 1)[0].split("+", 1)[0]
    nums = [int(p) if p.isdigit() else 0 for p in core_part.split(".")]
    while len(nums) < 3:
        nums.append(0)
    return (nums[0], nums[1], nums[2])


def is_newer_version(candidate: str, current: str = __version__) -> bool:
    """Return True strictly when candidate semver exceeds current semver."""
    return parse_semver(candidate) > parse_semver(current)


def detect_install_mode(
    *,
    platform_name: str | None = None,
    frozen: bool | None = None,
    executable_path: Path | None = None,
    env: dict[str, str] | None = None,
) -> str:
    """Detect how FluxDM is installed so updates can be applied silently in-place."""
    plat = platform_name or sys.platform
    is_frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    exe = Path(executable_path or sys.executable).resolve()
    environ = os.environ if env is None else env

    if plat == "win32" and is_frozen:
        exe_dir = exe.parent
        if (exe_dir / "unins000.exe").is_file() or (exe_dir / "_internal").is_dir():
            return "win_installer"
        return "win_portable_exe"

    if plat.startswith("linux"):
        if environ.get("APPIMAGE"):
            return "linux_appimage"
        if is_frozen:
            return "linux_tarball"

    project_root = Path(__file__).resolve().parent.parent
    if (project_root / ".git").is_dir():
        return "git_source"
    return "python_source"


def select_asset_for_mode(
    assets: list[ReleaseAsset],
    install_mode: str,
    *,
    platform_name: str | None = None,
) -> ReleaseAsset | None:
    """Choose the best release binary matching the user's OS and install mode."""
    plat = platform_name or sys.platform

    def _find(pred: Callable[[str], bool]) -> ReleaseAsset | None:
        for asset in assets:
            if pred(asset.name.lower()):
                return asset
        return None

    if install_mode == "win_portable_exe":
        return _find(lambda n: n.endswith("-win64-portable.exe")) or _find(
            lambda n: "setup" in n and n.endswith(".exe")
        )

    if install_mode == "win_installer" or plat == "win32":
        return _find(lambda n: "setup" in n and n.endswith(".exe")) or _find(
            lambda n: n.endswith("-win64-portable.exe")
        )

    if install_mode == "linux_tarball":
        return _find(lambda n: "linux" in n and n.endswith(".tar.gz")) or _find(
            lambda n: n.endswith(".appimage")
        )

    # linux_appimage or Linux source checkout
    return _find(lambda n: n.endswith(".appimage")) or _find(
        lambda n: "linux" in n and n.endswith(".tar.gz")
    )


def parse_sha256sums(text: str) -> dict[str, str]:
    """Parse standard 'sha256sum' output lines ('<64-hex>  <filename>') into a filename map."""
    mapping: dict[str, str] = {}
    for line in (text or "").splitlines():
        cleaned = line.strip()
        if not cleaned:
            continue
        match = re.match(r"^([a-fA-F0-9]{64})\s+\*?(.+)$", cleaned)
        if match:
            digest = match.group(1).lower()
            fname = Path(match.group(2).strip()).name
            mapping[fname] = digest
    return mapping


def _fallback_release_from_redirect(
    client: httpx.Client,
    *,
    current_version: str,
    install_mode: str,
    platform_name: str,
) -> UpdateCheckResult:
    """Fallback tag discovery via github.com/releases/latest redirect if REST API is rate-limited."""
    resp = client.get(f"{GITHUB_RELEASES_URL}/latest")
    resp.raise_for_status()
    final_url = str(resp.url)
    match = re.search(r"/releases/tag/(v?\d+\.\d+\.\d+[^\s/?#]*)", final_url)
    if not match:
        raise UpdateError("Could not determine latest version from GitHub Releases.")

    tag_name = match.group(1)
    latest_ver = tag_name.lstrip("vV")
    dl_base = f"{GITHUB_REPO_URL}/releases/download/{tag_name}"
    synthesized = [
        ReleaseAsset(f"FluxDM-Setup-{tag_name}-win64.exe", f"{dl_base}/FluxDM-Setup-{tag_name}-win64.exe"),
        ReleaseAsset(f"FluxDM-{tag_name}-win64-portable.exe", f"{dl_base}/FluxDM-{tag_name}-win64-portable.exe"),
        ReleaseAsset(f"FluxDM-{tag_name}-linux-x86_64.AppImage", f"{dl_base}/FluxDM-{tag_name}-linux-x86_64.AppImage"),
        ReleaseAsset(f"FluxDM-{tag_name}-linux-x86_64.tar.gz", f"{dl_base}/FluxDM-{tag_name}-linux-x86_64.tar.gz"),
        ReleaseAsset("SHA256SUMS.txt", f"{dl_base}/SHA256SUMS.txt"),
    ]
    matched = select_asset_for_mode(synthesized, install_mode, platform_name=platform_name)
    sha_asset = synthesized[-1]
    return UpdateCheckResult(
        current_version=current_version,
        latest_version=latest_ver,
        tag_name=tag_name,
        update_available=is_newer_version(latest_ver, current_version),
        html_url=final_url,
        release_notes=f"FluxDM {tag_name} is available on GitHub Releases.",
        assets=synthesized,
        matched_asset=matched,
        sha256_asset=sha_asset,
        install_mode=install_mode,
    )


def check_for_updates(
    *,
    current_version: str = __version__,
    api_url: str = GITHUB_LATEST_RELEASE_API,
    platform_name: str | None = None,
    install_mode: str | None = None,
    timeout: float = 12.0,
) -> UpdateCheckResult:
    """Query GitHub Releases for the latest FluxDM version and select the platform updater asset."""
    plat = platform_name or sys.platform
    mode = install_mode or detect_install_mode(platform_name=plat)

    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": UPDATER_USER_AGENT,
    }
    try:
        with httpx.Client(follow_redirects=True, timeout=timeout, headers=headers) as client:
            resp = client.get(api_url)
            if resp.status_code == 403 and api_url == GITHUB_LATEST_RELEASE_API:
                return _fallback_release_from_redirect(
                    client,
                    current_version=current_version,
                    install_mode=mode,
                    platform_name=plat,
                )
            resp.raise_for_status()
            payload = resp.json()
    except UpdateError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise UpdateError(f"Unable to reach GitHub Releases: {exc}") from exc

    tag_name = str(payload.get("tag_name") or "").strip()
    if not tag_name:
        raise UpdateError("GitHub Releases API returned an empty tag_name.")
    latest_ver = tag_name.lstrip("vV")

    assets: list[ReleaseAsset] = []
    sha_asset: ReleaseAsset | None = None
    for raw_asset in payload.get("assets") or []:
        if not isinstance(raw_asset, dict):
            continue
        name = str(raw_asset.get("name") or "").strip()
        dl_url = str(raw_asset.get("browser_download_url") or "").strip()
        size = int(raw_asset.get("size") or 0)
        if not name or not dl_url:
            continue
        asset_obj = ReleaseAsset(name=name, download_url=dl_url, size_bytes=max(0, size))
        assets.append(asset_obj)
        if name.upper() == "SHA256SUMS.TXT":
            sha_asset = asset_obj

    matched = select_asset_for_mode(assets, mode, platform_name=plat)
    return UpdateCheckResult(
        current_version=current_version,
        latest_version=latest_ver,
        tag_name=tag_name,
        update_available=is_newer_version(latest_ver, current_version),
        html_url=str(payload.get("html_url") or GITHUB_RELEASES_URL),
        published_at=str(payload.get("published_at") or ""),
        release_notes=str(payload.get("body") or "").strip(),
        assets=assets,
        matched_asset=matched,
        sha256_asset=sha_asset,
        install_mode=mode,
    )


def download_and_verify_update(
    check_result: UpdateCheckResult,
    *,
    dest_dir: Path | None = None,
    progress_callback: Callable[[int, int], None] | None = None,
    status_callback: Callable[[str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    timeout: float = 120.0,
) -> Path:
    """Download the matched update package into cache/updates and verify its SHA-256 checksum."""
    asset = check_result.matched_asset
    if asset is None:
        raise UpdateError("No compatible update binary was found for this platform.")

    updates_dir = dest_dir or (get_cache_dir(ensure_exists=True) / "updates")
    updates_dir.mkdir(parents=True, exist_ok=True)
    final_path = updates_dir / asset.name
    part_path = updates_dir / f"{asset.name}.part"

    def _emit_status(msg: str) -> None:
        if status_callback is not None:
            status_callback(msg)

    expected_sha256: str | None = None
    headers = {"User-Agent": UPDATER_USER_AGENT}

    with httpx.Client(follow_redirects=True, timeout=timeout, headers=headers) as client:
        if check_result.sha256_asset is not None:
            _emit_status("Fetching release SHA-256 checksums...")
            try:
                sha_resp = client.get(check_result.sha256_asset.download_url)
                if sha_resp.status_code < 400:
                    sums = parse_sha256sums(sha_resp.text)
                    expected_sha256 = sums.get(asset.name)
            except httpx.HTTPError:
                expected_sha256 = None

        _emit_status(f"Downloading {asset.name}...")
        hasher = hashlib.sha256()
        downloaded = 0

        try:
            with client.stream("GET", asset.download_url) as resp:
                resp.raise_for_status()
                total = int(resp.headers.get("content-length") or asset.size_bytes or 0)
                with part_path.open("wb") as fh:
                    for chunk in resp.iter_bytes(chunk_size=131072):
                        if cancel_check is not None and cancel_check():
                            raise InterruptedError("Update download canceled by user.")
                        if not chunk:
                            continue
                        fh.write(chunk)
                        hasher.update(chunk)
                        downloaded += len(chunk)
                        if progress_callback is not None:
                            progress_callback(downloaded, total)
        except Exception:
            part_path.unlink(missing_ok=True)
            raise

    computed_sha256 = hasher.hexdigest().lower()
    if expected_sha256 and not hmac.compare_digest(computed_sha256, expected_sha256.lower()):
        part_path.unlink(missing_ok=True)
        raise UpdateError(
            f"SHA-256 verification failed for {asset.name} "
            f"(expected {expected_sha256[:12]}..., got {computed_sha256[:12]}...)."
        )

    if os.name != "nt" and asset.name.lower().endswith(".appimage"):
        mode = os.stat(part_path).st_mode
        os.chmod(part_path, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    part_path.replace(final_path)
    _emit_status("Update verified and ready to install.")
    return final_path


def apply_in_place_update(
    downloaded_package: Path,
    *,
    install_mode: str | None = None,
    executable_path: Path | None = None,
) -> tuple[bool, str]:
    """Apply the verified update automatically without showing a manual Setup wizard.

    Returns (should_quit_app, user_message).
    """
    mode = install_mode or detect_install_mode()
    exe = Path(executable_path or sys.executable).resolve()
    pkg = Path(downloaded_package).resolve()

    if not pkg.is_file():
        raise UpdateError(f"Downloaded update file does not exist: {pkg}")

    popen_kwargs = build_subprocess_kwargs(new_process_group=True)

    # 1. Windows Installed App: silent unattended Inno Setup upgrade + automatic relaunch
    if mode == "win_installer":
        install_dir = exe.parent
        script_path = pkg.parent / "apply_fluxdm_update.cmd"
        script_body = (
            "@echo off\r\n"
            "ping 127.0.0.1 -n 3 > nul\r\n"
            f'"{pkg}" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS /DIR="{install_dir}"\r\n'
            f'start "" "{exe}"\r\n'
        )
        script_path.write_text(script_body, encoding="utf-8")
        subprocess.Popen(
            ["cmd.exe", "/c", str(script_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **popen_kwargs,
        )
        return True, "Applying silent update and restarting FluxDM..."

    # 2. Windows Single-File Portable .exe: swap binary after process exits + relaunch
    if mode == "win_portable_exe":
        script_path = pkg.parent / "apply_fluxdm_portable.cmd"
        script_body = (
            "@echo off\r\n"
            "ping 127.0.0.1 -n 3 > nul\r\n"
            f'move /Y "{pkg}" "{exe}" > nul\r\n'
            f'start "" "{exe}"\r\n'
        )
        script_path.write_text(script_body, encoding="utf-8")
        subprocess.Popen(
            ["cmd.exe", "/c", str(script_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **popen_kwargs,
        )
        return True, "Replacing portable executable and restarting FluxDM..."

    # 3. Linux AppImage: atomic in-place replacement + relaunch
    if mode == "linux_appimage":
        appimage_target = Path(os.environ["APPIMAGE"]).resolve()
        current_mode = os.stat(pkg).st_mode
        os.chmod(pkg, current_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        shutil.copy2(pkg, appimage_target.with_suffix(".AppImage.new"))
        new_tmp = appimage_target.with_suffix(".AppImage.new")
        os.chmod(new_tmp, current_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        new_tmp.replace(appimage_target)
        subprocess.Popen(
            [str(appimage_target)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **popen_kwargs,
        )
        return True, "AppImage updated in-place. Restarting FluxDM..."

    # 4. Linux Tarball Install: extract over install folder after exit + relaunch
    if mode == "linux_tarball" and pkg.name.endswith(".tar.gz"):
        install_dir = exe.parent
        script_path = pkg.parent / "apply_fluxdm_linux.sh"
        script_body = (
            "#!/usr/bin/env bash\n"
            "sleep 1.5\n"
            "TMP_EXTRACT=\"$(mktemp -d)\"\n"
            f"tar -xzf '{pkg}' -C \"${{TMP_EXTRACT}}\"\n"
            "if [[ -d \"${TMP_EXTRACT}/FluxDM-linux-x86_64/FluxDM\" ]]; then\n"
            f"  cp -a \"${{TMP_EXTRACT}}/FluxDM-linux-x86_64/FluxDM/.\" '{install_dir}/'\n"
            "fi\n"
            "rm -rf \"${TMP_EXTRACT}\"\n"
            f"exec '{exe}' >/dev/null 2>&1 &\n"
        )
        script_path.write_text(script_body, encoding="utf-8")
        os.chmod(script_path, 0o755)
        subprocess.Popen(
            ["/bin/bash", str(script_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **popen_kwargs,
        )
        return True, "Extracting update and restarting FluxDM..."

    # 5. Git checkout mode: fast-forward pull directly from origin
    if mode == "git_source":
        repo_root = Path(__file__).resolve().parent.parent
        proc = run_command_capture(["git", "-C", str(repo_root), "pull", "--ff-only"], timeout=25.0)
        if proc.returncode == 0:
            return False, f"Git repository updated cleanly ({proc.stdout.strip() or 'up to date'}). Restart FluxDM to load changes."

    return False, f"Update package verified and saved to:\n{pkg}"
