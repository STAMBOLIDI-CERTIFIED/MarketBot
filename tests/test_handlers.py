from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from aiogram.types import (
    Birthdate,
    BotCommandScopeChat,
    BotCommandScopeDefault,
    BufferedInputFile,
    CallbackQuery,
    Chat,
    DirectMessagesTopic,
    Message,
    PhotoSize,
    RichBlockPhoto,
    RichMessage,
    User,
)

from shopbot import reports, ui
from shopbot.app import set_commands
from shopbot.handlers import BotHandlers, Ctx
from shopbot.models import OrderStatus
from shopbot.money import format_rub
from shopbot.renderer import Renderer


class FakeMessage:
    def __init__(self, message_id: int) -> None:
        self.message_id = message_id


class FakeBot:
    def __init__(self, birthdate: Birthdate | None = None) -> None:
        self.birthdate = birthdate
        self.requested_user_ids: list[int] = []

    async def get_chat(self, user_id: int):
        self.requested_user_ids.append(user_id)
        return SimpleNamespace(birthdate=self.birthdate)


class FakeRenderer:
    def __init__(self, bot=None) -> None:
        self.bot = bot
        self.message_id = 100
        self.sent: list[tuple[int, int | None, ui.Screen]] = []
        self.edited: list[tuple[int, int, ui.Screen]] = []
        self.deleted: list[tuple[int, int]] = []
        self.owner_notices: list[ui.Screen] = []
        self.buyer_notices: list[tuple[object, ui.Screen]] = []
        self.documents: list[tuple[str, bytes, str]] = []
        self.receipts: list[tuple[object, str, str]] = []

    async def send_screen(self, chat_id, topic_id, screen):
        self.message_id += 1
        self.sent.append((chat_id, topic_id, screen))
        return FakeMessage(self.message_id)

    async def edit_screen(self, chat_id, message_id, screen):
        self.edited.append((chat_id, message_id, screen))
        return True

    async def delete_message(self, chat_id, message_id):
        self.deleted.append((chat_id, message_id))
        return True

    async def notify_owner(self, screen):
        self.owner_notices.append(screen)
        self.message_id += 1
        return FakeMessage(self.message_id)

    async def notify_order(self, order, screen):
        self.buyer_notices.append((order, screen))
        return FakeMessage(self.message_id + 1)

    async def forward_receipt(self, order, file_id, file_type):
        self.receipts.append((order, file_id, file_type))
        return True

    async def send_owner_document(self, filename, content, caption):
        self.documents.append((filename, content, caption))
        return True


def buyer_ctx(user_id: int = 1) -> Ctx:
    return Ctx(
        user_id=user_id,
        username=f"buyer{user_id}",
        full_name="Иванов Иван Иванович",
        chat_id=1000 + user_id,
        chat_type="private",
        topic_id=None,
        is_dm=False,
        message_id=None,
    )


def owner_ctx(owner_id: int) -> Ctx:
    return Ctx(
        user_id=owner_id,
        username="owner",
        full_name="Продавец",
        chat_id=owner_id,
        chat_type="private",
        topic_id=None,
        is_dm=False,
        message_id=None,
    )


def private_message(user_id: int, text: str) -> Message:
    return Message(
        message_id=1,
        date=datetime.now(timezone.utc),
        chat=Chat(id=user_id, type="private"),
        from_user=User(id=user_id, is_bot=False, first_name="Пользователь"),
        text=text,
    )


class FakeCallback:
    id = "cb-1"
    chat_instance = "chat-instance"

    def __init__(
        self,
        user_id: int,
        data: str,
        *,
        message: Message | None = None,
        from_user: User | None = None,
    ) -> None:
        self.from_user = from_user or User(
            id=user_id, is_bot=False, first_name="Пользователь"
        )
        self.data = data
        self.message = message or private_message(user_id, "")
        self.answers: list[tuple[str | None, bool]] = []

    async def answer(self, text=None, show_alert=False):
        self.answers.append((text, show_alert))


def test_new_bot_message_deletes_previous_screen(shop):
    repo, service, settings, _db = shop
    renderer = FakeRenderer()
    handlers = BotHandlers(settings, repo, service, renderer)
    ctx = buyer_ctx()

    async def run():
        await handlers._route(ctx, "catalog")
        first_id = repo.get_session(ctx.user_id).message_id
        await handlers._show_menu(ctx)
        second_id = repo.get_session(ctx.user_id).message_id

        assert first_id != second_id
        assert renderer.deleted == [(ctx.chat_id, first_id)]

    asyncio.run(run())


def test_add_to_cart_edits_product_screen(shop):
    repo, service, settings, _db = shop
    renderer = FakeRenderer()
    handlers = BotHandlers(settings, repo, service, renderer)
    product = repo.products(active_only=True)[0]
    ctx = buyer_ctx()

    async def run():
        ctx.message_id = 55
        await handlers._route(ctx, f"add:{product.id}")

        assert renderer.edited
        assert renderer.edited[-1][:2] == (ctx.chat_id, 55)
        assert not renderer.sent

    asyncio.run(run())


