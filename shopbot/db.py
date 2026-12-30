from __future__ import annotations

import logging
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from typing import Any, Callable, Iterator

try:
    import psycopg as _psycopg
    from psycopg.rows import dict_row as _dict_row
except ImportError:  # SQLite-режим может работать и без установленного psycopg
    _psycopg = None  # type: ignore[assignment]
    _dict_row = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

SCHEMA_PATH = Path(__file__).with_name("schema.sql")
POSTGRES_SCHEMA_PATH = Path(__file__).with_name("schema_postgres.sql")

MIGRATION_COLUMNS: dict[str, tuple[tuple[str, str], ...]] = {
    "products": (
        ("colors_note", "TEXT NOT NULL DEFAULT ''"),
        ("option_kind", "TEXT NOT NULL DEFAULT ''"),
        ("option_choices", "TEXT NOT NULL DEFAULT '[]'"),
        ("option_prices", "TEXT NOT NULL DEFAULT '{}'"),
        ("photo_paths", "TEXT NOT NULL DEFAULT '[]'"),
        ("delivery_size", "TEXT NOT NULL DEFAULT ''"),
    ),
    "cart_items": (
        ("selected_option", "TEXT NOT NULL DEFAULT ''"),
    ),
    "order_items": (
        ("selected_option", "TEXT NOT NULL DEFAULT ''"),
    ),
    "orders": (
        ("birthday", "TEXT NOT NULL DEFAULT ''"),
        ("payer_full_name", "TEXT NOT NULL DEFAULT ''"),
        ("payer_matches_recipient", "INTEGER NOT NULL DEFAULT 0"),
    ),
}

if _psycopg is not None:
    DATABASE_ERRORS: tuple[type[BaseException], ...] = (sqlite3.Error, _psycopg.Error)
    INTEGRITY_ERRORS: tuple[type[BaseException], ...] = (
        sqlite3.IntegrityError,
        _psycopg.IntegrityError,
    )
else:
    DATABASE_ERRORS = (sqlite3.Error,)
    INTEGRITY_ERRORS = (sqlite3.IntegrityError,)


def _postgres_sql(sql: str) -> str:
    """Replace positional `?` placeholders outside SQL string literals with `%s`."""
    if "?" not in sql:
        return sql
    out: list[str] = []
    in_quote = False
    i = 0
    while i < len(sql):
        ch = sql[i]
        if in_quote:
            out.append(ch)
            if ch == "'":
                if i + 1 < len(sql) and sql[i + 1] == "'":
                    out.append("'")
                    i += 1
                else:
                    in_quote = False
        elif ch == "'":
            in_quote = True
            out.append(ch)
        elif ch == "?":
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


