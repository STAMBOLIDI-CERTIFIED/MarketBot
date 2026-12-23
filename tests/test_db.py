from __future__ import annotations

import sqlite3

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