def test_cart_clear_confirmation_clears_cart_without_error(shop):
    repo, service, settings, _db = shop
    settings.owner_id = 999
    renderer = FakeRenderer()
    handlers = BotHandlers(settings, repo, service, renderer)
    product = repo.products(active_only=True)[0]
    repo.add_to_cart(1, product.id, 1)
    repo.save_session(
        user_id=1,
        chat_id=1,
        topic_id=None,
        state="cart",
        data={"customer": {"name": "Иван"}, "checkout_token": "tok"},
        message_id=50,
    )
    callback = FakeCallback(1, "cart:clear_yes")

    async def run():
        await handlers.on_callback(callback)

    asyncio.run(run())
    assert callback.answers == [(None, False)]
    assert service.get_cart(1).is_empty
    session = repo.get_session(1)
    assert session is not None
    assert session.state == "cart"
    assert "customer" not in session.data
    assert "checkout_token" not in session.data
    screen = renderer.edited[-1][2]
    assert "Не получилось" not in screen.plain_text()
    assert "Корзина" in screen.plain_text()


def test_text_input_replaces_previous_bot_message(shop):
    repo, service, settings, _db = shop
    renderer = FakeRenderer()
    handlers = BotHandlers(settings, repo, service, renderer)
    product = repo.products(active_only=True)[0]
    ctx = buyer_ctx()

    async def run():
        await handlers._route(ctx, f"add:{product.id}")
        first_id = repo.get_session(ctx.user_id).message_id

        ctx.message_id = first_id
        await handlers._route(ctx, "checkout")
        await handlers._route(ctx, "consent:yes")

        ctx.message_id = None
        await handlers._on_text(ctx, "Иванов Иван Иванович")

        assert renderer.deleted == [(ctx.chat_id, first_id)]
        assert repo.get_session(ctx.user_id).message_id == renderer.message_id

    asyncio.run(run())


def test_checkout_without_telegram_birthday_skips_birthday_greeting_data(shop):
    repo, service, settings, _db = shop
    renderer = FakeRenderer(FakeBot())
    handlers = BotHandlers(settings, repo, service, renderer)
    product = repo.products(active_only=True)[0]

    async def run():
        ctx = buyer_ctx()
        await handlers._route(ctx, f"add:{product.id}")
        ctx.message_id = renderer.message_id
        await handlers._route(ctx, "checkout")
        ctx.message_id = renderer.message_id
        await handlers._route(ctx, "consent:yes")

        ctx.message_id = None
        await handlers._on_text(ctx, "Иванов Иван Иванович")
        await handlers._on_text(ctx, "+7 912 345-67-89")
        await handlers._on_text(ctx, "Москва")
        await handlers._on_text(ctx, "ул. Ленина, д. 1")

        ctx.message_id = renderer.message_id
        await handlers._route(ctx, "co:delivery:cdek")
        assert handlers._state(ctx) == "checkout_comment"
        ctx.message_id = renderer.message_id
        await handlers._route(ctx, "co:comment_skip")
        assert handlers._state(ctx) == "summary"
        assert handlers._data(ctx)["customer"]["birthday"] == ""

        ctx.message_id = renderer.message_id
        await handlers._route(ctx, "co:confirm")
        order = service.user_orders(ctx.user_id)[0]
        assert order.birthday == ""
        assert ctx.user_id in renderer.bot.requested_user_ids

    asyncio.run(run())


