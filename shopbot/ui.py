from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Mapping

from aiogram.types import (
    BufferedInputFile,
    CopyTextButton,
    DisabledButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    InputRichBlockButtons,
    InputRichBlockCollage,
    InputRichBlockDivider,
    InputRichBlockFooter,
    InputRichBlockParagraph,
    InputRichBlockPhoto,
    InputRichBlockPreformatted,
    InputRichBlockSectionHeading,
    InputRichBlockTable,
    InputRichMessage,
    RichBlockCaption,
    RichBlockTableCell,
    RichMessageButton,
    RichTextBold,
    RichTextCode,
    RichTextItalic,
    RichTextStrikethrough,
)

from .cards import render_pair_cards
from .config import Settings
from .models import (
    STATUS_FILTERS,
    CartLine,
    CartView,
    Category,
    Customer,
    DELIVERY_LABELS,
    DELIVERY_SIZE_LABELS,
    DeliveryMethod,
    DeliverySize,
    Order,
    OrderItem,
    OrderStatus,
    Product,
)
from .money import format_rub
from .phone import format_phone, phone_example
from .photos import resolve_local_photo
from .services import Summary
from .utils import esc, fmt_date, fmt_dt, fmt_time, minutes_left, plural, truncate, tz, username_text


@dataclass(slots=True)
class Btn:
    text: str
    callback_data: str | None = None
    url: str | None = None
    copy_text: str | None = None
    style: str | None = None
    disabled: bool = False

    def to_inline(self) -> InlineKeyboardButton:
        kwargs: dict[str, Any] = {}
        if self.disabled:
            kwargs["disabled"] = DisabledButton()
        elif self.url:
            kwargs["url"] = self.url
        elif self.copy_text:
            kwargs["copy_text"] = CopyTextButton(text=self.copy_text)
        elif self.callback_data:
            kwargs["callback_data"] = self.callback_data
        else:
            kwargs["disabled"] = DisabledButton()
        return InlineKeyboardButton(text=self.text, style=self.style, **kwargs)

    def to_rich(self) -> RichMessageButton:
        kwargs: dict[str, Any] = {}
        if self.disabled:
            kwargs["disabled"] = DisabledButton()
        elif self.url:
            kwargs["url"] = self.url
        elif self.copy_text:
            kwargs["copy_text"] = CopyTextButton(text=self.copy_text)
        elif self.callback_data:
            kwargs["callback_data"] = self.callback_data
        else:
            kwargs["disabled"] = DisabledButton()
        return RichMessageButton(text=self.text, style=self.style, **kwargs)


def cb(text: str, data: str, style: str | None = None) -> Btn:
    return Btn(text=text, callback_data=data, style=style)


def link(text: str, url: str) -> Btn:
    return Btn(text=text, url=url)


def copy_btn(text: str, value: str) -> Btn:
    return Btn(text=text, copy_text=value)


def disabled(text: str) -> Btn:
    return Btn(text=text, disabled=True)


def rich_buttons(buttons: list[Btn]) -> InputRichBlockButtons:
    return InputRichBlockButtons(buttons=[button.to_rich() for button in buttons])


@dataclass(slots=True)
class Screen:
    blocks: list[Any]
    buttons: list[list[Btn]] = field(default_factory=list)
    fallback_buttons: list[list[Btn]] | None = None
    fallback: str = ""
    plain_only: bool = False

    def rich_message(self) -> InputRichMessage:
        blocks: list[Any] = list(self.blocks)
        if not blocks:
            blocks = [paragraph(" ")]
        return InputRichMessage(blocks=blocks)

    @staticmethod
    def _markup(rows_source: list[list[Btn]]) -> InlineKeyboardMarkup | None:
        rows = [
            [button.to_inline() for button in row]
            for row in rows_source
            if row
        ]
        if not rows:
            return None
        return InlineKeyboardMarkup(inline_keyboard=rows)

    def reply_markup(self) -> InlineKeyboardMarkup | None:
        return self._markup(self.buttons)

    def fallback_markup(self) -> InlineKeyboardMarkup | None:
        rows = self.buttons if self.fallback_buttons is None else self.fallback_buttons
        return self._markup(rows)

    def plain_text(self, limit: int = 3900) -> str:
        text = (self.fallback or "").strip()
        if len(text) > limit:
            text = text[: limit - 1] + "…"
        return text or "Откройте меню и выберите действие."


def heading(text: str, size: int = 2) -> InputRichBlockSectionHeading:
    return InputRichBlockSectionHeading(text=text, size=size)


def error_screen(message: str, *, back_data: str = "menu", back_text: str = "В меню") -> Screen:
    return Screen(
        blocks=[heading("Не получилось"), paragraph(bold(message))],
        buttons=[[cb(back_text, back_data)]],
        fallback=f"<b>Не получилось</b>\n{esc(message)}",
    )


def private_only_screen(message: str) -> Screen:
    return Screen(
        blocks=[heading("Доступ ограничен"), paragraph(bold(message))],
        fallback=f"<b>Доступ ограничен</b>\n{esc(message)}",
    )


def paragraph(text: Any) -> InputRichBlockParagraph:
    return InputRichBlockParagraph(text=text)


def divider() -> InputRichBlockDivider:
    return InputRichBlockDivider()


def footer(text: Any) -> InputRichBlockFooter:
    return InputRichBlockFooter(text=text)


def mono(text: str, language: str | None = None) -> InputRichBlockPreformatted:
    return InputRichBlockPreformatted(text=text, language=language)


def photo(media: str | BufferedInputFile, caption: str | None = None) -> InputRichBlockPhoto:
    cap = RichBlockCaption(text=caption) if caption else None
    return InputRichBlockPhoto(photo=InputMediaPhoto(media=media), caption=cap)


def _banner_photo(
    file_id: str,
    path: Path | None,
) -> InputRichBlockPhoto | None:
    if file_id:
        return photo(file_id)
    if path is not None:
        try:
            data = path.read_bytes()
        except OSError:
            return None
        if data:
            return photo(BufferedInputFile(data, filename=path.name))
    return None


def collage(photos: list[str]) -> InputRichBlockCollage:
    return InputRichBlockCollage(blocks=[photo(file_id) for file_id in photos])


def bold(text: Any) -> RichTextBold:
    return RichTextBold(text=text)


def italic(text: Any) -> RichTextItalic:
    return RichTextItalic(text=text)


def strike(text: Any) -> RichTextStrikethrough:
    return RichTextStrikethrough(text=text)


def code(text: Any) -> RichTextCode:
    return RichTextCode(text=text)


def table(
    headers: list[Any],
    rows: list[list[Any]],
    aligns: list[str] | None = None,
) -> InputRichBlockTable:
    cells: list[list[RichBlockTableCell]] = []
    for r, row in enumerate([headers, *rows]):
        line: list[RichBlockTableCell] = []
        for c, value in enumerate(row):
            align = aligns[c] if aligns and c < len(aligns) else "left"
            if r == 0 and isinstance(value, str):
                value = bold(value)
            line.append(
                RichBlockTableCell(
                    align=align,
                    valign="middle",
                    text=value,
                    is_header=True if r == 0 else None,
                )
            )
        cells.append(line)
    return InputRichBlockTable(
        cells=cells,
        is_bordered=True,
        is_striped=True,
        is_compact=True,
    )


def _price_with_old(product: Product, selected_option: str = "") -> Any:
    base_price = product.base_price_for(selected_option)
    unit_price = product.unit_price_for(selected_option)
    if product.discount_percent > 0:
        return [
            strike(format_rub(base_price)),
            "\n",
            bold(format_rub(unit_price)),
        ]
    return format_rub(unit_price)


def _stock_line(product: Product) -> str:
    if not product.is_active:
        return "Снят с продажи"
    if product.available <= 0:
        return "Нет в наличии"
    return f"В наличии: {product.available} {plural(product.available, 'шт.', 'шт.', 'шт.')}"


def _order_items_table(
    items: list[OrderItem],
    *,
    compact: bool = False,
) -> InputRichBlockTable:
    rows = []
    for item in items:
        if compact:
            price: Any = format_rub(item.unit_price_kopecks)
            if item.discount_percent > 0:
                price = [
                    strike(format_rub(item.price_kopecks)),
                    "\n",
                    bold(format_rub(item.unit_price_kopecks)),
                ]
            rows.append(
                [
                    truncate(item.display_title, 40),
                    str(item.qty),
                    price,
                    format_rub(item.line_total_kopecks),
                ]
            )
            continue
        rows.append(
            [
                truncate(item.display_title, 40),
                str(item.qty),
                format_rub(item.price_kopecks),
                format_rub(item.unit_price_kopecks),
                format_rub(item.line_total_kopecks),
            ]
        )
    if compact:
        return table(
            ["Товар", "Кол-во", "Цена", "Сумма"],
            rows,
            ["left", "center", "right", "right"],
        )
    return table(
        ["Товар", "Кол-во", "Без скидки", "Со скидкой", "Сумма"],
        rows,
        ["left", "center", "right", "right", "right"],
    )


_ORDER_FLOW_STEPS: tuple[str, ...] = (
    "Оплатите заказ по реквизитам, нажмите «Я оплатил» и пришлите скрин оплаты.",
    "Продавец проверит поступление оплаты и подтвердит заказ.",
    "Мы соберём и отправим заказ выбранной службой доставки.",
    "После отправки пришлём трек-номер в этот чат — он также появится в разделе «Мои заказы».",
    "После получения посылки продавец обновит статус заказа на «Получен».",
)

_ORDER_STATUS_HINTS: dict[str, str] = {
    OrderStatus.AWAITING_PAYMENT.value: "Переведите сумму заказа, нажмите «Я оплатил» и пришлите скрин оплаты.",
    OrderStatus.AWAITING_CONFIRMATION.value: "Скрин оплаты получен. Продавец проверит поступление и подтвердит заказ. После отправки пришлём трек-номер в этот чат.",
    OrderStatus.PAYMENT_FAILED.value: "Оплата не подтверждена. Проверьте перевод, пришлите скрин ещё раз или свяжитесь с продавцом.",
    OrderStatus.CONFIRMED.value: "Оплата подтверждена. Собираем заказ — после отправки пришлём трек-номер в этот чат.",
    OrderStatus.ASSEMBLING.value: "Заказ собирается. После отправки пришлём трек-номер в этот чат.",
    OrderStatus.SHIPPED.value: "Заказ отправлен. Трек-номер указан в карточке заказа — по нему можно отслеживать посылку.",
    OrderStatus.DELIVERED.value: "Заказ получен. Спасибо за покупку!",
    OrderStatus.CANCELLED.value: "Заказ отменён. Подробности — в карточке заказа.",
}


def _order_flow_blocks() -> list[Any]:
    blocks: list[Any] = [
        divider(),
        paragraph(bold("Как проходит заказ")),
    ]
    for index, step in enumerate(_ORDER_FLOW_STEPS, 1):
        blocks.append(paragraph(f"{index}. {step}"))
    return blocks


