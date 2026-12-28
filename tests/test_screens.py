from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo

from aiogram.types import (
    BufferedInputFile,
    InputRichBlockButtons,
    InputRichBlockDivider,
    InputRichBlockPhoto,
)
from PIL import Image

from shopbot import cards, ui
from shopbot.models import Customer, OrderStatus


def test_all_screens_serialize(shop, make_order):
    repo, service, settings, _db = shop
    categories = repo.buyer_categories()
    category = categories[0]
    products = repo.products(category.id, active_only=True)
    product = products[0]
    customer = Customer.from_dict(
        {
            "name": "Иванов Иван Иванович",
            "phone": "+79123456789",
            "city": "Москва",
            "address": "ул. Ленина, д. 1",
            "delivery": "cdek",
            "comment": "",
        }
    )
    order, _ordered_product, _ = make_order()

    repo.add_to_cart(2, product.id, 2)
    cart = service.get_cart(2)
    summary = service.summary(2, "cdek")
    items = repo.get_order_items(order.id)
    paid_order = replace(
        order,
        payer_full_name="Петров Пётр Петрович",
        payer_matches_recipient=False,
    )

    screens = {
        "menu": ui.menu_screen(
            settings,
            cart.count,
        ),
        "catalog": ui.catalog_screen(settings, products, 1, 1, cart.count),
        "product": ui.product_screen(product, 2, cart.count, "catalog:1"),
        "cart": ui.cart_screen(cart, cart.count, note="Товар добавлен."),
        "cart_error": ui.cart_screen(cart, cart.count, error="Проверьте остатки."),
        "consent": ui.consent_screen(settings),
        "checkout_name": ui.checkout_prompt("name", customer, cart.count),
        "checkout_phone": ui.checkout_prompt(
            "phone", customer, cart.count, error="Неверный номер"
        ),
        "delivery": ui.delivery_screen(settings, customer, summary.totals.delivery),
        "edit_menu": ui.edit_menu_screen(customer),
        "summary": ui.summary_screen(settings, summary, customer),
        "payment": ui.payment_screen(settings, order),
        "payment_payer": ui.payment_payer_screen(order),
        "payer_name": ui.payer_name_prompt(order),
        "pending": ui.pending_screen(order),
        "pending_paid": ui.pending_screen(paid_order),
        "receipt": ui.receipt_prompt(order),
        "receipt_paid": ui.receipt_prompt(paid_order),
        "orders": ui.orders_screen([order], 1, 1, settings),
        "order": ui.order_detail_screen(settings, order, items),
        "status": ui.status_notification_screen(settings, order, items),
        "help": ui.help_screen(settings),
        "owner": ui.owner_order_screen(settings, order, items),
        "owner_paid": ui.owner_order_screen(settings, paid_order, items),
        "admin_menu": ui.admin_menu_screen(
            {OrderStatus.AWAITING_PAYMENT.value: 1}, 3
        ),
        "admin_products": ui.admin_products_screen(
            products, 1, 1, len(products), category_id=category.id
        ),
        "admin_product": ui.admin_product_screen(product),
        "admin_add_category": ui.admin_add_screen("category", {}, categories),
        "admin_add_title": ui.admin_add_screen(
            "title",
            {"title": "Новый товар", "price_kopecks": 10_000},
            categories,
        ),
        "admin_edit": ui.admin_edit_prompt("title", product),
        "admin_edit_category": ui.admin_edit_category_screen(product, categories),
        "admin_edit_delivery_size": ui.admin_edit_delivery_size_screen(product),
        "admin_orders": ui.admin_orders_screen(
            [order],
            "all",
            1,
            1,
            {OrderStatus.AWAITING_PAYMENT.value: 1},
            settings,
            items_by_order={order.id: items},
            total=1,
            total_sum=order.total_kopecks,
        ),
        "admin_orders_date": ui.admin_orders_date_screen(),
        "admin_track": ui.admin_track_screen(order),
        "admin_cancel": ui.admin_cancel_screen(order),
        "admin_categories": ui.admin_categories_screen(categories),
        "admin_category_add": ui.admin_category_add_screen(),
        "admin_category": ui.admin_category_screen(category),
        "clear_cart": ui.clear_cart_screen(cart.count),
        "error": ui.error_screen("Ошибка"),
    }

    for name, screen in screens.items():
        dumped = screen.rich_message().model_dump()
        assert dumped["blocks"], name
        assert screen.plain_text(), name
        markup = screen.reply_markup()
        if markup is not None:
            for row in markup.inline_keyboard:
                for button in row:
                    data = button.callback_data
                    assert data is None or len(data.encode("utf-8")) <= 64, (name, data)


