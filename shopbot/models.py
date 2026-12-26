from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .money import discounted_price


class OrderStatus(str, Enum):
    AWAITING_PAYMENT = "awaiting_payment"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    PAYMENT_FAILED = "payment_failed"
    CONFIRMED = "confirmed"
    ASSEMBLING = "assembling"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


STATUS_LABELS: dict[str, str] = {
    OrderStatus.AWAITING_PAYMENT.value: "Ожидает оплаты",
    OrderStatus.AWAITING_CONFIRMATION.value: "Ожидает проверки оплаты",
    OrderStatus.PAYMENT_FAILED.value: "Оплата не поступила",
    OrderStatus.CONFIRMED.value: "Подтверждён",
    OrderStatus.ASSEMBLING.value: "Собирается",
    OrderStatus.SHIPPED.value: "Отправлен",
    OrderStatus.DELIVERED.value: "Получен",
    OrderStatus.CANCELLED.value: "Отменён",
}

STATUS_FILTERS: list[tuple[str, str]] = [
    ("all", "Все"),
    (OrderStatus.AWAITING_CONFIRMATION.value, "Ждут проверки"),
    (OrderStatus.AWAITING_PAYMENT.value, "Ждут оплаты"),
    (OrderStatus.CONFIRMED.value, "Подтверждены"),
    (OrderStatus.ASSEMBLING.value, "Собираются"),
    (OrderStatus.SHIPPED.value, "Отправлены"),
    (OrderStatus.DELIVERED.value, "Получены"),
    (OrderStatus.PAYMENT_FAILED.value, "Оплата не пришла"),
    (OrderStatus.CANCELLED.value, "Отменены"),
]

ACTIVE_RESERVE_STATUSES = {
    OrderStatus.AWAITING_PAYMENT.value,
    OrderStatus.PAYMENT_FAILED.value,
}

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    OrderStatus.AWAITING_PAYMENT.value: {
        OrderStatus.AWAITING_CONFIRMATION.value,
        OrderStatus.CANCELLED.value,
    },
    OrderStatus.AWAITING_CONFIRMATION.value: {
        OrderStatus.CONFIRMED.value,
        OrderStatus.PAYMENT_FAILED.value,
        OrderStatus.CANCELLED.value,
    },
    OrderStatus.PAYMENT_FAILED.value: {
        OrderStatus.AWAITING_CONFIRMATION.value,
        OrderStatus.CANCELLED.value,
    },
    OrderStatus.CONFIRMED.value: {
        OrderStatus.ASSEMBLING.value,
        OrderStatus.CANCELLED.value,
    },
    OrderStatus.ASSEMBLING.value: {
        OrderStatus.SHIPPED.value,
        OrderStatus.CANCELLED.value,
    },
    OrderStatus.SHIPPED.value: {OrderStatus.DELIVERED.value},
    OrderStatus.DELIVERED.value: set(),
    OrderStatus.CANCELLED.value: set(),
}

CANCELLABLE_BEFORE_CONFIRM = {
    OrderStatus.AWAITING_PAYMENT.value,
    OrderStatus.AWAITING_CONFIRMATION.value,
    OrderStatus.PAYMENT_FAILED.value,
}
CANCELLABLE_AFTER_CONFIRM = {
    OrderStatus.CONFIRMED.value,
    OrderStatus.ASSEMBLING.value,
}


class DeliveryMethod(str, Enum):
    CDEK = "cdek"
    YANDEX = "yandex"
    AVITO = "avito"
    OZON = "ozon"


class DeliverySize(str, Enum):
    SMALL = "small"
    MEDIUM = "medium"
    LARGE = "large"


DELIVERY_LABELS: dict[str, str] = {
    DeliveryMethod.CDEK.value: "СДЭК",
    DeliveryMethod.YANDEX.value: "Яндекс",
    DeliveryMethod.AVITO.value: "Авито",
    DeliveryMethod.OZON.value: "Озон",
    "wb": "ВБ",  # устаревший способ в старых заказах
}

DELIVERY_SIZE_LABELS: dict[str, str] = {
    DeliverySize.SMALL.value: "Мелкий товар",
    DeliverySize.MEDIUM.value: "Средний товар",
    DeliverySize.LARGE.value: "Крупный товар",
}

