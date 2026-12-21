from __future__ import annotations

from shopbot.db import _postgres_sql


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