def _order_flow_fallback() -> list[str]:
    return [
        "<b>Как проходит заказ</b>",
        *(f"{index}. {esc(step)}" for index, step in enumerate(_ORDER_FLOW_STEPS, 1)),
    ]


def _order_status_hint(order: Order) -> str:
    return _ORDER_STATUS_HINTS.get(
        order.status,
        "Откройте заказ, чтобы посмотреть подробности.",
    )


def _order_status_style(status: str) -> str | None:
    if status in {OrderStatus.PAYMENT_FAILED.value, OrderStatus.CANCELLED.value}:
        return "danger"
    if status == OrderStatus.DELIVERED.value:
        return "success"
    if status in {
        OrderStatus.AWAITING_PAYMENT.value,
        OrderStatus.AWAITING_CONFIRMATION.value,
    }:
        return "primary"
    return None


def _delivery_value(method: str, delivery: int) -> str:
    if method == DeliveryMethod.CDEK.value and delivery == 0:
        return "при получении"
    if delivery == 0:
        return "бесплатно"
    return format_rub(delivery)


def order_greeting(order: Order, settings: Settings) -> str:
    moment = datetime.fromtimestamp(order.created_at, tz=tz(settings.timezone))
    parts: list[str] = []
    if order.birthday and moment.strftime("%d.%m") == order.birthday:
        name_parts = order.customer_name.split()
        name = name_parts[1] if len(name_parts) >= 3 else (name_parts[0] if name_parts else "")
        address = f"{name}, " if name else ""
        parts.append(
            f"🎂 {address}с днём рождения! "
            "Пусть этот год принесёт только приятные поводы для радости, "
            "а техника радует с первого дня."
        )
    if moment.month == 12:
        parts.append(
            "✨ С наступающим Новым годом! "
            "Пусть он будет добрым, щедрым на хорошие события и новые впечатления. "
            "Спасибо за заказ!"
        )
    elif moment.month == 1 and moment.day <= 7:
        parts.append(
            "✨ С Новым годом! "
            "Пусть он принесёт много радости, удачи и приятных покупок. "
            "Спасибо за заказ!"
        )
    return "\n\n".join(parts)


def _totals_table(
    subtotal: int,
    discount: int,
    delivery: int,
    total: int,
    *,
    delivery_label: str = "Доставка",
    delivery_text: str | None = None,
) -> InputRichBlockTable:
    value = delivery_text
    if value is None:
        value = format_rub(delivery) if delivery else "0 ₽"
    return table(
        ["Сумма", "Значение"],
        [
            ["Товары без скидки", format_rub(subtotal)],
            ["Скидка", f"−{format_rub(discount)}" if discount else format_rub(0)],
            [delivery_label, value],
            [bold("Итого"), bold(format_rub(total))],
        ],
        ["left", "right"],
    )


def _customer_table(customer: Customer, *, with_comment: bool = True) -> InputRichBlockTable:
    rows = [
        ["ФИО", customer.name or "—"],
        ["Телефон", format_phone(customer.phone) if customer.phone else "—"],
        ["День рождения", customer.birthday or "—"],
        ["Город", customer.city or "—"],
        ["Адрес", customer.address or "—"],
        ["Доставка", DELIVERY_LABELS.get(customer.delivery, customer.delivery or "—")],
    ]
    if with_comment:
        rows.append(["Комментарий", customer.comment or "—"])
    return table(["Получатель", "Данные"], rows, ["left", "left"])


def _footer_note(settings: Settings) -> str:
    if settings.privacy_url:
        return f"Персональные данные обрабатываются для выполнения заказа. Политика: {settings.privacy_url}"
    return "Персональные данные обрабатываются только для выполнения заказа."


def menu_screen(
    settings: Settings,
    cart_count: int,
    *,
    title: str = "Здравствуйте!",
    banner_file_id: str = "",
    banner_path: Path | None = None,
) -> Screen:
    brand = f"🔥 {settings.shop_name} — электроника и аксессуары"
    address = "📍 ТК «Садовод», КА 2В 02/1"
    intro = (
        "Смартфоны, ноутбуки, аксессуары по выгодным ценам.\n"
        "Поможем выбрать, проконсультируем, гарантия 14 дней."
    )
    benefits = (
        "✅ Проверяем каждый товар\n"
        "🚚 Доставка по России\n"
        "💬 Подберём под задачу и бюджет"
    )
    cta = "Жмите «Техника» 👇"

    blocks: list[Any] = []
    fallback_lines: list[str] = []
    banner = _banner_photo(banner_file_id, banner_path)
    if banner is not None:
        blocks.append(banner)
    if title != "Здравствуйте!":
        blocks.append(heading(title, 2))
        fallback_lines.extend([f"<b>{esc(title)}</b>", ""])

    blocks.extend(
        [
            heading(brand, 1),
            paragraph(address),
            paragraph(intro),
            divider(),
            paragraph([bold("Почему ZAHODKA"), "\n", benefits]),
            paragraph([bold(cta)]),
        ]
    )
    fallback_lines.extend(
        [
            f"<b>{esc(brand)}</b>",
            esc(address),
            "",
            esc(intro),
            "",
            f"<b>Почему ZAHODKA</b>",
            esc(benefits),
            "",
            f"<b>{esc(cta)}</b>",
        ]
    )

    cart_text = f"🛒 Корзина · {cart_count}" if cart_count > 0 else "🛒 Корзина"
    buttons: list[list[Btn]] = [
        [cb("📱 Техника", "catalog", "primary")],
        [cb(cart_text, "cart", "success")],
    ]
    contact = settings.owner_contact_url()
    if contact:
        buttons.append([link("💬 Чат с продавцом", contact)])
    buttons.append(
        [
            cb("📦 Мои заказы", "orders:1", "primary"),
            cb("💬 Помощь", "help"),
        ]
    )

    return Screen(
        blocks=blocks,
        buttons=buttons,
        fallback="\n".join(fallback_lines),
    )


def catalog_screen(
    settings: Settings,
    products: list[Product],
    page: int,
    pages: int,
    cart_count: int,
    *,
    banner_file_id: str = "",
    banner_path: Path | None = None,
    total_products: int = 0,
    photo_paths: Mapping[int, Path] | None = None,
    placeholder_path: Path | None = None,
) -> Screen:
    total = total_products or len(products)
    blocks: list[Any] = []
    fallback_lines: list[str] = []
    banner = _banner_photo(banner_file_id, banner_path)
    if banner is not None:
        blocks.append(banner)
    blocks.append(heading("📱 Техника", 1))
    fallback_lines.append("<b>📱 Техника</b>")

    if pages > 1:
        crumb = f"Меню → Техника → Страница {page} из {pages}"
    else:
        crumb = "Меню → Техника"
    blocks.append(paragraph(crumb))
    fallback_lines.append(esc(crumb))

    intro = "Вся техника в одном месте. Выберите товар."
    blocks.append(paragraph(intro))
    fallback_lines.extend(["", intro])

    if products:
        stats = f"{total} {plural(total, 'товар', 'товара', 'товаров')} в каталоге"
        blocks.append(paragraph([bold(stats)]))
        blocks.append(divider())
        fallback_lines.extend(["", stats])
    else:
        empty = "В каталоге пока нет товаров."
        blocks.append(paragraph(empty))
        fallback_lines.extend(["", empty])

    buttons: list[list[Btn]] = []
    fallback_product_buttons: list[list[Btn]] = []
    for index in range(0, len(products), 2):
        pair = products[index : index + 2]
        if index:
            blocks.append(divider())

        actions: list[Btn] = []
        for product in pair:
            fallback_lines.extend(["", f"<b>{esc(product.title)}</b>"])
            if product.category_title:
                fallback_lines.append(esc(product.category_title))

            if not product.has_price:
                fallback_lines.extend(["Цена по запросу", "Наличие уточняйте у продавца."])
            else:
                if product.has_option_prices:
                    price_text = f"от {format_rub(product.min_unit_price)}"
                    if product.discount_percent > 0:
                        price_text += f" (−{product.discount_percent}%)"
                    fallback_lines.append(esc(price_text))
                elif product.discount_percent > 0:
                    fallback_lines.append(
                        f"Было: {esc(format_rub(product.price_kopecks))} · "
                        f"Сейчас: {esc(format_rub(product.unit_price))} "
                        f"(−{product.discount_percent}%)"
                    )
                else:
                    fallback_lines.append(esc(format_rub(product.unit_price)))
                fallback_lines.append(esc(_stock_line(product)))

            if product.description:
                fallback_lines.append(esc(truncate(product.description, 120)))

            actions.append(cb("Открыть", f"prod:{product.id}:{page}", "primary"))

        card_image = render_pair_cards(
            pair,
            photo_paths=photo_paths,
            placeholder_path=placeholder_path,
        )
        blocks.append(
            InputRichBlockPhoto(
                photo=InputMediaPhoto(
                    media=BufferedInputFile(
                        card_image,
                        filename=f"catalog_{page}_{index // 2 + 1}.jpg",
                    )
                )
            )
        )
        blocks.append(rich_buttons(actions))
        fallback_product_buttons.append(actions)

    if pages > 1:
        nav: list[Btn] = []
        if page > 1:
            nav.append(cb("◀️ Назад", f"catalog:{page - 1}"))
        else:
            nav.append(disabled("◀️ Назад"))
        nav.append(disabled(f"{page} / {pages}"))
        if page < pages:
            nav.append(cb("Дальше ▶️", f"catalog:{page + 1}"))
        else:
            nav.append(disabled("Дальше ▶️"))
        buttons.append(nav)

    cart_text = f"🛒 Корзина · {cart_count}" if cart_count > 0 else "🛒 Корзина"
    buttons.append([cb(cart_text, "cart", "success"), cb("⬅️ В меню", "menu")])
    return Screen(
        blocks=blocks,
        buttons=buttons,
        fallback_buttons=[*fallback_product_buttons, *buttons],
        fallback="\n".join(fallback_lines),
    )


def _product_photo_blocks(
    product: Product,
    photo_index: int,
) -> tuple[list[Any], int, int]:
    if product.photo_file_id:
        return [photo(product.photo_file_id)], 1, 0
    count = len(product.photo_paths)
    if count == 0:
        return [], 0, 0
    index = min(max(0, photo_index), count - 1)
    for offset in range(count):
        candidate = (index + offset) % count
        path = resolve_local_photo(product.photo_paths[candidate])
        if path is None:
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if data:
            return [
                photo(BufferedInputFile(data, filename=path.name))
            ], count, candidate
    return [], count, index


