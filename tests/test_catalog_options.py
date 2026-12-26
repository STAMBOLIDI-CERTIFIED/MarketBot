from __future__ import annotations

import asyncio

import pytest
from aiogram.types import BufferedInputFile, InputRichBlockPhoto

from shopbot import ui
from shopbot.db import Database
from shopbot.errors import CartError
from shopbot.handlers import BotHandlers
from shopbot.photos import PROJECT_ROOT, PhotoCache

from test_handlers import FakeRenderer, buyer_ctx

PHOTO_1 = "assets/products/10_airity_carbon_cases/57.jpg"
PHOTO_2 = "assets/products/10_airity_carbon_cases/58.jpg"


def _option_product(repo):
    category = repo.categories()[0]
    return repo.create_product(
        category_id=category.id,
        title="Товар с выбором цвета",
        description="Описание",
        price_kopecks=10_000,
        discount_percent=0,
        stock=5,
        photo_file_id=None,
        colors_note="Красный, синий (на фото)",
        option_kind="color",
        option_choices=["Красный", "Синий"],
        photo_paths=[PHOTO_1, PHOTO_2],
    )


def test_legacy_schema_gets_new_columns():
    db = Database(":memory:")
    db.conn.executescript(
        """
        CREATE TABLE products (id INTEGER PRIMARY KEY);
        CREATE TABLE cart_items (user_id INTEGER, product_id INTEGER);
        CREATE TABLE order_items (id INTEGER PRIMARY KEY);
        """
    )
    db._migrate_columns()
    db._migrate_columns()

    def columns(table: str) -> set[str]:
        return {row[1] for row in db.conn.execute(f"PRAGMA table_info({table})").fetchall()}

    assert {
        "colors_note",
        "option_kind",
        "option_choices",
        "option_prices",
        "photo_paths",
    } <= columns("products")
    assert "selected_option" in columns("cart_items")
    assert "selected_option" in columns("order_items")
    db.close()


def test_option_selection_is_required_and_saved_in_order(shop):
    repo, service, settings, _db = shop
    product = _option_product(repo)

    with pytest.raises(CartError):
        repo.add_to_cart(1, product.id, 1)
    with pytest.raises(CartError):
        repo.add_to_cart(1, product.id, 1, selected_option="Зелёный")

    new_qty, available = repo.add_to_cart(1, product.id, 2, selected_option="Синий")
    assert new_qty == 2
    assert available == 5
    cart = service.get_cart(1)
    assert cart.lines[0].selected_option == "Синий"
    assert "Синий" in cart.lines[0].display_title

    repo.save_consent(1, settings.consent_version)
    order, created, _token = service.create_order(
        user_id=1,
        chat_id=1001,
        topic_id=None,
        username="buyer1",
        data={
            "customer": {
                "name": "Иванов Иван Иванович",
                "phone": "+7 912 345-67-89",
                "city": "Москва",
                "address": "ул. Ленина, д. 1",
                "delivery": "cdek",
                "comment": "",
            },
            "checkout_token": "option-order",
        },
    )
    assert created is True
    items = repo.get_order_items(order.id)
    assert items[0].selected_option == "Синий"
    assert "Синий" in items[0].display_title


def test_product_screen_offers_exact_options_and_photo_gallery(shop):
    repo, _service, _settings, _db = shop
    product = _option_product(repo)

    screen = ui.product_screen(product, 1, 0, "catalog:1")
    callbacks = [
        button.callback_data
        for row in screen.buttons
        for button in row
        if button.callback_data
    ]
    assert f"color:{product.id}:0" in callbacks
    assert f"color:{product.id}:1" in callbacks
    assert f"add:{product.id}" not in callbacks
    assert f"photo:{product.id}:1" in callbacks
    assert "Красный, синий (на фото)" in screen.plain_text()
    assert "Выберите цвет" in screen.plain_text()

    selected = ui.product_screen(
        product,
        1,
        0,
        "catalog:1",
        selected_option="Синий",
        photo_index=1,
    )
    selected_callbacks = [
        button.callback_data
        for row in selected.buttons
        for button in row
        if button.callback_data
    ]
    assert f"add:{product.id}" in selected_callbacks
    assert f"photo:{product.id}:0" in selected_callbacks
    assert "Выбрано: Синий" in selected.plain_text()
    photos = [
        block
        for block in selected.rich_message().blocks
        if isinstance(block, InputRichBlockPhoto)
    ]
    assert len(photos) == 1
    media = photos[0].photo.media
    assert isinstance(media, BufferedInputFile)
    assert media.data == (PROJECT_ROOT / PHOTO_2).read_bytes()


