from __future__ import annotations

import pytest

from shopbot.errors import OrderError, StockError, ValidationError
from shopbot.models import OrderStatus
from shopbot.utils import now_ts
from shopbot.validation import validate_birthday

CUSTOMER = {
    "name": "Иванов Иван Иванович",
    "phone": "+7 912 345-67-89",
    "city": "Москва",
    "address": "ул. Ленина, д. 1, кв. 2",
    "delivery": "cdek",
    "comment": "",
}


def test_create_order_reserves_stock_and_clears_cart(shop, make_order):
    repo, service, settings, _db = shop
    order, product, created = make_order()
    assert created is True
    assert order.status == OrderStatus.AWAITING_PAYMENT.value
    assert order.public_number
    assert order.delivery_kopecks == 0
    assert order.total_kopecks == product.unit_price
    assert repo.get_product(product.id).reserved == 1
    assert service.get_cart(1).is_empty
    assert order.consent_version == settings.consent_version


def test_delivery_price_uses_parcel_formula_and_cdek_is_payable_on_receipt(shop):
    repo, service, _settings, _db = shop
    category = repo.categories()[0]

    def add(title: str, size: str):
        return repo.create_product(
            category_id=category.id,
            title=title,
            description="",
            price_kopecks=10_000,
            discount_percent=0,
            stock=5,
            photo_file_id=None,
            delivery_size=size,
        )

    small = add("Мелкий товар", "small")
    medium = add("Средний товар", "medium")
    large = add("Крупный товар", "large")

    repo.add_to_cart(1, small.id, 1)
    assert service.delivery_price("cdek", service.get_cart(1)) == 0
    assert service.delivery_price("yandex", service.get_cart(1)) == 30_000
    assert service.delivery_price("ozon", service.get_cart(1)) == 30_000
    with pytest.raises(ValidationError):
        service.delivery_price("avito", service.get_cart(1))

    repo.add_to_cart(1, medium.id, 1)
    assert service.delivery_price("yandex", service.get_cart(1)) == 50_000

    repo.add_to_cart(1, large.id, 2)
    assert service.delivery_price("yandex", service.get_cart(1)) == 150_000
    assert service.summary(1, "yandex").totals.delivery == 150_000
    assert service.summary(1, "cdek").totals.delivery == 0

    repo.add_to_cart(2, large.id, 1)
    repo.add_to_cart(2, medium.id, 1)
    assert service.delivery_price("yandex", service.get_cart(2)) == 100_000

    repo.add_to_cart(3, medium.id, 1)
    repo.add_to_cart(3, small.id, 1)
    assert service.delivery_price("yandex", service.get_cart(3)) == 50_000

    repo.add_to_cart(4, large.id, 2)
    assert service.delivery_price("yandex", service.get_cart(4)) == 150_000


def test_validate_birthday_formats_and_rejects_invalid_dates():
    assert validate_birthday("") == ""
    assert validate_birthday("31.12") == "31.12"
    assert validate_birthday("1.2.1990") == "01.02"
    assert validate_birthday("29.02") == "29.02"
    with pytest.raises(ValidationError):
        validate_birthday("31.02")
    with pytest.raises(ValidationError):
        validate_birthday("birthday")


def test_order_stores_birthday(shop, make_order):
    repo, service, settings, _db = shop
    product = repo.products(active_only=True)[0]
    repo.save_consent(1, settings.consent_version)
    repo.add_to_cart(1, product.id, 1)
    order, _created, _ = service.create_order(
        user_id=1,
        chat_id=1001,
        topic_id=7,
        username="buyer1",
        data={
            "customer": dict(CUSTOMER, birthday="31.12"),
            "checkout_token": "birthday-token",
        },
    )
    assert order.birthday == "31.12"
    assert repo.get_order(order.id).birthday == "31.12"


def test_create_order_is_idempotent(shop, make_order):
    _repo, service, _settings, _db = shop
    order, _product, _created = make_order(token="same")
    again, created, token = service.create_order(
        user_id=1,
        chat_id=1001,
        topic_id=7,
        username="buyer1",
        data={"customer": CUSTOMER, "checkout_token": "same"},
    )
    assert again.id == order.id
    assert created is False
    assert token == "same"


def test_order_lifecycle(shop, make_order):
    repo, service, _settings, _db = shop
    order, product, _ = make_order()

    claimed, changed = service.claim_payment(order.id, order.user_id)
    assert changed is True
    assert claimed.status == OrderStatus.AWAITING_CONFIRMATION.value

    same, changed = service.claim_payment(order.id, order.user_id)
    assert changed is False
    assert same.status == OrderStatus.AWAITING_CONFIRMATION.value

    confirmed, changed = service.owner_confirm(order.id)
    assert changed is True
    assert confirmed.status == OrderStatus.CONFIRMED.value
    refreshed = repo.get_product(product.id)
    assert refreshed.stock == product.stock - 1
    assert refreshed.reserved == 0

    assembling, changed = service.owner_start_assembling(order.id)
    assert changed is True
    assert assembling.status == OrderStatus.ASSEMBLING.value

    shipped, changed = service.owner_ship(order.id, "TRACK-123")
    assert changed is True
    assert shipped.status == OrderStatus.SHIPPED.value
    assert shipped.track_number == "TRACK-123"

    delivered, changed = service.owner_deliver(order.id)
    assert changed is True
    assert delivered.status == OrderStatus.DELIVERED.value


