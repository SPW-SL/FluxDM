"""Secure local Netscape cookies.txt storage for user-authenticated yt-dlp media sessions."""

from __future__ import annotations

import os
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.models import AppSettings
from utils.paths import get_config_dir

NETSCAPE_HEADER = (
    "# Netscape HTTP Cookie File\n"
    "# Managed locally by FluxDM for user-authenticated non-DRM media downloads.\n\n"
)


@dataclass(slots=True)
class NetscapeCookie:
    """Single parsed/normalized Netscape HTTP cookie record."""

    domain: str
    include_subdomains: bool
    path: str
    secure: bool
    expires: int
    name: str
    value: str

    def to_netscape_line(self) -> str:
        inc = "TRUE" if self.include_subdomains else "FALSE"
        sec = "TRUE" if self.secure else "FALSE"
        return f"{self.domain}\t{inc}\t{self.path}\t{sec}\t{self.expires}\t{self.name}\t{self.value}"


def _clean_field(raw: Any) -> str:
    return str(raw or "").replace("\t", "").replace("\r", "").replace("\n", "").strip()


def get_managed_cookie_file() -> Path:
    """Return path to FluxDM's local user-only Netscape cookies.txt file."""
    return get_config_dir(ensure_exists=True) / "extension_cookies.txt"


def _restrict_permissions(file_path: Path) -> None:
    if os.name != "nt" and file_path.exists():
        try:
            os.chmod(file_path, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass


def read_netscape_cookies(file_path: Path) -> list[NetscapeCookie]:
    """Read valid non-comment Netscape cookie entries from disk."""
    if not file_path.is_file():
        return []
    cookies: list[NetscapeCookie] = []
    try:
        text = file_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_") :]
        elif line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != 7:
            continue
        domain, inc_str, path, sec_str, exp_str, name, value = parts
        if not domain or not name:
            continue
        try:
            expires = max(0, int(float(exp_str)))
        except ValueError:
            expires = 0
        cookies.append(
            NetscapeCookie(
                domain=domain,
                include_subdomains=inc_str.upper() == "TRUE" or domain.startswith("."),
                path=path or "/",
                secure=sec_str.upper() == "TRUE",
                expires=expires,
                name=name,
                value=value,
            )
        )
    return cookies


def save_extension_cookies(
    raw_cookies: list[dict[str, Any]],
    *,
    target_file: Path | None = None,
) -> int:
    """Merge browser extension cookies into FluxDM's local Netscape cookie store."""
    cookie_path = target_file or get_managed_cookie_file()
    cookie_path.parent.mkdir(parents=True, exist_ok=True)

    now_ts = int(time.time())
    merged: dict[tuple[str, str, str], NetscapeCookie] = {}

    for existing in read_netscape_cookies(cookie_path):
        if existing.expires == 0 or existing.expires > now_ts:
            merged[(existing.domain.lower(), existing.path, existing.name)] = existing

    added_or_updated = 0
    for item in raw_cookies:
        if not isinstance(item, dict):
            continue
        domain = _clean_field(item.get("domain"))
        name = _clean_field(item.get("name"))
        value = _clean_field(item.get("value"))
        if not domain or not name:
            continue

        host_only = bool(item.get("hostOnly", False))
        if not host_only and not domain.startswith("."):
            domain = f".{domain}"
        include_subdomains = domain.startswith(".")
        path = _clean_field(item.get("path")) or "/"
        secure = bool(item.get("secure", False))

        exp_raw = item.get("expirationDate")
        if isinstance(exp_raw, int | float) and exp_raw > 0:
            expires = int(exp_raw)
        else:
            # Session cookie: valid for 24 hours so yt-dlp accepts it
            expires = now_ts + 86400

        record = NetscapeCookie(
            domain=domain,
            include_subdomains=include_subdomains,
            path=path,
            secure=secure,
            expires=expires,
            name=name,
            value=value,
        )
        merged[(domain.lower(), path, name)] = record
        added_or_updated += 1

    tmp_path = cookie_path.with_suffix(".txt.tmp")
    body = NETSCAPE_HEADER + "\n".join(c.to_netscape_line() for c in merged.values()) + "\n"
    tmp_path.write_text(body, encoding="utf-8")
    _restrict_permissions(tmp_path)
    tmp_path.replace(cookie_path)
    _restrict_permissions(cookie_path)
    return added_or_updated


def clear_managed_cookies(target_file: Path | None = None) -> None:
    """Remove locally synced extension cookies."""
    cookie_path = target_file or get_managed_cookie_file()
    cookie_path.unlink(missing_ok=True)


def cookie_store_summary(settings: AppSettings, *, managed_file: Path | None = None) -> str:
    """Return a concise status description of active media cookie configuration."""
    ext_file = managed_file or get_managed_cookie_file()
    ext_cookies = read_netscape_cookies(ext_file)
    domains = sorted({c.domain.lstrip(".") for c in ext_cookies})
    domain_preview = ", ".join(domains[:4]) + ("..." if len(domains) > 4 else "")

    if settings.cookie_source == "none":
        return "Disabled (no cookies sent to yt-dlp)"

    if settings.cookie_source == "browser":
        return f"Reading directly from {settings.cookie_browser.capitalize()} profile"

    if settings.cookie_source == "file":
        custom = Path(settings.cookie_file_path) if settings.cookie_file_path.strip() else None
        if custom and custom.is_file():
            cnt = len(read_netscape_cookies(custom))
            return f"Using cookies.txt ({cnt} cookies): {custom.name}"
        return "Custom cookies.txt file not found"

    # auto mode
    custom = Path(settings.cookie_file_path) if settings.cookie_file_path.strip() else None
    if custom and custom.is_file():
        cnt = len(read_netscape_cookies(custom))
        return f"Auto · Custom cookies.txt ({cnt} cookies)"
    if ext_cookies:
        return f"Auto · {len(ext_cookies)} cookies synced from Browser Extension ({domain_preview})"
    return "Auto · Waiting for Browser Extension cookie sync (or import cookies.txt)"


def resolve_ytdlp_cookie_options(
    settings: AppSettings | None,
    *,
    managed_file: Path | None = None,
) -> dict[str, Any]:
    """Produce yt-dlp cookiefile / cookiesfrombrowser options from AppSettings."""
    if settings is None or settings.cookie_source == "none":
        return {}

    ext_file = managed_file or get_managed_cookie_file()
    custom = Path(settings.cookie_file_path) if settings.cookie_file_path.strip() else None

    if settings.cookie_source == "browser":
        return {"cookiesfrombrowser": (settings.cookie_browser,)}

    if settings.cookie_source == "file":
        if custom and custom.is_file():
            return {"cookiefile": str(custom)}
        if ext_file.is_file() and read_netscape_cookies(ext_file):
            return {"cookiefile": str(ext_file)}
        return {}

    # "auto": prefer explicit cookie_file_path, then synced extension cookies
    if custom and custom.is_file() and read_netscape_cookies(custom):
        return {"cookiefile": str(custom)}
    if ext_file.is_file() and read_netscape_cookies(ext_file):
        return {"cookiefile": str(ext_file)}
    return {}