def test_buyer_checkout_and_owner_fulfillment(shop):
    repo, service, settings, _db = shop
    settings.owner_id = 999
    renderer = FakeRenderer(FakeBot(Birthdate(day=31, month=12)))
    handlers = BotHandlers(settings, repo, service, renderer)
    product = repo.products(active_only=True)[0]

    async def run():
        ctx = buyer_ctx()
        await handlers._route(ctx, f"add:{product.id}")
        assert handlers._state(ctx) == "cart"

        ctx.message_id = renderer.message_id
        await handlers._route(ctx, "checkout")
        assert handlers._state(ctx) == "consent"

        ctx.message_id = renderer.message_id
        await handlers._route(ctx, "consent:yes")
        assert handlers._state(ctx) == "checkout_name"

        ctx.message_id = None
        await handlers._on_text(ctx, "Иванов Иван Иванович")
        assert handlers._state(ctx) == "checkout_phone"

        await handlers._on_text(ctx, "+7 912 345-67-89")
        assert handlers._state(ctx) == "checkout_city"

        await handlers._on_text(ctx, "Москва")
        assert handlers._state(ctx) == "checkout_address"

        await handlers._on_text(ctx, "ул. Ленина, д. 1")
        assert handlers._state(ctx) == "checkout_delivery"

        ctx.message_id = renderer.message_id
        await handlers._route(ctx, "co:delivery:cdek")
        assert handlers._state(ctx) == "checkout_comment"

        ctx.message_id = None
        await handlers._on_text(ctx, "Позвоните за час")
        assert handlers._state(ctx) == "summary"
        assert ctx.user_id in renderer.bot.requested_user_ids

        ctx.message_id = renderer.message_id
        await handlers._route(ctx, "co:confirm")
        assert handlers._state(ctx) == "awaiting_payment"
        assert len(renderer.owner_notices) == 1

        order = service.user_orders(ctx.user_id)[0]
        assert order.status == OrderStatus.AWAITING_PAYMENT.value
        assert order.birthday == "31.12"
        assert service.get_cart(ctx.user_id).is_empty
        owner_message_id = service.get_order_view(order.id)[0].owner_message_id
        assert owner_message_id is not None

        ctx.message_id = renderer.message_id
        await handlers._route(ctx, f"pay:{order.id}")
        assert handlers._state(ctx) == "payment_payer"
        assert service.get_order_view(order.id)[0].status == OrderStatus.AWAITING_PAYMENT.value

        ctx.message_id = renderer.message_id
        await handlers._route(ctx, f"pay:self:{order.id}")
        assert handlers._state(ctx) == "receipt"
        order = service.get_order_view(order.id)[0]
        assert order.status == OrderStatus.AWAITING_PAYMENT.value
        assert order.payer_full_name == "Иванов Иван Иванович"
        assert order.payer_matches_recipient is True

        ctx.message_id = None
        await handlers._on_text(ctx, "готово")
        assert handlers._state(ctx) == "receipt"
        assert "Нужно приложить скрин оплаты" in renderer.sent[-1][2].plain_text()
        assert service.get_order_view(order.id)[0].status == OrderStatus.AWAITING_PAYMENT.value

        ctx.message_id = None
        await handlers._on_media(
            ctx,
            SimpleNamespace(
                photo=[SimpleNamespace(file_id="receipt-1")],
                document=None,
            ),
        )
        order = service.get_order_view(order.id)[0]
        assert order.status == OrderStatus.AWAITING_CONFIRMATION.value
        assert order.receipt_file_id == "receipt-1"
        assert handlers._state(ctx) == "awaiting_payment"
        assert len(renderer.receipts) == 1
        assert renderer.receipts[-1][0].public_number == order.public_number
        assert renderer.receipts[-1][1:] == ("receipt-1", "photo")
        assert any(
            chat_id == 999 and message_id == owner_message_id
            for chat_id, message_id, _screen in renderer.edited
        )

        await handlers._route(ctx, "orders:1")
        assert handlers._state(ctx) == "orders"

        ctx.message_id = renderer.message_id
        await handlers._route(ctx, f"order:open:{order.id}")
        assert handlers._state(ctx) == "order"

        owner = owner_ctx(999)
        await handlers._route(owner, f"owner:confirm:{order.id}")
        assert service.get_order_view(order.id)[0].status == OrderStatus.CONFIRMED.value
        assert any(
            chat_id == ctx.chat_id and "Ваш заказ подтверждён" in screen.plain_text()
            for chat_id, _message_id, screen in renderer.edited
        )

        await handlers._route(owner, f"owner:assembling:{order.id}")
        assert service.get_order_view(order.id)[0].status == OrderStatus.ASSEMBLING.value

        await handlers._route(owner, f"owner:ship:{order.id}")
        assert handlers._state(owner) == "admin_track"

        owner.message_id = None
        await handlers._on_text(owner, "TRACK-1")
        assert service.get_order_view(order.id)[0].status == OrderStatus.SHIPPED.value
        assert service.get_order_view(order.id)[0].track_number == "TRACK-1"

        await handlers._route(owner, f"owner:delivered:{order.id}")
        assert service.get_order_view(order.id)[0].status == OrderStatus.DELIVERED.value

        await handlers._route(owner, "admin:menu")
        assert handlers._state(owner) == "admin_menu"

        await handlers._route(owner, "admin:orders:all:1")
        assert handlers._state(owner) == "admin_orders"

        owner.message_id = renderer.message_id
        await handlers._route(owner, f"admin:order:{order.id}")
        assert handlers._state(owner) == "admin_order"

    asyncio.run(run())


