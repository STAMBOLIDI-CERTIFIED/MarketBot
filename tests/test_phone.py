from __future__ import annotations

import pytest

from shopbot.phone import format_phone, normalize_phone


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("+7 912 345-67-89", "+79123456789"),
        ("8 (912) 345-67-89", "+79123456789"),
        ("9123456789", "+79123456789"),
        ("79123456789", "+79123456789"),
        ("+1 415 555 2671", "+14155552671"),
    ],
)
def test_normalize_phone(raw, expected):
    assert normalize_phone(raw) == expected


@pytest.mark.parametrize("raw", ["", "abc", "123", "1234567890123456"])
def test_normalize_phone_rejects(raw):
    assert normalize_phone(raw) is None


def test_format_phone():
    assert format_phone("+79123456789") == "+7 912 345-67-89"
    assert format_phone("+14155552671") == "+14155552671"
