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


def test_delivery_total_cost_consolidates_units_by_thresholds():
    prices = {"small": 30_000, "medium": 50_000, "large": 100_000}
    # 1–4 мелких единиц -> 1 мелкая посылка (300 ₽)
    for count in (1, 2, 3, 4):
        assert delivery_total_cost(["small"] * count, 10_000, prices) == 30_000
    # 5–9 -> 1 средняя (500 ₽)
    for count in (5, 6, 9):
        assert delivery_total_cost(["small"] * count, 10_000, prices) == 50_000
    # 10–14 -> 2 средние (500 + 300 = 800 ₽)
    for count in (10, 14):
        assert delivery_total_cost(["small"] * count, 10_000, prices) == 80_000
    # 15–19 -> 3 средние (500 + 300 + 300 = 1 100 ₽)
    for count in (15, 19):
        assert delivery_total_cost(["small"] * count, 10_000, prices) == 110_000
    # 20–39 -> 1 крупная (1 000 ₽)
    for count in (20, 39):
        assert delivery_total_cost(["small"] * count, 10_000, prices) == 100_000
    # 40–59 -> 2 крупные (1 000 + 500 = 1 500 ₽)
    for count in (40, 59):
        assert delivery_total_cost(["small"] * count, 10_000, prices) == 150_000
    # 60 -> 3 крупные (1 000 + 500 + 500 = 2 000 ₽)
    assert delivery_total_cost(["small"] * 60, 10_000, prices) == 200_000

    assert delivery_total_cost(["medium"], 10_000, prices) == 50_000
    assert delivery_total_cost(["medium"] * 4, 10_000, prices) == 100_000
    assert delivery_total_cost(["medium"] * 7, 10_000, prices) == 100_000
    assert delivery_total_cost(["medium"] * 8, 10_000, prices) == 150_000
    assert delivery_total_cost(["large"], 10_000, prices) == 100_000
    assert delivery_total_cost(["large", "small"], 10_000, prices) == 100_000
    assert delivery_total_cost(["large", "large"], 10_000, prices) == 150_000
    assert delivery_total_cost(["large"] + ["medium"] * 4, 10_000, prices) == 150_000
    assert delivery_total_cost([], 10_000, prices) == 0
    assert delivery_total_cost(["small", "medium"], 50_000, prices, 50_000) == 0
    with pytest.raises(MoneyError):
        delivery_total_cost(["small", "unknown"], 10_000, prices)
