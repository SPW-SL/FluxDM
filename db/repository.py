"""Thread-safe SQLite repository for download tasks, segments, categories, and settings."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from core.categorizer import DEFAULT_CATEGORY_RULES, normalize_extension
from core.models import (
    AppSettings,
    CategoryRule,
    DownloadStatus,
    DownloadTask,
    EngineType,
    MediaOptions,
    SegmentInfo,
    utc_now_iso,
)
from db.schema import apply_schema
from utils.paths import get_db_path, get_default_downloads_dir


class DownloadRepository:
    """SQLite storage layer persisting tasks, segment progress, categories, and settings."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._db_path = Path(db_path) if db_path is not None else get_db_path()
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._settings_cache: AppSettings | None = None
        self.initialize()

    @property
    def db_path(self) -> Path:
        return self._db_path

    def _ensure_connection(self) -> sqlite3.Connection:
        if self._conn is None:
            conn = sqlite3.connect(
                str(self._db_path),
                timeout=30.0,
                check_same_thread=False,
            )
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.execute("PRAGMA temp_store=MEMORY;")
            conn.execute("PRAGMA cache_size=-8000;")
            self._conn = conn
        return self._conn

    def close(self) -> None:
        """Close the persistent SQLite connection cleanly."""
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except sqlite3.Error:
                    pass
                self._conn = None

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._ensure_connection()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def initialize(self) -> None:
        """Apply schema migrations and seed default categories & settings."""
        with self._connect() as conn:
            apply_schema(conn)

            existing_cats = conn.execute("SELECT COUNT(*) AS cnt FROM categories;").fetchone()
            if existing_cats and int(existing_cats["cnt"]) == 0:
                for idx, rule in enumerate(DEFAULT_CATEGORY_RULES):
                    conn.execute(
                        """
                        INSERT INTO categories(name, subfolder_name, extensions_json, sort_order)
                        VALUES (?, ?, ?, ?);
                        """,
                        (
                            rule.name,
                            rule.subfolder_name,
                            json.dumps(rule.extensions),
                            idx,
                        ),
                    )

            existing_settings = conn.execute("SELECT COUNT(*) AS cnt FROM settings;").fetchone()
            if existing_settings and int(existing_settings["cnt"]) == 0:
                defaults = AppSettings(
                    default_download_dir=str(get_default_downloads_dir(ensure_exists=True))
                )
                for key, value in defaults.to_dict().items():
                    conn.execute(
                        "INSERT INTO settings(key, value_json) VALUES (?, ?);",
                        (key, json.dumps(value)),
                    )

    # ------------------------------------------------------------------
    # Downloads CRUD & Crash Recovery
    # ------------------------------------------------------------------

    def upsert_download(self, task: DownloadTask) -> None:
        """Insert or update a download task and its optional segments."""
        task.updated_at = utc_now_iso()
        media_json = json.dumps(task.media_options.to_dict()) if task.media_options else None

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO downloads (
                    id, url, final_url, file_name, save_dir, category, engine_type, status,
                    total_bytes, downloaded_bytes, connections, speed_limit_kbps, accept_ranges,
                    etag, last_modified, aria2_gid, media_options_json, checksum_sha256,
                    error_message, created_at, updated_at, completed_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?
                )
                ON CONFLICT(id) DO UPDATE SET
                    url=excluded.url,
                    final_url=excluded.final_url,
                    file_name=excluded.file_name,
                    save_dir=excluded.save_dir,
                    category=excluded.category,
                    engine_type=excluded.engine_type,
                    status=excluded.status,
                    total_bytes=excluded.total_bytes,
                    downloaded_bytes=excluded.downloaded_bytes,
                    connections=excluded.connections,
                    speed_limit_kbps=excluded.speed_limit_kbps,
                    accept_ranges=excluded.accept_ranges,
                    etag=excluded.etag,
                    last_modified=excluded.last_modified,
                    aria2_gid=excluded.aria2_gid,
                    media_options_json=excluded.media_options_json,
                    checksum_sha256=excluded.checksum_sha256,
                    error_message=excluded.error_message,
                    updated_at=excluded.updated_at,
                    completed_at=excluded.completed_at;
                """,
                (
                    task.id,
                    task.url,
                    task.final_url or task.url,
                    task.file_name,
                    str(task.save_dir),
                    task.category,
                    task.engine_type.value,
                    task.status.value,
                    int(task.total_bytes),
                    int(task.downloaded_bytes),
                    int(task.connections),
                    int(task.speed_limit_kbps),
                    1 if task.accept_ranges else 0,
                    task.etag,
                    task.last_modified,
                    task.aria2_gid,
                    media_json,
                    task.checksum_sha256,
                    task.error_message,
                    task.created_at,
                    task.updated_at,
                    task.completed_at,
                ),
            )
            if task.segments:
                self._write_segments(conn, task.id, task.segments)

    def get_download(self, task_id: str) -> DownloadTask | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM downloads WHERE id = ?;", (task_id,)).fetchone()
            if row is None:
                return None
            segments = self._read_segments(conn, task_id)
            return self._row_to_task(row, segments)

    def list_downloads(
        self,
        *,
        status: DownloadStatus | None = None,
        category: str | None = None,
    ) -> list[DownloadTask]:
        clauses: list[str] = []
        params: list[Any] = []
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        if category is not None:
            clauses.append("category = ?")
            params.append(category)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        query = f"SELECT * FROM downloads {where_sql} ORDER BY created_at DESC;"

        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
            tasks: list[DownloadTask] = []
            for row in rows:
                segs = self._read_segments(conn, str(row["id"]))
                tasks.append(self._row_to_task(row, segs))
            return tasks

    def update_progress(
        self,
        task_id: str,
        *,
        downloaded_bytes: int | None = None,
        total_bytes: int | None = None,
        status: DownloadStatus | None = None,
        error_message: str | None = None,
        aria2_gid: str | None = None,
        checksum_sha256: str | None = None,
        file_name: str | None = None,
    ) -> None:
        updates: list[str] = ["updated_at = ?"]
        now = utc_now_iso()
        params: list[Any] = [now]

        if downloaded_bytes is not None:
            updates.append("downloaded_bytes = ?")
            params.append(int(downloaded_bytes))
        if total_bytes is not None:
            updates.append("total_bytes = ?")
            params.append(int(total_bytes))
        if status is not None:
            updates.append("status = ?")
            params.append(status.value)
            if status == DownloadStatus.COMPLETED:
                updates.append("completed_at = ?")
                params.append(now)
        if error_message is not None:
            updates.append("error_message = ?")
            params.append(error_message)
        if aria2_gid is not None:
            updates.append("aria2_gid = ?")
            params.append(aria2_gid)
        if checksum_sha256 is not None:
            updates.append("checksum_sha256 = ?")
            params.append(checksum_sha256)
        if file_name is not None:
            updates.append("file_name = ?")
            params.append(file_name)

        params.append(task_id)
        sql = f"UPDATE downloads SET {', '.join(updates)} WHERE id = ?;"
        with self._connect() as conn:
            conn.execute(sql, params)

    def delete_download(self, task_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM downloads WHERE id = ?;", (task_id,))

    def recover_interrupted_downloads(self) -> list[str]:
        """Transition tasks left in 'downloading' state after crash/close to 'paused'."""
        now = utc_now_iso()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id FROM downloads WHERE status = ?;",
                (DownloadStatus.DOWNLOADING.value,),
            ).fetchall()
            recovered_ids = [str(r["id"]) for r in rows]
            if recovered_ids:
                conn.execute(
                    """
                    UPDATE downloads
                    SET status = ?, updated_at = ?
                    WHERE status = ?;
                    """,
                    (
                        DownloadStatus.PAUSED.value,
                        now,
                        DownloadStatus.DOWNLOADING.value,
                    ),
                )
                conn.execute(
                    """
                    UPDATE download_segments
                    SET status = 'paused'
                    WHERE status = 'downloading';
                    """
                )
            return recovered_ids

    # ------------------------------------------------------------------
    # Segments CRUD
    # ------------------------------------------------------------------

    def save_segments(self, download_id: str, segments: list[SegmentInfo]) -> None:
        with self._connect() as conn:
            self._write_segments(conn, download_id, segments)

    def get_segments(self, download_id: str) -> list[SegmentInfo]:
        with self._connect() as conn:
            return self._read_segments(conn, download_id)

    def update_segment_progress(
        self,
        download_id: str,
        segment_index: int,
        downloaded_bytes: int,
        status: str = "downloading",
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE download_segments
                SET downloaded_bytes = ?, status = ?
                WHERE download_id = ? AND segment_index = ?;
                """,
                (int(downloaded_bytes), status, download_id, int(segment_index)),
            )

    @staticmethod
    def _write_segments(
        conn: sqlite3.Connection,
        download_id: str,
        segments: list[SegmentInfo],
    ) -> None:
        conn.execute("DELETE FROM download_segments WHERE download_id = ?;", (download_id,))
        conn.executemany(
            """
            INSERT INTO download_segments(
                download_id, segment_index, start_byte, end_byte, downloaded_bytes, status
            ) VALUES (?, ?, ?, ?, ?, ?);
            """,
            [
                (
                    download_id,
                    int(seg.segment_index),
                    int(seg.start_byte),
                    int(seg.end_byte),
                    int(seg.downloaded_bytes),
                    seg.status,
                )
                for seg in segments
            ],
        )

    @staticmethod
    def _read_segments(conn: sqlite3.Connection, download_id: str) -> list[SegmentInfo]:
        rows = conn.execute(
            """
            SELECT segment_index, start_byte, end_byte, downloaded_bytes, status
            FROM download_segments
            WHERE download_id = ?
            ORDER BY segment_index ASC;
            """,
            (download_id,),
        ).fetchall()
        return [
            SegmentInfo(
                segment_index=int(r["segment_index"]),
                start_byte=int(r["start_byte"]),
                end_byte=int(r["end_byte"]),
                downloaded_bytes=int(r["downloaded_bytes"]),
                status=str(r["status"]),
            )
            for r in rows
        ]

    @staticmethod
    def _row_to_task(row: sqlite3.Row, segments: list[SegmentInfo]) -> DownloadTask:
        media_raw = row["media_options_json"]
        media_opts = MediaOptions.from_dict(json.loads(media_raw)) if media_raw else None
        return DownloadTask(
            id=str(row["id"]),
            url=str(row["url"]),
            final_url=str(row["final_url"]),
            file_name=str(row["file_name"]),
            save_dir=Path(str(row["save_dir"])),
            category=str(row["category"]),
            engine_type=EngineType(str(row["engine_type"])),
            status=DownloadStatus(str(row["status"])),
            total_bytes=int(row["total_bytes"]),
            downloaded_bytes=int(row["downloaded_bytes"]),
            connections=int(row["connections"]),
            speed_limit_kbps=int(row["speed_limit_kbps"]),
            accept_ranges=bool(row["accept_ranges"]),
            etag=row["etag"],
            last_modified=row["last_modified"],
            aria2_gid=row["aria2_gid"],
            media_options=media_opts,
            checksum_sha256=row["checksum_sha256"],
            error_message=row["error_message"],
            segments=segments,
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            completed_at=row["completed_at"],
        )

    # ------------------------------------------------------------------
    # Categories CRUD
    # ------------------------------------------------------------------

    def get_categories(self) -> list[CategoryRule]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT name, subfolder_name, extensions_json FROM categories ORDER BY sort_order ASC;"
            ).fetchall()
            return [
                CategoryRule(
                    name=str(r["name"]),
                    subfolder_name=str(r["subfolder_name"]),
                    extensions=[normalize_extension(e) for e in json.loads(r["extensions_json"]) if e.strip()],
                )
                for r in rows
            ]

    def save_category(self, rule: CategoryRule, *, sort_order: int = 0) -> None:
        normalized_exts = [normalize_extension(e) for e in rule.extensions if e.strip()]
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT sort_order FROM categories WHERE name = ?;", (rule.name,)
            ).fetchone()
            order = int(existing["sort_order"]) if existing is not None else sort_order
            conn.execute(
                """
                INSERT INTO categories(name, subfolder_name, extensions_json, sort_order)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    subfolder_name=excluded.subfolder_name,
                    extensions_json=excluded.extensions_json,
                    sort_order=excluded.sort_order;
                """,
                (rule.name, rule.subfolder_name, json.dumps(normalized_exts), order),
            )

    # ------------------------------------------------------------------
    # Settings CRUD
    # ------------------------------------------------------------------

    def get_settings(self) -> AppSettings:
        with self._lock:
            if self._settings_cache is not None:
                return AppSettings.from_dict(self._settings_cache.to_dict())
            with self._connect() as conn:
                rows = conn.execute("SELECT key, value_json FROM settings;").fetchall()
                raw: dict[str, Any] = {str(r["key"]): json.loads(r["value_json"]) for r in rows}
                settings = AppSettings.from_dict(raw)
                if not settings.default_download_dir:
                    settings.default_download_dir = str(
                        get_default_downloads_dir(ensure_exists=True)
                    )
                self._settings_cache = AppSettings.from_dict(settings.to_dict())
                return settings

    def save_settings(self, settings: AppSettings) -> None:
        with self._lock:
            with self._connect() as conn:
                for key, value in settings.to_dict().items():
                    conn.execute(
                        """
                        INSERT INTO settings(key, value_json)
                        VALUES (?, ?)
                        ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json;
                        """,
                        (key, json.dumps(value)),
                    )
            self._settings_cache = AppSettings.from_dict(settings.to_dict())