def _option_blocks(
    product: Product,
    selected_option: str,
) -> tuple[list[Any], list[list[Btn]]]:
    blocks: list[Any] = []
    rows: list[list[Btn]] = []
    colors_heading = (
        "Доступные цвета:"
        if product.option_kind != "variant" or product.has_option_prices
        else "Доступные варианты:"
    )
    if product.colors_note:
        blocks.append(paragraph([bold(colors_heading + " "), product.colors_note]))
    if not product.requires_option:
        return blocks, rows
    if selected_option:
        selected_text = selected_option
        if selected_option in product.option_prices:
            selected_text = (
                f"{selected_option} — "
                f"{format_rub(product.unit_price_for(selected_option))}"
            )
        blocks.append(paragraph([bold("Выбрано: "), selected_text]))
    else:
        prompt = "Выберите вариант:" if product.option_kind == "variant" else "Выберите цвет:"
        blocks.append(paragraph(bold(prompt)))
    for index in range(0, len(product.option_choices), 2):
        row: list[Btn] = []
        for offset, choice in enumerate(product.option_choices[index : index + 2]):
            choice_index = index + offset
            label = choice
            if choice in product.option_prices:
                label = f"{choice} — {format_rub(product.unit_price_for(choice))}"
            row.append(
                cb(
                    label,
                    f"color:{product.id}:{choice_index}",
                    "success" if choice == selected_option else None,
                )
            )
        rows.append(row)
    return blocks, rows


def _photo_nav_row(
    product: Product,
    photo_index: int,
    photo_count: int,
) -> list[Btn] | None:
    if photo_count <= 1:
        return None
    row: list[Btn] = []
    if photo_index > 0:
        row.append(cb("◀️", f"photo:{product.id}:{photo_index - 1}"))
    else:
        row.append(disabled("◀️"))
    row.append(disabled(f"{photo_index + 1}/{photo_count}"))
    if photo_index + 1 < photo_count:
        row.append(cb("▶️", f"photo:{product.id}:{photo_index + 1}"))
    else:
        row.append(disabled("▶️"))
    return row


def product_screen(
    product: Product,
    qty: int,
    cart_count: int,
    back_data: str,
    *,
    selected_option: str = "",
    photo_index: int = 0,
) -> Screen:
    if selected_option not in product.option_choices:
        selected_option = ""
    photo_blocks, photo_count, current_photo = _product_photo_blocks(product, photo_index)
    blocks: list[Any] = list(photo_blocks)
    blocks.append(heading(product.title))
    fallback_lines = [f"<b>{esc(product.title)}</b>"]
    if product.description:
        blocks.append(paragraph(truncate(product.description, 900)))
        fallback_lines.append(esc(truncate(product.description, 700)))
    option_blocks, buttons = _option_blocks(product, selected_option)
    blocks.extend(option_blocks)
    if product.colors_note:
        heading_text = (
            "Доступные цвета"
            if product.option_kind != "variant" or product.has_option_prices
            else "Доступные варианты"
        )
        fallback_lines.append(f"{heading_text}: {esc(product.colors_note)}")
    if product.requires_option:
        if selected_option:
            fallback_lines.append(f"Выбрано: {esc(selected_option)}")
        else:
            fallback_lines.append(
                "Выберите вариант." if product.option_kind == "variant" else "Выберите цвет."
            )
    photo_nav = _photo_nav_row(product, current_photo, photo_count)
    if not product.has_price:
        blocks.append(paragraph([bold("Цена по запросу")]))
        blocks.append(paragraph("Стоимость уточняйте у продавца."))
        buttons.append([cb("💬 Уточнить цену", "help")])
        if photo_nav is not None:
            buttons.append(photo_nav)
        buttons.append([cb("Назад", back_data), cb(f"Корзина ({cart_count})", "cart")])
        fallback_lines.extend(["Цена по запросу", "Стоимость уточняйте у продавца."])
        return Screen(blocks=blocks, buttons=buttons, fallback="\n".join(fallback_lines))
    show_from = product.has_option_prices and not selected_option
    base_price = product.min_base_price_kopecks if show_from else product.base_price_for(selected_option)
    unit_price = product.min_unit_price if show_from else product.unit_price_for(selected_option)
    price_prefix = "от " if show_from else ""
    if product.discount_percent > 0 and not show_from:
        blocks.append(
            paragraph(
                [
                    "Старая цена: ",
                    strike(format_rub(base_price)),
                    "\nЦена: ",
                    bold(format_rub(unit_price)),
                    f"\nСкидка: {product.discount_percent}%",
                ]
            )
        )
    else:
        blocks.append(
            paragraph(
                [
                    "Цена: ",
                    bold(f"{price_prefix}{format_rub(unit_price)}"),
                ]
            )
        )
        if product.discount_percent > 0:
            blocks.append(paragraph(f"Скидка: {product.discount_percent}%"))
    blocks.append(paragraph(_stock_line(product)))
    available = product.available
    if available <= 0:
        blocks.append(paragraph("Этот товар сейчас нельзя добавить в корзину."))
    else:
        if qty < 1:
            qty = 1
        if qty > available:
            qty = available
            blocks.append(paragraph(f"Можно выбрать не больше {available} шт."))
        blocks.append(paragraph(f"Количество: {qty}"))
    if available > 0:
        buttons.append(
            [
                cb("−", f"qty:{product.id}:{-1}"),
                disabled(f"{qty} шт."),
                cb("+", f"qty:{product.id}:{1}"),
            ]
        )
        if product.requires_option and not selected_option:
            buttons.append([disabled(f"Сначала выберите {product.option_label}")])
        else:
            buttons.append([cb("В корзину", f"add:{product.id}", "success")])
    else:
        buttons.append([disabled("Нет в наличии")])
    if photo_nav is not None:
        buttons.append(photo_nav)
    buttons.append([cb("Назад", back_data), cb(f"Корзина ({cart_count})", "cart")])
    fallback_lines.append(
        f"Цена: {esc(price_prefix + format_rub(unit_price))}"
    )
    if product.discount_percent and not show_from:
        fallback_lines.append(
            f"Без скидки: {esc(format_rub(base_price))} ({product.discount_percent}%)"
        )
    fallback_lines.append(esc(_stock_line(product)))
    fallback_lines.append(f"Количество: {qty}")
    return Screen(blocks=blocks, buttons=buttons, fallback="\n".join(fallback_lines))


def cart_screen(
    cart: CartView,
    cart_count: int,
    *,
    error: str | None = None,
    note: str | None = None,
) -> Screen:
    blocks: list[Any] = [heading("Корзина")]
    if note:
        blocks.append(paragraph(note))
    if error:
        blocks.append(paragraph(bold(error)))
    if cart.is_empty:
        blocks.append(paragraph("Корзина пуста."))
        buttons = [[cb("В каталог", "catalog"), cb("Мои заказы", "orders:1")]]
        return Screen(
            blocks=blocks,
            buttons=buttons,
            fallback="<b>Корзина</b>\nКорзина пуста.",
        )
    rows = []
    for line in cart.lines:
        rows.append(
            [
                truncate(line.display_title, 36),
                str(line.qty),
                _price_with_old(line.product, line.selected_option),
                format_rub(line.total),
            ]
        )
    blocks.append(table(["Товар", "Кол-во", "Цена", "Сумма"], rows, ["left", "center", "right", "right"]))
    if cart.issues:
        blocks.append(paragraph("Проверьте остатки:\n" + "\n".join(f"• {issue}" for issue in cart.issues)))
    blocks.append(
        _totals_table(
            cart.subtotal,
            cart.discount,
            0,
            cart.goods_total,
            delivery_label="К оплате без доставки",
        )
    )
    buttons: list[list[Btn]] = []
    for line in cart.lines:
        buttons.append(
            [
                cb("−", f"cart:q:{line.product.id}:{-1}"),
                disabled(f"{line.qty} шт."),
                cb("+", f"cart:q:{line.product.id}:{1}"),
                cb("Удалить", f"cart:del:{line.product.id}", "danger"),
            ]
        )
    buttons.append([cb("Добавить ещё", "menu")])
    if cart.issues:
        buttons.append([disabled("Оформить заказ")])
    else:
        buttons.append([cb("Оформить заказ", "checkout", "success")])
    buttons.append([cb("Очистить корзину", "cart:clear", "danger"), cb("Мои заказы", "orders:1")])
    fallback = ["<b>Корзина</b>"]
    for line in cart.lines:
        fallback.append(
            f"• {esc(line.display_title)} × {line.qty} = {esc(format_rub(line.total))}"
        )
    fallback.append(f"Без скидки: {esc(format_rub(cart.subtotal))}")
    fallback.append(f"Скидка: {esc(format_rub(cart.discount))}")
    fallback.append(f"К оплате без доставки: {esc(format_rub(cart.goods_total))}")
    if cart.issues:
        fallback.append("Проблемы: " + "; ".join(esc(issue) for issue in cart.issues))
    return Screen(blocks=blocks, buttons=buttons, fallback="\n".join(fallback))


def clear_cart_screen(cart_count: int) -> Screen:
    return Screen(
        blocks=[
            heading("Очистить корзину?"),
            paragraph(f"Будет удалено товаров: {cart_count} шт."),
        ],
        buttons=[
            [cb("Да, очистить", "cart:clear_yes", "danger")],
            [cb("Нет, назад", "cart")],
        ],
        fallback="<b>Очистить корзину?</b>\nПодтвердите действие.",
    )


def consent_screen(settings: Settings) -> Screen:
    text = (
        "Для оформления заказа мне нужны имя, телефон, город и адрес. "
        "Я использую их только для сборки и доставки заказа, не передаю третьим лицам "
        "и не пишу в логи. Согласие можно отозвать, написав продавцу."
    )
    blocks: list[Any] = [
        heading("Согласие на обработку данных"),
        paragraph(text),
        paragraph(_footer_note(settings)),
    ]
    buttons: list[list[Btn]] = [[cb("Согласен", "consent:yes", "success")]]
    if settings.privacy_url:
        buttons.append([link("Открыть политику", settings.privacy_url)])
    buttons.append([cb("Отмена", "cart")])
    return Screen(
        blocks=blocks,
        buttons=buttons,
        fallback=(
            "<b>Согласие на обработку данных</b>\n"
            f"{esc(text)}\n{esc(_footer_note(settings))}\n"
            "Нажмите «Согласен», чтобы продолжить."
        ),
    )


_CHECKOUT_PROMPTS = {
    "name": (
        "ФИО получателя",
        "Укажите ФИО получателя полностью: фамилия, имя и отчество. "
        "Например: Иванов Иван Иванович.",
    ),
    "phone": ("Телефон для связи", f"Введите номер. Например: {phone_example()}."),
    "city": ("Город", "Введите город доставки."),
    "address": ("Адрес", "Улица, дом, квартира или адрес пункта выдачи."),
    "comment": (
        "Комментарий",
        "Добавьте пожелания к заказу или нажмите «Пропустить».",
    ),
}