def test_orders_screen_uses_order_cards_with_hints(shop, make_order):
    _repo, _service, settings, _db = shop
    order, _product, _ = make_order()

    screen = ui.orders_screen([order], 1, 1, settings, total=1)
    blocks = screen.rich_message().blocks
    order_buttons = [
        block for block in blocks if isinstance(block, InputRichBlockButtons)
    ]

    assert len(order_buttons) == 1
    assert order_buttons[0].buttons[0].text == f"Открыть заказ {order.public_number}"
    assert order_buttons[0].buttons[0].callback_data == f"order:open:{order.id}"
    assert "Всего заказов: 1" in screen.plain_text()
    assert "Переведите сумму заказа" in screen.plain_text()


def test_orders_screen_separates_header_from_order_cards(shop, make_order):
    _repo, _service, settings, _db = shop
    first, _product, _ = make_order(user_id=1, token="orders-1")
    second, _product, _ = make_order(user_id=2, token="orders-2")

    screen = ui.orders_screen([first, second], 1, 1, settings, total=2)
    blocks = screen.rich_message().blocks
    dividers = [
        index
        for index, block in enumerate(blocks)
        if isinstance(block, InputRichBlockDivider)
    ]
    order_buttons = [
        index
        for index, block in enumerate(blocks)
        if isinstance(block, InputRichBlockButtons)
    ]

    assert len(order_buttons) == 2
    assert dividers == [3, 8]
    assert dividers[0] < order_buttons[0]
    assert dividers[1] < order_buttons[1]


def test_admin_orders_screen_shows_day_items_and_keeps_date(shop, make_order):
    repo, _service, settings, _db = shop
    order, _product, _ = make_order()
    items = repo.get_order_items(order.id)
    selected = date(2026, 12, 23)

    screen = ui.admin_orders_screen(
        [order],
        "all",
        1,
        1,
        {OrderStatus.AWAITING_PAYMENT.value: 1},
        settings,
        items_by_order={order.id: items},
        selected_date=selected,
        total=1,
        total_sum=order.total_kopecks,
    )
    text = screen.plain_text()
    callbacks = [button.callback_data for row in screen.buttons for button in row]

    assert "Заказы за 23.12.2026" in text
    assert "Заказов: 1" in text
    assert "Сумма:" in text
    assert "Заказы с 22:00 по Москве переносятся на следующий день." in text
    assert items[0].display_title in text
    assert f"× {items[0].qty}" in text
    assert "admin:orders:all:2026-12-23:1" in callbacks
    assert "admin:orders:awaiting_payment:2026-12-23:1" in callbacks
    assert "admin:orders_date:all:2026-12-23" in callbacks
    assert "admin:orders:all:2026-12-22:1" in callbacks
    assert "admin:orders:all:2026-12-24:1" in callbacks

    menu_callbacks = [
        button.callback_data
        for row in ui.admin_menu_screen({}, 1).buttons
        for button in row
    ]
    assert "admin:orders:all:today:1" in menu_callbacks
    assert "admin:orders:all:yesterday:1" in menu_callbacks
    assert "admin:orders:all:all:1" in menu_callbacks
    assert "admin:report" in menu_callbacks


