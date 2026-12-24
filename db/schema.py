"""SQLite database schema definitions and migrations for downloads.db."""

from __future__ import annotations

import sqlite3

SCHEMA_VERSION = 1

DDL_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS schema_meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS downloads (
        id TEXT PRIMARY KEY,
        url TEXT NOT NULL,
        final_url TEXT NOT NULL,
        file_name TEXT NOT NULL,
        save_dir TEXT NOT NULL,
        category TEXT NOT NULL DEFAULT 'Other',
        engine_type TEXT NOT NULL DEFAULT 'aria2',
        status TEXT NOT NULL DEFAULT 'queued',
        total_bytes INTEGER NOT NULL DEFAULT 0,
        downloaded_bytes INTEGER NOT NULL DEFAULT 0,
        connections INTEGER NOT NULL DEFAULT 8,
        speed_limit_kbps INTEGER NOT NULL DEFAULT 0,
        accept_ranges INTEGER NOT NULL DEFAULT 0,
        etag TEXT,
        last_modified TEXT,
        aria2_gid TEXT,
        media_options_json TEXT,
        checksum_sha256 TEXT,
        error_message TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        completed_at TEXT
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_downloads_status ON downloads(status);
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_downloads_category ON downloads(category);
    """,
    """
    CREATE TABLE IF NOT EXISTS download_segments (
        download_id TEXT NOT NULL,
        segment_index INTEGER NOT NULL,
        start_byte INTEGER NOT NULL,
        end_byte INTEGER NOT NULL,
        downloaded_bytes INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'pending',
        PRIMARY KEY (download_id, segment_index),
        FOREIGN KEY (download_id) REFERENCES downloads(id) ON DELETE CASCADE
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS categories (
        name TEXT PRIMARY KEY,
        subfolder_name TEXT NOT NULL,
        extensions_json TEXT NOT NULL,
        sort_order INTEGER NOT NULL DEFAULT 0
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value_json TEXT NOT NULL
    );
    """,
)


def apply_schema(conn: sqlite3.Connection) -> None:
    """Configure WAL pragmas and apply all idempotent DDL statements."""
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    for ddl in DDL_STATEMENTS:
        conn.execute(ddl)
    conn.execute(
        "INSERT OR REPLACE INTO schema_meta(key, value) VALUES ('version', ?);",
        (str(SCHEMA_VERSION),),
    )
    conn.commit()
