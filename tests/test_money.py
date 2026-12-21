from __future__ import annotations

import pytest

from shopbot.money import (
    MoneyError,
    delivery_cost,
    discounted_price,
    format_rub,
    line_amounts,
    parse_rub_to_kopecks,
)


@pytest.mark.parametrize(
    ("price", "discount", "expected"),
    [(100, 0, 100), (100, 10, 90), (19990, 15, 16992), (1, 50, 1), (0, 50, 0)],
)
def test_discounted_price(price, discount, expected):
    assert discounted_price(price, discount) == expected


def test_discounted_price_rejects_bad_values():
    with pytest.raises(MoneyError):
        discounted_price(-1, 0)
    with pytest.raises(MoneyError):
        discounted_price(100, 101)


def test_line_amounts():
    assert line_amounts(19990, 15, 2) == (39980, 5996, 33984)


@pytest.mark.parametrize(
    ("kopecks", "expected"),
    [
        (0, "0 ₽"),
        (100, "1 ₽"),
        (123456, "1 234,56 ₽"),
        (7999000, "79 990 ₽"),
        (-10050, "-100,50 ₽"),
    ],
)
def test_format_rub(kopecks, expected):
    assert format_rub(kopecks) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("19990", 1999000),
        ("19990,50", 1999050),
        ("1 999,99 ₽", 199999),
        ("0", 0),
    ],
)
def test_parse_rub_to_kopecks(raw, expected):
    assert parse_rub_to_kopecks(raw) == expected


@pytest.mark.parametrize("raw", ["", "abc", "-5", "1.2.3", "10000001"])
def test_parse_rub_to_kopecks_rejects(raw):
    with pytest.raises(MoneyError):
        parse_rub_to_kopecks(raw)


def test_delivery_cost():
    prices = {"cdek": 40000, "post": 30000}
    assert delivery_cost("cdek", 10_000, prices) == 40000
    assert delivery_cost("cdek", 50_000, prices, free_from_kopecks=50_000) == 0
    assert delivery_cost("cdek", 49_999, prices, free_from_kopecks=50_000) == 40000
    with pytest.raises(MoneyError):
        delivery_cost("courier", 10_000, prices)