class Database:
    def __init__(self, path: str | Path, *, database_url: str | None = None) -> None:
        self.path = Path(path)
        self._lock = RLock()
        self._database_url = (database_url or "").strip()
        self._tx_depth = 0
        self.is_postgres = bool(self._database_url)
        if self.is_postgres:
            if _psycopg is None:
                raise RuntimeError(
                    "DATABASE_URL задан, но psycopg не установлен. "
                    "Установите зависимости: pip install -r requirements.txt"
                )
            self.conn: Any = self._connect_postgres()
            return

        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(self.path.parent, 0o700)
            except OSError:
                pass
        self.conn = sqlite3.connect(
            str(self.path),
            timeout=10,
            isolation_level=None,
            check_same_thread=False,
        )
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA busy_timeout = 10000")
        if str(self.path) != ":memory:":
            self.conn.execute("PRAGMA journal_mode = WAL")
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass

    def _connect_postgres(self) -> Any:
        return _psycopg.connect(
            self._database_url,
            autocommit=True,
            row_factory=_dict_row,
            connect_timeout=10,
        )

    def _connection_broken(self) -> bool:
        return bool(
            getattr(self.conn, "closed", False)
            or getattr(self.conn, "broken", False)
        )

    def _reconnect_postgres(self) -> None:
        old_conn = getattr(self, "conn", None)
        if old_conn is not None and not getattr(old_conn, "closed", False):
            try:
                old_conn.close()
            except Exception:
                pass
        self.conn = self._connect_postgres()

    def _ensure_connection(self) -> None:
        if self.is_postgres and self._connection_broken():
            logger.warning("PostgreSQL connection is closed; reconnecting")
            self._reconnect_postgres()

    def _run_postgres(self, operation: Callable[[Any], Any]) -> Any:
        if self._tx_depth:
            return operation(self.conn)
        self._ensure_connection()
        try:
            return operation(self.conn)
        except _psycopg.OperationalError:
            logger.warning("PostgreSQL connection lost; reconnecting")
            self._reconnect_postgres()
            return operation(self.conn)

    def _rollback_postgres(self) -> None:
        try:
            if self._connection_broken():
                logger.warning("PostgreSQL connection is closed during rollback; reconnecting")
                self._reconnect_postgres()
            else:
                self.conn.execute("ROLLBACK")
        except Exception:
            logger.warning("PostgreSQL rollback failed; reconnecting")
            try:
                self._reconnect_postgres()
            except Exception:
                logger.exception("PostgreSQL reconnect after rollback failure failed")

    def initialize(self) -> None:
        schema_path = POSTGRES_SCHEMA_PATH if self.is_postgres else SCHEMA_PATH
        schema = schema_path.read_text(encoding="utf-8")
        with self._lock:
            if self.is_postgres:
                with self.transaction():
                    self.conn.execute(schema)
                    self._migrate_columns()
                    self._backfill_delivery_sizes()
            else:
                self.conn.executescript(schema)
                with self.transaction():
                    self._migrate_columns()
                    self._backfill_delivery_sizes()

    def _migrate_columns(self) -> None:
        for table, columns in MIGRATION_COLUMNS.items():
            if self.is_postgres:
                rows = self.conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = %s",
                    (table,),
                ).fetchall()
                existing = {row["column_name"] for row in rows}
            else:
                rows = self.conn.execute(f"PRAGMA table_info({table})").fetchall()
                existing = {row[1] for row in rows}
            if not existing:
                continue
            for name, definition in columns:
                if name not in existing:
                    self.conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN {name} {definition}"
                    )

    def _backfill_delivery_sizes(self) -> None:
        self.conn.execute(
            """
            UPDATE products
            SET delivery_size = CASE
                WHEN category_id IN (
                    SELECT id FROM categories WHERE title = 'Пылесосы'
                ) THEN 'large'
                WHEN category_id IN (
                    SELECT id FROM categories
                    WHERE title IN (
                        'Аксессуары', 'Защитные стёкла', 'Чехлы',
                        'Зарядные устройства', 'Умные часы'
                    )
                ) THEN 'small'
                WHEN category_id IN (
                    SELECT id FROM categories WHERE title = 'Наушники'
                ) AND (
                    LOWER(title) LIKE '%max%' OR LOWER(title) LIKE '%полноразмер%'
                ) THEN 'medium'
                WHEN category_id IN (
                    SELECT id FROM categories WHERE title = 'Наушники'
                ) THEN 'small'
                ELSE 'medium'
            END
            WHERE delivery_size = ''
            """
        )

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        with self._lock:
            if self.is_postgres:
                self._ensure_connection()
                try:
                    self.conn.execute("BEGIN")
                except _psycopg.OperationalError:
                    logger.warning("PostgreSQL connection lost before transaction; reconnecting")
                    self._reconnect_postgres()
                    self.conn.execute("BEGIN")
                self._tx_depth += 1
                try:
                    yield self.conn
                except BaseException:
                    self._tx_depth -= 1
                    self._rollback_postgres()
                    raise
                else:
                    self._tx_depth -= 1
                    try:
                        self.conn.execute("COMMIT")
                    except Exception:
                        logger.warning("PostgreSQL commit failed; reconnecting")
                        try:
                            self._reconnect_postgres()
                        except Exception:
                            logger.exception("PostgreSQL reconnect after commit failure failed")
                        raise
                return

            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
            except BaseException:
                self.conn.rollback()
                raise
            else:
                self.conn.commit()

    def _execute(self, sql: str, params: tuple[Any, ...] | dict[str, Any] = ()) -> Any:
        if self.is_postgres:
            return self._run_postgres(
                lambda conn: conn.execute(_postgres_sql(sql), params)
            )
        return self.conn.execute(sql, params)

    def execute(
        self, sql: str, params: tuple[Any, ...] | dict[str, Any] = ()
    ) -> Any:
        with self._lock:
            return self._execute(sql, params)

    def executemany(self, sql: str, params: list[tuple[Any, ...]]) -> Any:
        with self._lock:
            if self.is_postgres:
                def operation(conn: Any) -> Any:
                    cur = conn.cursor()
                    cur.executemany(_postgres_sql(sql), params)
                    return cur

                return self._run_postgres(operation)
            return self.conn.executemany(sql, params)

    def fetchone(
        self, sql: str, params: tuple[Any, ...] | dict[str, Any] = ()
    ) -> Any | None:
        with self._lock:
            if self.is_postgres:
                return self._run_postgres(
                    lambda conn: conn.execute(_postgres_sql(sql), params).fetchone()
                )
            return self._execute(sql, params).fetchone()

    def fetchall(
        self, sql: str, params: tuple[Any, ...] | dict[str, Any] = ()
    ) -> list[Any]:
        with self._lock:
            if self.is_postgres:
                return list(
                    self._run_postgres(
                        lambda conn: conn.execute(_postgres_sql(sql), params).fetchall()
                    )
                )
            return list(self._execute(sql, params).fetchall())

    def scalar(self, sql: str, params: tuple[Any, ...] | dict[str, Any] = ()) -> Any:
        row = self.fetchone(sql, params)
        if row is None:
            return None
        if isinstance(row, dict):
            return next(iter(row.values()))
        return row[0]

    def close(self) -> None:
        with self._lock:
            self.conn.close()
