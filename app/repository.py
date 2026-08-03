from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator

from app.domain import URLRecord, parse_iso_datetime, to_iso, utc_now
from app.errors import ConflictError, GoneError, NotFoundError


class SQLiteURLRepository:
    """Small repository boundary; each operation owns its SQLite connection."""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def initialize(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        migration = Path(__file__).with_name("migrations") / "001_initial.sql"
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(migration.read_text(encoding="utf-8"))

    @staticmethod
    def _to_record(row: sqlite3.Row) -> URLRecord:
        created = parse_iso_datetime(row["created_at"])
        assert created is not None
        return URLRecord(
            short_code=row["short_code"],
            original_url=row["original_url"],
            created_at=created,
            expires_at=parse_iso_datetime(row["expires_at"]),
            is_active=bool(row["is_active"]),
            click_count=int(row["click_count"]),
        )

    def create(
        self,
        record: URLRecord,
        *,
        idempotency_key: str | None,
        request_hash: str,
    ) -> tuple[URLRecord, bool]:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if idempotency_key:
                existing = connection.execute(
                    """
                    SELECT i.request_hash, u.*
                    FROM idempotency_keys i
                    JOIN urls u ON u.short_code = i.short_code
                    WHERE i.idempotency_key = ?
                    """,
                    (idempotency_key,),
                ).fetchone()
                if existing:
                    if existing["request_hash"] != request_hash:
                        raise ConflictError(
                            "Idempotency-Key was already used for a different request",
                            code="idempotency_conflict",
                        )
                    return self._to_record(existing), True
            try:
                connection.execute(
                    """
                    INSERT INTO urls
                        (short_code, original_url, created_at, expires_at, is_active, click_count)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        record.short_code,
                        record.original_url,
                        to_iso(record.created_at),
                        to_iso(record.expires_at) if record.expires_at else None,
                        int(record.is_active),
                        record.click_count,
                    ),
                )
                if idempotency_key:
                    connection.execute(
                        """
                        INSERT INTO idempotency_keys
                            (idempotency_key, request_hash, short_code, created_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (idempotency_key, request_hash, record.short_code, to_iso(utc_now())),
                    )
            except sqlite3.IntegrityError as exc:
                raise ConflictError(
                    "The requested custom alias is already in use",
                    code="alias_conflict",
                ) from exc
        return record, False

    def get(self, short_code: str) -> URLRecord:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM urls WHERE short_code = ?", (short_code,)
            ).fetchone()
        if not row:
            raise NotFoundError()
        return self._to_record(row)

    def disable(self, short_code: str) -> None:
        with self._connection() as connection:
            cursor = connection.execute(
                "UPDATE urls SET is_active = 0 WHERE short_code = ? AND is_active = 1",
                (short_code,),
            )
        if cursor.rowcount == 0:
            record = self.get(short_code)
            if not record.is_active:
                raise GoneError()

    def record_click(self, short_code: str, clicked_at: datetime) -> URLRecord:
        timestamp = to_iso(clicked_at)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """
                UPDATE urls
                SET click_count = click_count + 1
                WHERE short_code = ?
                  AND is_active = 1
                  AND (expires_at IS NULL OR expires_at > ?)
                """,
                (short_code, timestamp),
            )
            if cursor.rowcount == 0:
                row = connection.execute(
                    "SELECT * FROM urls WHERE short_code = ?", (short_code,)
                ).fetchone()
                if not row:
                    raise NotFoundError()
                raise GoneError()
            connection.execute(
                "INSERT INTO click_events (short_code, clicked_at) VALUES (?, ?)",
                (short_code, timestamp),
            )
            row = connection.execute(
                "SELECT * FROM urls WHERE short_code = ?", (short_code,)
            ).fetchone()
            assert row is not None
            return self._to_record(row)

    def analytics(self, short_code: str, *, recent_limit: int = 10) -> tuple[URLRecord, list[str]]:
        record = self.get(short_code)
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT clicked_at FROM click_events
                WHERE short_code = ?
                ORDER BY clicked_at DESC, id DESC
                LIMIT ?
                """,
                (short_code, recent_limit),
            ).fetchall()
        return record, [row["clicked_at"] for row in rows]

    def count_urls(self) -> int:
        with self._connection() as connection:
            row = connection.execute("SELECT COUNT(*) AS count FROM urls").fetchone()
            assert row is not None
            return int(row["count"])