DELIVERY_SIZE_ORDER: dict[str, int] = {
    DeliverySize.SMALL.value: 1,
    DeliverySize.MEDIUM.value: 2,
    DeliverySize.LARGE.value: 3,
}


class State(str, Enum):
    IDLE = "idle"
    MENU = "menu"
    CATALOG = "catalog"
    CATEGORY = "category"
    PRODUCT = "product"
    CART = "cart"
    CONSENT = "consent"
    CHECKOUT_NAME = "checkout_name"
    CHECKOUT_PHONE = "checkout_phone"
    CHECKOUT_CITY = "checkout_city"
    CHECKOUT_ADDRESS = "checkout_address"
    CHECKOUT_DELIVERY = "checkout_delivery"
    CHECKOUT_COMMENT = "checkout_comment"
    SUMMARY = "summary"
    AWAITING_PAYMENT = "awaiting_payment"
    PAYMENT_PAYER = "payment_payer"
    PAYMENT_PAYER_NAME = "payment_payer_name"
    RECEIPT = "receipt"
    ORDERS = "orders"
    ORDER = "order"
    HELP = "help"
    ADMIN_MENU = "admin_menu"
    ADMIN_PRODUCTS = "admin_products"
    ADMIN_PRODUCT = "admin_product"
    ADMIN_ADD = "admin_add"
    ADMIN_EDIT = "admin_edit"
    ADMIN_ORDERS = "admin_orders"
    ADMIN_ORDERS_DATE = "admin_orders_date"
    ADMIN_ORDER = "admin_order"
    ADMIN_TRACK = "admin_track"
    ADMIN_CANCEL = "admin_cancel"
    ADMIN_CATEGORIES = "admin_categories"
    ADMIN_CATEGORY_ADD = "admin_category_add"


def _json_string_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    if not value:
        return []
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item) for item in parsed]


def _json_price_map(value: Any) -> dict[str, int]:
    if isinstance(value, dict):
        source = value
    elif not value:
        return {}
    else:
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return {}
        if not isinstance(parsed, dict):
            return {}
        source = parsed
    result: dict[str, int] = {}
    for key, raw_price in source.items():
        name = str(key).strip()
        if not name:
            continue
        try:
            price = int(raw_price)
        except (TypeError, ValueError):
            continue
        if price >= 0:
            result[name] = price
    return result


@dataclass(slots=True)
class Product:
    id: int
    category_id: int
    title: str
    description: str
    price_kopecks: int
    discount_percent: int
    stock: int
    reserved: int
    photo_file_id: str | None
    is_active: bool
    category_title: str = ""
    created_at: int = 0
    colors_note: str = ""
    option_kind: str = ""
    option_choices: list[str] = field(default_factory=list)
    option_prices: dict[str, int] = field(default_factory=dict)
    photo_paths: list[str] = field(default_factory=list)
    delivery_size: str = DeliverySize.MEDIUM.value

    @property
    def available(self) -> int:
        return max(0, self.stock - self.reserved)

    def base_price_for(self, selected_option: str = "") -> int:
        if selected_option and selected_option in self.option_prices:
            return self.option_prices[selected_option]
        return self.price_kopecks

    def unit_price_for(self, selected_option: str = "") -> int:
        return discounted_price(
            self.base_price_for(selected_option), self.discount_percent
        )

    @property
    def unit_price(self) -> int:
        return self.unit_price_for()

    @property
    def has_option_prices(self) -> bool:
        return bool(self.option_prices)

    @property
    def has_price(self) -> bool:
        return self.price_kopecks > 0 or any(
            price > 0 for price in self.option_prices.values()
        )

    @property
    def min_base_price_kopecks(self) -> int:
        prices = [price for price in self.option_prices.values() if price > 0]
        if self.price_kopecks > 0:
            prices.append(self.price_kopecks)
        return min(prices) if prices else 0

    @property
    def min_unit_price(self) -> int:
        base = self.min_base_price_kopecks
        return discounted_price(base, self.discount_percent) if base > 0 else 0

    @property
    def requires_option(self) -> bool:
        return len(self.option_choices) > 1

    @property
    def option_label(self) -> str:
        return "вариант" if self.option_kind == "variant" else "цвет"

    @classmethod
    def from_row(cls, row: Any) -> "Product":
        keys = row.keys()
        return cls(
            id=row["id"],
            category_id=row["category_id"],
            title=row["title"],
            description=row["description"],
            price_kopecks=row["price_kopecks"],
            discount_percent=row["discount_percent"],
            stock=row["stock"],
            reserved=row["reserved"],
            photo_file_id=row["photo_file_id"],
            is_active=bool(row["is_active"]),
            category_title=row["category_title"] if "category_title" in keys else "",
            created_at=row["created_at"] if "created_at" in keys else 0,
            colors_note=row["colors_note"] if "colors_note" in keys else "",
            option_kind=row["option_kind"] if "option_kind" in keys else "",
            option_choices=(
                _json_string_list(row["option_choices"])
                if "option_choices" in keys
                else []
            ),
            option_prices=(
                _json_price_map(row["option_prices"])
                if "option_prices" in keys
                else {}
            ),
            photo_paths=(
                _json_string_list(row["photo_paths"]) if "photo_paths" in keys else []
            ),
            delivery_size=(
                row["delivery_size"]
                if "delivery_size" in keys and row["delivery_size"]
                else DeliverySize.MEDIUM.value
            ),
        )