def test_handlers_select_option_and_switch_photo(shop):
    repo, service, settings, _db = shop
    settings.owner_id = 999
    product = _option_product(repo)
    renderer = FakeRenderer()
    handlers = BotHandlers(settings, repo, service, renderer)

    async def run():
        ctx = buyer_ctx()
        await handlers._route(ctx, f"prod:{product.id}:1")
        assert handlers._state(ctx) == "product"

        ctx.message_id = renderer.message_id
        await handlers._route(ctx, f"photo:{product.id}:1")
        edited = renderer.edited[-1][2]
        callbacks = [
            button.callback_data
            for row in edited.buttons
            for button in row
            if button.callback_data
        ]
        assert f"photo:{product.id}:0" in callbacks

        ctx.message_id = renderer.message_id
        await handlers._route(ctx, f"color:{product.id}:1")
        assert handlers._state(ctx) == "product"
        selected = renderer.edited[-1][2]
        assert "Выбрано: Синий" in selected.plain_text()
        selected_callbacks = [
            button.callback_data
            for row in selected.buttons
            for button in row
            if button.callback_data
        ]
        assert f"add:{product.id}" in selected_callbacks
        assert f"photo:{product.id}:0" in selected_callbacks

        ctx.message_id = renderer.message_id
        await handlers._route(ctx, f"add:{product.id}")
        assert handlers._state(ctx) == "cart"
        cart = service.get_cart(ctx.user_id)
        assert cart.lines[0].selected_option == "Синий"

    asyncio.run(run())


def _priced_option_product(repo):
    category = repo.categories()[0]
    return repo.create_product(
        category_id=category.id,
        title="Выпрямитель с кейсом",
        description="Два варианта комплектации",
        price_kopecks=499_900,
        discount_percent=0,
        stock=5,
        photo_file_id=None,
        colors_note="Чёрный, медный",
        option_kind="variant",
        option_choices=["С кейсом", "Без кейса"],
        option_prices={"С кейсом": 599_900, "Без кейса": 499_900},
        photo_paths=[PHOTO_1, PHOTO_2],
    )


def test_priced_options_change_cart_and_order_price(shop):
    repo, service, settings, _db = shop
    product = _priced_option_product(repo)

    assert product.has_option_prices
    assert product.has_price
    assert product.min_base_price_kopecks == 499_900
    assert product.min_unit_price == 499_900
    assert product.base_price_for("С кейсом") == 599_900
    assert product.unit_price_for("С кейсом") == 599_900
    assert product.base_price_for("Без кейса") == 499_900

    with pytest.raises(CartError):
        repo.add_to_cart(1, product.id, 1)

    repo.add_to_cart(1, product.id, 1, selected_option="С кейсом")
    cart = service.get_cart(1)
    line = cart.lines[0]
    assert line.selected_option == "С кейсом"
    assert line.base_price == 599_900
    assert line.unit_price == 599_900
    assert line.subtotal == 599_900
    assert line.total == 599_900
    assert cart.goods_total == 599_900

    repo.save_consent(1, settings.consent_version)
    order, created, _token = service.create_order(
        user_id=1,
        chat_id=1001,
        topic_id=None,
        username="buyer1",
        data={
            "customer": {
                "name": "Иванов Иван Иванович",
                "phone": "+7 912 345-67-89",
                "city": "Москва",
                "address": "ул. Ленина, д. 1",
                "delivery": "cdek",
                "comment": "",
            },
            "checkout_token": "priced-option-order",
        },
    )
    assert created is True
    assert order.total_kopecks == 599_900
    item = repo.get_order_items(order.id)[0]
    assert item.selected_option == "С кейсом"
    assert item.price_kopecks == 599_900
    assert item.unit_price_kopecks == 599_900
    assert item.line_total_kopecks == 599_900