def test_order_detail_explains_status_and_uses_compact_items(shop, make_order):
    repo, _service, settings, _db = shop
    order, _product, _ = make_order()
    items = repo.get_order_items(order.id)

    screen = ui.order_detail_screen(settings, order, items)
    dumped = str(screen.rich_message().model_dump())

    assert "Переведите сумму заказа" in screen.plain_text()
    assert "при получении" in screen.plain_text()
    assert "Цена" in dumped
    assert "Без скидки" not in dumped
    callbacks = [
        button.callback_data for row in screen.buttons for button in row
    ]
    assert f"pay:{order.id}" in callbacks
    assert f"receipt:{order.id}" in callbacks

    awaiting = replace(order, status=OrderStatus.AWAITING_CONFIRMATION.value)
    awaiting_screen = ui.order_detail_screen(settings, awaiting, items)
    awaiting_callbacks = [
        button.callback_data
        for row in awaiting_screen.buttons
        for button in row
    ]
    assert f"receipt:{order.id}" in awaiting_callbacks
    assert f"pay:{order.id}" not in awaiting_callbacks
    assert "Скрин оплаты получен" in awaiting_screen.plain_text()

    cancelled = replace(
        order,
        status=OrderStatus.CANCELLED.value,
        cancel_reason="Отменено продавцом",
    )
    cancelled_screen = ui.order_detail_screen(settings, cancelled, items)
    assert "Заказ отменён" in cancelled_screen.plain_text()
    assert "Отменено продавцом" in cancelled_screen.plain_text()


def test_payment_screens_ask_payer_and_identify_receipt_order(shop, make_order):
    repo, _service, settings, _db = shop
    order, _product, _ = make_order()
    items = repo.get_order_items(order.id)

    payer_screen = ui.payment_payer_screen(order)
    payer_callbacks = [
        button.callback_data for row in payer_screen.buttons for button in row
    ]
    assert f"pay:self:{order.id}" in payer_callbacks
    assert f"pay:other:{order.id}" in payer_callbacks
    assert order.public_number in payer_screen.plain_text()
    assert "ФИО получателя: Иванов Иван Иванович" in payer_screen.plain_text()

    name_screen = ui.payer_name_prompt(order)
    assert "фамилия, имя и отчество" in name_screen.plain_text()
    assert order.public_number in name_screen.plain_text()

    paid_order = replace(
        order,
        payer_full_name="Петров Пётр Петрович",
        payer_matches_recipient=False,
        receipt_file_id="receipt-1",
        receipt_type="photo",
    )
    receipt_text = ui.receipt_prompt(paid_order).plain_text()
    assert f"Скрин оплаты по заказу {paid_order.public_number}" in receipt_text
    assert "Плательщик: Петров Пётр Петрович" in receipt_text
    assert "другое лицо" in receipt_text
    assert "Без скрина оплата не будет передана на проверку" in receipt_text

    same_order = replace(paid_order, payer_matches_recipient=True)
    assert "совпадает с получателем" in ui.receipt_prompt(same_order).plain_text()
    assert "совпадает с получателем" in ui.pending_screen(same_order).plain_text()

    owner_screen = ui.owner_order_screen(settings, paid_order, items)
    owner_text = owner_screen.plain_text()
    assert "Петров Пётр Петрович (другое лицо)" in owner_text
    assert "Скрин оплаты" in owner_text
    owner_callbacks = [
        button.callback_data for row in owner_screen.buttons for button in row
    ]
    assert f"owner:receipt:{order.id}" in owner_callbacks


