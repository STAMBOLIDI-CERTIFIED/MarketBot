from __future__ import annotations

import sqlite3

import pytest

from shopbot import db as db_module
from shopbot.db import Database, _postgres_sql


def test_postgres_placeholders_do_not_touch_string_literals():
    sql = (
        "SELECT * FROM t "
        "WHERE a = ? AND b = '?' AND c = 'it''?''?' AND d = ?"
    )
    assert _postgres_sql(sql) == (
        "SELECT * FROM t "
        "WHERE a = %s AND b = '?' AND c = 'it''?''?' AND d = %s"
    )


def test_postgres_sql_without_placeholders_is_unchanged():
    sql = "SELECT 1 FROM t WHERE name = 'plain'"
    assert _postgres_sql(sql) == sql


def test_delivery_size_migration_backfills_existing_products(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL UNIQUE,
            sort_order INTEGER NOT NULL DEFAULT 0,
            is_active INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1
        );
        INSERT INTO categories(title, sort_order, is_active)
        VALUES ('Пылесосы', 10, 1), ('Аксессуары', 20, 1), ('Наушники', 30, 1);
        INSERT INTO products(category_id, title, is_active)
        VALUES
            (1, 'Пылесос Dyson', 1),
            (2, 'Кабель Type-C', 1),
            (3, 'AirPods 5', 1),
            (3, 'Наушники AirPods Max', 1);
        """
    )
    conn.commit()
    conn.close()

    db = Database(path)
    db.initialize()
    rows = db.fetchall(
        "SELECT title, delivery_size FROM products ORDER BY id"
    )
    db.close()

    assert [(row["title"], row["delivery_size"]) for row in rows] == [
        ("Пылесос Dyson", "large"),
        ("Кабель Type-C", "small"),
        ("AirPods 5", "small"),
        ("Наушники AirPods Max", "medium"),
    ]


class FakePgCursor:
    def __init__(self, *, row=None, rows=None) -> None:
        self.row = row
        self.rows = list(rows or [])

    def fetchone(self):
        return self.row

    def fetchall(self):
        return list(self.rows)


class FakePgConnection:
    def __init__(
        self,
        *,
        closed: bool = False,
        row=None,
        rows=None,
        fail_operational: bool = False,
    ) -> None:
        self.closed = closed
        self.broken = False
        self.row = row
        self.rows = rows
        self.fail_operational = fail_operational
        self.statements: list[str] = []

    def execute(self, sql, params=()):
        self.statements.append(sql)
        if self.fail_operational:
            self.closed = True
            raise db_module._psycopg.OperationalError("the connection is closed")
        return FakePgCursor(row=self.row, rows=self.rows)

    def close(self):
        self.closed = True


@pytest.mark.skipif(db_module._psycopg is None, reason="psycopg is not installed")
def test_postgres_reconnects_when_query_fails_with_closed_connection(monkeypatch):
    first = FakePgConnection(fail_operational=True)
    second = FakePgConnection(row={"id": 7})
    connections = [first, second]

    def fake_connect(*args, **kwargs):
        return connections.pop(0)

    monkeypatch.setattr(db_module._psycopg, "connect", fake_connect)
    db = Database(":memory:", database_url="postgresql://user:pass@localhost/shop")
    try:
        assert db.fetchone("SELECT ?", (7,)) == {"id": 7}
        assert db.conn is second
        assert second.statements == ["SELECT %s"]
    finally:
        db.close()


@pytest.mark.skipif(db_module._psycopg is None, reason="psycopg is not installed")
def test_postgres_replaces_closed_connection_before_query(monkeypatch):
    stale = FakePgConnection(closed=True)
    fresh = FakePgConnection(rows=[{"id": 1}, {"id": 2}])
    connections = [stale, fresh]

    def fake_connect(*args, **kwargs):
        return connections.pop(0)

    monkeypatch.setattr(db_module._psycopg, "connect", fake_connect)
    db = Database(":memory:", database_url="postgresql://user:pass@localhost/shop")
    try:
        assert db.fetchall("SELECT * FROM t") == [{"id": 1}, {"id": 2}]
        assert db.conn is fresh
        assert stale.statements == []
        assert fresh.statements == ["SELECT * FROM t"]
    finally:
        db.close()


@pytest.mark.skipif(db_module._psycopg is None, reason="psycopg is not installed")
def test_postgres_transaction_reconnects_before_begin(monkeypatch):
    stale = FakePgConnection(closed=True)
    fresh = FakePgConnection(row={"id": 1})
    connections = [stale, fresh]

    def fake_connect(*args, **kwargs):
        return connections.pop(0)

    monkeypatch.setattr(db_module._psycopg, "connect", fake_connect)
    db = Database(":memory:", database_url="postgresql://user:pass@localhost/shop")
    try:
        with db.transaction():
            assert db.fetchone("SELECT 1") == {"id": 1}
        assert db.conn is fresh
        assert fresh.statements == ["BEGIN", "SELECT 1", "COMMIT"]
        assert stale.statements == []
    finally:
        db.close()


@pytest.mark.skipif(db_module._psycopg is None, reason="psycopg is not installed")
def test_postgres_does_not_retry_inside_failed_transaction(monkeypatch):
    first = FakePgConnection()
    replacement = FakePgConnection(row={"id": 9})
    connections = [first, replacement]

    def fake_connect(*args, **kwargs):
        return connections.pop(0)

    monkeypatch.setattr(db_module._psycopg, "connect", fake_connect)
    db = Database(":memory:", database_url="postgresql://user:pass@localhost/shop")
    try:
        with pytest.raises(db_module._psycopg.OperationalError):
            with db.transaction():
                first.fail_operational = True
                db.fetchone("SELECT 1")
        assert db.conn is replacement
        assert replacement.statements == []
        assert db.fetchone("SELECT 2") == {"id": 9}
    finally:
        db.close()


def test_orders_payer_columns_migration():
    db = Database(":memory:")
    db.conn.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY)")
    db._migrate_columns()
    columns = {
        row["name"]: row for row in db.fetchall("PRAGMA table_info(orders)")
    }
    db.close()

    assert "payer_full_name" in columns
    assert "payer_matches_recipient" in columns
    assert columns["payer_full_name"]["dflt_value"] == "''"
    assert columns["payer_matches_recipient"]["dflt_value"] == "0"