_CHECKOUT_STEPS = {
    "name": 1,
    "phone": 2,
    "city": 3,
    "address": 4,
    "delivery": 5,
    "comment": 6,
}


def checkout_prompt(
    field: str,
    customer: Customer,
    cart_count: int,
    *,
    error: str | None = None,
    return_to_summary: bool = False,
) -> Screen:
    title, prompt = _CHECKOUT_PROMPTS[field]
    step = _CHECKOUT_STEPS[field]
    current = getattr(customer, field, "")
    if field == "phone" and current:
        current = format_phone(current)
    blocks: list[Any] = [
        heading("Оформление заказа"),
        paragraph(f"Шаг {step} из {len(_CHECKOUT_STEPS)}"),
        paragraph(bold(title)),
        paragraph(prompt),
    ]
    if current:
        blocks.append(paragraph(["Сейчас: ", code(current)]))
    if error:
        blocks.append(paragraph(bold(error)))
    buttons = [[cb("Назад", "co:back"), cb("Отмена", "menu")]]
    if field == "comment":
        buttons.insert(0, [cb("Пропустить", "co:comment_skip")])
    fallback = [
        "<b>Оформление заказа</b>",
        f"Шаг {step} из {len(_CHECKOUT_STEPS)}. {esc(title)}",
        esc(prompt),
    ]
    if current:
        fallback.append(f"Сейчас: {esc(current)}")
    if error:
        fallback.append(f"<b>{esc(error)}</b>")
    return Screen(blocks=blocks, buttons=buttons, fallback="\n".join(fallback))


def _method_price_text(method: DeliveryMethod, price: int) -> str:
    if method == DeliveryMethod.CDEK:
        return "при получении"
    if price == 0:
        return "бесплатно"
    return format_rub(price)


def delivery_screen(settings: Settings, customer: Customer, price: int) -> Screen:
    rows = [
        [DELIVERY_LABELS[method.value], _method_price_text(method, price)]
        for method in DeliveryMethod
    ]
    parcel_prices = (
        "Яндекс и Озон: "
        f"мелкая посылка — {format_rub(settings.delivery_small_kopecks)}, "
        f"средняя — {format_rub(settings.delivery_medium_kopecks)}, "
        f"крупная — {format_rub(settings.delivery_large_kopecks)}."
    )
    blocks: list[Any] = [
        heading("Способ доставки"),
        paragraph(
            "Доставка СДЭК, Яндекс или Озон. "
            "Стоимость СДЭК сообщат при получении."
        ),
        paragraph(parcel_prices),
        table(["Способ", "Стоимость"], rows, ["left", "right"]),
    ]
    if settings.free_delivery_from_kopecks and price == 0:
        blocks.append(
            paragraph(
                f"Бесплатная доставка от {format_rub(settings.free_delivery_from_kopecks)}."
            )
        )
    buttons: list[list[Btn]] = []
    for method in DeliveryMethod:
        style = "primary" if customer.delivery == method.value else None
        buttons.append(
            [
                cb(
                    f"{DELIVERY_LABELS[method.value]} — {_method_price_text(method, price)}",
                    f"co:delivery:{method.value}",
                    style,
                )
            ]
        )
    buttons.append([cb("Назад", "co:back")])
    fallback = ["<b>Способ доставки</b>", esc(parcel_prices)]
    for method in DeliveryMethod:
        fallback.append(
            f"• {DELIVERY_LABELS[method.value]} — {esc(_method_price_text(method, price))}"
        )
    return Screen(blocks=blocks, buttons=buttons, fallback="\n".join(fallback))


def summary_screen(
    settings: Settings,
    summary: Summary,
    customer: Customer,
    *,
    error: str | None = None,
) -> Screen:
    blocks: list[Any] = [heading("Проверьте заказ")]
    if error:
        blocks.append(paragraph(bold(error)))
    rows = []
    for line in summary.cart.lines:
        rows.append(
            [
                truncate(line.display_title, 36),
                str(line.qty),
                format_rub(line.unit_price),
                format_rub(line.total),
            ]
        )
    blocks.append(table(["Товар", "Кол-во", "Цена", "Сумма"], rows, ["left", "center", "right", "right"]))
    delivery_text = _delivery_value(customer.delivery, summary.totals.delivery)
    blocks.append(
        _totals_table(
            summary.totals.subtotal,
            summary.totals.discount,
            summary.totals.delivery,
            summary.totals.total,
            delivery_label=f"Доставка {DELIVERY_LABELS.get(customer.delivery, customer.delivery)}",
            delivery_text=delivery_text,
        )
    )
    blocks.append(_customer_table(customer))
    if (
        customer.delivery != DeliveryMethod.CDEK.value
        and settings.free_delivery_from_kopecks
        and summary.totals.delivery == 0
    ):
        blocks.append(paragraph("Доставка бесплатная."))
    next_steps = (
        "После подтверждения вы получите реквизиты для оплаты. Продавец проверит "
        "оплату, соберёт и отправит заказ, а трек-номер придёт в этот чат и появится "
        "в разделе «Мои заказы»."
    )
    blocks.append(paragraph(next_steps))
    buttons = [
        [cb("Подтвердить заказ", "co:confirm", "success")],
        [cb("Изменить данные", "co:edit_menu")],
        [cb("В корзину", "cart")],
    ]
    fallback = ["<b>Проверьте заказ</b>"]
    for line in summary.cart.lines:
        fallback.append(
            f"• {esc(line.display_title)} × {line.qty} = {esc(format_rub(line.total))}"
        )
    fallback.append(f"Без скидки: {esc(format_rub(summary.totals.subtotal))}")
    fallback.append(f"Скидка: {esc(format_rub(summary.totals.discount))}")
    fallback.append(
        f"Доставка: {esc(DELIVERY_LABELS.get(customer.delivery, customer.delivery))} — "
        f"{esc(delivery_text)}"
    )
    fallback.append(f"<b>Итого: {esc(format_rub(summary.totals.total))}</b>")
    fallback.append(f"ФИО получателя: {esc(customer.name)}")
    fallback.append(f"Телефон: {esc(format_phone(customer.phone))}")
    fallback.append(f"Город: {esc(customer.city)}")
    fallback.append(f"Адрес: {esc(customer.address)}")
    if customer.birthday:
        fallback.append(f"День рождения: {esc(customer.birthday)}")
    if customer.comment:
        fallback.append(f"Комментарий: {esc(customer.comment)}")
    fallback.append(esc(next_steps))
    return Screen(blocks=blocks, buttons=buttons, fallback="\n".join(fallback))


def edit_menu_screen(customer: Customer) -> Screen:
    blocks = [
        heading("Изменить данные"),
        paragraph("Выберите поле, которое нужно исправить."),
        _customer_table(customer),
    ]
    buttons = [
        [cb("ФИО", "co:edit:name"), cb("Телефон", "co:edit:phone")],
        [cb("Город", "co:edit:city"), cb("Адрес", "co:edit:address")],
        [cb("Доставка", "co:edit:delivery"), cb("Комментарий", "co:edit:comment")],
        [cb("Назад к заказу", "co:summary")],
    ]
    return Screen(
        blocks=blocks,
        buttons=buttons,
        fallback="<b>Изменить данные</b>\nВыберите поле.",
    )


def _payment_blocks(settings: Settings, order: Order) -> list[Any]:
    blocks: list[Any] = []
    details: list[Any] = [heading("Реквизиты для оплаты")]
    if settings.payment_bank:
        details.append(paragraph(["Банк: ", bold(settings.payment_bank)]))
    if settings.payment_recipient:
        details.append(paragraph(["Получатель: ", bold(settings.payment_recipient)]))
    if settings.payment_card:
        details.append(paragraph(["Карта: ", code(settings.payment_card)]))
    if settings.payment_phone:
        details.append(paragraph(["Телефон: ", code(settings.payment_phone)]))
    details.append(paragraph(["Сумма: ", bold(format_rub(order.total_kopecks))]))
    details.append(paragraph(["Номер заказа: ", bold(order.public_number)]))
    if order.payer_full_name:
        details.append(paragraph(["Плательщик: ", bold(order.payer_full_name)]))
        details.append(
            paragraph(
                "ФИО плательщика: "
                + (
                    "совпадает с получателем."
                    if order.payer_matches_recipient
                    else "другое лицо."
                )
            )
        )
    details.append(
        paragraph(
            "В комментарии к переводу укажите номер заказа. "
            "После перевода нажмите «Я оплатил» и пришлите скрин оплаты."
        )
    )
    if not settings.payment_configured():
        details.append(
            paragraph(
                bold(
                    "Реквизиты ещё не настроены. Напишите продавцу, чтобы получить их."
                )
            )
        )
    blocks.extend(details)
    return blocks


def payment_screen(settings: Settings, order: Order, *, kind: str = "awaiting_payment") -> Screen:
    blocks: list[Any] = [
        heading(f"Заказ {order.public_number}"),
        paragraph(f"Статус: {order.status_label}"),
    ]
    greeting = order_greeting(order, settings) if kind != "cancelled" else ""
    if greeting:
        blocks.append(divider())
        blocks.append(paragraph(bold("🎉 Поздравляем!")))
        blocks.append(paragraph(greeting))
        blocks.append(divider())
    left = minutes_left(order.reserve_expires_at)
    if kind == "awaiting_payment" and left:
        blocks.append(
            paragraph(
                f"Бронь действует ещё {left} {plural(left, 'минуту', 'минуты', 'минут')}. "
                f"До {fmt_time(order.reserve_expires_at, settings.timezone)}."
            )
        )
    if kind == "payment_failed":
        blocks.append(
            paragraph(
                "Оплата пока не найдена. Проверьте перевод и пришлите скрин оплаты "
                "или напишите продавцу."
            )
        )
    if kind == "cancelled":
        blocks.append(paragraph("Заказ отменён, бронь снята."))
    else:
        blocks.extend(_payment_blocks(settings, order))
    blocks.append(
        _totals_table(
            order.subtotal_kopecks,
            order.discount_kopecks,
            order.delivery_kopecks,
            order.total_kopecks,
            delivery_label=f"Доставка {order.delivery_label}",
            delivery_text=_delivery_value(order.delivery_method, order.delivery_kopecks),
        )
    )
    if kind != "cancelled":
        blocks.extend(_order_flow_blocks())
    buttons: list[list[Btn]] = []
    if kind in {"awaiting_payment", "payment_failed"}:
        buttons.append([cb("Я оплатил", f"pay:{order.id}", "success")])
        buttons.append([cb("Приложить скрин оплаты", f"receipt:{order.id}")])
    if kind == "cancelled":
        buttons.append([cb("Оформить заново", "menu", "primary")])
    if settings.payment_card:
        buttons.append([copy_btn("Скопировать карту", settings.payment_card)])
    if settings.payment_phone:
        buttons.append([copy_btn("Скопировать телефон", settings.payment_phone)])
    contact = settings.owner_contact_url()
    row: list[Btn] = [cb("Мои заказы", "orders:1")]
    if contact:
        row.append(link("Связаться", contact))
    buttons.append(row)
    fallback = [
        f"<b>Заказ {esc(order.public_number)}</b>",
        f"Статус: {esc(order.status_label)}",
    ]
    if greeting:
        fallback.append(f"<b>🎉 Поздравляем!</b>\n{esc(greeting)}")
    fallback.append(f"Сумма: {esc(format_rub(order.total_kopecks))}")
    if settings.payment_bank:
        fallback.append(f"Банк: {esc(settings.payment_bank)}")
    if settings.payment_recipient:
        fallback.append(f"Получатель: {esc(settings.payment_recipient)}")
    if settings.payment_card:
        fallback.append(f"Карта: {esc(settings.payment_card)}")
    if settings.payment_phone:
        fallback.append(f"Телефон: {esc(settings.payment_phone)}")
    if not settings.payment_configured():
        fallback.append("Реквизиты ещё не настроены. Напишите продавцу, чтобы получить их.")
    fallback.append("В комментарии к переводу укажите номер заказа.")
    if kind == "payment_failed":
        fallback.append("Оплата пока не найдена. Проверьте перевод или напишите продавцу.")
    if kind == "cancelled":
        fallback.append("Заказ отменён, бронь снята.")
    else:
        fallback.extend(_order_flow_fallback())
    return Screen(blocks=blocks, buttons=buttons, fallback="\n".join(fallback))