def test_order_flow_explains_track_number_after_checkout(shop, make_order):
    repo, _service, settings, _db = shop
    order, _product, _ = make_order()
    items = repo.get_order_items(order.id)

    payment_text = ui.payment_screen(settings, order).plain_text()
    assert "Как проходит заказ" in payment_text
    assert "Продавец проверит поступление оплаты и подтвердит заказ" in payment_text
    assert "пришлём трек-номер в этот чат" in payment_text
    assert "в разделе «Мои заказы»" in payment_text
    assert "«Получен»" in payment_text

    pending_text = ui.pending_screen(order).plain_text()
    assert "Трек-номер придёт в этот чат" in pending_text
    assert "в разделе «Мои заказы»" in pending_text

    confirmed = replace(order, status=OrderStatus.CONFIRMED.value)
    assert "пришлём трек-номер" in ui.order_detail_screen(
        settings, confirmed, items
    ).plain_text()

    shipped = replace(
        order,
        status=OrderStatus.SHIPPED.value,
        track_number="CDEK1234567",
    )
    notification = ui.status_notification_screen(settings, shipped, items)
    assert "Трек-номер: CDEK1234567" in notification.plain_text()
    assert "трек-номер" in notification.plain_text().lower()
    assert "CDEK1234567" in str(notification.rich_message().model_dump())

    help_text = ui.help_screen(settings).plain_text()
    assert "Как проходит заказ" in help_text
    assert "присылаем трек-номер в этот чат" in help_text
    assert "«Получен»" in help_text


def test_checkout_and_edit_menu_have_no_manual_birthday_step(shop):
    _repo, _service, _settings, _db = shop
    customer = Customer.from_dict({"name": "Иванов Иван Иванович"})
    comment = ui.checkout_prompt("comment", customer, 1)
    comment_callbacks = [
        button.callback_data for row in comment.buttons for button in row
    ]
    assert "Шаг 6 из 6" in comment.plain_text()
    assert "co:comment_skip" in comment_callbacks
    assert "co:birthday_skip" not in comment_callbacks
    edit_menu = ui.edit_menu_screen(customer)
    edit_callbacks = [
        button.callback_data for row in edit_menu.buttons for button in row
    ]
    assert "co:edit:birthday" not in edit_callbacks


def test_order_greeting_for_new_year_and_birthday(shop, make_order):
    repo, _service, settings, _db = shop
    order, _product, _ = make_order()
    items = repo.get_order_items(order.id)
    zone = ZoneInfo(settings.timezone)

    holiday = replace(
        order,
        birthday="25.12",
        created_at=int(datetime(2026, 12, 25, 12, 0, tzinfo=zone).timestamp()),
    )
    holiday_text = ui.payment_screen(settings, holiday).plain_text()
    assert "С наступающим Новым годом" in holiday_text
    assert "с днём рождения" in holiday_text
    assert "Спасибо за заказ!" in holiday_text
    assert "Иван" in holiday_text
    assert "С наступающим Новым годом" in ui.order_detail_screen(
        settings, holiday, items
    ).plain_text()

    new_year = replace(
        order,
        birthday="02.01",
        created_at=int(datetime(2026, 1, 2, 12, 0, tzinfo=zone).timestamp()),
    )
    new_year_text = ui.payment_screen(settings, new_year).plain_text()
    assert "С Новым годом" in new_year_text
    assert "с днём рождения" in new_year_text
    assert "Спасибо за заказ!" in new_year_text

    no_birthday_holiday = replace(
        order,
        birthday="",
        created_at=int(datetime(2026, 12, 25, 12, 0, tzinfo=zone).timestamp()),
    )
    no_birthday_text = ui.payment_screen(settings, no_birthday_holiday).plain_text()
    assert "С наступающим Новым годом" in no_birthday_text
    assert "Спасибо за заказ!" in no_birthday_text
    assert "с днём рождения" not in no_birthday_text

    regular = replace(
        order,
        birthday="15.06",
        created_at=int(datetime(2026, 6, 15, 12, 0, tzinfo=zone).timestamp()),
    )
    regular_text = ui.payment_screen(settings, regular).plain_text()
    assert "с днём рождения" in regular_text
    assert "Новым годом" not in regular_text

    no_holiday = replace(
        order,
        birthday="",
        created_at=int(datetime(2026, 6, 20, 12, 0, tzinfo=zone).timestamp()),
    )
    no_holiday_text = ui.payment_screen(settings, no_holiday).plain_text()
    assert "с днём рождения" not in no_holiday_text
    assert "Новым годом" not in no_holiday_text