def test_confirm_rolls_back_when_stock_is_missing(shop, make_order):
    repo, service, _settings, db = shop
    order, product, _ = make_order()
    service.claim_payment(order.id, order.user_id)
    db.execute("UPDATE products SET stock = 0 WHERE id = ?", (product.id,))
    with pytest.raises(StockError):
        service.owner_confirm(order.id)
    assert repo.get_order(order.id).status == OrderStatus.AWAITING_CONFIRMATION.value


def test_cancel_before_confirm_releases_reserved(shop, make_order):
    repo, service, _settings, _db = shop
    order, product, _ = make_order()
    cancelled, changed = service.owner_cancel(order.id, "нет товара")
    assert changed is True
    assert cancelled.status == OrderStatus.CANCELLED.value
    refreshed = repo.get_product(product.id)
    assert refreshed.reserved == 0
    assert refreshed.stock == product.stock


def test_cancel_after_confirm_returns_stock(shop, make_order):
    repo, service, _settings, _db = shop
    order, product, _ = make_order()
    service.claim_payment(order.id, order.user_id)
    service.owner_confirm(order.id)
    cancelled, changed = service.owner_cancel(order.id, "клиент передумал")
    assert changed is True
    assert cancelled.status == OrderStatus.CANCELLED.value
    assert repo.get_product(product.id).stock == product.stock


def test_payment_failed_can_be_claimed_again(shop, make_order):
    _repo, service, _settings, _db = shop
    order, _product, _ = make_order()
    service.claim_payment(order.id, order.user_id)
    failed, changed = service.owner_reject(order.id)
    assert changed is True
    assert failed.status == OrderStatus.PAYMENT_FAILED.value
    again, changed = service.claim_payment(order.id, order.user_id)
    assert changed is True
    assert again.status == OrderStatus.AWAITING_CONFIRMATION.value


def test_payer_is_required_and_receipt_can_be_replaced(shop, make_order):
    _repo, service, _settings, _db = shop
    order, _product, _ = make_order()

    with pytest.raises(OrderError):
        service.attach_receipt(
            order.id,
            order.user_id,
            file_id="receipt-1",
            file_type="photo",
        )

    with pytest.raises(ValidationError):
        service.set_payment_payer(
            order.id,
            order.user_id,
            payer_full_name="Петров Пётр",
            matches_recipient=False,
        )

    updated = service.set_payment_payer(
        order.id,
        order.user_id,
        payer_full_name="Петров Пётр Петрович",
        matches_recipient=False,
    )
    assert updated.payer_full_name == "Петров Пётр Петрович"
    assert updated.payer_matches_recipient is False

    attached, changed = service.attach_receipt(
        order.id,
        order.user_id,
        file_id="receipt-1",
        file_type="photo",
    )
    assert changed is True
    assert attached.status == OrderStatus.AWAITING_CONFIRMATION.value
    assert attached.receipt_file_id == "receipt-1"

    replaced, changed = service.attach_receipt(
        order.id,
        order.user_id,
        file_id="receipt-2",
        file_type="document",
    )
    assert changed is False
    assert replaced.status == OrderStatus.AWAITING_CONFIRMATION.value
    assert replaced.receipt_file_id == "receipt-2"
    assert replaced.receipt_type == "document"

    confirmed, _changed = service.owner_confirm(order.id)
    assert confirmed.status == OrderStatus.CONFIRMED.value
    with pytest.raises(OrderError):
        service.set_payment_payer(
            order.id,
            order.user_id,
            payer_full_name="Сидоров Сидор Сидорович",
            matches_recipient=False,
        )


def test_expire_orders_cancels_and_releases(shop, make_order):
    repo, service, _settings, db = shop
    order, product, _ = make_order()
    db.execute(
        "UPDATE orders SET reserve_expires_at = ? WHERE id = ?",
        (now_ts() - 1, order.id),
    )
    expired = service.expire_orders()
    assert [item.id for item in expired] == [order.id]
    assert repo.get_order(order.id).status == OrderStatus.CANCELLED.value
    assert repo.get_product(product.id).reserved == 0
    with pytest.raises(OrderError):
        service.claim_payment(order.id, order.user_id)


def test_claim_payment_rejects_expired(shop, make_order):
    repo, service, _settings, db = shop
    order, _product, _ = make_order()
    db.execute(
        "UPDATE orders SET reserve_expires_at = ? WHERE id = ?",
        (now_ts() - 1, order.id),
    )
    with pytest.raises(OrderError):
        service.claim_payment(order.id, order.user_id)
    assert repo.get_order(order.id).status == OrderStatus.CANCELLED.value


def test_create_order_requires_consent(shop):
    repo, service, _settings, _db = shop
    product = repo.products(active_only=True)[0]
    repo.add_to_cart(1, product.id, 1)
    with pytest.raises(ValidationError):
        service.create_order(
            user_id=1,
            chat_id=1001,
            topic_id=None,
            username="buyer",
            data={"customer": CUSTOMER, "checkout_token": "no-consent"},
        )


def test_add_to_cart_respects_stock(shop):
    repo, _service, _settings, _db = shop
    product = repo.products(active_only=True)[0]
    new_qty, available = repo.add_to_cart(1, product.id, 999)
    assert new_qty == product.stock
    assert available == product.stock


def test_cart_reports_issue_when_stock_is_gone(shop, make_order):
    repo, service, _settings, _db = shop
    product = repo.products(active_only=True)[0]
    repo.add_to_cart(2, product.id, 1)
    make_order(user_id=1, qty=product.stock)
    cart = service.get_cart(2)
    assert cart.issues
