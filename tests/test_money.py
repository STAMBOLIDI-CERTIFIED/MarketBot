from __future__ import annotations

import pytest

from shopbot.money import (
    MoneyError,
    additional_delivery_cost,
    delivery_cost,
    delivery_total_cost,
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
    prices = {"small": 30_000, "medium": 50_000, "large": 100_000}
    assert delivery_cost("small", 10_000, prices) == 30_000
    assert delivery_cost("medium", 10_000, prices) == 50_000
    assert delivery_cost("large", 10_000, prices) == 100_000
    assert delivery_cost("large", 50_000, prices, free_from_kopecks=50_000) == 0
    assert delivery_cost("large", 49_999, prices, free_from_kopecks=50_000) == 100_000
    with pytest.raises(MoneyError):
        delivery_cost("unknown", 10_000, prices)


def test_additional_delivery_cost_rounds_half_up_to_100_rubles():
    assert additional_delivery_cost(30_000) == 20_000
    assert additional_delivery_cost(50_000) == 30_000
    assert additional_delivery_cost(100_000) == 50_000


def test_delivery_total_cost_uses_largest_full_and_extras_half_price():
    prices = {"small": 30_000, "medium": 50_000, "large": 100_000}
    assert delivery_total_cost(["small", "medium"], 10_000, prices) == 70_000
    assert delivery_total_cost(["large", "medium"], 10_000, prices) == 130_000
    assert delivery_total_cost(["large", "large"], 10_000, prices) == 150_000
    assert delivery_total_cost(["small", "small"], 10_000, prices) == 50_000
    assert delivery_total_cost(["small", "medium", "large"], 10_000, prices) == 150_000
    assert delivery_total_cost(["small", "medium"], 50_000, prices, 50_000) == 0
    with pytest.raises(MoneyError):
        delivery_total_cost(["small", "unknown"], 10_000, prices)
