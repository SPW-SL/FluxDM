"""Pure-Python BitTorrent (.torrent bencode) and Magnet URI parser & encoder."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse


class BencodeError(ValueError):
    """Raised when a .torrent payload is not valid bencoded data."""


@dataclass(slots=True)
class TorrentFileEntry:
    """Single file entry inside a single-file or multi-file .torrent."""

    relative_path: str
    size_bytes: int


@dataclass(slots=True)
class TorrentMetadata:
    """Normalized metadata extracted from a .torrent file or magnet:? URI."""

    name: str
    info_hash: str = ""
    total_bytes: int = 0
    is_magnet: bool = False
    is_multi_file: bool = False
    files: list[TorrentFileEntry] = field(default_factory=list)
    trackers: list[str] = field(default_factory=list)
    source_path: str | None = None

    @property
    def file_count(self) -> int:
        return len(self.files) if self.files else 1


def is_magnet_uri(text: str) -> bool:
    """Return True if text is a valid BitTorrent magnet:? URI."""
    cleaned = (text or "").strip()
    if not cleaned.lower().startswith("magnet:?"):
        return False
    parsed = urlparse(cleaned)
    params = parse_qs(parsed.query)
    xt_values = [v.lower() for v in params.get("xt", [])]
    return any(v.startswith(("urn:btih:", "urn:btmh:")) for v in xt_values)


def is_torrent_file_path(text: str | Path) -> bool:
    """Return True if text/path refers to an existing local .torrent file (or file:// URI)."""
    raw = str(text).strip()
    if not raw:
        return False
    if raw.lower().startswith("file://"):
        parsed = urlparse(raw)
        raw_path = unquote(parsed.path)
        if len(raw_path) >= 3 and raw_path[0] == "/" and raw_path[2] == ":":
            raw_path = raw_path[1:]
        candidate = Path(raw_path)
        return candidate.suffix.lower() == ".torrent" and candidate.is_file()
    if raw.lower().startswith(("http://", "https://", "magnet:")):
        return False
    candidate = Path(raw)
    return candidate.suffix.lower() == ".torrent" and candidate.is_file()


def resolve_local_torrent_path(text: str | Path) -> Path:
    """Convert a local path or file:// URI into a resolved Path."""
    raw = str(text).strip()
    if raw.lower().startswith("file://"):
        parsed = urlparse(raw)
        raw_path = unquote(parsed.path)
        if len(raw_path) >= 3 and raw_path[0] == "/" and raw_path[2] == ":":
            raw_path = raw_path[1:]
        return Path(raw_path).resolve()
    return Path(raw).expanduser().resolve()


def parse_magnet_uri(uri: str) -> TorrentMetadata:
    """Extract info-hash, display name, exact length, and trackers from a magnet URI."""
    cleaned = uri.strip()
    if not is_magnet_uri(cleaned):
        raise ValueError(f"Invalid magnet URI: {uri!r}")

    parsed = urlparse(cleaned)
    params = parse_qs(parsed.query)

    info_hash = ""
    for xt in params.get("xt", []):
        lower = xt.lower()
        if lower.startswith("urn:btih:"):
            info_hash = xt[9:].strip().lower()
            break
        if lower.startswith("urn:btmh:"):
            info_hash = xt[9:].strip().lower()
            break

    dn_list = params.get("dn", [])
    raw_name = unquote(dn_list[0]).strip() if dn_list else ""
    fallback_name = f"torrent-{info_hash[:12]}" if info_hash else "magnet-download"
    name = raw_name or fallback_name

    total_bytes = 0
    xl_list = params.get("xl", [])
    if xl_list and xl_list[0].isdigit():
        total_bytes = int(xl_list[0])

    trackers = [unquote(tr).strip() for tr in params.get("tr", []) if tr.strip()]
    return TorrentMetadata(
        name=name,
        info_hash=info_hash,
        total_bytes=total_bytes,
        is_magnet=True,
        is_multi_file=False,
        files=[],
        trackers=trackers,
    )


def bencode_encode(value: Any) -> bytes:
    """Encode Python ints, bytes, strings, lists, and dicts into BitTorrent bencode format."""
    if isinstance(value, bool):
        return b"i1e" if value else b"i0e"
    if isinstance(value, int):
        return f"i{value}e".encode("ascii")
    if isinstance(value, bytes):
        return f"{len(value)}:".encode("ascii") + value
    if isinstance(value, str):
        raw = value.encode("utf-8")
        return f"{len(raw)}:".encode("ascii") + raw
    if isinstance(value, list | tuple):
        return b"l" + b"".join(bencode_encode(item) for item in value) + b"e"
    if isinstance(value, dict):
        items: list[tuple[bytes, Any]] = []
        for k, v in value.items():
            key_bytes = k if isinstance(k, bytes) else str(k).encode("utf-8")
            items.append((key_bytes, v))
        items.sort(key=lambda pair: pair[0])
        out = bytearray(b"d")
        for key_bytes, val in items:
            out.extend(bencode_encode(key_bytes))
            out.extend(bencode_encode(val))
        out.append(ord("e"))
        return bytes(out)
    raise TypeError(f"Unsupported type for bencode: {type(value)!r}")


def _bencode_decode_at(
    data: bytes,
    idx: int,
    *,
    capture_info_span: list[tuple[int, int]] | None = None,
) -> tuple[Any, int]:
    if idx >= len(data):
        raise BencodeError("Unexpected end of bencoded data")

    token = data[idx : idx + 1]
    if token == b"i":
        end = data.find(b"e", idx + 1)
        if end == -1:
            raise BencodeError("Unterminated integer in bencoded data")
        num_bytes = data[idx + 1 : end]
        try:
            return int(num_bytes.decode("ascii")), end + 1
        except ValueError as exc:
            raise BencodeError("Malformed integer in bencoded data") from exc

    if token == b"l":
        idx += 1
        arr: list[Any] = []
        while idx < len(data) and data[idx : idx + 1] != b"e":
            val, idx = _bencode_decode_at(data, idx, capture_info_span=None)
            arr.append(val)
        if idx >= len(data):
            raise BencodeError("Unterminated list in bencoded data")
        return arr, idx + 1

    if token == b"d":
        idx += 1
        mapping: dict[bytes, Any] = {}
        while idx < len(data) and data[idx : idx + 1] != b"e":
            key, idx = _bencode_decode_at(data, idx, capture_info_span=None)
            if not isinstance(key, bytes):
                raise BencodeError("Dictionary key in bencoded data must be byte string")
            val_start = idx
            val, idx = _bencode_decode_at(data, idx, capture_info_span=None)
            val_end = idx
            if key == b"info" and capture_info_span is not None and not capture_info_span:
                capture_info_span.append((val_start, val_end))
            mapping[key] = val
        if idx >= len(data):
            raise BencodeError("Unterminated dict in bencoded data")
        return mapping, idx + 1

    if b"0" <= token <= b"9":
        colon = data.find(b":", idx)
        if colon == -1:
            raise BencodeError("Missing colon in bencoded byte string")
        try:
            length = int(data[idx:colon].decode("ascii"))
        except ValueError as exc:
            raise BencodeError("Invalid byte-string length in bencoded data") from exc
        if length < 0 or colon + 1 + length > len(data):
            raise BencodeError("Byte-string length exceeds bencoded buffer")
        start = colon + 1
        return data[start : start + length], start + length

    raise BencodeError(f"Invalid bencode token at offset {idx}: {token!r}")


def _decode_str(raw: Any, fallback: str = "") -> str:
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="replace").strip() or fallback
    if isinstance(raw, str):
        return raw.strip() or fallback
    return fallback


