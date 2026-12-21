from __future__ import annotations

import re

_DIGITS_RE = re.compile(r"\D+")


def normalize_phone(raw: str) -> str | None:
    """Normalize a Russian phone number to +7XXXXXXXXXX.

    Accepts 8XXXXXXXXXX, 7XXXXXXXXXX, +7XXXXXXXXXX and 10-digit numbers.
    Also accepts international E.164 numbers with 11-15 digits.
    """
    value = (raw or "").strip()
    if not value or any(ch.isalpha() for ch in value):
        return None
    digits = _DIGITS_RE.sub("", value)
    if len(digits) < 10 or len(digits) > 15:
        return None
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    elif len(digits) == 10:
        digits = "7" + digits
    if len(digits) == 11 and digits.startswith("7"):
        return "+" + digits
    if value.startswith("+") and 11 <= len(digits) <= 15:
        return "+" + digits
    return None


def format_phone(normalized: str) -> str:
    if not normalized:
        return ""
    if normalized.startswith("+7") and len(normalized) == 12:
        d = normalized[2:]
        return f"+7 {d[0:3]} {d[3:6]}-{d[6:8]}-{d[8:10]}"
    return normalized


def phone_example() -> str:
    return "+7 912 345-67-89"
