from __future__ import annotations

import pytest

from shopbot.config import Settings
from shopbot.db import Database
from shopbot.repository import Repository
from shopbot.services import ShopService

CUSTOMER = {
    "name": "Иван Петров",
    "phone": "+7 912 345-67-89",
    "city": "Москва",
    "address": "ул. Ленина, д. 1, кв. 2",
    "delivery": "cdek",
    "comment": "",
}


@pytest.fixture
def shop():
    db = Database(":memory:")
    db.initialize()
    repo = Repository(db)
    assert repo.seed_demo() == 3
    settings = Settings(
        delivery_cdek_small_kopecks=30_000,
        delivery_cdek_medium_kopecks=50_000,
        delivery_cdek_large_kopecks=100_000,
        free_delivery_from_kopecks=0,
        reserve_minutes=30,
        consent_version="1",
        timezone="Europe/Samara",
        payment_bank="Т-Банк",
        payment_recipient="ИП Иванов",
        payment_card="+7 900 000-00-00",
        payment_phone="+7 900 000-00-00",
        privacy_url="https://example.com/privacy",
    )
    settings.delivery_size_prices = {
        "small": settings.delivery_cdek_small_kopecks,
        "medium": settings.delivery_cdek_medium_kopecks,
        "large": settings.delivery_cdek_large_kopecks,
    }
    service = ShopService(repo, settings)
    yield repo, service, settings, db
    db.close()


@pytest.fixture
def make_order(shop):
    def create(*, user_id=1, qty=1, token="tok-1", delivery="cdek"):
        repo, service, settings, _db = shop
        product = repo.products(active_only=True)[0]
        repo.save_consent(user_id, settings.consent_version)
        repo.add_to_cart(user_id, product.id, qty)
        customer = dict(CUSTOMER, delivery=delivery)
        order, created, _ = service.create_order(
            user_id=user_id,
            chat_id=1000 + user_id,
            topic_id=7,
            username=f"buyer{user_id}",
            data={"customer": customer, "checkout_token": token},
        )
        return order, product, created

    return create
