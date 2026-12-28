from __future__ import annotations

import asyncio
import logging
import secrets
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from aiogram import Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import CallbackQuery, Message

from . import reports, ui
from .config import Settings
from .db import DATABASE_ERRORS, INTEGRITY_ERRORS
from .errors import CartError, OrderError, ShopError, StockError, ValidationError
from .models import (
    Customer,
    DeliveryMethod,
    DeliverySize,
    Order,
    OrderStatus,
    Product,
    State,
)
from .photos import PhotoCache
from .renderer import Renderer
from .repository import Repository
from .services import ShopService
from .utils import tz
from .validation import (
    validate_address,
    validate_birthday,
    validate_category_title,
    validate_city,
    validate_comment,
    validate_discount,
    validate_name,
    validate_payer_name,
    validate_phone,
    validate_price,
    validate_product_description,
    validate_product_title,
    validate_stock,
    validate_track,
)

logger = logging.getLogger(__name__)

PER_PAGE_ORDERS = 5
PER_PAGE_ADMIN_ORDERS = 8
PER_PAGE_PRODUCTS = 8
PER_PAGE_CATALOG = 6

CHECKOUT_STATES = {
    "name": State.CHECKOUT_NAME.value,
    "phone": State.CHECKOUT_PHONE.value,
    "city": State.CHECKOUT_CITY.value,
    "address": State.CHECKOUT_ADDRESS.value,
    "delivery": State.CHECKOUT_DELIVERY.value,
    "comment": State.CHECKOUT_COMMENT.value,
}

BACK_TARGETS = {
    State.CHECKOUT_NAME.value: "cart",
    State.CHECKOUT_PHONE.value: "name",
    State.CHECKOUT_CITY.value: "phone",
    State.CHECKOUT_ADDRESS.value: "city",
    State.CHECKOUT_DELIVERY.value: "address",
    State.CHECKOUT_COMMENT.value: "delivery",
    State.SUMMARY.value: "cart",
    State.CONSENT.value: "cart",
}

EDIT_FIELD_DB = {
    "title": "title",
    "description": "description",
    "price": "price_kopecks",
    "discount": "discount_percent",
    "stock": "stock",
    "photo": "photo_file_id",
    "category": "category_id",
    "delivery_size": "delivery_size",
}

KNOWN_STATUSES = {status.value for status in OrderStatus}
PRIVATE_ONLY_MESSAGE = "Бот работает только в личных сообщениях канала."


class CallbackAlert(Exception):
    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.text = text


