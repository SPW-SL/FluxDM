"""Streaming chunked SHA-256 and MD5 checksum verifier (off-UI-thread safe)."""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Callable
from pathlib import Path

SUPPORTED_HASH_ALGORITHMS = ("sha256", "md5")
DEFAULT_HASH_CHUNK_BYTES = 1024 * 1024  # 1 MiB


def compute_file_hash(
    file_path: Path,
    algorithm: str = "sha256",
    *,
    chunk_size: int = DEFAULT_HASH_CHUNK_BYTES,
    cancel_check: Callable[[], bool] | None = None,
    progress_callback: Callable[[int, int], None] | None = None,
) -> str:
    """Compute hex digest of a file using constant-memory streaming reads."""
    algo = algorithm.strip().lower().replace("-", "")
    if algo not in SUPPORTED_HASH_ALGORITHMS:
        raise ValueError(f"Unsupported hash algorithm: {algorithm!r}. Use SHA-256 or MD5.")

    target = Path(file_path)
    if not target.is_file():
        raise FileNotFoundError(f"File not found for checksum verification: {target}")

    total_size = target.stat().st_size
    processed = 0
    hasher = hashlib.new(algo)

    with target.open("rb") as fh:
        while True:
            if cancel_check is not None and cancel_check():
                raise InterruptedError("Checksum calculation canceled.")
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            hasher.update(chunk)
            processed += len(chunk)
            if progress_callback is not None:
                progress_callback(processed, total_size)

    return hasher.hexdigest()


def verify_file_checksum(
    file_path: Path,
    expected_hex: str,
    algorithm: str = "sha256",
    *,
    cancel_check: Callable[[], bool] | None = None,
    progress_callback: Callable[[int, int], None] | None = None,
) -> tuple[bool, str]:
    """Compute file digest and compare it constant-time against expected_hex."""
    actual = compute_file_hash(
        file_path,
        algorithm=algorithm,
        cancel_check=cancel_check,
        progress_callback=progress_callback,
    )
    normalized_expected = expected_hex.strip().lower()
    if normalized_expected.startswith("0x"):
        normalized_expected = normalized_expected[2:]
    matches = hmac.compare_digest(actual.lower(), normalized_expected)
    return matches, actual