def test_admin_orders_day_view_shows_items_and_date_input(shop, make_order):
    repo, service, settings, db = shop
    settings.owner_id = 999
    renderer = FakeRenderer()
    handlers = BotHandlers(settings, repo, service, renderer)
    zone = ZoneInfo(settings.timezone)
    first, first_product, _ = make_order(user_id=1, token="admin-day-1")
    second, _second_product, _ = make_order(
        user_id=2, qty=2, token="admin-day-2"
    )
    day_start = int(datetime(2026, 12, 23, 0, 0, tzinfo=zone).timestamp())
    next_start = int(datetime(2026, 12, 24, 0, 0, tzinfo=zone).timestamp())
    db.execute(
        "UPDATE orders SET created_at = ? WHERE id = ?",
        (day_start + 12 * 3600, first.id),
    )
    db.execute(
        "UPDATE orders SET created_at = ? WHERE id = ?",
        (next_start + 60, second.id),
    )
    owner = owner_ctx(999)

    async def run():
        await handlers._route(owner, "admin:orders:all:2026-12-23:1")
        screen = renderer.sent[-1][2]
        text = screen.plain_text()

        assert "Заказы за 23.12.2026" in text
        assert first.public_number in text
        assert second.public_number not in text
        assert first_product.title in text
        assert f"Заказов: 1  ·  Сумма: {format_rub(first.total_kopecks)}" in text
        assert any("Ждут оплаты (1)" in button.text for row in screen.buttons for button in row)
        callbacks = [
            button.callback_data for row in screen.buttons for button in row
        ]
        assert "admin:orders:all:2026-12-23:1" in callbacks

        owner.message_id = None
        await handlers._route(owner, f"admin:order:{first.id}")
        order_callbacks = [
            button.callback_data
            for row in renderer.sent[-1][2].buttons
            for button in row
        ]
        assert "admin:orders:all:2026-12-23:1" in order_callbacks

        owner.message_id = None
        await handlers._route(owner, "admin:orders_date:all:2026-12-23")
        assert handlers._state(owner) == "admin_orders_date"
        prompt_callbacks = [
            button.callback_data
            for row in renderer.sent[-1][2].buttons
            for button in row
        ]
        assert "admin:orders:all:2026-12-23:1" in prompt_callbacks

        owner.message_id = None
        await handlers._on_text(owner, "не дата")
        assert handlers._state(owner) == "admin_orders_date"
        assert "Не получилось разобрать дату" in renderer.sent[-1][2].plain_text()

        owner.message_id = None
        await handlers._on_text(owner, "23.12.2026")
        assert handlers._state(owner) == "admin_orders"
        date_text = renderer.sent[-1][2].plain_text()
        assert "Заказы за 23.12.2026" in date_text
        assert first_product.title in date_text

    asyncio.run(run())


def test_daily_report_sends_excel_and_marks_day_sent(shop, make_order, tmp_path):
    repo, service, settings, db = shop
    settings.owner_id = 999
    settings.daily_report_dir = tmp_path / "reports"
    renderer = FakeRenderer()
    handlers = BotHandlers(settings, repo, service, renderer)
    order, _product, _ = make_order(user_id=1, token="daily-report-send")
    zone = ZoneInfo(settings.daily_report_timezone)
    created_at = int(datetime(2026, 12, 23, 12, 0, tzinfo=zone).timestamp())
    db.execute(
        "UPDATE orders SET created_at = ? WHERE id = ?",
        (created_at, order.id),
    )

    async def run():
        sent = await handlers._send_daily_report(date(2026, 12, 23), mark_sent=True)
        assert sent
        assert len(renderer.documents) == 1
        filename, content, caption = renderer.documents[0]
        assert filename == "report_2026-12-23.xlsx"
        assert "Отчёт за 23.12.2026" in caption
        assert "Заказов: 1" in caption
        assert content[:2] == b"PK"
        assert (settings.daily_report_dir / filename).read_bytes() == content
        assert reports.last_sent_report_day(settings.daily_report_dir) == date(2026, 12, 23)

    asyncio.run(run())


def test_admin_report_button_sends_excel_for_today(shop, make_order, tmp_path):
    repo, service, settings, db = shop
    settings.owner_id = 999
    settings.daily_report_dir = tmp_path / "reports"
    renderer = FakeRenderer()
    handlers = BotHandlers(settings, repo, service, renderer)
    order, _product, _ = make_order(user_id=1, token="admin-report")
    zone = ZoneInfo(settings.daily_report_timezone)
    today = datetime.now(zone).date()
    day_start, _day_end = reports.business_day_bounds(
        today,
        hour=settings.daily_report_hour,
        timezone_name=settings.daily_report_timezone,
    )
    db.execute(
        "UPDATE orders SET created_at = ? WHERE id = ?",
        (day_start + 3600, order.id),
    )
    owner = owner_ctx(999)

    async def run():
        await handlers._route(owner, "admin:report")
        assert handlers._state(owner) == "admin_menu"
        assert len(renderer.documents) == 1
        filename, _content, caption = renderer.documents[0]
        assert filename == f"report_{today.isoformat()}.xlsx"
        assert "Excel-отчёт" in str(
            renderer.sent[-1][2].rich_message().model_dump()
        )
        assert "Заказов: 1" in caption
        assert reports.last_sent_report_day(settings.daily_report_dir) is None

    asyncio.run(run())