def payment_payer_screen(order: Order, *, error: str | None = None) -> Screen:
    blocks: list[Any] = [
        heading(f"Подтверждение оплаты {order.public_number}"),
        paragraph(
            "Укажите, совпадает ли ФИО плательщика с ФИО получателя. "
            "Это нужно, чтобы продавец смог найти перевод в банке."
        ),
        paragraph(f"Заказ: {order.public_number}"),
        paragraph(f"Сумма: {format_rub(order.total_kopecks)}"),
        paragraph(f"ФИО получателя: {order.customer_name}"),
    ]
    if error:
        blocks.append(paragraph(bold(error)))
    buttons = [
        [cb("ФИО совпадает с получателем", f"pay:self:{order.id}", "primary")],
        [cb("Оплачивает другое лицо", f"pay:other:{order.id}")],
        [cb("Назад", f"order:open:{order.id}")],
    ]
    fallback = [
        f"<b>Подтверждение оплаты {esc(order.public_number)}</b>",
        "Укажите, совпадает ли ФИО плательщика с ФИО получателя.",
        f"Сумма: {esc(format_rub(order.total_kopecks))}",
        f"ФИО получателя: {esc(order.customer_name)}",
    ]
    if error:
        fallback.append(esc(error))
    return Screen(blocks=blocks, buttons=buttons, fallback="\n".join(fallback))


def payer_name_prompt(order: Order, *, error: str | None = None) -> Screen:
    blocks: list[Any] = [
        heading("ФИО плательщика"),
        paragraph(
            "Введите ФИО того, кто перевёл оплату, как оно указано в банке: "
            "фамилия, имя и отчество. Например: Петров Пётр Петрович."
        ),
        paragraph(f"Заказ: {order.public_number}"),
        paragraph(f"Сумма: {format_rub(order.total_kopecks)}"),
        paragraph(f"ФИО получателя: {order.customer_name}"),
    ]
    if error:
        blocks.append(paragraph(bold(error)))
    fallback = [
        "<b>ФИО плательщика</b>",
        "Введите ФИО плательщика полностью: фамилия, имя и отчество.",
        f"Заказ: {esc(order.public_number)}",
        f"Сумма: {esc(format_rub(order.total_kopecks))}",
        f"ФИО получателя: {esc(order.customer_name)}",
    ]
    if error:
        fallback.append(esc(error))
    return Screen(
        blocks=blocks,
        buttons=[
            [cb("Назад", f"pay:{order.id}"), cb("К заказу", f"order:open:{order.id}")]
        ],
        fallback="\n".join(fallback),
    )


def pending_screen(order: Order) -> Screen:
    blocks: list[Any] = [
        heading("Ожидает проверки оплаты"),
        paragraph(
            "Скрин оплаты получен. Продавец проверит поступление вручную "
            "и подтвердит заказ."
        ),
        paragraph(
            "После подтверждения мы соберём и отправим заказ. Трек-номер придёт "
            "в этот чат и появится в разделе «Мои заказы»."
        ),
        paragraph(f"Заказ: {order.public_number}"),
        paragraph(f"Сумма: {format_rub(order.total_kopecks)}"),
        paragraph(f"Статус: {order.status_label}"),
    ]
    fallback = [
        "<b>Ожидает проверки оплаты</b>",
        f"Заказ: {esc(order.public_number)}",
        f"Сумма: {esc(format_rub(order.total_kopecks))}",
        "Скрин оплаты получен. Продавец проверит поступление вручную.",
        "После подтверждения мы соберём и отправим заказ. Трек-номер придёт "
        "в этот чат и появится в разделе «Мои заказы».",
    ]
    if order.payer_full_name:
        payer_note = (
            "совпадает с получателем"
            if order.payer_matches_recipient
            else "другое лицо"
        )
        blocks.append(paragraph(f"Плательщик: {order.payer_full_name}"))
        blocks.append(paragraph(f"ФИО плательщика: {payer_note}."))
        fallback.append(f"Плательщик: {esc(order.payer_full_name)}")
        fallback.append(f"ФИО плательщика: {payer_note}.")
    buttons = [
        [cb("Заменить скрин оплаты", f"receipt:{order.id}")],
        [cb("Мои заказы", "orders:1")],
    ]
    return Screen(blocks=blocks, buttons=buttons, fallback="\n".join(fallback))


def receipt_prompt(order: Order, *, error: str | None = None) -> Screen:
    blocks: list[Any] = [
        heading(f"Скрин оплаты по заказу {order.public_number}"),
        paragraph(
            "Пришлите скрин перевода или чека именно по этому заказу. "
            "Без скрина оплата не будет передана на проверку."
        ),
        paragraph(f"Заказ: {order.public_number}"),
        paragraph(f"Сумма: {format_rub(order.total_kopecks)}"),
    ]
    fallback = [
        f"<b>Скрин оплаты по заказу {esc(order.public_number)}</b>",
        "Пришлите скрин перевода или чека именно по этому заказу. "
        "Без скрина оплата не будет передана на проверку.",
        f"Заказ: {esc(order.public_number)}",
        f"Сумма: {esc(format_rub(order.total_kopecks))}",
    ]
    if order.payer_full_name:
        payer_note = (
            "совпадает с получателем"
            if order.payer_matches_recipient
            else "другое лицо"
        )
        blocks.append(paragraph(f"Плательщик: {order.payer_full_name}"))
        blocks.append(paragraph(f"ФИО плательщика: {payer_note}."))
        fallback.append(f"Плательщик: {esc(order.payer_full_name)}")
        fallback.append(f"ФИО плательщика: {payer_note}.")
    blocks.append(
        paragraph("В назначении платежа желательно указать номер заказа. Отправьте фото или файл.")
    )
    fallback.append(
        "В назначении платежа желательно указать номер заказа. Отправьте фото или файл."
    )
    if error:
        blocks.append(paragraph(bold(error)))
        fallback.append(esc(error))
    return Screen(
        blocks=blocks,
        buttons=[[cb("Назад к заказу", f"order:open:{order.id}")]],
        fallback="\n".join(fallback),
    )


def orders_screen(
    orders: list[Order],
    page: int,
    pages: int,
    settings: Settings,
    *,
    total: int | None = None,
) -> Screen:
    blocks: list[Any] = [heading("Мои заказы")]
    if not orders:
        blocks.append(
            paragraph(
                "Заказов пока нет. Выберите товар в каталоге — "
                "после оформления он появится здесь."
            )
        )
        return Screen(
            blocks=blocks,
            buttons=[[cb("В каталог", "catalog"), cb("Корзина", "cart")]],
            fallback="<b>Мои заказы</b>\nЗаказов пока нет.",
        )
    intro = "Новые заказы сверху. Нажмите на заказ, чтобы открыть состав, статус и доставку."
    blocks.append(paragraph(intro))
    if total is not None:
        blocks.append(paragraph(f"Всего заказов: {total}"))
    if pages > 1:
        blocks.append(paragraph(f"Страница {page} из {pages}"))
    buttons: list[list[Btn]] = []
    fallback_buttons: list[list[Btn]] = []
    fallback_lines = ["<b>Мои заказы</b>", esc(intro)]
    if total is not None:
        fallback_lines.append(f"Всего заказов: {total}")
    if pages > 1:
        fallback_lines.append(f"Страница {page} из {pages}")
    for order in orders:
        blocks.append(divider())
        hint = _order_status_hint(order)
        blocks.append(
            paragraph(
                [
                    bold(f"Заказ {order.public_number}"),
                    "  ·  ",
                    bold(order.status_label),
                ]
            )
        )
        blocks.append(
            paragraph(
                [
                    f"Сумма: {format_rub(order.total_kopecks)}",
                    "  ·  ",
                    f"Создан: {fmt_dt(order.created_at, settings.timezone)}",
                ]
            )
        )
        blocks.append(paragraph(hint))
        action = [
            cb(
                f"Открыть заказ {order.public_number}",
                f"order:open:{order.id}",
                _order_status_style(order.status),
            )
        ]
        blocks.append(rich_buttons(action))
        fallback_buttons.append(action)
        fallback_lines.extend(
            [
                "",
                f"<b>Заказ {esc(order.public_number)}</b> — {esc(order.status_label)}",
                f"Сумма: {esc(format_rub(order.total_kopecks))}",
                f"Создан: {esc(fmt_dt(order.created_at, settings.timezone))}",
                esc(hint),
            ]
        )
    nav: list[Btn] = []
    if page > 1:
        nav.append(cb("Назад", f"orders:{page - 1}"))
    if page < pages:
        nav.append(cb("Дальше", f"orders:{page + 1}"))
    if nav:
        buttons.append(nav)
    buttons.append([cb("В каталог", "catalog"), cb("Корзина", "cart")])
    return Screen(
        blocks=blocks,
        buttons=buttons,
        fallback_buttons=[*fallback_buttons, *buttons],
        fallback="\n".join(fallback_lines),
    )


