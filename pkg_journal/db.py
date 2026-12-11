"""SQLite storage for pkg-journal."""

from __future__ import annotations

import contextlib
import os
import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "1"


def default_data_dir() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / "pkg-journal"


def default_db_path() -> Path:
    override = os.environ.get("PKG_JOURNAL_DB", "").strip()
    if override:
        return Path(override).expanduser()
    return default_data_dir() / "journal.db"


def default_spool_path() -> Path:
    override = os.environ.get("PKG_JOURNAL_SPOOL", "").strip()
    if override:
        return Path(override).expanduser()
    runtime = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    if runtime and Path(runtime).is_dir():
        return Path(runtime) / "pkg-journal.spool"
    return Path(f"/tmp/pkg-journal-{os.getuid()}.spool")


class JournalDB:
    """Thin, concurrency-safe SQLite wrapper for package usage tracking."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else default_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=5.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=5000")
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        now = int(time.time())
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS package_usage (
                    package TEXT PRIMARY KEY,
                    first_seen INTEGER NOT NULL,
                    last_seen INTEGER NOT NULL,
                    run_count INTEGER NOT NULL DEFAULT 1,
                    last_binary TEXT NOT NULL DEFAULT '',
                    last_source TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS pinned (
                    package TEXT PRIMARY KEY,
                    reason TEXT NOT NULL DEFAULT '',
                    pinned_at INTEGER NOT NULL
                );
                """
            )
            conn.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version', ?)",
                (SCHEMA_VERSION,),
            )
            conn.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES('tracking_since', ?)",
                (str(now),),
            )

    def tracking_since(self) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM meta WHERE key = 'tracking_since'"
            ).fetchone()
            return int(row["value"]) if row else int(time.time())

    def record_usage_batch(
        self, events: list[tuple[str, str, str, int, bool]]
    ) -> int:
        """Record a batch of (package, binary, source, ts, increment_count) events."""
        if not events:
            return 0
        with self._connect() as conn:
            for package, binary, source, ts, increment in events:
                if not package:
                    continue
                inc = 1 if increment else 0
                conn.execute(
                    """
                    INSERT INTO package_usage (
                        package, first_seen, last_seen, run_count, last_binary, last_source
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(package) DO UPDATE SET
                        first_seen = MIN(first_seen, excluded.first_seen),
                        last_seen = MAX(last_seen, excluded.last_seen),
                        run_count = package_usage.run_count + ?,
                        last_binary = CASE
                            WHEN excluded.last_seen >= package_usage.last_seen AND excluded.last_binary != ''
                            THEN excluded.last_binary
                            ELSE package_usage.last_binary
                        END,
                        last_source = CASE
                            WHEN excluded.last_seen >= package_usage.last_seen AND excluded.last_source != ''
                            THEN excluded.last_source
                            ELSE package_usage.last_source
                        END
                    """,
                    (package, ts, ts, max(1, inc), binary[:256], source[:32], inc),
                )
        return len(events)

    def record_usage(
        self,
        package: str,
        binary: str = "",
        source: str = "manual",
        ts: int | None = None,
        increment: bool = True,
    ) -> None:
        self.record_usage_batch(
            [(package, binary, source, int(ts or time.time()), increment)]
        )

    def all_usage(self) -> dict[str, dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM package_usage").fetchall()
            return {row["package"]: dict(row) for row in rows}

    def all_pinned(self) -> dict[str, dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM pinned").fetchall()
            return {row["package"]: dict(row) for row in rows}

    def pin(self, package: str, reason: str = "") -> None:
        now = int(time.time())
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO pinned (package, reason, pinned_at)
                VALUES (?, ?, ?)
                ON CONFLICT(package) DO UPDATE SET
                    reason = excluded.reason,
                    pinned_at = excluded.pinned_at
                """,
                (package, reason.strip()[:200], now),
            )

    def unpin(self, package: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM pinned WHERE package = ?", (package,))
            return cur.rowcount > 0

    def is_pinned(self, package: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM pinned WHERE package = ?", (package,)
            ).fetchone()
            return row is not None