def test_channel_dm_uses_topic_user_and_continues_checkout(shop):
    repo, service, settings, _db = shop
    settings.owner_id = 999
    renderer = FakeRenderer()
    handlers = BotHandlers(settings, repo, service, renderer)
    product = repo.products(active_only=True)[0]

    customer = User(
        id=818439646,
        is_bot=False,
        first_name="Иван",
        last_name="Петров",
        username="buyer",
    )
    channel_bot = User(
        id=136817688,
        is_bot=True,
        first_name="Channel",
        username="Channel_Bot",
    )
    chat = Chat(id=-2075778878274, type="supergroup", is_direct_messages=True)
    topic = DirectMessagesTopic(topic_id=customer.id, user=customer)
    message = Message(
        message_id=1,
        date=datetime.now(timezone.utc),
        chat=chat,
        from_user=channel_bot,
        direct_messages_topic=topic,
    )
    callback = CallbackQuery(
        id="callback-1",
        from_user=channel_bot,
        chat_instance="chat-instance",
        message=message,
    )

    async def run():
        ctx = Ctx.from_message(message)
        callback_ctx = Ctx.from_callback(callback)
        assert ctx is not None
        assert callback_ctx is not None
        assert ctx.user_id == customer.id
        assert callback_ctx.user_id == customer.id
        assert ctx.is_dm and callback_ctx.is_dm

        dm_callback = FakeCallback(
            customer.id,
            f"add:{product.id}",
            message=message,
            from_user=channel_bot,
        )
        await handlers.on_callback(dm_callback)
        assert dm_callback.answers == [(None, False)]
        assert handlers._state(ctx) == "cart"

        ctx.message_id = renderer.message_id
        await handlers._route(ctx, "checkout")
        assert handlers._state(ctx) == "consent"

        ctx.message_id = renderer.message_id
        await handlers._route(ctx, "consent:yes")
        assert handlers._state(ctx) == "checkout_name"

        ctx.message_id = None
        await handlers._on_text(ctx, "Иванов Иван Иванович")
        assert handlers._state(ctx) == "checkout_phone"
        assert repo.get_session(customer.id).data["customer"]["name"] == "Иванов Иван Иванович"

    asyncio.run(run())


def test_private_chat_allows_buyers_to_order_but_hides_admin(shop):
    repo, service, settings, _db = shop
    settings.owner_id = 999
    renderer = FakeRenderer()
    handlers = BotHandlers(settings, repo, service, renderer)
    product = repo.products(active_only=True)[0]

    async def run():
        await handlers.on_message(private_message(1, "/start"))
        session = repo.get_session(1)
        assert session is not None
        assert session.state == "menu"

        screen = renderer.sent[-1][2]
        text = screen.plain_text()
        assert "Админка" not in text
        callbacks = [
            button.callback_data for row in screen.buttons for button in row
        ]
        assert "catalog" in callbacks
        assert "cart" in callbacks
        assert not any(
            callback and callback.startswith(("admin:", "owner:"))
            for callback in callbacks
        )

        add = FakeCallback(1, f"add:{product.id}")
        await handlers.on_callback(add)
        assert add.answers == [(None, False)]
        assert not service.get_cart(1).is_empty
        assert repo.get_session(1).state == "cart"

        checkout = FakeCallback(1, "checkout")
        await handlers.on_callback(checkout)
        assert checkout.answers == [(None, False)]
        assert repo.get_session(1).state == "consent"

        admin = FakeCallback(1, "admin:menu")
        await handlers.on_callback(admin)
        assert admin.answers == [(None, False)]
        assert repo.get_session(1).state == "consent"
        error_screen = renderer.edited[-1][2]
        assert "Доступно только продавцу." in error_screen.plain_text()
        admin_callbacks = [
            button.callback_data
            for row in error_screen.buttons
            for button in row
        ]
        assert "menu" in admin_callbacks
        assert not any(
            callback and callback.startswith(("admin:", "owner:"))
            for callback in admin_callbacks
        )

        await handlers.on_message(private_message(1, "/admin"))
        assert repo.get_session(1).state == "consent"
        message_screen = renderer.sent[-1][2]
        assert "Доступно только продавцу." in message_screen.plain_text()
        assert not any(
            button.callback_data and button.callback_data.startswith(("admin:", "owner:"))
            for row in message_screen.buttons
            for button in row
        )

        owner_action = FakeCallback(1, "owner:confirm:1")
        await handlers.on_callback(owner_action)
        assert owner_action.answers == [(None, False)]
        assert repo.get_session(1).state == "consent"
        assert "Доступно только продавцу." in renderer.edited[-1][2].plain_text()

    asyncio.run(run())


def test_set_commands_hides_admin_from_buyers_and_shows_to_owner():
    calls: list[tuple[list[object], object]] = []

    class CommandBot:
        async def set_my_commands(self, commands, scope=None):
            calls.append((commands, scope))
            return True

    async def run():
        await set_commands(CommandBot(), owner_id=999)

    asyncio.run(run())
    assert len(calls) == 2

    buyer_commands, buyer_scope = calls[0]
    assert isinstance(buyer_scope, BotCommandScopeDefault)
    buyer_names = [command.command for command in buyer_commands]
    assert "start" in buyer_names
    assert "admin" not in buyer_names

    owner_commands, owner_scope = calls[1]
    assert isinstance(owner_scope, BotCommandScopeChat)
    assert owner_scope.chat_id == 999
    owner_names = [command.command for command in owner_commands]
    assert "start" in owner_names
    assert "admin" in owner_names