def order_detail_screen(
    settings: Settings,
    order: Order,
    items: list[OrderItem],
) -> Screen:
    hint = _order_status_hint(order)
    blocks: list[Any] = [
        heading(f"Заказ {order.public_number}"),
        paragraph([bold("Статус: "), bold(order.status_label)]),
        paragraph(hint),
        paragraph(f"Создан: {fmt_dt(order.created_at, settings.timezone)}"),
    ]
    greeting = order_greeting(order, settings)
    if greeting and order.status != OrderStatus.CANCELLED.value:
        blocks.append(paragraph(bold("🎉 Поздравляем!")))
        blocks.append(paragraph(greeting))
    if order.track_number:
        blocks.append(paragraph(["Трек-номер: ", code(order.track_number)]))
    if order.status == OrderStatus.CANCELLED.value and order.cancel_reason:
        blocks.append(paragraph(f"Причина отмены: {order.cancel_reason}"))
    if order.reserve_expires_at and order.status in {
        OrderStatus.AWAITING_PAYMENT.value,
        OrderStatus.PAYMENT_FAILED.value,
    }:
        left = minutes_left(order.reserve_expires_at)
        if left:
            blocks.append(
                paragraph(
                    f"Бронь ещё {left} {plural(left, 'минуту', 'минуты', 'минут')}."
                )
            )
    blocks.append(divider())
    blocks.append(paragraph(bold("Состав заказа")))
    blocks.append(_order_items_table(items, compact=True))
    blocks.append(divider())
    blocks.append(paragraph(bold("Сумма")))
    blocks.append(
        _totals_table(
            order.subtotal_kopecks,
            order.discount_kopecks,
            order.delivery_kopecks,
            order.total_kopecks,
            delivery_label=f"Доставка {order.delivery_label}",
            delivery_text=_delivery_value(order.delivery_method, order.delivery_kopecks),
        )
    )
    blocks.append(divider())
    blocks.append(paragraph(bold("Получатель и доставка")))
    blocks.append(
        table(
            ["Поле", "Данные"],
            [
                ["Способ доставки", order.delivery_label],
                ["ФИО получателя", order.customer_name],
                ["Телефон", format_phone(order.phone)],
                ["День рождения", order.birthday or "—"],
                ["Город", order.city],
                ["Адрес", order.address],
                ["Комментарий", order.comment or "—"],
            ],
            ["left", "left"],
        )
    )
    buttons: list[list[Btn]] = []
    if order.status in {
        OrderStatus.AWAITING_PAYMENT.value,
        OrderStatus.PAYMENT_FAILED.value,
    }:
        buttons.append([cb("Я оплатил", f"pay:{order.id}", "success")])
    if order.status in {
        OrderStatus.AWAITING_PAYMENT.value,
        OrderStatus.AWAITING_CONFIRMATION.value,
        OrderStatus.PAYMENT_FAILED.value,
    }:
        buttons.append([cb("Приложить скрин оплаты", f"receipt:{order.id}")])
    row: list[Btn] = [cb("Мои заказы", "orders:1")]
    contact = settings.owner_contact_url()
    if contact:
        row.append(link("Связаться", contact))
    buttons.append(row)
    fallback = [
        f"<b>Заказ {esc(order.public_number)}</b>",
        f"Статус: {esc(order.status_label)}",
        esc(hint),
        f"Создан: {esc(fmt_dt(order.created_at, settings.timezone))}",
        f"Сумма: {esc(format_rub(order.total_kopecks))}",
        f"Доставка: {esc(order.delivery_label)} — "
        f"{esc(_delivery_value(order.delivery_method, order.delivery_kopecks))}",
        f"Адрес: {esc(order.city)}, {esc(order.address)}",
    ]
    if greeting and order.status != OrderStatus.CANCELLED.value:
        fallback.append(f"<b>🎉 Поздравляем!</b>\n{esc(greeting)}")
    if order.track_number:
        fallback.append(f"Трек-номер: {esc(order.track_number)}")
    if order.status == OrderStatus.CANCELLED.value and order.cancel_reason:
        fallback.append(f"Причина отмены: {esc(order.cancel_reason)}")
    for item in items:
        fallback.append(
            f"• {esc(item.display_title)} × {item.qty} — "
            f"{esc(format_rub(item.line_total_kopecks))}"
        )
    return Screen(blocks=blocks, buttons=buttons, fallback="\n".join(fallback))


def status_notification_screen(settings: Settings, order: Order, items: list[OrderItem]) -> Screen:
    headings = {
        OrderStatus.CONFIRMED.value: "Ваш заказ подтверждён",
        OrderStatus.ASSEMBLING.value: "Заказ собирается",
        OrderStatus.SHIPPED.value: "Заказ отправлен",
        OrderStatus.DELIVERED.value: "Заказ получен",
        OrderStatus.CANCELLED.value: "Заказ отменён",
        OrderStatus.PAYMENT_FAILED.value: "Оплата не поступила",
    }
    status_hint = _order_status_hint(order)
    blocks: list[Any] = [
        heading(headings.get(order.status, "Статус заказа изменён")),
        paragraph(f"Заказ: {order.public_number}"),
        paragraph(f"Статус: {order.status_label}"),
        paragraph(status_hint),
    ]
    if order.track_number:
        blocks.append(paragraph(["Трек-номер: ", code(order.track_number)]))
    if order.status == OrderStatus.CANCELLED.value and order.cancel_reason:
        blocks.append(paragraph(f"Причина: {order.cancel_reason}"))
    blocks.append(_order_items_table(items))
    blocks.append(
        _totals_table(
            order.subtotal_kopecks,
            order.discount_kopecks,
            order.delivery_kopecks,
            order.total_kopecks,
            delivery_label=f"Доставка {order.delivery_label}",
            delivery_text=_delivery_value(order.delivery_method, order.delivery_kopecks),
        )
    )
    buttons: list[list[Btn]] = [[cb("Мои заказы", "orders:1")]]
    contact = settings.owner_contact_url()
    if contact:
        buttons.append([link("Связаться", contact)])
    if order.status in {OrderStatus.AWAITING_PAYMENT.value, OrderStatus.PAYMENT_FAILED.value}:
        buttons.insert(0, [cb("Я оплатил", f"pay:{order.id}", "success")])
    fallback = [
        f"<b>{esc(headings.get(order.status, 'Статус заказа изменён'))}</b>",
        f"Заказ: {esc(order.public_number)}",
        f"Статус: {esc(order.status_label)}",
        esc(status_hint),
    ]
    if order.track_number:
        fallback.append(f"Трек-номер: {esc(order.track_number)}")
    fallback.append(f"Сумма: {esc(format_rub(order.total_kopecks))}")
    return Screen(
        blocks=blocks,
        buttons=buttons,
        fallback="\n".join(fallback),
    )


def help_screen(settings: Settings) -> Screen:
    blocks: list[Any] = [
        heading("Помощь"),
        heading("Как проходит заказ", size=3),
        paragraph(
            "1. Оформляете заказ и получаете реквизиты для оплаты."
        ),
        paragraph(
            "2. Переводите сумму, нажимаете «Я оплатил», указываете ФИО плательщика "
            "и присылаете скрин оплаты."
        ),
        paragraph(
            "3. Продавец вручную проверяет поступление и подтверждает заказ."
        ),
        paragraph(
            "4. Мы собираем и отправляем заказ выбранной службой доставки."
        ),
        paragraph(
            "5. После отправки присылаем трек-номер в этот чат — он также появляется "
            "в разделе «Мои заказы»."
        ),
        paragraph(
            "6. После получения посылки продавец обновит статус заказа на «Получен»."
        ),
    ]
    blocks.append(divider())
    blocks.append(
        paragraph("Бот не подтверждает оплату автоматически — это делает продавец.")
    )
    if settings.privacy_url:
        blocks.append(paragraph(["Политика данных: ", settings.privacy_url]))
    blocks.append(paragraph(
        "Если ошиблись с данными или нужен другой способ доставки, напишите продавцу."
    ))
    buttons: list[list[Btn]] = []
    contact = settings.owner_contact_url()
    if contact:
        buttons.append([link("Связаться с продавцом", contact)])
    buttons.append([cb("Назад", "menu"), cb("Мои заказы", "orders:1")])
    fallback = [
        "<b>Помощь</b>",
        "<b>Как проходит заказ</b>",
        "1. Оформляете заказ и получаете реквизиты для оплаты.",
        "2. Переводите сумму, нажимаете «Я оплатил», указываете ФИО плательщика "
        "и присылаете скрин оплаты.",
        "3. Продавец вручную проверяет поступление и подтверждает заказ.",
        "4. Мы собираем и отправляем заказ выбранной службой доставки.",
        "5. После отправки присылаем трек-номер в этот чат — он также появляется "
        "в разделе «Мои заказы».",
        "6. После получения посылки продавец обновит статус заказа на «Получен».",
        "Бот не подтверждает оплату автоматически — это делает продавец.",
        "Если ошиблись с данными или нужен другой способ доставки, напишите продавцу.",
    ]
    return Screen(
        blocks=blocks,
        buttons=buttons,
        fallback="\n".join(fallback),
    )


# ---------- owner screens ----------