@dataclass(slots=True)
class Category:
    id: int
    title: str
    sort_order: int = 0

    @classmethod
    def from_row(cls, row: Any) -> "Category":
        return cls(id=row["id"], title=row["title"], sort_order=row["sort_order"])


@dataclass(slots=True)
class CartLine:
    product: Product
    qty: int
    selected_option: str = ""

    @property
    def display_title(self) -> str:
        if self.selected_option:
            return f"{self.product.title} — {self.selected_option}"
        return self.product.title

    @property
    def base_price(self) -> int:
        return self.product.base_price_for(self.selected_option)

    @property
    def unit_price(self) -> int:
        return self.product.unit_price_for(self.selected_option)

    @property
    def subtotal(self) -> int:
        return self.base_price * self.qty

    @property
    def total(self) -> int:
        return self.unit_price * self.qty

    @property
    def discount(self) -> int:
        return self.subtotal - self.total


@dataclass(slots=True)
class CartView:
    lines: list[CartLine]
    subtotal: int
    discount: int
    goods_total: int
    count: int
    issues: list[str] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not self.lines

    @property
    def has_issues(self) -> bool:
        return bool(self.issues)


@dataclass(slots=True)
class Customer:
    name: str = ""
    phone: str = ""
    city: str = ""
    address: str = ""
    delivery: str = ""
    comment: str = ""
    birthday: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Customer":
        source = data or {}
        return cls(
            name=str(source.get("name", "")),
            phone=str(source.get("phone", "")),
            city=str(source.get("city", "")),
            address=str(source.get("address", "")),
            delivery=str(source.get("delivery", "")),
            comment=str(source.get("comment", "")),
            birthday=str(source.get("birthday", "")),
        )

    def as_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "phone": self.phone,
            "city": self.city,
            "address": self.address,
            "delivery": self.delivery,
            "comment": self.comment,
            "birthday": self.birthday,
        }


@dataclass(slots=True)
class Totals:
    subtotal: int
    discount: int
    delivery: int
    total: int

    @property
    def goods_total(self) -> int:
        return self.subtotal - self.discount


@dataclass(slots=True)
class OrderItem:
    id: int
    order_id: int
    product_id: int
    title: str
    price_kopecks: int
    discount_percent: int
    unit_price_kopecks: int
    qty: int
    line_subtotal_kopecks: int
    line_total_kopecks: int
    selected_option: str = ""

    @property
    def display_title(self) -> str:
        if self.selected_option:
            return f"{self.title} — {self.selected_option}"
        return self.title

    @property
    def line_discount_kopecks(self) -> int:
        return self.line_subtotal_kopecks - self.line_total_kopecks

    @classmethod
    def from_row(cls, row: Any) -> "OrderItem":
        keys = row.keys()
        return cls(
            id=row["id"],
            order_id=row["order_id"],
            product_id=row["product_id"],
            title=row["title"],
            price_kopecks=row["price_kopecks"],
            discount_percent=row["discount_percent"],
            unit_price_kopecks=row["unit_price_kopecks"],
            qty=row["qty"],
            line_subtotal_kopecks=row["line_subtotal_kopecks"],
            line_total_kopecks=row["line_total_kopecks"],
            selected_option=row["selected_option"] if "selected_option" in keys else "",
        )