def test_owner_start_opens_admin_order_shortcuts(shop):
    repo, service, settings, _db = shop
    settings.owner_id = 999
    renderer = FakeRenderer()
    handlers = BotHandlers(settings, repo, service, renderer)

    async def run():
        await handlers.on_message(private_message(999, "/start"))
        session = repo.get_session(999)
        assert session is not None
        assert session.state == "admin_menu"

        screen = renderer.sent[-1][2]
        text = screen.plain_text()
        assert "Админка" in text
        assert "Каталог" not in text
        callbacks = [
            button.callback_data for row in screen.buttons for button in row
        ]
        assert "admin:orders:all:today:1" in callbacks
        assert "admin:orders:all:yesterday:1" in callbacks
        assert "admin:orders:all:all:1" in callbacks

        owner = owner_ctx(999)
        await handlers._route(owner, "menu")
        assert handlers._state(owner) == "admin_menu"

    asyncio.run(run())


def test_admin_orders_shortcuts_filter_today_yesterday_and_all(shop, make_order):
    repo, service, settings, db = shop
    settings.owner_id = 999
    renderer = FakeRenderer()
    handlers = BotHandlers(settings, repo, service, renderer)
    zone = ZoneInfo(settings.daily_report_timezone)
    today = datetime.now(zone).date()
    orders = []
    for offset, token, user_id in (
        (0, "shortcut-today", 101),
        (1, "shortcut-yesterday", 102),
        (2, "shortcut-older", 103),
    ):
        order, _product, _created = make_order(user_id=user_id, token=token)
        day = today - timedelta(days=offset)
        start, _end = reports.business_day_bounds(
            day,
            hour=settings.daily_report_hour,
            timezone_name=settings.daily_report_timezone,
        )
        db.execute(
            "UPDATE orders SET created_at = ? WHERE id = ?",
            (start + 3600, order.id),
        )
        orders.append(order)
    owner = owner_ctx(999)

    async def run():
        for token, expected in (
            ("today", [orders[0]]),
            ("yesterday", [orders[1]]),
            ("all", orders),
        ):
            owner.message_id = None
            await handlers._route(owner, f"admin:orders:all:{token}:1")
            assert handlers._state(owner) == "admin_orders"
            text = renderer.sent[-1][2].plain_text()
            assert f"Заказов: {len(expected)}" in text
            for order in orders:
                if order in expected:
                    assert order.public_number in text
                else:
                    assert order.public_number not in text

    asyncio.run(run())


def test_admin_can_change_product_delivery_size(shop):
    repo, service, settings, _db = shop
    settings.owner_id = 999
    renderer = FakeRenderer()
    handlers = BotHandlers(settings, repo, service, renderer)
    product = repo.products(active_only=True)[0]
    owner = owner_ctx(999)

    async def run():
        owner.message_id = renderer.message_id
        await handlers._route(owner, f"admin:edit:{product.id}:delivery_size")
        assert renderer.edited
        assert "Размер для доставки" in renderer.edited[-1][2].plain_text()

        owner.message_id = renderer.message_id
        await handlers._route(owner, f"admin:setdelivery:{product.id}:large")
        assert repo.get_product(product.id).delivery_size == "large"

    asyncio.run(run())


def test_catalog_callback_opens_catalog(shop):
    repo, service, settings, _db = shop
    settings.owner_id = 999
    renderer = FakeRenderer()
    handlers = BotHandlers(settings, repo, service, renderer)

    async def run():
        ctx = buyer_ctx()
        await handlers._route(ctx, "catalog")
        assert handlers._state(ctx) == "catalog"
        assert renderer.sent or renderer.edited

    asyncio.run(run())


def test_catalog_paginates_six_products_and_keeps_page_on_back(shop):
    repo, service, settings, _db = shop
    category = repo.categories()[0]
    for index in range(5):
        repo.create_product(
            category_id=category.id,
            title=f"Товар {index + 1}",
            description="",
            price_kopecks=10_000,
            discount_percent=0,
            stock=5,
            photo_file_id=None,
        )
    settings.owner_id = 999
    renderer = FakeRenderer()
    handlers = BotHandlers(settings, repo, service, renderer)

    async def run():
        ctx = buyer_ctx()
        await handlers._route(ctx, "catalog")
        assert handlers._state(ctx) == "catalog"
        screen = renderer.sent[-1][2]
        rows = screen.fallback_buttons if screen.fallback_buttons is not None else screen.buttons
        buttons = [button for row in rows for button in row]
        product_buttons = [
            button
            for button in buttons
            if button.callback_data and button.callback_data.startswith("prod:")
        ]
        assert len(product_buttons) == 6
        assert any(button.callback_data == "catalog:2" for button in buttons)
        assert not any(
            button.callback_data and button.callback_data.startswith("cat:")
            for button in buttons
        )

        await handlers._route(ctx, "catalog:2")
        assert handlers._state(ctx) == "catalog"
        second_screen = renderer.sent[-1][2]
        second_rows = (
            second_screen.fallback_buttons
            if second_screen.fallback_buttons is not None
            else second_screen.buttons
        )
        second_buttons = [button for row in second_rows for button in row]
        second_products = [
            button
            for button in second_buttons
            if button.callback_data and button.callback_data.startswith("prod:")
        ]
        assert len(second_products) == 2
        assert any(button.callback_data == "catalog:1" for button in second_buttons)
        assert second_products[0].callback_data.endswith(":2")

        await handlers._route(ctx, second_products[0].callback_data)
        assert handlers._state(ctx) == "product"
        product_screen = renderer.sent[-1][2]
        product_callbacks = [
            button.callback_data
            for row in product_screen.buttons
            for button in row
        ]
        assert "catalog:2" in product_callbacks

    asyncio.run(run())