def test_priced_options_screen_shows_prices_and_cart_uses_selection(shop):
    repo, service, _settings, _db = shop
    product = _priced_option_product(repo)

    screen = ui.product_screen(product, 1, 0, "catalog:1")
    labels = [button.text for row in screen.buttons for button in row]
    assert "С кейсом — 5 999 ₽" in labels
    assert "Без кейса — 4 999 ₽" in labels
    assert "Цена: от 4 999 ₽" in screen.plain_text()
    assert "Доступные цвета: Чёрный, медный" in screen.plain_text()

    selected = ui.product_screen(
        product,
        1,
        0,
        "catalog:1",
        selected_option="С кейсом",
    )
    selected_labels = [button.text for row in selected.buttons for button in row]
    assert "add:%s" % product.id in [
        button.callback_data
        for row in selected.buttons
        for button in row
        if button.callback_data
    ]
    assert any("С кейсом — 5 999 ₽" == label for label in selected_labels)
    assert "Цена: 5 999 ₽" in selected.plain_text()
    assert "Выбрано: С кейсом" in selected.plain_text()

    repo.add_to_cart(1, product.id, 1, selected_option="С кейсом")
    cart_screen = ui.cart_screen(service.get_cart(1), 1)
    assert "5 999 ₽" in cart_screen.plain_text()


def test_import_parses_simple_price_variants_and_keeps_complex_grid():
    from scripts.import_catalog import parse_price_variants, price_kopecks

    text = "С кейсом: 5 999 ₽\nБез кейса: 4 999 ₽"
    expected = {"С кейсом": 599_900, "Без кейса": 499_900}
    assert parse_price_variants(text) == expected
    price, variants, note = price_kopecks(text)
    assert price == 499_900
    assert variants == expected
    assert note == ""

    complex_grid = (
        "За штуку: 1 шт. / от 5 шт.\n\n"
        "iPhone, обычное: 250 / 200 ₽\n"
        "* Цену от 5 шт. сверить"
    )
    assert parse_price_variants(complex_grid) == {}
    price, variants, note = price_kopecks(complex_grid)
    assert price == 0
    assert variants == {}
    assert note == complex_grid


def test_additional_catalog_rows_parse_options_and_prices():
    from scripts.import_catalog import (
        CATEGORIES,
        GROUPS,
        delivery_size_for,
        parse_options,
        price_kopecks,
    )

    assert set(range(16, 21)) <= set(GROUPS)
    assert sum(end - start + 1 for _folder, start, end in GROUPS.values()) == 83
    assert CATEGORIES[16] == "Аксессуары"
    assert CATEGORIES[17] == "Аксессуары"
    assert CATEGORIES[18] == "Наушники"
    assert CATEGORIES[19] == "Наушники"
    assert CATEGORIES[20] == "Зарядные устройства"

    assert parse_options(16, "Фуксия, синий, серебристый, золотистый") == (
        "Фуксия, синий, серебристый, золотистый",
        "color",
        ["Фуксия", "синий", "серебристый", "золотистый"],
    )
    assert parse_options(17, "16 цветов (названия не указаны)") == (
        "16 цветов (названия не указаны)",
        "",
        [],
    )
    assert parse_options(18, "Бежевый (Beige), синий (Blue), коричневый (Brown)") == (
        "Бежевый (Beige), синий (Blue), коричневый (Brown)",
        "color",
        ["Бежевый (Beige)", "синий (Blue)", "коричневый (Brown)"],
    )
    assert price_kopecks(1400)[0] == 140_000
    assert price_kopecks(3990)[0] == 399_000
    assert price_kopecks(4490)[0] == 449_000
    assert price_kopecks(None) == (0, {}, "")
    assert price_kopecks(3999)[0] == 399_900
    assert (
        delivery_size_for(
            "Наушники", "Накладные беспроводные наушники Marshall Major V"
        )
        == "medium"
    )
    assert (
        delivery_size_for(
            "Умные очки", "Очки с фотохромными линзами — Неоригинальный аналог Ray-Ban Wayfarer Gen 2"
        )
        == "small"
    )
    assert delivery_size_for("Умные очки", "Овальные смарт-очки с камерой") == "small"


def test_append_import_matches_existing_by_photo(shop):
    from scripts.import_catalog import existing_product_id

    repo, _service, _settings, db = shop
    product = _option_product(repo)
    assert (
        existing_product_id(db, "Новое название", product.photo_paths, match_photo=True)
        == product.id
    )
    assert (
        existing_product_id(
            db, "Новое название", product.photo_paths, match_photo=False
        )
        is None
    )


def test_photo_cache_uses_local_paths(shop, tmp_path):
    repo, _service, _settings, _db = shop
    product = _option_product(repo)

    async def run():
        cache = PhotoCache(object(), tmp_path)
        mapping = await cache.paths([product])
        assert mapping[product.id] == (PROJECT_ROOT / PHOTO_1).resolve()

    asyncio.run(run())
