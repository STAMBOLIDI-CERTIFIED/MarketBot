from __future__ import annotations

import re
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


class MoneyError(ValueError):
    pass


def discounted_price(price_kopecks: int, discount_percent: int) -> int:
    """Return the unit price after a percentage discount, rounded half-up."""
    if price_kopecks < 0:
        raise MoneyError("price must not be negative")
    if not 0 <= discount_percent <= 100:
        raise MoneyError("discount must be between 0 and 100")
    numerator = price_kopecks * (100 - discount_percent)
    return (numerator + 50) // 100


def line_amounts(price_kopecks: int, discount_percent: int, qty: int) -> tuple[int, int, int]:
    """Return (subtotal, discount, total) for one order line."""
    if qty <= 0:
        raise MoneyError("quantity must be positive")
    unit = discounted_price(price_kopecks, discount_percent)
    subtotal = price_kopecks * qty
    total = unit * qty
    return subtotal, subtotal - total, total


def format_rub(kopecks: int) -> str:
    sign = "-" if kopecks < 0 else ""
    rub, kop = divmod(abs(int(kopecks)), 100)
    rub_text = f"{rub:,}".replace(",", " ")
    if kop:
        return f"{sign}{rub_text},{kop:02d} ₽"
    return f"{sign}{rub_text} ₽"


_RUB_RE = re.compile(r"[^\d,.\-]")


def parse_rub_to_kopecks(raw: str) -> int:
    text = _RUB_RE.sub("", (raw or "").strip()).replace(",", ".")
    if text in {"", "-", ".", "-."}:
        raise MoneyError("Введите цену числом, например 19990 или 19990,50")
    if text.count(".") > 1:
        raise MoneyError("Слишком много разделителей в цене")
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise MoneyError("Не удалось разобрать цену") from exc
    if amount < 0:
        raise MoneyError("Цена не может быть отрицательной")
    if amount > Decimal("10000000"):
        raise MoneyError("Слишком большая цена")
    kopecks = (amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(kopecks)


def delivery_cost(
    size: str,
    goods_total_kopecks: int,
    prices: dict[str, int],
    free_from_kopecks: int = 0,
) -> int:
    return delivery_total_cost(
        (size,),
        goods_total_kopecks,
        prices,
        free_from_kopecks,
    )


def additional_delivery_cost(price_kopecks: int) -> int:
    """Return the price of an extra parcel: 50% of the tariff, rounded up to 100 ₽."""
    if price_kopecks < 0:
        raise MoneyError("price must not be negative")
    return ((price_kopecks + 19_999) // 20_000) * 10_000


_DELIVERY_UNITS = {
    "small": 1,
    "medium": 5,
    "large": 20,
}


def delivery_total_cost(
    sizes: Iterable[str],
    goods_total_kopecks: int,
    prices: dict[str, int],
    free_from_kopecks: int = 0,
) -> int:
    """Price parcels after consolidating small units: 5 units = medium, 20 = large."""
    if free_from_kopecks > 0 and goods_total_kopecks >= free_from_kopecks:
        return 0
    units = 0
    for size in sizes:
        if size not in _DELIVERY_UNITS or size not in prices:
            raise MoneyError("unknown delivery size")
        units += _DELIVERY_UNITS[size]
    if units <= 0:
        return 0
    if units >= 20:
        parcel_size, count = "large", units // 20
    elif units >= 5:
        parcel_size, count = "medium", units // 5
    else:
        parcel_size, count = "small", 1
    price = prices[parcel_size]
    return price + additional_delivery_cost(price) * (count - 1)