def test_payment_for_another_person_requires_fio_and_screenshot(shop, make_order):
    repo, service, settings, _db = shop
    settings.owner_id = 999
    renderer = FakeRenderer()
    handlers = BotHandlers(settings, repo, service, renderer)
    order, _product, _created = make_order()
    ctx = buyer_ctx()

    async def run():
        await handlers._route(ctx, f"pay:{order.id}")
        assert handlers._state(ctx) == "payment_payer"
        payer_screen = renderer.sent[-1][2]
        callbacks = [
            button.callback_data for row in payer_screen.buttons for button in row
        ]
        assert f"pay:self:{order.id}" in callbacks
        assert f"pay:other:{order.id}" in callbacks
        assert "ФИО получателя: Иванов Иван Иванович" in payer_screen.plain_text()

        await handlers._on_media(
            ctx,
            SimpleNamespace(
                photo=[SimpleNamespace(file_id="too-early")],
                document=None,
            ),
        )
        assert handlers._state(ctx) == "payment_payer"
        assert "Сначала выберите вариант" in renderer.sent[-1][2].plain_text()
        current = service.get_order_view(order.id)[0]
        assert current.status == OrderStatus.AWAITING_PAYMENT.value
        assert current.receipt_file_id is None

        await handlers._route(ctx, f"pay:other:{order.id}")
        assert handlers._state(ctx) == "payment_payer_name"
        current = service.get_order_view(order.id)[0]
        assert current.payer_full_name == ""

        await handlers._on_text(ctx, "Петров Пётр")
        assert handlers._state(ctx) == "payment_payer_name"
        assert "Укажите ФИО полностью" in renderer.sent[-1][2].plain_text()
        assert service.get_order_view(order.id)[0].payer_full_name == ""

        await handlers._on_text(ctx, "Петров Пётр Петрович")
        assert handlers._state(ctx) == "receipt"
        current = service.get_order_view(order.id)[0]
        assert current.status == OrderStatus.AWAITING_PAYMENT.value
        assert current.payer_full_name == "Петров Пётр Петрович"
        assert current.payer_matches_recipient is False
        receipt_text = renderer.sent[-1][2].plain_text()
        assert current.public_number in receipt_text
        assert "Плательщик: Петров Пётр Петрович" in receipt_text
        assert "другое лицо" in receipt_text

        await handlers._on_text(ctx, "скрин позже")
        assert service.get_order_view(order.id)[0].status == OrderStatus.AWAITING_PAYMENT.value
        assert "Нужно приложить скрин оплаты" in renderer.sent[-1][2].plain_text()

        await handlers._on_media(
            ctx,
            SimpleNamespace(
                photo=None,
                document=SimpleNamespace(file_id="receipt-other"),
            ),
        )
        current = service.get_order_view(order.id)[0]
        assert current.status == OrderStatus.AWAITING_CONFIRMATION.value
        assert current.receipt_file_id == "receipt-other"
        assert current.receipt_type == "document"
        assert handlers._state(ctx) == "awaiting_payment"
        assert len(renderer.receipts) == 1
        forwarded = renderer.receipts[-1][0]
        assert forwarded.public_number == current.public_number
        assert forwarded.payer_full_name == "Петров Пётр Петрович"
        assert renderer.receipts[-1][1:] == ("receipt-other", "document")

        owner = owner_ctx(999)
        await handlers._route(owner, f"owner:receipt:{order.id}")
        assert len(renderer.receipts) == 2
        assert renderer.receipts[-1][0].public_number == current.public_number
        assert renderer.receipts[-1][1:] == ("receipt-other", "document")

        owner_card = ui.owner_order_screen(
            settings, current, repo.get_order_items(order.id)
        )
        card_text = owner_card.plain_text()
        assert "Петров Пётр Петрович (другое лицо)" in card_text
        assert "Скрин оплаты" in card_text
        card_callbacks = [
            button.callback_data for row in owner_card.buttons for button in row
        ]
        assert f"owner:receipt:{order.id}" in card_callbacks

    asyncio.run(run())