def parse_torrent_bytes(data: bytes, *, source_path: str | None = None) -> TorrentMetadata:
    """Parse raw .torrent bytes, compute exact SHA-1 info_hash, and list payload files."""
    if not data:
        raise BencodeError("Empty .torrent file")

    info_spans: list[tuple[int, int]] = []
    root, _ = _bencode_decode_at(data, 0, capture_info_span=info_spans)
    if not isinstance(root, dict):
        raise BencodeError("Top-level .torrent structure must be a dictionary")

    info = root.get(b"info")
    if not isinstance(info, dict):
        raise BencodeError("Missing 'info' dictionary in .torrent file")

    if info_spans:
        s_idx, e_idx = info_spans[0]
        raw_info_bytes = data[s_idx:e_idx]
    else:
        raw_info_bytes = bencode_encode(info)
    info_hash = hashlib.sha1(raw_info_bytes).hexdigest()

    name = _decode_str(info.get(b"name.utf-8") or info.get(b"name"), fallback=f"torrent-{info_hash[:10]}")

    files: list[TorrentFileEntry] = []
    total_bytes = 0
    is_multi_file = False

    raw_files = info.get(b"files")
    if isinstance(raw_files, list) and raw_files:
        is_multi_file = True
        for entry in raw_files:
            if not isinstance(entry, dict):
                continue
            f_len = int(entry.get(b"length", 0) or 0)
            path_parts_raw = entry.get(b"path.utf-8") or entry.get(b"path") or []
            parts = [
                _decode_str(p)
                for p in (path_parts_raw if isinstance(path_parts_raw, list) else [])
                if _decode_str(p)
            ]
            rel_path = "/".join(parts) if parts else name
            files.append(TorrentFileEntry(relative_path=rel_path, size_bytes=max(0, f_len)))
            total_bytes += max(0, f_len)
    else:
        single_len = max(0, int(info.get(b"length", 0) or 0))
        total_bytes = single_len
        files.append(TorrentFileEntry(relative_path=name, size_bytes=single_len))

    trackers: list[str] = []
    announce = _decode_str(root.get(b"announce"))
    if announce:
        trackers.append(announce)

    announce_list = root.get(b"announce-list")
    if isinstance(announce_list, list):
        for tier in announce_list:
            tier_items = tier if isinstance(tier, list) else [tier]
            for tr in tier_items:
                tr_str = _decode_str(tr)
                if tr_str and tr_str not in trackers:
                    trackers.append(tr_str)

    return TorrentMetadata(
        name=name,
        info_hash=info_hash,
        total_bytes=total_bytes,
        is_magnet=False,
        is_multi_file=is_multi_file,
        files=files,
        trackers=trackers,
        source_path=source_path,
    )


def parse_torrent_file(path: str | Path) -> TorrentMetadata:
    """Read and parse a local .torrent file from disk."""
    resolved = resolve_local_torrent_path(path)
    data = resolved.read_bytes()
    return parse_torrent_bytes(data, source_path=str(resolved))