def test_delivery_screen_offers_three_methods_and_cdek_payable_on_receipt(shop):
    _repo, _service, settings, _db = shop
    customer = Customer.from_dict({"delivery": "cdek"})
    screen = ui.delivery_screen(settings, customer, 50_000)
    callbacks = [
        button.callback_data
        for row in screen.buttons
        for button in row
    ]
    assert callbacks == [
        "co:delivery:cdek",
        "co:delivery:yandex",
        "co:delivery:ozon",
        "co:back",
    ]
    text = screen.plain_text()
    assert "СДЭК" in text
    assert "при получении" in text
    assert "Яндекс" in text
    assert "Авито" not in text
    assert "ВБ" not in text
    assert "Озон" in text
    assert "500 ₽" in text
    assert "мелкая посылка — 300 ₽" in text
    assert "средняя — 500 ₽" in text
    assert "крупная — 1 000 ₽" in text
    assert "мелкая единица" not in text
    assert "каждая следующая" not in text
    assert "Почта" not in text
    assert "Курьер" not in text


def test_catalog_products_use_two_column_cards(shop):
    repo, _service, settings, _db = shop
    products = repo.products(active_only=True)
    screen = ui.catalog_screen(settings, products, 1, 1, 0)
    blocks = screen.rich_message().blocks
    cards = [block for block in blocks if isinstance(block, InputRichBlockPhoto)]
    assert len(cards) == (len(products) + 1) // 2
    assert all(isinstance(block.photo.media, BufferedInputFile) for block in cards)
    assert all(block.photo.media.data.startswith(b"\xff\xd8\xff") for block in cards)
    assert all(block.photo.media.filename.endswith(".jpg") for block in cards)

    card_buttons = [block for block in blocks if isinstance(block, InputRichBlockButtons)]
    assert len(card_buttons) == (len(products) + 1) // 2
    assert all(1 <= len(block.buttons) <= 2 for block in card_buttons)
    callbacks = [button.callback_data for block in card_buttons for button in block.buttons]
    assert len(callbacks) == len(products)
    assert all(callback and callback.startswith("prod:") for callback in callbacks)

    fallback = screen.plain_text()
    assert all(product.title in fallback for product in products)
    assert "Техника" in fallback

    fallback_markup = screen.fallback_markup()
    assert fallback_markup is not None
    fallback_callbacks = [
        button.callback_data
        for row in fallback_markup.inline_keyboard
        for button in row
    ]
    assert sum(callback and callback.startswith("prod:") for callback in fallback_callbacks) == len(products)
    assert not any(callback and callback.startswith("cat:") for callback in fallback_callbacks)


def _solid_photo(path, color):
    Image.new("RGB", (300, 200), color).save(path, format="PNG")
    return path


def test_catalog_uses_bundled_dejavu_fonts():
    assert Path(cards._font_path(False)).is_file()
    assert Path(cards._font_path(True)).is_file()
    assert Path(cards._font_path(False)).parent == cards.BUNDLED_FONTS_DIR
    assert Path(cards._font_path(True)).parent == cards.BUNDLED_FONTS_DIR