def test_legacy_awaiting_confirmation_order_can_add_payer_and_receipt(shop, make_order):
    repo, service, settings, _db = shop
    settings.owner_id = 999
    renderer = FakeRenderer()
    handlers = BotHandlers(settings, repo, service, renderer)
    order, _product, _created = make_order()
    service.claim_payment(order.id, order.user_id)
    ctx = buyer_ctx()

    async def run():
        await handlers._route(ctx, f"receipt:{order.id}")
        assert handlers._state(ctx) == "payment_payer"
        assert "ФИО получателя: Иванов Иван Иванович" in renderer.sent[-1][2].plain_text()

        await handlers._route(ctx, f"pay:self:{order.id}")
        assert handlers._state(ctx) == "receipt"
        current = service.get_order_view(order.id)[0]
        assert current.payer_full_name == "Иванов Иван Иванович"
        assert current.payer_matches_recipient is True

        await handlers._on_media(
            ctx,
            SimpleNamespace(
                photo=None,
                document=SimpleNamespace(file_id="legacy-receipt"),
            ),
        )
        current = service.get_order_view(order.id)[0]
        assert current.status == OrderStatus.AWAITING_CONFIRMATION.value
        assert current.receipt_file_id == "legacy-receipt"
        assert renderer.receipts[-1][1:] == ("legacy-receipt", "document")

    asyncio.run(run())


def test_forward_receipt_caption_identifies_order_and_payer(shop, make_order):
    _repo, service, settings, _db = shop
    settings.owner_id = 999
    order, _product, _created = make_order()
    order = service.set_payment_payer(
        order.id,
        order.user_id,
        payer_full_name="Петров Пётр Петрович",
        matches_recipient=False,
    )
    calls: list[tuple[str, dict]] = []

    class Bot:
        async def send_photo(self, **kwargs):
            calls.append(("photo", kwargs))

        async def send_document(self, **kwargs):
            calls.append(("document", kwargs))

    renderer = Renderer(Bot(), settings)

    async def run():
        assert await renderer.forward_receipt(order, "file-1", "photo") is True

    asyncio.run(run())
    kind, kwargs = calls[0]
    caption = kwargs["caption"]
    assert kind == "photo"
    assert kwargs["chat_id"] == 999
    assert kwargs["photo"] == "file-1"
    assert f"Скрин оплаты по заказу {order.public_number}" in caption
    assert f"Сумма: {format_rub(order.total_kopecks)}" in caption
    assert "Плательщик: Петров Пётр Петрович (другое лицо)" in caption
    assert f"Получатель: {order.customer_name}" in caption
    assert f"Телефон: {order.phone}" in caption


def test_renderer_reuses_uploaded_media_file_id(shop):
    _repo, _service, settings, _db = shop
    sent: list[dict] = []

    class Bot:
        async def send_rich_message(self, **kwargs):
            sent.append(kwargs)
            return Message(
                message_id=1,
                date=datetime(2026, 1, 1, tzinfo=timezone.utc),
                chat=Chat(id=1, type="private"),
                rich_message=RichMessage(
                    blocks=[
                        RichBlockPhoto(
                            photo=[
                                PhotoSize(
                                    file_id="file-id-1",
                                    file_unique_id="unique-1",
                                    width=10,
                                    height=10,
                                )
                            ]
                        )
                    ]
                ),
            )

    renderer = Renderer(Bot(), settings)
    screen = ui.Screen(
        blocks=[ui.photo(BufferedInputFile(b"image-bytes", "card.jpg"))],
        fallback="card",
    )

    async def run():
        await renderer.send_screen(1, None, screen)
        await renderer.send_screen(1, None, screen)

    asyncio.run(run())
    first_media = sent[0]["rich_message"].blocks[0].photo.media
    second_media = sent[1]["rich_message"].blocks[0].photo.media
    assert second_media == "file-id-1"
    assert first_media is not second_media


def test_callback_is_answered_before_rendering_catalog(shop):
    _repo, _service, settings, _db = shop
    settings.owner_id = 55
    renderer = FakeRenderer()
    handlers = BotHandlers(settings, _repo, _service, renderer)
    events: list[str] = []

    class Callback:
        id = "cb-1"
        data = "catalog"
        chat_instance = "chat-instance"

        def __init__(self):
            self.from_user = User(id=55, is_bot=False, first_name="Иван")
            self.message = Message(
                message_id=10,
                date=datetime(2026, 1, 1, tzinfo=timezone.utc),
                chat=Chat(id=1000, type="private"),
                from_user=self.from_user,
            )

        async def answer(self, text=None, show_alert=False):
            events.append("answer")

    original_edit = renderer.edit_screen

    async def edit_screen(chat_id, message_id, screen):
        events.append("edit")
        return await original_edit(chat_id, message_id, screen)

    renderer.edit_screen = edit_screen

    async def run():
        await handlers.on_callback(Callback())

    asyncio.run(run())
    assert events[:2] == ["answer", "edit"]
