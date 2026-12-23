from __future__ import annotations

import re
from datetime import datetime

from .errors import ValidationError
from .models import DeliveryMethod
from .money import MoneyError, parse_rub_to_kopecks
from .phone import normalize_phone
from .utils import one_line


def clean_text(raw: str, field: str, min_len: int, max_len: int) -> str:
    value = one_line(raw or "")
    if len(value) < min_len:
        raise ValidationError(field, f"Слишком короткое значение. Минимум {min_len} символа.")
    if len(value) > max_len:
        raise ValidationError(field, f"Слишком длинное значение. Максимум {max_len} символов.")
    return value


_FIO_PART_RE = re.compile(r"^[A-Za-zА-Яа-яЁё]+(?:[-'][A-Za-zА-Яа-яЁё]+)*$")


def validate_fio(raw: str, field: str = "name") -> str:
    value = one_line(raw or "")
    if len(value) > 120:
        raise ValidationError(field, "ФИО длиннее 120 символов.")
    parts = value.split()
    if len(parts) != 3 or not all(_FIO_PART_RE.fullmatch(part) for part in parts):
        raise ValidationError(
            field,
            "Укажите ФИО полностью: фамилия, имя и отчество. "
            "Например: Иванов Иван Иванович.",
        )
    return value


def validate_name(raw: str) -> str:
    return validate_fio(raw, "name")


def validate_payer_name(raw: str) -> str:
    return validate_fio(raw, "payer")


def validate_city(raw: str) -> str:
    return clean_text(raw, "city", 2, 80)


def validate_address(raw: str) -> str:
    return clean_text(raw, "address", 5, 300)


def validate_comment(raw: str) -> str:
    value = one_line(raw or "")
    if len(value) > 500:
        raise ValidationError("comment", "Комментарий длиннее 500 символов.")
    return value


def validate_phone(raw: str) -> str:
    phone = normalize_phone(raw)
    if not phone:
        raise ValidationError(
            "phone",
            "Не удалось распознать номер. Пример: +7 912 345-67-89.",
        )
    return phone


_BIRTHDAY_RE = re.compile(r"^(\d{1,2})[.\-/](\d{1,2})(?:[.\-/](\d{2,4}))?$")


def validate_birthday(raw: str) -> str:
    value = one_line(raw or "")
    if not value or value.lower() in {"-", "нет", "пропустить"}:
        return ""
    match = _BIRTHDAY_RE.fullmatch(value)
    if match is None:
        raise ValidationError(
            "birthday",
            "Введите дату рождения в формате ДД.ММ, например 31.12, или пропустите шаг.",
        )
    day, month = int(match.group(1)), int(match.group(2))
    year_text = match.group(3)
    if year_text:
        year = int(year_text)
        if len(year_text) == 2:
            year += 2000
        if not 1900 <= year <= datetime.now().year:
            raise ValidationError("birthday", "Проверьте год рождения.")
    else:
        year = 2000
    try:
        datetime(year, month, day)
    except ValueError as exc:
        raise ValidationError("birthday", "Такой даты не существует.") from exc
    return f"{day:02d}.{month:02d}"


def validate_delivery(raw: str) -> str:
    if raw not in {method.value for method in DeliveryMethod}:
        raise ValidationError("delivery", "Выберите способ доставки кнопкой.")
    return raw


def validate_customer(data: dict[str, str]) -> dict[str, str]:
    return {
        "name": validate_name(data.get("name", "")),
        "phone": validate_phone(data.get("phone", "")),
        "city": validate_city(data.get("city", "")),
        "address": validate_address(data.get("address", "")),
        "delivery": validate_delivery(data.get("delivery", "")),
        "comment": validate_comment(data.get("comment", "")),
        "birthday": validate_birthday(data.get("birthday", "")),
    }


def validate_product_title(raw: str) -> str:
    return clean_text(raw, "title", 2, 80)


def validate_product_description(raw: str) -> str:
    value = one_line(raw or "")
    if len(value) < 3:
        raise ValidationError("description", "Описание слишком короткое.")
    if len(value) > 1000:
        raise ValidationError("description", "Описание длиннее 1000 символов.")
    return value


def validate_price(raw: str) -> int:
    try:
        return parse_rub_to_kopecks(raw)
    except MoneyError as exc:
        raise ValidationError("price", str(exc)) from exc


def validate_discount(raw: str) -> int:
    text = (raw or "").strip().replace("%", "")
    if not text:
        return 0
    try:
        value = int(text)
    except ValueError as exc:
        raise ValidationError("discount", "Скидка должна быть целым числом от 0 до 100.") from exc
    if not 0 <= value <= 100:
        raise ValidationError("discount", "Скидка должна быть от 0 до 100.")
    return value


def validate_stock(raw: str) -> int:
    try:
        value = int((raw or "").strip())
    except ValueError as exc:
        raise ValidationError("stock", "Остаток должен быть целым числом.") from exc
    if value < 0:
        raise ValidationError("stock", "Остаток не может быть отрицательным.")
    if value > 1_000_000:
        raise ValidationError("stock", "Слишком большой остаток.")
    return value


def validate_track(raw: str) -> str:
    return clean_text(raw, "track", 1, 100)


def validate_category_title(raw: str) -> str:
    return clean_text(raw, "category", 2, 40)