def test_catalog_card_border_wraps_photo_and_text(shop, tmp_path):
    repo, _service, _settings, _db = shop
    first, second, *_ = repo.products(active_only=True)
    red = _solid_photo(tmp_path / "red.png", (220, 20, 30))
    blue = _solid_photo(tmp_path / "blue.png", (20, 60, 220))

    data = cards.render_pair_cards(
        [first, second],
        photo_paths={first.id: red, second.id: blue},
    )
    image = Image.open(BytesIO(data)).convert("RGB")
    assert image.size == (
        cards.MARGIN * 2 + 2 * cards.CARD_W + cards.GAP,
        cards.CARD_H + cards.MARGIN * 2,
    )

    for index, expected_photo in enumerate(((220, 20, 30), (20, 60, 220))):
        x = cards.MARGIN + index * (cards.CARD_W + cards.GAP)
        top_border = image.getpixel((x + cards.CARD_W // 2, cards.MARGIN + 2))
        photo_pixel = image.getpixel(
            (x + cards.CARD_W // 2, cards.MARGIN + cards.BORDER + cards.PHOTO_H // 2)
        )
        bottom_border = image.getpixel(
            (x + cards.CARD_W // 2, cards.MARGIN + cards.CARD_H - 3)
        )
        assert all(abs(a - b) <= 24 for a, b in zip(top_border, cards.CARD_BORDER[:3]))
        assert all(abs(a - b) <= 24 for a, b in zip(photo_pixel, expected_photo))
        assert all(abs(a - b) <= 24 for a, b in zip(bottom_border, cards.CARD_BORDER[:3]))


def test_catalog_passes_photo_paths_into_card_image(shop, tmp_path):
    repo, _service, settings, _db = shop
    first, second, *_ = repo.products(active_only=True)
    first = replace(first, photo_file_id="photo-first")
    second = replace(second, photo_file_id="photo-second")
    green = _solid_photo(tmp_path / "green.png", (20, 200, 40))

    screen = ui.catalog_screen(
        settings,
        [first, second],
        1,
        1,
        0,
        photo_paths={first.id: green},
    )
    photos = [
        block
        for block in screen.rich_message().blocks
        if isinstance(block, InputRichBlockPhoto)
    ]
    assert len(photos) == 1
    media = photos[0].photo.media
    assert isinstance(media, BufferedInputFile)
    image = Image.open(BytesIO(media.data)).convert("RGB")
    pixel = image.getpixel(
        (cards.MARGIN + cards.CARD_W // 2, cards.MARGIN + cards.BORDER + cards.PHOTO_H // 2)
    )
    assert all(abs(a - b) <= 24 for a, b in zip(pixel, (20, 200, 40)))


def test_catalog_single_product_uses_single_card_width(shop):
    repo, _service, settings, _db = shop
    product = repo.products(active_only=True)[0]
    screen = ui.catalog_screen(settings, [product], 1, 1, 0)
    photos = [
        block
        for block in screen.rich_message().blocks
        if isinstance(block, InputRichBlockPhoto)
    ]
    assert len(photos) == 1
    media = photos[0].photo.media
    assert isinstance(media, BufferedInputFile)
    image = Image.open(BytesIO(media.data))
    assert image.size == (cards.MARGIN * 2 + cards.CARD_W, cards.CARD_H + cards.MARGIN * 2)

    buttons = [
        block
        for block in screen.rich_message().blocks
        if isinstance(block, InputRichBlockButtons)
    ]
    assert len(buttons) == 1
    assert len(buttons[0].buttons) == 1


def test_admin_edit_photo_prompt(shop):
    repo, _service, settings, _db = shop
    product = replace(repo.products(active_only=True)[0], photo_file_id=None)

    screen = ui.admin_edit_prompt("photo", product)
    text = screen.plain_text()
    assert "Изменить фото" in text
    assert "Сейчас: нет" in text
    assert "/skip" in text
    assert screen.rich_message().model_dump()["blocks"]


def test_catalog_banner_is_first_block_when_configured(shop):
    repo, _service, settings, _db = shop
    products = repo.products(active_only=True)
    screen = ui.catalog_screen(
        settings, products, 1, 1, 0, banner_file_id="test-banner"
    )
    dumped = screen.rich_message().model_dump()
    assert dumped["blocks"][0]["type"] == "photo"
    assert "Техника" in screen.rich_message().blocks[1].text


def test_menu_banner_is_first_block_when_configured(shop):
    _repo, service, settings, _db = shop
    menu = ui.menu_screen(settings, service.get_cart(2).count, banner_file_id="menu-banner")
    dumped = menu.rich_message().model_dump()
    assert dumped["blocks"][0]["type"] == "photo"


def test_menu_banner_from_local_file(shop, tmp_path):
    _repo, service, settings, _db = shop
    banner = _solid_photo(tmp_path / "menu.png", (10, 20, 30))
    menu = ui.menu_screen(settings, service.get_cart(2).count, banner_path=banner)
    first = menu.rich_message().blocks[0]
    assert isinstance(first, InputRichBlockPhoto)
    assert isinstance(first.photo.media, BufferedInputFile)
    assert first.photo.media.filename == "menu.png"


def test_catalog_banner_from_local_file(shop, tmp_path):
    repo, _service, settings, _db = shop
    products = repo.products(active_only=True)
    banner = _solid_photo(tmp_path / "catalog.png", (40, 50, 60))
    screen = ui.catalog_screen(settings, products, 1, 1, 0, banner_path=banner)
    first = screen.rich_message().blocks[0]
    assert isinstance(first, InputRichBlockPhoto)
    assert isinstance(first.photo.media, BufferedInputFile)
    assert first.photo.media.filename == "catalog.png"


def test_catalog_pagination_controls(shop):
    repo, service, settings, _db = shop
    products = repo.products(active_only=True)
    cart_count = service.get_cart(2).count

    first = ui.catalog_screen(settings, products, 1, 2, cart_count, total_products=12)
    callbacks = [b.callback_data for row in first.buttons for b in row]
    assert "catalog:2" in callbacks
    assert "catalog:0" not in callbacks
    assert "1 / 2" in [b.text for row in first.buttons for b in row]
    assert "Меню → Техника → Страница 1 из 2" in first.plain_text()

    second = ui.catalog_screen(settings, products, 2, 2, cart_count, total_products=12)
    callbacks = [b.callback_data for row in second.buttons for b in row]
    assert "catalog:1" in callbacks
    assert "catalog:3" not in callbacks


def test_main_menu_has_seller_chat_button(shop):
    _repo, service, settings, _db = shop
    cart = service.get_cart(2)

    settings.owner_username = "seller_shop"
    menu = ui.menu_screen(settings, cart.count)
    buttons = [button for row in menu.buttons for button in row]
    contact = next(button for button in buttons if button.text == "💬 Чат с продавцом")
    assert contact.url == "https://t.me/seller_shop"
    assert contact.callback_data is None

    settings.owner_username = ""
    settings.owner_id = 4242
    menu = ui.menu_screen(settings, cart.count)
    buttons = [button for row in menu.buttons for button in row]
    contact = next(button for button in buttons if button.text == "💬 Чат с продавцом")
    assert contact.url == "tg://user?id=4242"


def test_main_menu_opens_tekhnika_instead_of_categories(shop):
    repo, service, settings, _db = shop
    cart = service.get_cart(2)

    menu = ui.menu_screen(settings, cart.count)
    menu_buttons = [b for row in menu.buttons for b in row]
    assert any(b.text == "📱 Техника" and b.callback_data == "catalog" for b in menu_buttons)
    assert not any(b.callback_data and b.callback_data.startswith("cat:") for b in menu_buttons)

    catalog = ui.catalog_screen(settings, repo.products(active_only=True), 1, 1, cart.count)
    callbacks = [
        button.callback_data
        for block in catalog.rich_message().blocks
        if isinstance(block, InputRichBlockButtons)
        for button in block.buttons
    ]
    assert any(c and c.startswith("prod:") for c in callbacks)
    assert not any(c and c.startswith("cat:") for c in callbacks)


def test_price_on_request_products_are_not_added_to_cart(shop):
    repo, _service, settings, _db = shop
    product = repo.products(active_only=True)[0]
    product = replace(product, price_kopecks=0, discount_percent=0)

    catalog = ui.catalog_screen(settings, [product], 1, 1, 0)
    assert "Цена по запросу" in catalog.plain_text()

    screen = ui.product_screen(product, 1, 0, "catalog:1")
    callbacks = [button.callback_data for row in screen.buttons for button in row]
    assert not any(callback and callback.startswith("add:") for callback in callbacks)
    assert "Цена по запросу" in screen.plain_text()


def test_reply_markup_is_none_without_buttons():
    screen = ui.Screen(blocks=[ui.paragraph("test")])
    assert screen.reply_markup() is None