def _pages(total: int, per_page: int) -> int:
    return max(1, (total + per_page - 1) // per_page)


def _parse_order_date(raw: str) -> date | None:
    value = raw.strip()
    for fmt in ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def _int(value: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise CallbackAlert("Кнопка устарела. Откройте меню заново.") from exc


@dataclass(slots=True)
class Ctx:
    user_id: int
    username: str | None
    full_name: str
    chat_id: int
    chat_type: str
    topic_id: int | None
    is_dm: bool
    message_id: int | None
    _session_cache: Any = field(default=None, init=False, repr=False, compare=False)
    _session_loaded: bool = field(default=False, init=False, repr=False, compare=False)

    @classmethod
    def from_message(cls, message: Message) -> "Ctx | None":
        topic = message.direct_messages_topic
        # In channel direct messages the channel owner can write on behalf of
        # the channel, which makes from_user the shared Channel_Bot account.
        # The topic user is the real customer whose conversation this is.
        user = topic.user if topic and topic.user else message.from_user
        if user is None:
            return None
        chat = message.chat
        return cls(
            user_id=user.id,
            username=user.username,
            full_name=user.full_name,
            chat_id=chat.id,
            chat_type=chat.type,
            topic_id=topic.topic_id if topic else None,
            is_dm=bool(getattr(chat, "is_direct_messages", False) or topic is not None),
            message_id=None,
        )

    @classmethod
    def from_callback(cls, callback: CallbackQuery) -> "Ctx | None":
        message = callback.message
        if not isinstance(message, Message):
            return None
        topic = message.direct_messages_topic
        user = topic.user if topic and topic.user else callback.from_user
        chat = message.chat
        return cls(
            user_id=user.id,
            username=user.username,
            full_name=user.full_name,
            chat_id=chat.id,
            chat_type=chat.type,
            topic_id=topic.topic_id if topic else None,
            is_dm=bool(getattr(chat, "is_direct_messages", False) or topic is not None),
            message_id=message.message_id,
        )


class BotHandlers:
    def __init__(
        self,
        settings: Settings,
        repo: Repository,
        service: ShopService,
        renderer: Renderer,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.service = service
        self.renderer = renderer
        bot = getattr(renderer, "bot", None)
        self.photo_cache = (
            PhotoCache(bot, Path(settings.db_path).parent / "photo_cache")
            if bot is not None
            else None
        )
        self.router = Router(name="shop")
        self.router.message.register(self.on_message)
        self.router.callback_query.register(self.on_callback)

    # ---------- session ----------

    def _session(self, ctx: Ctx):
        if not ctx._session_loaded:
            ctx._session_cache = self.repo.get_session(ctx.user_id)
            ctx._session_loaded = True
        return ctx._session_cache

    def _state(self, ctx: Ctx) -> str:
        session = self._session(ctx)
        return session.state if session else State.MENU.value

    def _data(self, ctx: Ctx) -> dict[str, Any]:
        session = self._session(ctx)
        return dict(session.data) if session else {}

    async def _telegram_birthday(self, user_id: int) -> str:
        bot = getattr(self.renderer, "bot", None)
        if bot is None:
            return ""
        try:
            chat = await bot.get_chat(user_id)
        except TelegramAPIError as exc:
            logger.info("telegram birthdate is unavailable for user %s: %s", user_id, exc)
            return ""
        birthdate = getattr(chat, "birthdate", None)
        if birthdate is None:
            return ""
        try:
            return validate_birthday(f"{birthdate.day:02d}.{birthdate.month:02d}")
        except (AttributeError, TypeError, ValueError, ValidationError):
            logger.warning("telegram returned invalid birthdate for user %s", user_id)
            return ""

    def _save(
        self,
        ctx: Ctx,
        state: str,
        data: dict[str, Any],
        message_id: int | None = None,
    ) -> None:
        existing = self._session(ctx)
        if (
            message_id is None
            and existing is not None
            and existing.chat_id == ctx.chat_id
            and existing.topic_id == ctx.topic_id
        ):
            message_id = existing.message_id
        saved = self.repo.save_session(
            user_id=ctx.user_id,
            chat_id=ctx.chat_id,
            topic_id=ctx.topic_id,
            state=state,
            data=data,
            message_id=message_id,
        )
        ctx._session_cache = saved
        ctx._session_loaded = True

    # ---------- rendering ----------

    def _tracked_message_id(self, ctx: Ctx) -> int | None:
        existing = self._session(ctx)
        if (
            existing is not None
            and existing.chat_id == ctx.chat_id
            and existing.topic_id == ctx.topic_id
        ):
            return existing.message_id
        return None

    async def _respond(
        self,
        ctx: Ctx,
        screen: ui.Screen,
        state: str,
        data: dict[str, Any],
    ) -> int | None:
        tracked = self._tracked_message_id(ctx)
        if ctx.message_id is not None:
            if await self.renderer.edit_screen(ctx.chat_id, ctx.message_id, screen):
                self._save(ctx, state, data, ctx.message_id)
                if tracked is not None and tracked != ctx.message_id:
                    await self.renderer.delete_message(ctx.chat_id, tracked)
                return ctx.message_id
            old_ids = {message_id for message_id in (ctx.message_id, tracked) if message_id}
        else:
            old_ids = {tracked} if tracked is not None else set()
        return await self._send_replacement(ctx, screen, state, data, old_ids)

    async def _respond_new(
        self,
        ctx: Ctx,
        screen: ui.Screen,
        state: str,
        data: dict[str, Any],
    ) -> int | None:
        tracked = self._tracked_message_id(ctx)
        old_ids = {
            message_id for message_id in (ctx.message_id, tracked) if message_id
        }
        return await self._send_replacement(ctx, screen, state, data, old_ids)

    async def _send_replacement(
        self,
        ctx: Ctx,
        screen: ui.Screen,
        state: str,
        data: dict[str, Any],
        old_ids: set[int],
    ) -> int | None:
        message = await self.renderer.send_screen(ctx.chat_id, ctx.topic_id, screen)
        message_id = message.message_id if message else None
        if message_id is None:
            self._save(ctx, state, data)
            return None
        self._save(ctx, state, data, message_id)
        old_ids.discard(message_id)
        for old_id in old_ids:
            await self.renderer.delete_message(ctx.chat_id, old_id)
        return message_id

    def _menu(self, ctx: Ctx, note: str | None = None) -> ui.Screen:
        return ui.menu_screen(
            self.settings,
            self.repo.cart_count(ctx.user_id),
            title=note or "Здравствуйте!",
            banner_file_id=self.settings.menu_banner_file_id,
            banner_path=self.settings.menu_banner_path,
        )

    def _cart_count(self, ctx: Ctx) -> int:
        return self.repo.cart_count(ctx.user_id)

    def _is_owner_private(self, ctx: Ctx) -> bool:
        return (
            ctx.chat_type == "private"
            and not ctx.is_dm
            and ctx.user_id == self.settings.owner_id
        )

    def _is_blocked_private(self, ctx: Ctx) -> bool:
        return (
            ctx.chat_type == "private"
            and not ctx.is_dm
            and ctx.user_id != self.settings.owner_id
        )

    # ---------- message entry ----------

    async def on_message(self, message: Message) -> None:
        ctx = Ctx.from_message(message)
        if ctx is None:
            return
        if ctx.chat_type != "private" and not ctx.is_dm:
            return
        if self._is_blocked_private(ctx):
            try:
                await self.renderer.send_screen(
                    ctx.chat_id,
                    None,
                    ui.private_only_screen(PRIVATE_ONLY_MESSAGE),
                )
            except Exception:
                logger.exception("failed to send private access notice")
            return
        try:
            if message.photo or message.document:
                await self._on_media(ctx, message)
                return
            if message.contact and message.contact.phone_number:
                await self._on_contact(ctx, message)
                return
            text = (message.text or "").strip()
            if not text:
                if self._is_owner_private(ctx):
                    await self._admin_menu(ctx, note="Выберите действие кнопкой.")
                else:
                    await self._respond_new(
                        ctx,
                        self._menu(ctx, "Выберите действие кнопкой."),
                        State.MENU.value,
                        self._data(ctx),
                    )
                return
            if text.startswith("/"):
                await self._on_command(ctx, text)
                return
            await self._on_text(ctx, text)
        except ValidationError as exc:
            await self._respond_new(
                ctx,
                ui.error_screen(exc.message),
                self._state(ctx),
                self._data(ctx),
            )
        except ShopError as exc:
            await self._respond_new(
                ctx,
                ui.error_screen(exc.message),
                self._state(ctx),
                self._data(ctx),
            )
        except Exception:
            logger.exception("message handler failed")
            await self._respond_new(
                ctx,
                ui.error_screen("Что-то пошло не так. Попробуйте ещё раз."),
                State.MENU.value,
                {},
            )

    async def _on_command(self, ctx: Ctx, text: str) -> None:
        command = text.split()[0].lower().split("@", 1)[0]
        if command in {"/start", "/menu"}:
            await self._show_menu(ctx)
            return
        if command == "/help":
            await self._show_help(ctx)
            return
        if command == "/cancel":
            await self._cancel_flow(ctx)
            return
        if command == "/admin":
            await self._admin_menu(ctx)
            return
        if command == "/id":
            await self._show_ids(ctx)
            return
        await self._show_menu(ctx, "Неизвестная команда. Выберите действие кнопкой.")

    async def _show_menu(self, ctx: Ctx, note: str | None = None) -> None:
        if self._is_owner_private(ctx):
            await self._admin_menu(ctx, note=note)
            return
        await self._respond(
            ctx,
            self._menu(ctx, note),
            State.MENU.value,
            self._data(ctx),
        )

    async def _show_help(self, ctx: Ctx) -> None:
        if self._is_owner_private(ctx):
            await self._admin_menu(ctx)
            return
        screen = ui.help_screen(self.settings)
        await self._respond(ctx, screen, State.HELP.value, self._data(ctx))

    async def _cancel_flow(self, ctx: Ctx) -> None:
        if self._is_owner_private(ctx):
            await self._admin_menu(ctx, note="Действие отменено.")
            return
        await self._respond_new(
            ctx,
            self._menu(ctx, "Действие отменено."),
            State.MENU.value,
            {},
        )

    async def _show_ids(self, ctx: Ctx) -> None:
        lines = [
            f"Telegram ID: {ctx.user_id}",
            f"Chat ID: {ctx.chat_id}",
        ]
        if ctx.topic_id:
            lines.append(f"Topic ID: {ctx.topic_id}")
        lines.append("Чат: личные сообщения канала" if ctx.is_dm else f"Тип чата: {ctx.chat_type}")
        if ctx.user_id == self.settings.owner_id:
            lines.append(f"OWNER_ID: {self.settings.owner_id}")
            if self.settings.channel_id:
                lines.append(f"CHANNEL_ID: {self.settings.channel_id}")
        screen = ui.Screen(
            blocks=[ui.heading("Идентификаторы"), ui.paragraph("\n".join(lines))],
            fallback="<b>Идентификаторы</b>\n" + "\n".join(ui.esc(line) for line in lines),
        )
        await self._respond_new(ctx, screen, self._state(ctx), self._data(ctx))

    async def _on_contact(self, ctx: Ctx, message: Message) -> None:
        if self._state(ctx) != State.CHECKOUT_PHONE.value:
            if self._is_owner_private(ctx):
                await self._admin_menu(ctx, note="Выберите действие кнопкой.")
            else:
                await self._respond_new(
                    ctx,
                    self._menu(ctx, "Контакт можно отправить на шаге ввода телефона."),
                    State.MENU.value,
                    self._data(ctx),
                )
            return
        await self._text_phone(ctx, message.contact.phone_number if message.contact else "")

    # ---------- callback entry ----------

    async def on_callback(self, callback: CallbackQuery) -> None:
        ctx = Ctx.from_callback(callback)
        if ctx is None:
            await self._answer(callback, "Эта кнопка устарела. Откройте меню заново.", True)
            return
        if ctx.chat_type != "private" and not ctx.is_dm:
            await self._answer(callback, "Этот чат не поддерживается.", True)
            return
        if self._is_blocked_private(ctx):
            await self._answer(callback, PRIVATE_ONLY_MESSAGE, True)
            return
        await self._answer(callback)
        try:
            data = callback.data or ""
            if not data:
                raise CallbackAlert("Кнопка устарела. Откройте меню заново.")
            await self._route(ctx, data)
        except CallbackAlert as exc:
            await self._show_callback_error(ctx, exc.text)
            return
        except ShopError as exc:
            await self._show_callback_error(ctx, getattr(exc, "message", str(exc)))
            return
        except Exception:
            logger.exception("callback handler failed")
            await self._show_callback_error(
                ctx, "Что-то пошло не так. Попробуйте ещё раз."
            )
            return

    async def _show_callback_error(self, ctx: Ctx, message: str) -> None:
        screen = ui.error_screen(message, back_data="menu")
        try:
            await self._respond(ctx, screen, self._state(ctx), self._data(ctx))
        except Exception:
            logger.exception("failed to show callback error")

    async def _answer(
        self,
        callback: CallbackQuery,
        text: str | None = None,
        alert: bool = False,
    ) -> None:
        try:
            await callback.answer(text=text, show_alert=alert)
        except TelegramBadRequest as exc:
            logger.debug("answer callback failed: %s", exc.message)

    async def _route(self, ctx: Ctx, data: str) -> None:
        if data == "menu":
            await self._show_menu(ctx)
            return
        if data == "catalog":
            await self._show_catalog(ctx)
            return
        if data.startswith("catalog:"):
            await self._show_catalog(ctx, _int(data.split(":", 2)[1]))
            return
        if data == "cart":
            await self._show_cart(ctx)
            return
        if data == "checkout":
            await self._start_checkout(ctx)
            return
        if data.startswith("cat:"):
            await self._show_catalog(ctx)
            return
        if data.startswith("prod:"):
            parts = data.split(":")
            page = _int(parts[2]) if len(parts) > 2 else 1
            await self._show_product(ctx, _int(parts[1]), catalog_page=page)
            return
        if data.startswith("color:"):
            await self._select_option(ctx, data)
            return
        if data.startswith("photo:"):
            await self._change_product_photo(ctx, data)
            return
        if data.startswith("qty:"):
            await self._change_product_qty(ctx, data)
            return
        if data.startswith("add:"):
            await self._add_to_cart(ctx, _int(data.split(":", 2)[1]))
            return
        if data.startswith("cart:"):
            await self._cart_action(ctx, data)
            return
        if data.startswith("consent:"):
            await self._consent_action(ctx, data)
            return
        if data.startswith("co:"):
            await self._checkout_action(ctx, data)
            return
        if data.startswith("orders:"):
            await self._show_orders(ctx, _int(data.split(":", 2)[1]))
            return
        if data.startswith("order:open:"):
            await self._show_order(ctx, _int(data.split(":", 3)[2]))
            return
        if data.startswith("pay:"):
            await self._payment_action(ctx, data)
            return
        if data.startswith("receipt:"):
            await self._receipt_prompt(ctx, _int(data.split(":", 2)[1]))
            return
        if data.startswith("owner:"):
            await self._owner_action(ctx, data)
            return
        if data.startswith("admin:"):
            await self._admin_action(ctx, data)
            return
        raise CallbackAlert("Кнопка устарела. Откройте меню заново.")

    # ---------- catalog ----------

    async def _show_catalog(self, ctx: Ctx, page: int = 1) -> None:
        products, total = self.repo.products_page(
            page=page,
            per_page=PER_PAGE_CATALOG,
            active_only=True,
        )
        pages = _pages(total, PER_PAGE_CATALOG)
        clamped = min(max(1, page), pages)
        if clamped != page:
            page = clamped
            products, total = self.repo.products_page(
                page=page,
                per_page=PER_PAGE_CATALOG,
                active_only=True,
            )
        photo_paths = (
            await self.photo_cache.paths(products)
            if self.photo_cache is not None
            else None
        )
        screen = ui.catalog_screen(
            self.settings,
            products,
            page,
            pages,
            self._cart_count(ctx),
            banner_file_id=self.settings.catalog_banner_file_id,
            banner_path=self.settings.catalog_banner_path,
            total_products=total,
            photo_paths=photo_paths,
        )
        data = self._data(ctx)
        data["catalog_page"] = page
        await self._respond(ctx, screen, State.CATALOG.value, data)

    async def _show_cart(self, ctx: Ctx, *, error: str | None = None, note: str | None = None, new: bool = False) -> None:
        cart = self.service.get_cart(ctx.user_id)
        screen = ui.cart_screen(cart, cart.count, error=error, note=note)
        data = self._data(ctx)
        if new:
            await self._respond_new(ctx, screen, State.CART.value, data)
        else:
            await self._respond(ctx, screen, State.CART.value, data)

    def _product_view(
        self,
        ctx: Ctx,
        product: Product,
        data: dict[str, Any],
        *,
        photo_index: int | None = None,
    ) -> ui.Screen:
        qty_map = dict(data.get("qty") or {})
        qty = int(qty_map.get(str(product.id), 1))
        qty = max(1, min(qty, product.available or 1))
        qty_map[str(product.id)] = qty
        data["qty"] = qty_map
        page = max(1, int(data.get("catalog_page", 1)))
        data["catalog_page"] = page
        selected_map = dict(data.get("selected_options") or {})
        selected = str(selected_map.get(str(product.id), ""))
        if selected not in product.option_choices:
            selected = ""
        photos = dict(data.get("product_photos") or {})
        if photo_index is not None:
            photos[str(product.id)] = max(0, photo_index)
            data["product_photos"] = photos
        return ui.product_screen(
            product,
            qty,
            self._cart_count(ctx),
            f"catalog:{page}",
            selected_option=selected,
            photo_index=int(photos.get(str(product.id), 0)),
        )

    async def _show_product(
        self,
        ctx: Ctx,
        product_id: int,
        *,
        catalog_page: int = 1,
    ) -> None:
        product = self.repo.get_product(product_id)
        if product is None or not product.is_active:
            raise CallbackAlert("Товар недоступен.")
        data = self._data(ctx)
        data["catalog_page"] = max(1, catalog_page)
        screen = self._product_view(ctx, product, data, photo_index=0)
        await self._respond(ctx, screen, State.PRODUCT.value, data)

    async def _select_option(self, ctx: Ctx, callback_data: str) -> None:
        parts = callback_data.split(":")
        if len(parts) != 3:
            raise CallbackAlert("Кнопка устарела. Откройте меню заново.")
        product_id = _int(parts[1])
        choice_index = _int(parts[2])
        product = self.repo.get_product(product_id)
        if product is None or not product.is_active:
            raise CallbackAlert("Товар недоступен.")
        if choice_index < 0 or choice_index >= len(product.option_choices):
            raise CallbackAlert("Такой вариант недоступен.")
        data = self._data(ctx)
        selected_map = dict(data.get("selected_options") or {})
        selected_map[str(product_id)] = product.option_choices[choice_index]
        data["selected_options"] = selected_map
        screen = self._product_view(ctx, product, data)
        await self._respond(ctx, screen, State.PRODUCT.value, data)

    async def _change_product_photo(self, ctx: Ctx, callback_data: str) -> None:
        parts = callback_data.split(":")
        if len(parts) != 3:
            raise CallbackAlert("Кнопка устарела. Откройте меню заново.")
        product_id = _int(parts[1])
        photo_index = _int(parts[2])
        product = self.repo.get_product(product_id)
        if product is None or not product.is_active:
            raise CallbackAlert("Товар недоступен.")
        count = 1 if product.photo_file_id else len(product.photo_paths)
        if count <= 0 or photo_index < 0 or photo_index >= count:
            raise CallbackAlert("Фото недоступно.")
        data = self._data(ctx)
        screen = self._product_view(ctx, product, data, photo_index=photo_index)
        await self._respond(ctx, screen, State.PRODUCT.value, data)

    async def _change_product_qty(self, ctx: Ctx, data: str) -> None:
        parts = data.split(":")
        if len(parts) != 3:
            raise CallbackAlert("Кнопка устарела. Откройте меню заново.")
        product_id = _int(parts[1])
        delta = _int(parts[2])
        product = self.repo.get_product(product_id)
        if product is None or not product.is_active:
            raise CallbackAlert("Товар недоступен.")
        session_data = self._data(ctx)
        qty_map = dict(session_data.get("qty") or {})
        current = int(qty_map.get(str(product_id), 1))
        limit = max(1, product.available)
        qty_map[str(product_id)] = max(1, min(limit, current + delta))
        session_data["qty"] = qty_map
        screen = self._product_view(ctx, product, session_data)
        await self._respond(ctx, screen, State.PRODUCT.value, session_data)

    async def _add_to_cart(self, ctx: Ctx, product_id: int) -> None:
        session_data = self._data(ctx)
        qty = int((session_data.get("qty") or {}).get(str(product_id), 1))
        selected_map = dict(session_data.get("selected_options") or {})
        selected = str(selected_map.get(str(product_id), ""))
        new_qty, available = self.repo.add_to_cart(
            ctx.user_id,
            product_id,
            max(1, qty),
            selected_option=selected,
        )
        if new_qty <= 0 or available <= 0:
            raise CallbackAlert("Этого товара нет в наличии.")
        qty_map = dict(session_data.get("qty") or {})
        qty_map[str(product_id)] = new_qty
        session_data["qty"] = qty_map
        selected_map.pop(str(product_id), None)
        session_data["selected_options"] = selected_map
        photos = dict(session_data.get("product_photos") or {})
        photos.pop(str(product_id), None)
        session_data["product_photos"] = photos
        cart = self.service.get_cart(ctx.user_id)
        await self._respond(
            ctx,
            ui.cart_screen(cart, cart.count, note="Товар добавлен в корзину."),
            State.CART.value,
            session_data,
        )

    async def _cart_action(self, ctx: Ctx, data: str) -> None:
        parts = data.split(":")
        if parts[:2] == ["cart", "q"] and len(parts) == 4:
            product_id = _int(parts[2])
            delta = _int(parts[3])
            cart = self.service.get_cart(ctx.user_id)
            current = 0
            for line in cart.lines:
                if line.product.id == product_id:
                    current = line.qty
                    break
            self.repo.set_cart_qty(ctx.user_id, product_id, current + delta)
            await self._show_cart(ctx)
            return
        if parts[:2] == ["cart", "del"] and len(parts) == 3:
            self.repo.remove_cart_item(ctx.user_id, _int(parts[2]))
            await self._show_cart(ctx)
            return
        if data == "cart:clear":
            cart = self.service.get_cart(ctx.user_id)
            await self._respond(ctx, ui.clear_cart_screen(cart.count), State.CART.value, self._data(ctx))
            return
        if data == "cart:clear_yes":
            self.repo.clear_cart(ctx.user_id)
            data_now = self._data(ctx)
            for key in ("customer", "checkout_token", "return_to_summary"):
                data_now.pop(key, None)
            await self._save(ctx, State.CART.value, data_now)
            await self._show_cart(ctx, note="Корзина очищена.", new=False)
            return
        raise CallbackAlert("Кнопка устарела. Откройте меню заново.")

    # ---------- checkout ----------

    async def _consent_action(self, ctx: Ctx, data: str) -> None:
        if data != "consent:yes":
            raise CallbackAlert("Кнопка устарела. Откройте меню заново.")
        self.repo.save_consent(ctx.user_id, self.settings.consent_version)
        await self._start_checkout(ctx)

    async def _start_checkout(self, ctx: Ctx) -> None:
        cart = self.service.get_cart(ctx.user_id)
        if cart.is_empty:
            await self._show_cart(ctx, error="Корзина пуста.")
            return
        if cart.issues:
            await self._show_cart(ctx, error="Проверьте остатки: " + "; ".join(cart.issues))
            return
        if not self.repo.has_consent(ctx.user_id, self.settings.consent_version):
            await self._respond(
                ctx,
                ui.consent_screen(self.settings),
                State.CONSENT.value,
                self._data(ctx),
            )
            return
        data = self._data(ctx)
        customer = Customer.from_dict(data.get("customer"))
        customer.birthday = await self._telegram_birthday(ctx.user_id)
        if not customer.name:
            customer.name = (ctx.full_name or "").strip()[:80]
        data["customer"] = customer.as_dict()
        data.setdefault("checkout_token", secrets.token_hex(8))
        data.pop("return_to_summary", None)
        await self._prompt(ctx, "name", data=data, new=False)

    async def _prompt(
        self,
        ctx: Ctx,
        field: str,
        *,
        data: dict[str, Any] | None = None,
        error: str | None = None,
        new: bool = True,
    ) -> None:
        data = data if data is not None else self._data(ctx)
        customer = Customer.from_dict(data.get("customer"))
        screen = ui.checkout_prompt(
            field,
            customer,
            self._cart_count(ctx),
            error=error,
            return_to_summary=bool(data.get("return_to_summary")),
        )
        state = CHECKOUT_STATES[field]
        if new:
            await self._respond_new(ctx, screen, state, data)
        else:
            await self._respond(ctx, screen, state, data)

    async def _show_delivery(
        self,
        ctx: Ctx,
        *,
        data: dict[str, Any] | None = None,
        new: bool = False,
    ) -> None:
        data = data if data is not None else self._data(ctx)
        cart = self.service.get_cart(ctx.user_id)
        if cart.is_empty:
            await self._show_cart(ctx, error="Корзина пуста.", new=True)
            return
        customer = Customer.from_dict(data.get("customer"))
        price = self.service.delivery_price(DeliveryMethod.YANDEX.value, cart)
        screen = ui.delivery_screen(self.settings, customer, price)
        if new:
            await self._respond_new(ctx, screen, State.CHECKOUT_DELIVERY.value, data)
        else:
            await self._respond(ctx, screen, State.CHECKOUT_DELIVERY.value, data)

    async def _show_summary(
        self,
        ctx: Ctx,
        *,
        data: dict[str, Any] | None = None,
        error: str | None = None,
        new: bool = False,
    ) -> None:
        data = data if data is not None else self._data(ctx)
        customer = Customer.from_dict(data.get("customer"))
        if not customer.delivery:
            await self._show_delivery(ctx, data=data, new=new)
            return
        try:
            summary = self.service.summary(ctx.user_id, customer.delivery)
        except CartError as exc:
            await self._show_cart(ctx, error=exc.message, new=new)
            return
        if summary.cart.issues:
            await self._show_cart(ctx, error="; ".join(summary.cart.issues), new=new)
            return
        screen = ui.summary_screen(self.settings, summary, customer, error=error)
        if new:
            await self._respond_new(ctx, screen, State.SUMMARY.value, data)
        else:
            await self._respond(ctx, screen, State.SUMMARY.value, data)

    async def _checkout_action(self, ctx: Ctx, data: str) -> None:
        if data == "co:back":
            await self._checkout_back(ctx)
            return
        if data == "co:edit_menu":
            customer = Customer.from_dict(self._data(ctx).get("customer"))
            await self._respond(
                ctx,
                ui.edit_menu_screen(customer),
                State.SUMMARY.value,
                self._data(ctx),
            )
            return
        if data.startswith("co:edit:"):
            field = data.split(":", 3)[2]
            if field == "delivery":
                session_data = self._data(ctx)
                session_data["return_to_summary"] = True
                await self._show_delivery(ctx, data=session_data)
                return
            if field not in CHECKOUT_STATES:
                raise CallbackAlert("Это поле нельзя изменить.")
            session_data = self._data(ctx)
            session_data["return_to_summary"] = True
            await self._prompt(ctx, field, data=session_data, new=False)
            return
        if data.startswith("co:delivery:"):
            method = data.split(":", 3)[2]
            if method not in {item.value for item in DeliveryMethod}:
                raise CallbackAlert("Выберите способ доставки кнопкой.")
            session_data = self._data(ctx)
            customer = Customer.from_dict(session_data.get("customer"))
            customer.delivery = method
            session_data["customer"] = customer.as_dict()
            if session_data.pop("return_to_summary", False):
                await self._show_summary(ctx, data=session_data)
                return
            session_data["return_to_summary"] = False
            await self._prompt(ctx, "comment", data=session_data, new=False)
            return
        if data == "co:comment_skip":
            session_data = self._data(ctx)
            customer = Customer.from_dict(session_data.get("customer"))
            customer.comment = ""
            session_data["customer"] = customer.as_dict()
            await self._after_checkout_field(ctx, session_data, "summary")
            return
        if data == "co:summary":
            session_data = self._data(ctx)
            session_data.pop("return_to_summary", None)
            await self._show_summary(ctx, data=session_data)
            return
        if data == "co:confirm":
            await self._confirm_order(ctx)
            return
        raise CallbackAlert("Кнопка устарела. Откройте меню заново.")

    async def _checkout_back(self, ctx: Ctx) -> None:
        state = self._state(ctx)
        target = BACK_TARGETS.get(state, "cart")
        if target == "cart":
            await self._show_cart(ctx)
            return
        if target == "delivery":
            await self._show_delivery(ctx)
            return
        await self._prompt(ctx, target, new=False)

    async def _confirm_order(self, ctx: Ctx) -> None:
        data = self._data(ctx)
        customer = Customer.from_dict(data.get("customer"))
        customer.birthday = await self._telegram_birthday(ctx.user_id)
        data["customer"] = customer.as_dict()
        if not customer.delivery:
            await self._show_delivery(ctx, data=data)
            return
        try:
            order, created, _token = self.service.create_order(
                user_id=ctx.user_id,
                chat_id=ctx.chat_id,
                topic_id=ctx.topic_id,
                username=ctx.username,
                data={
                    "customer": customer.as_dict(),
                    "checkout_token": data.get("checkout_token"),
                },
            )
        except (CartError, StockError) as exc:
            await self._show_cart(
                ctx,
                error=getattr(exc, "message", str(exc)),
                new=False,
            )
            return
        except ShopError as exc:
            await self._show_summary(ctx, data=data, error=getattr(exc, "message", str(exc)))
            return
        new_data = {"order_id": order.id}
        if order.status in {
            OrderStatus.AWAITING_PAYMENT.value,
            OrderStatus.PAYMENT_FAILED.value,
        }:
            screen = ui.payment_screen(self.settings, order)
            state = State.AWAITING_PAYMENT.value
        else:
            items = self.repo.get_order_items(order.id)
            screen = ui.order_detail_screen(
                self.settings,
                order,
                items,
            )
            state = State.ORDER.value
        message_id = await self._respond(ctx, screen, state, new_data)
        if message_id:
            self.repo.set_user_message_id(order.id, message_id)
        if created:
            await self._notify_owner_new_order(order)

    # ---------- text flow ----------

    async def _on_text(self, ctx: Ctx, text: str) -> None:
        state = self._state(ctx)
        data = self._data(ctx)
        if state == State.CHECKOUT_NAME.value:
            await self._text_name(ctx, text, data)
            return
        if state == State.CHECKOUT_PHONE.value:
            await self._text_phone(ctx, text, data)
            return
        if state == State.CHECKOUT_CITY.value:
            await self._text_city(ctx, text, data)
            return
        if state == State.CHECKOUT_ADDRESS.value:
            await self._text_address(ctx, text, data)
            return
        if state == State.CHECKOUT_COMMENT.value:
            await self._text_comment(ctx, text, data)
            return
        if state == State.PAYMENT_PAYER_NAME.value:
            await self._text_payer_name(ctx, text, data)
            return
        if state == State.RECEIPT.value:
            await self._text_receipt(ctx, data)
            return
        if state == State.ADMIN_ADD.value:
            await self._admin_add_text(ctx, text, data)
            return
        if state == State.ADMIN_ORDERS_DATE.value:
            await self._admin_orders_date_text(ctx, text, data)
            return
        if state == State.ADMIN_EDIT.value:
            await self._admin_edit_text(ctx, text, data)
            return
        if state == State.ADMIN_TRACK.value:
            await self._admin_track_text(ctx, text, data)
            return
        if state == State.ADMIN_CATEGORY_ADD.value:
            await self._admin_category_text(ctx, text, data)
            return
        if state.startswith("admin_"):
            await self._admin_menu(ctx, note="Выберите действие кнопкой.")
            return
        if state == State.CHECKOUT_DELIVERY.value:
            await self._show_delivery(ctx, data=data)
            return
        await self._show_menu(ctx, "Выберите действие кнопкой.")

    def _set_customer(self, data: dict[str, Any], **values: Any) -> Customer:
        customer = Customer.from_dict(data.get("customer"))
        for key, value in values.items():
            setattr(customer, key, value)
        data["customer"] = customer.as_dict()
        return customer

    async def _after_checkout_field(self, ctx: Ctx, data: dict[str, Any], next_field: str) -> None:
        if data.pop("return_to_summary", False) or next_field == "summary":
            await self._show_summary(ctx, data=data, new=True)
            return
        if next_field == "delivery":
            await self._show_delivery(ctx, data=data, new=True)
            return
        await self._prompt(ctx, next_field, data=data, new=True)

    async def _text_name(self, ctx: Ctx, text: str, data: dict[str, Any]) -> None:
        try:
            name = validate_name(text)
        except ValidationError as exc:
            await self._prompt(ctx, "name", data=data, error=exc.message, new=True)
            return
        self._set_customer(data, name=name)
        await self._after_checkout_field(ctx, data, "phone")

    async def _text_phone(self, ctx: Ctx, text: str, data: dict[str, Any] | None = None) -> None:
        data = data if data is not None else self._data(ctx)
        try:
            phone = validate_phone(text)
        except ValidationError as exc:
            await self._prompt(ctx, "phone", data=data, error=exc.message, new=True)
            return
        self._set_customer(data, phone=phone)
        await self._after_checkout_field(ctx, data, "city")

    async def _text_city(self, ctx: Ctx, text: str, data: dict[str, Any]) -> None:
        try:
            city = validate_city(text)
        except ValidationError as exc:
            await self._prompt(ctx, "city", data=data, error=exc.message, new=True)
            return
        self._set_customer(data, city=city)
        await self._after_checkout_field(ctx, data, "address")

    async def _text_address(self, ctx: Ctx, text: str, data: dict[str, Any]) -> None:
        try:
            address = validate_address(text)
        except ValidationError as exc:
            await self._prompt(ctx, "address", data=data, error=exc.message, new=True)
            return
        self._set_customer(data, address=address)
        await self._after_checkout_field(ctx, data, "delivery")

    async def _text_comment(self, ctx: Ctx, text: str, data: dict[str, Any]) -> None:
        try:
            comment = validate_comment(text)
        except ValidationError as exc:
            await self._prompt(ctx, "comment", data=data, error=exc.message, new=True)
            return
        self._set_customer(data, comment=comment)
        await self._after_checkout_field(ctx, data, "summary")

    # ---------- payment and receipts ----------

    def _user_order(self, ctx: Ctx, order_id: int) -> Order:
        try:
            return self.service.get_order_for_user(order_id, ctx.user_id)
        except OrderError as exc:
            raise CallbackAlert(exc.message) from exc

    async def _show_orders(self, ctx: Ctx, page: int) -> None:
        total = self.service.count_user_orders(ctx.user_id)
        pages = _pages(total, PER_PAGE_ORDERS)
        page = min(max(1, page), pages)
        orders = self.service.user_orders(ctx.user_id, page=page, per_page=PER_PAGE_ORDERS)
        screen = ui.orders_screen(orders, page, pages, self.settings, total=total)
        await self._respond(ctx, screen, State.ORDERS.value, {})

    async def _show_order(self, ctx: Ctx, order_id: int) -> None:
        order = self._user_order(ctx, order_id)
        items = self.repo.get_order_items(order.id)
        screen = ui.order_detail_screen(
            self.settings,
            order,
            items,
        )
        await self._respond(ctx, screen, State.ORDER.value, {"order_id": order.id})

    async def _payment_action(self, ctx: Ctx, data: str) -> None:
        parts = data.split(":")
        if len(parts) == 2:
            await self._payment_payer_screen(ctx, _int(parts[1]))
            return
        if len(parts) == 3 and parts[1] in {"self", "other"}:
            order_id = _int(parts[2])
            if parts[1] == "self":
                await self._choose_payment_payer(ctx, order_id, matches_recipient=True)
            else:
                await self._payer_name_prompt(ctx, order_id)
            return
        raise CallbackAlert("Кнопка устарела. Откройте меню заново.")

    async def _payment_payer_screen(
        self,
        ctx: Ctx,
        order_id: int,
        *,
        error: str | None = None,
        new: bool = False,
    ) -> None:
        order = self._user_order(ctx, order_id)
        data = {"order_id": order.id}
        if order.status == OrderStatus.CANCELLED.value:
            screen = ui.payment_screen(self.settings, order, kind="cancelled")
            if new:
                await self._respond_new(ctx, screen, State.ORDER.value, data)
            else:
                await self._respond(ctx, screen, State.ORDER.value, data)
            return
        if order.status == OrderStatus.AWAITING_CONFIRMATION.value and order.payer_full_name:
            await self._respond(
                ctx,
                ui.pending_screen(order),
                State.AWAITING_PAYMENT.value,
                data,
            )
            return
        if order.status not in {
            OrderStatus.AWAITING_PAYMENT.value,
            OrderStatus.PAYMENT_FAILED.value,
        } and not (
            order.status == OrderStatus.AWAITING_CONFIRMATION.value
            and not order.payer_full_name
        ):
            raise CallbackAlert("Для этого заказа оплата уже не требуется.")
        screen = ui.payment_payer_screen(order, error=error)
        if new:
            await self._respond_new(ctx, screen, State.PAYMENT_PAYER.value, data)
        else:
            await self._respond(ctx, screen, State.PAYMENT_PAYER.value, data)

    async def _choose_payment_payer(
        self,
        ctx: Ctx,
        order_id: int,
        *,
        matches_recipient: bool,
    ) -> None:
        order = self._user_order(ctx, order_id)
        if order.status == OrderStatus.AWAITING_CONFIRMATION.value and order.payer_full_name:
            await self._payment_payer_screen(ctx, order_id)
            return
        if order.status not in {
            OrderStatus.AWAITING_PAYMENT.value,
            OrderStatus.PAYMENT_FAILED.value,
        } and not (
            order.status == OrderStatus.AWAITING_CONFIRMATION.value
            and not order.payer_full_name
        ):
            raise CallbackAlert("Для этого заказа оплата уже не требуется.")
        if matches_recipient:
            try:
                payer_name = validate_name(order.customer_name)
            except ValidationError:
                await self._payer_name_prompt(
                    ctx,
                    order.id,
                    error="В заказе указано неполное ФИО получателя. Введите ФИО плательщика полностью.",
                    matches_recipient=True,
                )
                return
        else:
            raise CallbackAlert("Кнопка устарела. Откройте меню заново.")
        try:
            order = self.service.set_payment_payer(
                order.id,
                ctx.user_id,
                payer_full_name=payer_name,
                matches_recipient=True,
            )
        except OrderError as exc:
            await self._payment_error_response(ctx, order.id, exc.message, new=False)
            return
        await self._receipt_prompt(ctx, order.id)

    async def _payer_name_prompt(
        self,
        ctx: Ctx,
        order_id: int,
        *,
        error: str | None = None,
        matches_recipient: bool = False,
        new: bool = False,
    ) -> None:
        order = self._user_order(ctx, order_id)
        data = {
            "order_id": order.id,
            "payer_matches_recipient": matches_recipient,
        }
        if order.status == OrderStatus.CANCELLED.value:
            screen = ui.payment_screen(self.settings, order, kind="cancelled")
            if new:
                await self._respond_new(ctx, screen, State.ORDER.value, data)
            else:
                await self._respond(ctx, screen, State.ORDER.value, data)
            return
        if order.status not in {
            OrderStatus.AWAITING_PAYMENT.value,
            OrderStatus.AWAITING_CONFIRMATION.value,
            OrderStatus.PAYMENT_FAILED.value,
        }:
            raise CallbackAlert("Для этого заказа оплата уже не требуется.")
        screen = ui.payer_name_prompt(order, error=error)
        if new:
            await self._respond_new(ctx, screen, State.PAYMENT_PAYER_NAME.value, data)
        else:
            await self._respond(ctx, screen, State.PAYMENT_PAYER_NAME.value, data)

    async def _text_payer_name(self, ctx: Ctx, text: str, data: dict[str, Any]) -> None:
        order_id = _int(str(data.get("order_id")))
        order = self._user_order(ctx, order_id)
        try:
            payer_name = validate_payer_name(text)
        except ValidationError as exc:
            await self._payer_name_prompt(
                ctx,
                order.id,
                error=exc.message,
                matches_recipient=bool(data.get("payer_matches_recipient")),
                new=True,
            )
            return
        try:
            order = self.service.set_payment_payer(
                order.id,
                ctx.user_id,
                payer_full_name=payer_name,
                matches_recipient=bool(data.get("payer_matches_recipient")),
            )
        except OrderError as exc:
            await self._payment_error_response(ctx, order.id, exc.message, new=True)
            return
        await self._receipt_prompt(ctx, order.id, new=True)

    async def _payment_error_response(
        self,
        ctx: Ctx,
        order_id: int,
        message: str,
        *,
        new: bool,
    ) -> None:
        try:
            order = self.service.get_order_for_user(order_id, ctx.user_id)
        except OrderError as exc:
            raise CallbackAlert(message) from exc
        if order.status == OrderStatus.CANCELLED.value:
            screen = ui.payment_screen(self.settings, order, kind="cancelled")
            if new:
                await self._respond_new(ctx, screen, State.ORDER.value, {"order_id": order.id})
            else:
                await self._respond(ctx, screen, State.ORDER.value, {"order_id": order.id})
            return
        if new:
            await self._respond_new(
                ctx,
                ui.error_screen(
                    message,
                    back_data=f"order:open:{order.id}",
                    back_text="К заказу",
                ),
                State.ORDER.value,
                {"order_id": order.id},
            )
            return
        raise CallbackAlert(message)

    async def _receipt_prompt(
        self,
        ctx: Ctx,
        order_id: int,
        *,
        error: str | None = None,
        new: bool = False,
    ) -> None:
        order = self._user_order(ctx, order_id)
        data = {"order_id": order.id}
        if order.status not in {
            OrderStatus.AWAITING_PAYMENT.value,
            OrderStatus.AWAITING_CONFIRMATION.value,
            OrderStatus.PAYMENT_FAILED.value,
        }:
            raise CallbackAlert("Скрин оплаты можно приложить только к неоплаченному заказу.")
        if not order.payer_full_name:
            await self._payment_payer_screen(ctx, order.id, new=new)
            return
        screen = ui.receipt_prompt(order, error=error)
        if new:
            await self._respond_new(ctx, screen, State.RECEIPT.value, data)
        else:
            await self._respond(ctx, screen, State.RECEIPT.value, data)

    async def _text_receipt(self, ctx: Ctx, data: dict[str, Any]) -> None:
        order_id = data.get("order_id")
        if order_id is None:
            await self._show_menu(ctx, "Пришлите скрин оплаты к заказу.")
            return
        order = self._user_order(ctx, int(order_id))
        if not order.payer_full_name:
            await self._payment_payer_screen(ctx, order.id, new=True)
            return
        await self._receipt_prompt(
            ctx,
            order.id,
            error="Нужно приложить скрин оплаты. Отправьте фото или файл.",
            new=True,
        )

    def _latest_active_order(self, ctx: Ctx) -> Order | None:
        for order in self.service.user_orders(ctx.user_id, page=1, per_page=PER_PAGE_ORDERS):
            if order.status in {
                OrderStatus.AWAITING_PAYMENT.value,
                OrderStatus.AWAITING_CONFIRMATION.value,
                OrderStatus.PAYMENT_FAILED.value,
            }:
                return order
        return None

    async def _on_media(self, ctx: Ctx, message: Message) -> None:
        state = self._state(ctx)
        data = self._data(ctx)
        file_id: str | None = None
        file_type = "document"
        if message.photo:
            file_id = message.photo[-1].file_id
            file_type = "photo"
        elif message.document:
            file_id = message.document.file_id
        if not file_id:
            await self._respond_new(
                ctx,
                ui.error_screen("Пришлите фото или файл."),
                state,
                data,
            )
            return
        if state == State.ADMIN_ADD.value:
            if data.get("step") == "photo":
                draft = dict(data.get("draft") or {})
                draft["photo_file_id"] = file_id
                data["draft"] = draft
                await self._create_draft_product(ctx, data)
                return
            await self._respond_new(
                ctx,
                ui.error_screen("Сейчас бот ждёт текст, а не файл."),
                state,
                data,
            )
            return
        if state == State.ADMIN_EDIT.value:
            if data.get("field") == "photo":
                product_id = _int(str(data.get("product_id")))
                try:
                    self.repo.update_product(product_id, photo_file_id=file_id)
                except ValueError:
                    await self._respond_new(
                        ctx,
                        ui.error_screen("Не удалось обновить фото."),
                        State.ADMIN_PRODUCT.value,
                        {"view": "admin", "product_id": product_id},
                    )
                    return
                await self._show_admin_product(ctx, product_id, new=True)
                return
            await self._respond_new(
                ctx,
                ui.error_screen("Сейчас бот ждёт текст, а не файл."),
                state,
                data,
            )
            return
        order_id = data.get("order_id")
        order: Order | None = None
        if order_id:
            try:
                order = self.service.get_order_for_user(int(order_id), ctx.user_id)
            except (OrderError, ValueError):
                order = None
        if order is None:
            order = self._latest_active_order(ctx)
        if order is None:
            await self._respond_new(
                ctx,
                ui.error_screen(
                    "Скрин оплаты можно приложить к заказу, который ждёт оплаты. "
                    "Откройте «Мои заказы» и нажмите «Приложить скрин оплаты».",
                    back_data="orders:1",
                    back_text="Мои заказы",
                ),
                State.ORDERS.value,
                {},
            )
            return
        if state == State.PAYMENT_PAYER.value:
            await self._payment_payer_screen(
                ctx,
                order.id,
                error="Сначала выберите вариант кнопкой, затем пришлите скрин оплаты.",
                new=True,
            )
            return
        if state == State.PAYMENT_PAYER_NAME.value:
            await self._payer_name_prompt(
                ctx,
                order.id,
                error="Сначала введите ФИО плательщика текстом, затем пришлите скрин оплаты.",
                matches_recipient=bool(data.get("payer_matches_recipient")),
                new=True,
            )
            return
        if not order.payer_full_name:
            await self._payment_payer_screen(
                ctx,
                order.id,
                error="Сначала укажите ФИО плательщика, затем пришлите скрин оплаты.",
                new=True,
            )
            return
        try:
            order, _changed = self.service.attach_receipt(
                order.id,
                ctx.user_id,
                file_id=file_id,
                file_type=file_type,
            )
        except OrderError as exc:
            await self._payment_error_response(ctx, order.id, exc.message, new=True)
            return
        message_id = await self._respond_new(
            ctx,
            ui.pending_screen(order),
            State.AWAITING_PAYMENT.value,
            {"order_id": order.id},
        )
        if message_id:
            self.repo.set_user_message_id(order.id, message_id)
        await self.renderer.forward_receipt(order, file_id, file_type)
        await self._notify_owner_receipt(order)

    # ---------- owner notifications ----------

    async def _notify_owner_order(self, order: Order) -> None:
        items = self.repo.get_order_items(order.id)
        screen = ui.owner_order_screen(self.settings, order, items)
        if (
            self.settings.owner_id
            and order.owner_message_id
            and await self.renderer.edit_screen(
                self.settings.owner_id,
                order.owner_message_id,
                screen,
            )
        ):
            return
        message = await self.renderer.notify_owner(screen)
        if message is not None:
            self.repo.set_owner_message_id(order.id, message.message_id)

    async def _notify_owner_new_order(self, order: Order) -> None:
        await self._notify_owner_order(order)

    async def _notify_owner_payment(self, order: Order) -> None:
        await self._notify_owner_order(order)

    async def _notify_owner_receipt(self, order: Order) -> None:
        await self._notify_owner_order(order)

    async def _update_buyer_order_message(self, order: Order, screen: ui.Screen) -> bool:
        session = self.repo.get_session(order.user_id)
        if (
            session is None
            or session.message_id is None
            or session.chat_id != order.chat_id
            or session.topic_id != order.topic_id
        ):
            return False
        if session.state not in {
            State.ORDER.value,
            State.AWAITING_PAYMENT.value,
        }:
            return False
        try:
            session_order_id = int(session.data.get("order_id") or 0)
        except (TypeError, ValueError):
            return False
        if session_order_id != order.id:
            return False
        if await self.renderer.edit_screen(order.chat_id, session.message_id, screen):
            self.repo.set_user_message_id(order.id, session.message_id)
            return True
        return False

    async def _notify_buyer_status(self, order: Order) -> None:
        items = self.repo.get_order_items(order.id)
        screen = ui.status_notification_screen(self.settings, order, items)
        if await self._update_buyer_order_message(order, screen):
            return
        await self.renderer.notify_order(order, screen)

    async def _notify_buyer_payment_failed(self, order: Order) -> None:
        screen = ui.payment_screen(self.settings, order, kind="payment_failed")
        if await self._update_buyer_order_message(order, screen):
            return
        await self.renderer.notify_order(order, screen)

    # ---------- owner actions ----------

    def _require_owner(self, ctx: Ctx) -> None:
        if ctx.user_id != self.settings.owner_id:
            raise CallbackAlert("Доступно только продавцу.")

    def _require_admin(self, ctx: Ctx) -> None:
        self._require_owner(ctx)
        if self.settings.admin_in_private_only and ctx.chat_type != "private":
            raise CallbackAlert("Админка доступна только в личке бота.")

    async def _owner_action(self, ctx: Ctx, data: str) -> None:
        self._require_owner(ctx)
        parts = data.split(":")
        if len(parts) != 3:
            raise CallbackAlert("Кнопка устарела. Откройте меню заново.")
        action = parts[1]
        order_id = _int(parts[2])
        session_data = self._data(ctx)
        if action == "receipt":
            order = self.service.get_order_view(order_id)[0]
            if not order.receipt_file_id:
                raise CallbackAlert("Скрин оплаты ещё не приложен.")
            await self.renderer.forward_receipt(
                order,
                order.receipt_file_id,
                order.receipt_type or "photo",
            )
            return
        if action == "confirm":
            order, changed = self.service.owner_confirm(order_id)
            if changed:
                await self._notify_buyer_status(order)
            await self._show_owner_order(ctx, order, session_data)
            return
        if action == "reject":
            order, changed = self.service.owner_reject(order_id)
            if changed:
                await self._notify_buyer_payment_failed(order)
            await self._show_owner_order(ctx, order, session_data)
            return
        if action == "assembling":
            order, changed = self.service.owner_start_assembling(order_id)
            if changed:
                await self._notify_buyer_status(order)
            await self._show_owner_order(ctx, order, session_data)
            return
        if action == "ship":
            order = self.service.get_order_view(order_id)[0]
            session_data["order_id"] = order.id
            await self._respond(
                ctx,
                ui.admin_track_screen(order),
                State.ADMIN_TRACK.value,
                session_data,
            )
            return
        if action == "delivered":
            order, changed = self.service.owner_deliver(order_id)
            if changed:
                await self._notify_buyer_status(order)
            await self._show_owner_order(ctx, order, session_data)
            return
        if action == "cancel":
            order = self.service.get_order_view(order_id)[0]
            session_data["order_id"] = order.id
            await self._respond(
                ctx,
                ui.admin_cancel_screen(order),
                State.ADMIN_ORDER.value,
                session_data,
            )
            return
        if action == "cancel_yes":
            order, changed = self.service.owner_cancel(
                order_id,
                reason="Отменено продавцом",
            )
            if changed:
                await self._notify_buyer_status(order)
            await self._show_owner_order(ctx, order, session_data)
            return
        raise CallbackAlert("Кнопка устарела. Откройте меню заново.")

    async def _show_owner_order(
        self,
        ctx: Ctx,
        order: Order,
        data: dict[str, Any],
        *,
        new: bool = False,
    ) -> None:
        items = self.repo.get_order_items(order.id)
        admin = data.get("view") == "admin"
        screen = ui.owner_order_screen(
            self.settings,
            order,
            items,
            admin=admin,
            back_data=self._admin_orders_back(data) if admin else None,
        )
        data = dict(data)
        data["order_id"] = order.id
        state = State.ADMIN_ORDER.value if admin else State.ORDER.value
        if new:
            await self._respond_new(ctx, screen, state, data)
        else:
            await self._respond(ctx, screen, state, data)

    # ---------- admin ----------

    async def _admin_menu(self, ctx: Ctx, note: str | None = None) -> None:
        try:
            self._require_admin(ctx)
        except CallbackAlert as exc:
            await self._respond_new(
                ctx,
                ui.error_screen(exc.text),
                self._state(ctx),
                self._data(ctx),
            )
            return
        counts = self.service.status_counts()
        product_count = self.repo.count_products(active_only=False)
        screen = ui.admin_menu_screen(counts, product_count)
        if note:
            screen.blocks.insert(1, ui.paragraph(note))
        await self._respond(ctx, screen, State.ADMIN_MENU.value, {"view": "admin"})

    async def _admin_action(self, ctx: Ctx, data: str) -> None:
        self._require_admin(ctx)
        parts = data.split(":")
        if data == "admin:menu":
            await self._admin_menu(ctx)
            return
        if data == "admin:report":
            await self._admin_report(ctx)
            return
        if data == "admin:add":
            session_data = {"view": "admin", "draft": {}, "step": "category"}
            await self._respond(
                ctx,
                ui.admin_add_screen("category", {}, self.repo.categories()),
                State.ADMIN_ADD.value,
                session_data,
            )
            return
        if data == "admin:categories":
            await self._respond(
                ctx,
                ui.admin_categories_screen(self.repo.categories()),
                State.ADMIN_CATEGORIES.value,
                {"view": "admin"},
            )
            return
        if data == "admin:cat_add":
            await self._respond(
                ctx,
                ui.admin_category_add_screen(),
                State.ADMIN_CATEGORY_ADD.value,
                {"view": "admin"},
            )
            return
        if len(parts) == 3 and parts[1] == "products":
            await self._show_admin_products(ctx, _int(parts[2]))
            return
        if len(parts) == 4 and parts[1] == "products_cat":
            await self._show_admin_products(ctx, _int(parts[3]), category_id=_int(parts[2]))
            return
        if len(parts) == 3 and parts[1] == "product":
            await self._show_admin_product(ctx, _int(parts[2]))
            return
        if len(parts) == 3 and parts[1] == "add_cat":
            session_data = self._data(ctx)
            draft = dict(session_data.get("draft") or {})
            category_id = _int(parts[2])
            if self.repo.get_category(category_id) is None:
                raise CallbackAlert("Категория не найдена.")
            draft["category_id"] = category_id
            session_data["draft"] = draft
            session_data["view"] = "admin"
            session_data["step"] = "title"
            await self._respond(
                ctx,
                ui.admin_add_screen("title", draft, self.repo.categories()),
                State.ADMIN_ADD.value,
                session_data,
            )
            return
        if len(parts) == 4 and parts[1] == "edit":
            await self._admin_edit_start(ctx, _int(parts[2]), parts[3])
            return
        if len(parts) == 4 and parts[1] == "setcat":
            product_id = _int(parts[2])
            category_id = _int(parts[3])
            if self.repo.get_category(category_id) is None:
                raise CallbackAlert("Категория не найдена.")
            self.repo.update_product(product_id, category_id=category_id)
            await self._show_admin_product(ctx, product_id)
            return
        if len(parts) == 4 and parts[1] == "setdelivery":
            product_id = _int(parts[2])
            size = parts[3]
            if size not in {item.value for item in DeliverySize}:
                raise CallbackAlert("Неизвестный размер доставки.")
            self.repo.update_product(product_id, delivery_size=size)
            await self._show_admin_product(ctx, product_id)
            return
        if len(parts) == 3 and parts[1] == "toggle":
            product_id = _int(parts[2])
            product = self.repo.get_product(product_id)
            if product is None:
                raise CallbackAlert("Товар не найден.")
            self.repo.set_product_active(product_id, not product.is_active)
            await self._show_admin_product(ctx, product_id)
            return
        if len(parts) in {4, 5} and parts[1] == "orders":
            if len(parts) == 4:
                await self._show_admin_orders(ctx, parts[2], _int(parts[3]))
            else:
                await self._show_admin_orders(
                    ctx,
                    parts[2],
                    _int(parts[4]),
                    date_token=parts[3],
                )
            return
        if len(parts) == 4 and parts[1] == "orders_date":
            await self._admin_orders_date_prompt(ctx, parts[2], parts[3])
            return
        if len(parts) == 3 and parts[1] == "order":
            order_id = _int(parts[2])
            try:
                order, items = self.service.get_order_view(order_id)
            except OrderError as exc:
                raise CallbackAlert(exc.message) from exc
            session_data = self._data(ctx)
            session_data["view"] = "admin"
            session_data["order_id"] = order.id
            await self._respond(
                ctx,
                ui.owner_order_screen(
                    self.settings,
                    order,
                    items,
                    admin=True,
                    back_data=self._admin_orders_back(session_data),
                ),
                State.ADMIN_ORDER.value,
                session_data,
            )
            return
        if len(parts) == 3 and parts[1] == "cat_show":
            category = self.repo.get_category(_int(parts[2]))
            if category is None:
                raise CallbackAlert("Категория не найдена.")
            await self._respond(
                ctx,
                ui.admin_category_screen(category),
                State.ADMIN_CATEGORIES.value,
                {"view": "admin"},
            )
            return
        raise CallbackAlert("Кнопка устарела. Откройте меню заново.")

    async def _show_admin_products(
        self,
        ctx: Ctx,
        page: int,
        *,
        category_id: int | None = None,
    ) -> None:
        total = self.repo.count_products(category_id=category_id, active_only=False)
        pages = _pages(total, PER_PAGE_PRODUCTS)
        page = min(max(1, page), pages)
        products = self.repo.products(
            category_id,
            page=page,
            per_page=PER_PAGE_PRODUCTS,
            active_only=False,
        )
        screen = ui.admin_products_screen(
            products,
            page,
            pages,
            total,
            category_id=category_id,
        )
        session_data = {"view": "admin"}
        if category_id is not None:
            session_data["admin_category_id"] = category_id
        await self._respond(ctx, screen, State.ADMIN_PRODUCTS.value, session_data)

    async def _show_admin_product(
        self,
        ctx: Ctx,
        product_id: int,
        *,
        new: bool = False,
    ) -> None:
        product = self.repo.get_product(product_id)
        if product is None:
            raise CallbackAlert("Товар не найден.")
        session_data = self._data(ctx)
        session_data["view"] = "admin"
        session_data["product_id"] = product.id
        for key in ("draft", "step", "field"):
            session_data.pop(key, None)
        if new:
            await self._respond_new(
                ctx,
                ui.admin_product_screen(product),
                State.ADMIN_PRODUCT.value,
                session_data,
            )
        else:
            await self._respond(
                ctx,
                ui.admin_product_screen(product),
                State.ADMIN_PRODUCT.value,
                session_data,
            )

    def _resolve_admin_date(self, token: str) -> date | None:
        value = (token or "").strip()
        if value in {"", "all"}:
            return None
        today = datetime.now(tz(self.settings.daily_report_timezone)).date()
        if value == "today":
            return today
        if value == "yesterday":
            return today - timedelta(days=1)
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None

    def _day_bounds(self, day: date) -> tuple[int, int]:
        return reports.business_day_bounds(
            day,
            hour=self.settings.daily_report_hour,
            timezone_name=self.settings.daily_report_timezone,
        )

    def _admin_orders_back(self, data: dict[str, Any]) -> str:
        status = str(data.get("admin_status") or "all")
        if status != "all" and status not in KNOWN_STATUSES:
            status = "all"
        selected = self._resolve_admin_date(str(data.get("admin_date") or "all"))
        date_token = selected.isoformat() if selected else "all"
        try:
            page = max(1, int(data.get("admin_page") or 1))
        except (TypeError, ValueError):
            page = 1
        return f"admin:orders:{status}:{date_token}:{page}"

    async def _show_admin_orders(
        self,
        ctx: Ctx,
        status: str,
        page: int,
        *,
        date_token: str = "all",
        new: bool = False,
    ) -> None:
        if status != "all" and status not in KNOWN_STATUSES:
            status = "all"
        selected_date = self._resolve_admin_date(date_token)
        date_from: int | None = None
        date_to: int | None = None
        if selected_date is not None:
            date_from, date_to = self._day_bounds(selected_date)
        total = self.service.count_admin_orders(
            status,
            date_from=date_from,
            date_to=date_to,
        )
        pages = _pages(total, PER_PAGE_ADMIN_ORDERS)
        page = min(max(1, page), pages)
        orders = self.service.admin_orders(
            status,
            page=page,
            per_page=PER_PAGE_ADMIN_ORDERS,
            date_from=date_from,
            date_to=date_to,
        )
        counts = self.service.status_counts(date_from=date_from, date_to=date_to)
        total_sum = self.service.admin_orders_sum(
            status,
            date_from=date_from,
            date_to=date_to,
        )
        items_by_order = {
            order.id: self.repo.get_order_items(order.id) for order in orders
        }
        stored_date = selected_date.isoformat() if selected_date else "all"
        screen = ui.admin_orders_screen(
            orders,
            status,
            page,
            pages,
            counts,
            self.settings,
            items_by_order=items_by_order,
            selected_date=selected_date,
            total=total,
            total_sum=total_sum,
        )
        session_data = {
            "view": "admin",
            "admin_status": status,
            "admin_date": stored_date,
            "admin_page": page,
        }
        if new:
            await self._respond_new(
                ctx,
                screen,
                State.ADMIN_ORDERS.value,
                session_data,
            )
        else:
            await self._respond(
                ctx,
                screen,
                State.ADMIN_ORDERS.value,
                session_data,
            )

    async def _admin_orders_date_prompt(
        self,
        ctx: Ctx,
        status: str,
        date_token: str,
    ) -> None:
        if status != "all" and status not in KNOWN_STATUSES:
            status = "all"
        selected = self._resolve_admin_date(date_token)
        stored_date = selected.isoformat() if selected else "all"
        session_data = {
            "view": "admin",
            "admin_status": status,
            "admin_date": stored_date,
            "admin_page": 1,
        }
        back_data = f"admin:orders:{status}:{stored_date}:1"
        await self._respond(
            ctx,
            ui.admin_orders_date_screen(back_data=back_data),
            State.ADMIN_ORDERS_DATE.value,
            session_data,
        )

    async def _admin_orders_date_text(
        self,
        ctx: Ctx,
        text: str,
        data: dict[str, Any],
    ) -> None:
        status = str(data.get("admin_status") or "all")
        if status != "all" and status not in KNOWN_STATUSES:
            status = "all"
        selected = self._resolve_admin_date(str(data.get("admin_date") or "all"))
        stored_date = selected.isoformat() if selected else "all"
        back_data = f"admin:orders:{status}:{stored_date}:1"
        parsed = _parse_order_date(text)
        if parsed is None:
            error_data = {
                "view": "admin",
                "admin_status": status,
                "admin_date": stored_date,
                "admin_page": 1,
            }
            await self._respond_new(
                ctx,
                ui.admin_orders_date_screen(
                    error="Не получилось разобрать дату. Введите, например, 23.12.2026.",
                    back_data=back_data,
                ),
                State.ADMIN_ORDERS_DATE.value,
                error_data,
            )
            return
        await self._show_admin_orders(
            ctx,
            status,
            1,
            date_token=parsed.isoformat(),
            new=True,
        )

    async def _admin_edit_start(self, ctx: Ctx, product_id: int, field: str) -> None:
        product = self.repo.get_product(product_id)
        if product is None:
            raise CallbackAlert("Товар не найден.")
        if field not in EDIT_FIELD_DB:
            raise CallbackAlert("Это поле нельзя изменить.")
        session_data = self._data(ctx)
        session_data["view"] = "admin"
        session_data["product_id"] = product.id
        session_data["field"] = field
        if field == "category":
            await self._respond(
                ctx,
                ui.admin_edit_category_screen(product, self.repo.categories()),
                State.ADMIN_PRODUCT.value,
                session_data,
            )
            return
        if field == "delivery_size":
            await self._respond(
                ctx,
                ui.admin_edit_delivery_size_screen(product),
                State.ADMIN_PRODUCT.value,
                session_data,
            )
            return
        await self._respond(
            ctx,
            ui.admin_edit_prompt(field, product),
            State.ADMIN_EDIT.value,
            session_data,
        )

    async def _admin_add_text(self, ctx: Ctx, text: str, data: dict[str, Any]) -> None:
        step = data.get("step")
        draft = dict(data.get("draft") or {})
        if step == "category":
            await self._respond_new(
                ctx,
                ui.admin_add_screen(
                    "category",
                    draft,
                    self.repo.categories(),
                    error="Выберите категорию кнопкой.",
                ),
                State.ADMIN_ADD.value,
                data,
            )
            return
        try:
            if step == "title":
                draft["title"] = validate_product_title(text)
                await self._admin_add_step(ctx, data, draft, "description")
                return
            if step == "description":
                draft["description"] = validate_product_description(text)
                await self._admin_add_step(ctx, data, draft, "price")
                return
            if step == "price":
                draft["price_kopecks"] = validate_price(text)
                await self._admin_add_step(ctx, data, draft, "discount")
                return
            if step == "discount":
                draft["discount_percent"] = 0 if text.lower() == "/skip" else validate_discount(text)
                await self._admin_add_step(ctx, data, draft, "stock")
                return
            if step == "stock":
                draft["stock"] = validate_stock(text)
                await self._admin_add_step(ctx, data, draft, "photo")
                return
            if step == "photo":
                if text.lower() != "/skip":
                    raise ValidationError("photo", "Отправьте фото товара или /skip.")
                draft["photo_file_id"] = None
                data["draft"] = draft
                await self._create_draft_product(ctx, data)
                return
        except ValidationError as exc:
            await self._respond_new(
                ctx,
                ui.admin_add_screen(
                    str(step),
                    draft,
                    self.repo.categories(),
                    error=exc.message,
                ),
                State.ADMIN_ADD.value,
                data,
            )
            return
        await self._admin_menu(ctx, note="Выберите действие кнопкой.")

    async def _admin_add_step(
        self,
        ctx: Ctx,
        data: dict[str, Any],
        draft: dict[str, Any],
        step: str,
    ) -> None:
        data["draft"] = draft
        data["step"] = step
        data["view"] = "admin"
        await self._respond_new(
            ctx,
            ui.admin_add_screen(step, draft, self.repo.categories()),
            State.ADMIN_ADD.value,
            data,
        )

    async def _create_draft_product(self, ctx: Ctx, data: dict[str, Any]) -> None:
        draft = dict(data.get("draft") or {})
        try:
            product = self.repo.create_product(
                category_id=int(draft["category_id"]),
                title=str(draft["title"]),
                description=str(draft["description"]),
                price_kopecks=int(draft["price_kopecks"]),
                discount_percent=int(draft.get("discount_percent", 0)),
                stock=int(draft.get("stock", 0)),
                photo_file_id=draft.get("photo_file_id"),
            )
        except (KeyError, ValueError) + DATABASE_ERRORS:
            logger.exception("failed to create product")
            await self._respond_new(
                ctx,
                ui.admin_add_screen(
                    "photo",
                    draft,
                    self.repo.categories(),
                    error="Не удалось создать товар. Проверьте данные.",
                ),
                State.ADMIN_ADD.value,
                data,
            )
            return
        await self._show_admin_product(ctx, product.id, new=True)

    async def _admin_edit_text(self, ctx: Ctx, text: str, data: dict[str, Any]) -> None:
        product_id = _int(str(data.get("product_id")))
        field = str(data.get("field") or "")
        product = self.repo.get_product(product_id)
        if product is None:
            raise CallbackAlert("Товар не найден.")
        db_field = EDIT_FIELD_DB.get(field)
        if db_field is None:
            raise CallbackAlert("Это поле нельзя изменить.")
        if field == "category":
            await self._respond_new(
                ctx,
                ui.admin_edit_category_screen(product, self.repo.categories()),
                State.ADMIN_PRODUCT.value,
                data,
            )
            return
        if field == "delivery_size":
            await self._respond_new(
                ctx,
                ui.admin_edit_delivery_size_screen(product),
                State.ADMIN_PRODUCT.value,
                data,
            )
            return
        if field == "photo":
            if text.lower() != "/skip":
                await self._respond_new(
                    ctx,
                    ui.admin_edit_prompt("photo", product, error="Отправьте фото или /skip."),
                    State.ADMIN_EDIT.value,
                    data,
                )
                return
            await self._show_admin_product(ctx, product.id, new=True)
            return
        try:
            if field == "title":
                value: Any = validate_product_title(text)
            elif field == "description":
                value = validate_product_description(text)
            elif field == "price":
                value = validate_price(text)
            elif field == "discount":
                value = 0 if text.lower() == "/skip" else validate_discount(text)
            elif field == "stock":
                value = validate_stock(text)
            else:
                raise CallbackAlert("Это поле нельзя изменить.")
        except ValidationError as exc:
            await self._respond_new(
                ctx,
                ui.admin_edit_prompt(field, product, error=exc.message),
                State.ADMIN_EDIT.value,
                data,
            )
            return
        self.repo.update_product(product_id, **{db_field: value})
        data.pop("field", None)
        await self._show_admin_product(ctx, product_id, new=True)

    async def _admin_track_text(self, ctx: Ctx, text: str, data: dict[str, Any]) -> None:
        order_id = _int(str(data.get("order_id")))
        try:
            track = validate_track(text)
        except ValidationError as exc:
            try:
                order = self.service.get_order_view(order_id)[0]
            except OrderError:
                raise CallbackAlert(exc.message) from exc
            await self._respond_new(
                ctx,
                ui.admin_track_screen(order, error=exc.message),
                State.ADMIN_TRACK.value,
                data,
            )
            return
        try:
            order, changed = self.service.owner_ship(order_id, track)
        except ShopError as exc:
            order = self.service.get_order_view(order_id)[0]
            await self._respond_new(
                ctx,
                ui.admin_track_screen(order, error=getattr(exc, "message", str(exc))),
                State.ADMIN_TRACK.value,
                data,
            )
            return
        if changed:
            await self._notify_buyer_status(order)
        await self._show_owner_order(ctx, order, data, new=True)

    async def _admin_category_text(self, ctx: Ctx, text: str, data: dict[str, Any]) -> None:
        try:
            title = validate_category_title(text)
        except ValidationError as exc:
            await self._respond_new(
                ctx,
                ui.admin_category_add_screen(error=exc.message),
                State.ADMIN_CATEGORY_ADD.value,
                data,
            )
            return
        try:
            self.repo.add_category(title)
        except INTEGRITY_ERRORS:
            await self._respond_new(
                ctx,
                ui.admin_category_add_screen(error="Категория с таким названием уже есть."),
                State.ADMIN_CATEGORY_ADD.value,
                data,
            )
            return
        await self._respond_new(
            ctx,
            ui.admin_categories_screen(self.repo.categories()),
            State.ADMIN_CATEGORIES.value,
            {"view": "admin"},
        )

    async def _send_daily_report(self, day: date, *, mark_sent: bool) -> bool:
        start_ts, end_ts = reports.business_day_bounds(
            day,
            hour=self.settings.daily_report_hour,
            timezone_name=self.settings.daily_report_timezone,
        )
        orders = self.repo.get_orders_between(start_ts, end_ts)
        items_by_order = {
            order.id: self.repo.get_order_items(order.id) for order in orders
        }
        content = reports.build_daily_report(
            day,
            orders,
            items_by_order,
            hour=self.settings.daily_report_hour,
            timezone_name=self.settings.daily_report_timezone,
        )
        path = reports.save_report(self.settings.daily_report_dir, day, content)
        sent = await self.renderer.send_owner_document(
            reports.report_filename(day),
            content,
            reports.report_caption(day, orders),
        )
        if sent and mark_sent:
            try:
                reports.mark_report_sent(self.settings.daily_report_dir, day)
            except OSError:
                logger.exception("failed to save daily report state")
        if sent:
            logger.info("daily report %s saved to %s and sent", day, path)
        else:
            logger.warning("daily report %s generated but not sent", day)
        return sent

    async def _admin_report(self, ctx: Ctx) -> None:
        today = datetime.now(tz(self.settings.daily_report_timezone)).date()
        sent = await self._send_daily_report(today, mark_sent=False)
        note = (
            f"Excel-отчёт за {today:%d.%m.%Y} отправлен в этот чат."
            if sent
            else "Не удалось отправить Excel-отчёт."
        )
        await self._admin_menu(ctx, note=note)

    async def daily_report_loop(self) -> None:
        if not self.settings.daily_report_enabled:
            return
        timezone_name = self.settings.daily_report_timezone
        hour = self.settings.daily_report_hour
        while True:
            try:
                now = datetime.now(tz(timezone_name))
                last_closed = reports.last_closed_report_day(
                    now,
                    hour=hour,
                    timezone_name=timezone_name,
                )
                if (
                    reports.last_sent_report_day(self.settings.daily_report_dir)
                    != last_closed
                ):
                    sent = await self._send_daily_report(last_closed, mark_sent=True)
                    if not sent:
                        await asyncio.sleep(300)
                        continue
                target = reports.next_report_at(
                    now,
                    hour=hour,
                    timezone_name=timezone_name,
                )
                await asyncio.sleep(max(1.0, (target - now).total_seconds()))
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("daily report loop failed")
                await asyncio.sleep(60)

    # ---------- expiry ----------

    async def expiry_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(self.settings.expiry_check_seconds)
                expired = self.service.expire_orders()
                for order in expired:
                    items = self.repo.get_order_items(order.id)
                    screen = ui.status_notification_screen(self.settings, order, items)
                    await self.renderer.notify_order(order, screen)
                    logger.info("order %s expired and cancelled", order.public_number)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("expiry loop failed")