def owner_order_screen(
    settings: Settings,
    order: Order,
    items: list[OrderItem],
    *,
    admin: bool = False,
    back_data: str | None = None,
) -> Screen:
    blocks: list[Any] = [
        heading(f"Заказ {order.public_number}"),
        paragraph(f"Статус: {order.status_label}"),
        paragraph(
            f"Создан: {fmt_dt(order.created_at, settings.timezone)}  ·  "
            f"Обновлён: {fmt_dt(order.updated_at, settings.timezone)}"
        ),
    ]
    if order.reserve_expires_at and order.status in {
        OrderStatus.AWAITING_PAYMENT.value,
        OrderStatus.PAYMENT_FAILED.value,
    }:
        blocks.append(
            paragraph(
                f"Бронь до {fmt_dt(order.reserve_expires_at, settings.timezone)}"
            )
        )
    if order.paid_claimed_at:
        blocks.append(paragraph(f"Покупатель нажал «Я оплатил»: {fmt_dt(order.paid_claimed_at, settings.timezone)}"))
    blocks.append(_order_items_table(items))
    blocks.append(
        _totals_table(
            order.subtotal_kopecks,
            order.discount_kopecks,
            order.delivery_kopecks,
            order.total_kopecks,
            delivery_label=f"Доставка {order.delivery_label}",
            delivery_text=_delivery_value(order.delivery_method, order.delivery_kopecks),
        )
    )
    blocks.append(
        table(
            ["Покупатель", "Данные"],
            [
                ["ФИО получателя", order.customer_name],
                ["Телефон", format_phone(order.phone)],
                ["День рождения", order.birthday or "—"],
                ["Username", username_text(order.username)],
                ["Telegram ID", str(order.user_id)],
                ["Город", order.city],
                ["Адрес", order.address],
                ["Доставка", order.delivery_label],
                ["Комментарий", order.comment or "—"],
                ["Согласие", fmt_dt(order.consent_at, settings.timezone) if order.consent_at else "—"],
                [
                    "ФИО плательщика",
                    (
                        order.payer_full_name
                        + (
                            " (совпадает с получателем)"
                            if order.payer_matches_recipient
                            else " (другое лицо)"
                        )
                        if order.payer_full_name
                        else "—"
                    ),
                ],
                ["Скрин оплаты", "получен" if order.receipt_file_id else "нет"],
            ],
            ["left", "left"],
        )
    )
    if order.track_number:
        blocks.append(paragraph(["Трек-номер: ", code(order.track_number)]))
    buttons: list[list[Btn]] = []
    status = order.status
    if status == OrderStatus.AWAITING_CONFIRMATION.value:
        buttons.append([cb("Оплата пришла", f"owner:confirm:{order.id}", "success")])
        buttons.append([cb("Оплата не пришла", f"owner:reject:{order.id}", "danger")])
    elif status == OrderStatus.PAYMENT_FAILED.value:
        buttons.append([cb("Оплата пришла", f"owner:confirm:{order.id}", "success")])
        buttons.append([cb("Отменить заказ", f"owner:cancel:{order.id}", "danger")])
    elif status == OrderStatus.CONFIRMED.value:
        buttons.append([cb("Собирается", f"owner:assembling:{order.id}", "primary")])
        buttons.append([cb("Отменить заказ", f"owner:cancel:{order.id}", "danger")])
    elif status == OrderStatus.ASSEMBLING.value:
        buttons.append([cb("Отправлен", f"owner:ship:{order.id}", "primary")])
        buttons.append([cb("Отменить заказ", f"owner:cancel:{order.id}", "danger")])
    elif status == OrderStatus.SHIPPED.value:
        buttons.append([cb("Получен", f"owner:delivered:{order.id}", "success")])
    elif status == OrderStatus.AWAITING_PAYMENT.value:
        buttons.append([cb("Отменить заказ", f"owner:cancel:{order.id}", "danger")])
    if order.receipt_file_id:
        buttons.append([cb("Показать скрин оплаты", f"owner:receipt:{order.id}")])
    contact = settings.owner_contact_url_for_user(order.user_id, order.username)
    if contact:
        buttons.append([link("Связаться с покупателем", contact)])
    if admin:
        buttons.append([cb("К списку заказов", back_data or "admin:orders:all:all:1")])
    else:
        buttons.append([cb("Открыть в админке", f"admin:order:{order.id}")])
    fallback = [
        f"<b>Заказ {esc(order.public_number)}</b>",
        f"Статус: {esc(order.status_label)}",
        f"Сумма: {esc(format_rub(order.total_kopecks))}",
        f"ФИО получателя: {esc(order.customer_name)}",
        f"ФИО плательщика: {esc(order.payer_full_name or '—')}"
        + (
            " (совпадает с получателем)"
            if order.payer_matches_recipient
            else " (другое лицо)"
            if order.payer_full_name
            else ""
        ),
        f"Скрин оплаты: {'получен' if order.receipt_file_id else 'нет'}",
        f"Телефон: {esc(format_phone(order.phone))}",
        f"Город: {esc(order.city)}",
        f"Адрес: {esc(order.address)}",
        f"Доставка: {esc(order.delivery_label)} — "
        f"{esc(_delivery_value(order.delivery_method, order.delivery_kopecks))}",
        f"День рождения: {esc(order.birthday or '—')}",
        f"Комментарий: {esc(order.comment or '—')}",
    ]
    return Screen(blocks=blocks, buttons=buttons, fallback="\n".join(fallback))


# ---------- admin screens ----------


def admin_menu_screen(counts: dict[str, int], product_count: int) -> Screen:
    awaiting = counts.get(OrderStatus.AWAITING_CONFIRMATION.value, 0)
    waiting = counts.get(OrderStatus.AWAITING_PAYMENT.value, 0)
    blocks = [
        heading("Админка"),
        paragraph(f"Ждут проверки оплаты: {awaiting}"),
        paragraph(f"Ждут оплаты: {waiting}"),
        paragraph(f"Товаров: {product_count}"),
    ]
    buttons = [
        [cb("Заказы за сегодня", "admin:orders:all:today:1", "primary")],
        [cb("Заказы за вчера", "admin:orders:all:yesterday:1")],
        [cb("Заказы за всё время", "admin:orders:all:all:1")],
        [cb("Товары", "admin:products:1")],
        [cb("Добавить товар", "admin:add", "success")],
        [cb("Excel-отчёт за сегодня", "admin:report")],
        [cb("Категории", "admin:categories")],
    ]
    return Screen(blocks=blocks, buttons=buttons, fallback="<b>Админка</b>\nУправление товарами и заказами.")


def admin_products_screen(
    products: list[Product],
    page: int,
    pages: int,
    total: int,
    *,
    category_id: int | None = None,
) -> Screen:
    blocks: list[Any] = [heading("Товары"), paragraph(f"Всего: {total}")]
    if pages > 1:
        blocks.append(paragraph(f"Страница {page} из {pages}"))
    buttons: list[list[Btn]] = []
    for product in products:
        state = "скрыт" if not product.is_active else f"остаток {product.available}"
        blocks.append(
            paragraph(
                [
                    bold(product.title),
                    "  ·  ",
                    format_rub(product.unit_price),
                    "  ·  ",
                    state,
                ]
            )
        )
        buttons.append([cb(f"{truncate(product.title, 36)} — {format_rub(product.unit_price)}", f"admin:product:{product.id}")])
    if not products:
        blocks.append(paragraph("Товаров пока нет."))
    nav_prefix = f"admin:products_cat:{category_id}" if category_id else "admin:products"
    nav: list[Btn] = []
    if page > 1:
        nav.append(cb("Назад", f"{nav_prefix}:{page - 1}"))
    if page < pages:
        nav.append(cb("Дальше", f"{nav_prefix}:{page + 1}"))
    if nav:
        buttons.append(nav)
    buttons.append([cb("Добавить товар", "admin:add", "success")])
    buttons.append([cb("В админку", "admin:menu")])
    fallback = ["<b>Товары</b>"]
    for product in products:
        fallback.append(f"• {esc(product.title)} — {esc(format_rub(product.unit_price))}")
    return Screen(blocks=blocks, buttons=buttons, fallback="\n".join(fallback))


def admin_product_screen(product: Product) -> Screen:
    size_label = DELIVERY_SIZE_LABELS.get(
        product.delivery_size, DELIVERY_SIZE_LABELS[DeliverySize.MEDIUM.value]
    )
    option_price_lines = [
        f"{name}: {format_rub(product.unit_price_for(name))}"
        for name in product.option_prices
    ]
    blocks = [
        heading(product.title),
        paragraph(f"Категория: {product.category_title}"),
        paragraph(f"Размер для доставки: {size_label}"),
        paragraph(f"Цена без скидки: {format_rub(product.price_kopecks)}"),
        paragraph(f"Скидка: {product.discount_percent}%"),
        paragraph(f"Цена со скидкой: {format_rub(product.unit_price)}"),
        paragraph(f"Остаток: {product.stock}, зарезервировано: {product.reserved}, доступно: {product.available}"),
        paragraph(f"Статус: {'активен' if product.is_active else 'скрыт'}"),
        paragraph(product.description or "Описание не заполнено."),
    ]
    if option_price_lines:
        blocks.append(paragraph("Цены вариантов: " + "; ".join(option_price_lines)))
    if product.photo_file_id:
        blocks.append(paragraph("Фото добавлено."))
    buttons = [
        [cb("Название", f"admin:edit:{product.id}:title"), cb("Описание", f"admin:edit:{product.id}:description")],
        [cb("Цена", f"admin:edit:{product.id}:price"), cb("Скидка", f"admin:edit:{product.id}:discount")],
        [cb("Остаток", f"admin:edit:{product.id}:stock"), cb("Категория", f"admin:edit:{product.id}:category")],
        [cb("Размер доставки", f"admin:edit:{product.id}:delivery_size")],
        [cb("Фото", f"admin:edit:{product.id}:photo")],
        [cb("Скрыть" if product.is_active else "Показать", f"admin:toggle:{product.id}", "danger" if product.is_active else "success")],
        [cb("К товарам", "admin:products:1")],
    ]
    return Screen(
        blocks=blocks,
        buttons=buttons,
        fallback=(
            f"<b>{esc(product.title)}</b>\nЦена: {esc(format_rub(product.unit_price))}"
            + (
                f"\nВарианты: {esc('; '.join(option_price_lines))}"
                if option_price_lines
                else ""
            )
            + f"\nОстаток: {product.available}"
        ),
    )


def admin_add_screen(
    step: str,
    draft: dict,
    categories: list[Category],
    *,
    error: str | None = None,
) -> Screen:
    prompts = {
        "category": ("Категория", "Выберите категорию нового товара."),
        "title": ("Название", "Напишите название товара."),
        "description": ("Описание", "Напишите описание товара."),
        "price": ("Цена", "Введите цену в рублях. Например: 19990 или 19990,50."),
        "discount": ("Скидка", "Введите скидку в процентах от 0 до 100 или /skip."),
        "stock": ("Остаток", "Введите количество на складе."),
        "photo": ("Фото", "Отправьте фото товара или /skip."),
    }
    title, prompt = prompts[step]
    blocks: list[Any] = [
        heading("Новый товар"),
        paragraph(bold(title)),
        paragraph(prompt),
    ]
    if draft:
        labels = {
            "category_id": "категория",
            "title": "название",
            "description": "описание",
            "price_kopecks": "цена",
            "discount_percent": "скидка",
            "stock": "остаток",
            "photo_file_id": "фото",
        }
        parts: list[str] = []
        for key, value in draft.items():
            if value in (None, ""):
                continue
            label = labels.get(key, key)
            if key == "category_id":
                value = next(
                    (category.title for category in categories if category.id == value),
                    value,
                )
            elif key == "price_kopecks":
                value = format_rub(int(value))
            elif key == "discount_percent":
                value = f"{value}%"
            elif key == "photo_file_id":
                value = "добавлено"
            parts.append(f"{label}: {value}")
        if parts:
            blocks.append(paragraph("Черновик: " + ", ".join(parts)))
    if error:
        blocks.append(paragraph(bold(error)))
    buttons: list[list[Btn]] = []
    if step == "category":
        for category in categories:
            buttons.append([cb(truncate(category.title, 30), f"admin:add_cat:{category.id}")])
        if not categories:
            blocks.append(paragraph("Сначала создайте категорию."))
            buttons.append([cb("Создать категорию", "admin:cat_add", "success")])
    buttons.append([cb("Отмена", "admin:menu")])
    return Screen(
        blocks=blocks,
        buttons=buttons,
        fallback=f"<b>Новый товар</b>\n{esc(title)}\n{esc(prompt)}",
    )