@dataclass(slots=True)
class Order:
    id: int
    public_number: str
    user_id: int
    chat_id: int
    topic_id: int | None
    username: str | None
    customer_name: str
    phone: str
    city: str
    address: str
    delivery_method: str
    comment: str
    birthday: str
    subtotal_kopecks: int
    discount_kopecks: int
    delivery_kopecks: int
    total_kopecks: int
    status: str
    reserve_expires_at: int | None
    created_at: int
    updated_at: int
    paid_claimed_at: int | None
    confirmed_at: int | None
    shipped_at: int | None
    delivered_at: int | None
    cancelled_at: int | None
    cancel_reason: str
    track_number: str
    receipt_file_id: str | None
    receipt_type: str | None
    receipt_added_at: int | None
    payer_full_name: str
    payer_matches_recipient: bool
    idempotency_key: str
    owner_message_id: int | None
    user_message_id: int | None
    consent_version: str
    consent_at: int | None

    @property
    def status_label(self) -> str:
        return STATUS_LABELS.get(self.status, self.status)

    @property
    def delivery_label(self) -> str:
        return DELIVERY_LABELS.get(self.delivery_method, self.delivery_method)

    @property
    def goods_total(self) -> int:
        return self.subtotal_kopecks - self.discount_kopecks

    @property
    def is_paid_status(self) -> bool:
        return self.status in {
            OrderStatus.CONFIRMED.value,
            OrderStatus.ASSEMBLING.value,
            OrderStatus.SHIPPED.value,
            OrderStatus.DELIVERED.value,
        }

    @classmethod
    def from_row(cls, row: Any) -> "Order":
        return cls(
            id=row["id"],
            public_number=row["public_number"] or "",
            user_id=row["user_id"],
            chat_id=row["chat_id"],
            topic_id=row["topic_id"],
            username=row["username"],
            customer_name=row["customer_name"],
            phone=row["phone"],
            city=row["city"],
            address=row["address"],
            delivery_method=row["delivery_method"],
            comment=row["comment"] or "",
            birthday=(
                row["birthday"]
                if "birthday" in row.keys() and row["birthday"]
                else ""
            ),
            subtotal_kopecks=row["subtotal_kopecks"],
            discount_kopecks=row["discount_kopecks"],
            delivery_kopecks=row["delivery_kopecks"],
            total_kopecks=row["total_kopecks"],
            status=row["status"],
            reserve_expires_at=row["reserve_expires_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            paid_claimed_at=row["paid_claimed_at"],
            confirmed_at=row["confirmed_at"],
            shipped_at=row["shipped_at"],
            delivered_at=row["delivered_at"],
            cancelled_at=row["cancelled_at"],
            cancel_reason=row["cancel_reason"] or "",
            track_number=row["track_number"] or "",
            receipt_file_id=row["receipt_file_id"],
            receipt_type=row["receipt_type"],
            receipt_added_at=row["receipt_added_at"],
            payer_full_name=(
                row["payer_full_name"]
                if "payer_full_name" in row.keys() and row["payer_full_name"]
                else ""
            ),
            payer_matches_recipient=(
                bool(row["payer_matches_recipient"])
                if "payer_matches_recipient" in row.keys()
                else False
            ),
            idempotency_key=row["idempotency_key"],
            owner_message_id=row["owner_message_id"],
            user_message_id=row["user_message_id"],
            consent_version=row["consent_version"] or "",
            consent_at=row["consent_at"],
        )


@dataclass(slots=True)
class Session:
    user_id: int
    chat_id: int
    topic_id: int | None
    state: str
    data: dict[str, Any]
    message_id: int | None
    updated_at: int

    @classmethod
    def from_row(cls, row: Any) -> "Session":
        try:
            data = json.loads(row["data"] or "{}")
        except (TypeError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        return cls(
            user_id=row["user_id"],
            chat_id=row["chat_id"],
            topic_id=row["topic_id"],
            state=row["state"],
            data=data,
            message_id=row["message_id"],
            updated_at=row["updated_at"],
        )