def admin_edit_prompt(field: str, product: Product, *, error: str | None = None) -> Screen:
    labels = {
        "title": "название",
        "description": "описание",
        "price": "цену",
        "discount": "скидку",
        "stock": "остаток",
        "photo": "фото",
    }
    current = {
        "title": product.title,
        "description": product.description,
        "price": format_rub(product.price_kopecks),
        "discount": f"{product.discount_percent}%",
        "stock": str(product.stock),
        "photo": "добавлено" if product.photo_file_id else "нет",
    }[field]
    prompt = (
        "Отправьте фото товара или /skip."
        if field == "photo"
        else "Отправьте новое значение сообщением."
    )
    blocks = [
        heading(f"Изменить {labels[field]}"),
        paragraph(f"Сейчас: {current}"),
        paragraph(prompt),
    ]
    if error:
        blocks.append(paragraph(bold(error)))
    return Screen(
        blocks=blocks,
        buttons=[[cb("Назад", f"admin:product:{product.id}")]],
        fallback=f"<b>Изменить {esc(labels[field])}</b>\nСейчас: {esc(current)}\n{esc(prompt)}",
    )


def admin_orders_screen(
    orders: list[Order],
    status: str,
    page: int,
    pages: int,
    counts: dict[str, int],
    settings: Settings,
    *,
    items_by_order: dict[int, list[OrderItem]],
    selected_date: date | None = None,
    total: int | None = None,
    total_sum: int = 0,
) -> Screen:
    today = datetime.now(tz(settings.daily_report_timezone)).date()
    yesterday = today - timedelta(days=1)
    date_token = selected_date.isoformat() if selected_date else "all"
    title = (
        f"Заказы за {selected_date.strftime('%d.%m.%Y')}"
        if selected_date
        else "Все заказы"
    )
    resolved_total = len(orders) if total is None else total
    summary = f"Заказов: {resolved_total}  ·  Сумма: {format_rub(total_sum)}"
    cutoff_note = (
        f"Заказы с {settings.daily_report_hour:02d}:00 по Москве "
        "переносятся на следующий день."
    )
    blocks: list[Any] = [heading(title), paragraph(summary), paragraph(cutoff_note)]
    buttons: list[list[Btn]] = [
        [
            cb(
                "Сегодня",
                f"admin:orders:{status}:{today.isoformat()}:1",
                "primary" if selected_date == today else None,
            ),
            cb(
                "Вчера",
                f"admin:orders:{status}:{yesterday.isoformat()}:1",
                "primary" if selected_date == yesterday else None,
            ),
            cb(
                "За всё время",
                f"admin:orders:{status}:all:1",
                "primary" if selected_date is None else None,
            ),
        ]
    ]
    if selected_date is not None:
        prev_day = selected_date - timedelta(days=1)
        next_day = selected_date + timedelta(days=1)
        buttons.append(
            [
                cb(
                    f"← {prev_day.strftime('%d.%m')}",
                    f"admin:orders:{status}:{prev_day.isoformat()}:1",
                ),
                cb("Выбрать дату", f"admin:orders_date:{status}:{date_token}"),
                cb(
                    f"{next_day.strftime('%d.%m')} →",
                    f"admin:orders:{status}:{next_day.isoformat()}:1",
                ),
            ]
        )
    else:
        buttons.append([cb("Выбрать дату", f"admin:orders_date:{status}:all")])
    filter_rows: list[list[Btn]] = []
    row: list[Btn] = []
    for value, label in STATUS_FILTERS:
        suffix = ""
        if value != "all":
            suffix = f" ({counts.get(value, 0)})"
        row.append(
            cb(
                f"{label}{suffix}",
                f"admin:orders:{value}:{date_token}:1",
                "primary" if value == status else None,
            )
        )
        if len(row) == 3:
            filter_rows.append(row)
            row = []
    if row:
        filter_rows.append(row)
    blocks.append(paragraph("Фильтр по статусу:"))
    buttons.extend(filter_rows)
    if pages > 1:
        blocks.append(paragraph(f"Страница {page} из {pages}"))
    if not orders:
        blocks.append(paragraph("Заказов не найдено."))
    for order in orders:
        order_items = items_by_order.get(order.id, [])
        blocks.append(divider())
        blocks.append(
            paragraph(
                [
                    bold(order.public_number),
                    "  ·  ",
                    order.status_label,
                    "  ·  ",
                    format_rub(order.total_kopecks),
                    "\n",
                    f"{order.customer_name}  ·  {fmt_dt(order.created_at, settings.timezone)}",
                ]
            )
        )
        if order_items:
            item_lines = [
                f"• {truncate(item.display_title, 60)} × {item.qty} — "
                f"{format_rub(item.line_total_kopecks)}"
                for item in order_items
            ]
            blocks.append(paragraph([bold("Состав:"), "\n", "\n".join(item_lines)]))
        else:
            blocks.append(paragraph([bold("Состав:"), " —"]))
        buttons.append(
            [
                cb(
                    f"{order.public_number} — {order.status_label}",
                    f"admin:order:{order.id}",
                )
            ]
        )
    nav: list[Btn] = []
    if page > 1:
        nav.append(cb("Назад", f"admin:orders:{status}:{date_token}:{page - 1}"))
    if page < pages:
        nav.append(cb("Дальше", f"admin:orders:{status}:{date_token}:{page + 1}"))
    if nav:
        buttons.append(nav)
    buttons.append([cb("В админку", "admin:menu")])
    fallback_lines = [f"<b>{esc(title)}</b>", esc(summary), esc(cutoff_note)]
    if not orders:
        fallback_lines.append("Заказов не найдено.")
    for order in orders:
        fallback_lines.extend(
            [
                "",
                f"<b>{esc(order.public_number)}</b> · {esc(order.status_label)} · "
                f"{esc(format_rub(order.total_kopecks))}",
                f"{esc(order.customer_name)} · "
                f"{esc(fmt_dt(order.created_at, settings.timezone))}",
            ]
        )
        order_items = items_by_order.get(order.id, [])
        if order_items:
            fallback_lines.append("Состав:")
            for item in order_items:
                fallback_lines.append(
                    f"• {esc(truncate(item.display_title, 60))} × {item.qty} — "
                    f"{esc(format_rub(item.line_total_kopecks))}"
                )
        else:
            fallback_lines.append("Состав: —")
    return Screen(
        blocks=blocks,
        buttons=buttons,
        fallback="\n".join(fallback_lines),
    )


def admin_orders_date_screen(
    *,
    error: str | None = None,
    back_data: str = "admin:orders:all:all:1",
) -> Screen:
    blocks: list[Any] = [
        heading("Заказы за дату"),
        paragraph("Напишите дату в формате ДД.ММ.ГГГГ, например 23.12.2026."),
    ]
    if error:
        blocks.append(paragraph(bold(error)))
    fallback = (
        f"<b>Заказы за дату</b>\n"
        f"{esc(error or 'Напишите дату в формате ДД.ММ.ГГГГ.')}"
    )
    return Screen(
        blocks=blocks,
        buttons=[[cb("Назад", back_data)]],
        fallback=fallback,
    )


def admin_track_screen(order: Order, *, error: str | None = None) -> Screen:
    blocks = [
        heading("Трек-номер"),
        paragraph(f"Заказ {order.public_number} будет переведён в статус «Отправлен»."),
        paragraph("Отправьте трек-номер сообщением."),
    ]
    if error:
        blocks.append(paragraph(bold(error)))
    return Screen(
        blocks=blocks,
        buttons=[[cb("Назад", f"admin:order:{order.id}")]],
        fallback=f"<b>Трек-номер</b>\nЗаказ {esc(order.public_number)}",
    )


def admin_cancel_screen(order: Order) -> Screen:
    blocks = [
        heading("Отменить заказ?"),
        paragraph(f"Заказ {order.public_number} на сумму {format_rub(order.total_kopecks)}."),
        paragraph("Покупатель получит уведомление об отмене."),
    ]
    return Screen(
        blocks=blocks,
        buttons=[
            [cb("Да, отменить", f"owner:cancel_yes:{order.id}", "danger")],
            [cb("Нет, назад", f"admin:order:{order.id}")],
        ],
        fallback=f"<b>Отменить заказ {esc(order.public_number)}?</b>",
    )


def admin_categories_screen(categories: list[Category]) -> Screen:
    blocks: list[Any] = [heading("Категории")]
    buttons: list[list[Btn]] = []
    for category in categories:
        blocks.append(paragraph(category.title))
        buttons.append([cb(category.title, f"admin:cat_show:{category.id}")])
    buttons.append([cb("Добавить категорию", "admin:cat_add", "success")])
    buttons.append([cb("В админку", "admin:menu")])
    return Screen(blocks=blocks, buttons=buttons, fallback="<b>Категории</b>")


def admin_edit_category_screen(product: Product, categories: list[Category]) -> Screen:
    blocks: list[Any] = [
        heading("Категория товара"),
        paragraph(f"Сейчас: {product.category_title or '—'}"),
        paragraph("Выберите новую категорию."),
    ]
    buttons: list[list[Btn]] = [
        [cb(truncate(category.title, 30), f"admin:setcat:{product.id}:{category.id}")]
        for category in categories
    ]
    if not categories:
        blocks.append(paragraph("Категорий пока нет. Создайте категорию в админке."))
    buttons.append([cb("Назад", f"admin:product:{product.id}")])
    return Screen(
        blocks=blocks,
        buttons=buttons,
        fallback=f"<b>Категория</b>\nСейчас: {esc(product.category_title or '—')}",
    )


def admin_edit_delivery_size_screen(product: Product) -> Screen:
    current = DELIVERY_SIZE_LABELS.get(
        product.delivery_size, DELIVERY_SIZE_LABELS[DeliverySize.MEDIUM.value]
    )
    blocks: list[Any] = [
        heading("Размер для доставки"),
        paragraph(f"Сейчас: {current}"),
        paragraph("Выберите размер товара для расчёта доставки СДЭК."),
    ]
    buttons: list[list[Btn]] = [
        [cb(DELIVERY_SIZE_LABELS[size.value], f"admin:setdelivery:{product.id}:{size.value}")]
        for size in DeliverySize
    ]
    buttons.append([cb("Назад", f"admin:product:{product.id}")])
    return Screen(
        blocks=blocks,
        buttons=buttons,
        fallback=f"<b>Размер для доставки</b>\nСейчас: {esc(current)}",
    )


def admin_category_add_screen(*, error: str | None = None) -> Screen:
    blocks = [heading("Новая категория"), paragraph("Напишите название категории.")]
    if error:
        blocks.append(paragraph(bold(error)))
    return Screen(
        blocks=blocks,
        buttons=[[cb("Назад", "admin:categories")]],
        fallback="<b>Новая категория</b>\nНапишите название.",
    )


def admin_category_screen(category: Category) -> Screen:
    blocks = [
        heading(category.title),
        paragraph("Категория используется для группировки товаров."),
    ]
    return Screen(
        blocks=blocks,
        buttons=[
            [cb("Товары категории", f"admin:products_cat:{category.id}:1")],
            [cb("К категориям", "admin:categories")],
        ],
        fallback=f"<b>{esc(category.title)}</b>",
    )
