from __future__ import annotations

from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .models import STATUS_LABELS, Order, OrderItem, OrderStatus
from .money import format_rub
from .utils import tz

MONEY_FORMAT = '#,##0.00" ₽"'
DATETIME_FORMAT = "DD.MM.YYYY HH:MM"
REPORT_STATE_FILE = ".last_sent"

TITLE_FONT = Font(bold=True, size=14)
SECTION_FONT = Font(bold=True, size=12)
HEADER_FONT = Font(bold=True, color="FFFFFF")
TOTAL_FONT = Font(bold=True)
HEADER_FILL = PatternFill("solid", fgColor="2F5597")


def business_day_bounds(
    day: date,
    *,
    hour: int = 22,
    timezone_name: str = "Europe/Moscow",
) -> tuple[int, int]:
    """Return [start, end) timestamps for a business day ending at `hour` on `day`."""
    zone = tz(timezone_name)
    start_day = day - timedelta(days=1)
    start = datetime(start_day.year, start_day.month, start_day.day, hour, tzinfo=zone)
    end = datetime(day.year, day.month, day.day, hour, tzinfo=zone)
    return int(start.timestamp()), int(end.timestamp())


def last_closed_report_day(
    moment: datetime,
    *,
    hour: int = 22,
    timezone_name: str = "Europe/Moscow",
) -> date:
    """Return the latest business day whose report has already closed."""
    zone = tz(timezone_name)
    local = moment.astimezone(zone)
    today = local.date()
    cutoff = datetime(today.year, today.month, today.day, hour, tzinfo=zone)
    if local >= cutoff:
        return today
    return today - timedelta(days=1)


def next_report_at(
    moment: datetime,
    *,
    hour: int = 22,
    timezone_name: str = "Europe/Moscow",
) -> datetime:
    """Return the next scheduled report moment in the report timezone."""
    zone = tz(timezone_name)
    local = moment.astimezone(zone)
    target = local.replace(hour=hour, minute=0, second=0, microsecond=0)
    if local >= target:
        target += timedelta(days=1)
    return target


def report_filename(day: date) -> str:
    return f"report_{day.isoformat()}.xlsx"


def report_caption(day: date, orders: list[Order]) -> str:
    total = sum(order.total_kopecks for order in orders)
    return (
        f"Отчёт за {day:%d.%m.%Y}\n"
        f"Заказов: {len(orders)} · Сумма: {format_rub(total)}"
    )


def save_report(report_dir: Path, day: date, content: bytes) -> Path:
    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / report_filename(day)
    path.write_bytes(content)
    return path


def last_sent_report_day(report_dir: Path) -> date | None:
    try:
        raw = (report_dir / REPORT_STATE_FILE).read_text(encoding="utf-8").strip()
        return date.fromisoformat(raw)
    except (OSError, ValueError):
        return None


def mark_report_sent(report_dir: Path, day: date) -> None:
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / REPORT_STATE_FILE).write_text(day.isoformat(), encoding="utf-8")


def _cell_value(value: object) -> object:
    if isinstance(value, str) and value.startswith("="):
        return "'" + value
    return value


def _style_header(ws, row: int, columns: int) -> None:
    for col in range(1, columns + 1):
        cell = ws.cell(row, col)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[row].height = 32


def _set_widths(ws, widths: list[int]) -> None:
    for index, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(index)].width = width


def _payment_state(order: Order) -> str:
    if order.is_paid_status:
        return "Оплачен"
    if order.status == OrderStatus.CANCELLED.value:
        return "Отменён"
    if order.status == OrderStatus.AWAITING_CONFIRMATION.value:
        return "На проверке"
    if order.status == OrderStatus.PAYMENT_FAILED.value:
        return "Оплата не поступила"
    return "Ожидает оплаты"


def _build_summary_sheet(
    ws,
    *,
    day: date,
    orders: list[Order],
    hour: int,
    timezone_name: str,
) -> None:
    zone = tz(timezone_name)
    start_ts, end_ts = business_day_bounds(
        day, hour=hour, timezone_name=timezone_name
    )
    start_text = datetime.fromtimestamp(start_ts, zone).strftime("%d.%m.%Y %H:%M")
    end_text = datetime.fromtimestamp(end_ts, zone).strftime("%d.%m.%Y %H:%M")
    title = f"Отчёт за {day:%d.%m.%Y}"
    ws.merge_cells("A1:C1")
    ws["A1"] = title
    ws["A1"].font = TITLE_FONT
    ws["A2"] = f"Период: {start_text} — {end_text} (МСК)"
    ws["A3"] = (
        f"Операционный день заканчивается в {hour:02d}:00 по Москве; "
        "заказы с этого времени относятся к следующему дню."
    )

    cancelled_status = OrderStatus.CANCELLED.value
    cancelled = [order for order in orders if order.status == cancelled_status]
    active = [order for order in orders if order.status != cancelled_status]
    paid = [order for order in orders if order.is_paid_status]
    total_sum = sum(order.total_kopecks for order in orders)
    cancelled_sum = sum(order.total_kopecks for order in cancelled)
    active_sum = sum(order.total_kopecks for order in active)
    paid_sum = sum(order.total_kopecks for order in paid)

    row = 5
    ws.cell(row, 1, "Показатель")
    ws.cell(row, 2, "Количество")
    ws.cell(row, 3, "Сумма, ₽")
    _style_header(ws, row, 3)
    row += 1
    metrics = [
        ("Всего заказов (включая отменённые)", len(orders), total_sum),
        ("Отменённые", len(cancelled), cancelled_sum),
        ("Сумма без отменённых", len(active), active_sum),
        ("Оплаченные и подтверждённые", len(paid), paid_sum),
    ]
    for label, count, amount in metrics:
        ws.cell(row, 1, label)
        ws.cell(row, 2, count).alignment = Alignment(horizontal="right")
        cell = ws.cell(row, 3, amount / 100)
        cell.number_format = MONEY_FORMAT
        cell.alignment = Alignment(horizontal="right")
        row += 1

    row += 1
    section = ws.cell(row, 1, "По статусам")
    section.font = SECTION_FONT
    row += 1
    ws.cell(row, 1, "Статус")
    ws.cell(row, 2, "Количество")
    ws.cell(row, 3, "Сумма, ₽")
    _style_header(ws, row, 3)
    row += 1
    status_order = list(STATUS_LABELS)
    for order in orders:
        if order.status not in status_order:
            status_order.append(order.status)
    for status in status_order:
        status_orders = [order for order in orders if order.status == status]
        ws.cell(row, 1, STATUS_LABELS.get(status, status))
        ws.cell(row, 2, len(status_orders)).alignment = Alignment(horizontal="right")
        cell = ws.cell(row, 3, sum(order.total_kopecks for order in status_orders) / 100)
        cell.number_format = MONEY_FORMAT
        cell.alignment = Alignment(horizontal="right")
        row += 1
    ws.cell(row, 1, "ИТОГО").font = TOTAL_FONT
    ws.cell(row, 2, len(orders)).font = TOTAL_FONT
    ws.cell(row, 2).alignment = Alignment(horizontal="right")
    total_cell = ws.cell(row, 3, total_sum / 100)
    total_cell.number_format = MONEY_FORMAT
    total_cell.font = TOTAL_FONT
    total_cell.alignment = Alignment(horizontal="right")

    _set_widths(ws, [46, 14, 18])
    ws.sheet_view.showGridLines = False


def _build_orders_sheet(
    ws,
    *,
    orders: list[Order],
    items_by_order: dict[int, list[OrderItem]],
    timezone_name: str,
) -> None:
    zone = tz(timezone_name)
    headers = [
        "Номер",
        "Дата и время (МСК)",
        "Статус",
        "Оплата",
        "Покупатель",
        "Телефон",
        "Город",
        "Адрес",
        "Доставка",
        "Состав",
        "Сумма товаров, ₽",
        "Скидка, ₽",
        "Доставка, ₽",
        "Итого, ₽",
        "Комментарий",
        "Трек-номер",
    ]
    for col, title in enumerate(headers, start=1):
        ws.cell(1, col, title)
    _style_header(ws, 1, len(headers))

    for row, order in enumerate(orders, start=2):
        items = items_by_order.get(order.id, [])
        composition = "; ".join(
            f"{item.display_title} × {item.qty}" for item in items
        )
        created = datetime.fromtimestamp(order.created_at, zone).replace(tzinfo=None)
        values = [
            order.public_number,
            created,
            order.status_label,
            _payment_state(order),
            order.customer_name,
            order.phone,
            order.city,
            order.address,
            order.delivery_label,
            composition,
            order.subtotal_kopecks / 100,
            order.discount_kopecks / 100,
            order.delivery_kopecks / 100,
            order.total_kopecks / 100,
            order.comment,
            order.track_number,
        ]
        for col, value in enumerate(values, start=1):
            cell = ws.cell(row, col, _cell_value(value))
            cell.alignment = Alignment(vertical="top", wrap_text=col in {8, 10, 15})
            if col == 2:
                cell.number_format = DATETIME_FORMAT
            if col in {11, 12, 13, 14}:
                cell.number_format = MONEY_FORMAT

    last_data_row = max(1, len(orders) + 1)
    ws.auto_filter.ref = f"A1:P{last_data_row}"
    ws.freeze_panes = "A2"

    total_row = last_data_row + 1
    ws.cell(total_row, 1, "ИТОГО").font = TOTAL_FONT
    totals = {
        11: sum(order.subtotal_kopecks for order in orders) / 100,
        12: sum(order.discount_kopecks for order in orders) / 100,
        13: sum(order.delivery_kopecks for order in orders) / 100,
        14: sum(order.total_kopecks for order in orders) / 100,
    }
    for col, amount in totals.items():
        cell = ws.cell(total_row, col, amount)
        cell.number_format = MONEY_FORMAT
        cell.font = TOTAL_FONT
        cell.alignment = Alignment(horizontal="right")

    _set_widths(ws, [14, 20, 25, 18, 22, 18, 16, 32, 14, 48, 17, 13, 14, 15, 30, 18])


def _build_items_sheet(
    ws,
    *,
    orders: list[Order],
    items_by_order: dict[int, list[OrderItem]],
    timezone_name: str,
) -> None:
    zone = tz(timezone_name)
    headers = [
        "Номер заказа",
        "Дата и время (МСК)",
        "Статус",
        "Товар",
        "Вариант",
        "Цена без скидки, ₽",
        "Скидка, %",
        "Цена со скидкой, ₽",
        "Количество",
        "Сумма позиции, ₽",
    ]
    for col, title in enumerate(headers, start=1):
        ws.cell(1, col, title)
    _style_header(ws, 1, len(headers))

    row = 2
    for order in orders:
        created = datetime.fromtimestamp(order.created_at, zone).replace(tzinfo=None)
        for item in items_by_order.get(order.id, []):
            values = [
                order.public_number,
                created,
                order.status_label,
                item.title,
                item.selected_option,
                item.price_kopecks / 100,
                item.discount_percent,
                item.unit_price_kopecks / 100,
                item.qty,
                item.line_total_kopecks / 100,
            ]
            for col, value in enumerate(values, start=1):
                cell = ws.cell(row, col, _cell_value(value))
                cell.alignment = Alignment(vertical="top", wrap_text=col in {4, 5})
                if col == 2:
                    cell.number_format = DATETIME_FORMAT
                if col in {6, 8, 10}:
                    cell.number_format = MONEY_FORMAT
            row += 1

    last_data_row = max(1, row - 1)
    ws.auto_filter.ref = f"A1:J{last_data_row}"
    ws.freeze_panes = "A2"
    _set_widths(ws, [14, 20, 25, 34, 24, 18, 12, 18, 12, 18])


def build_daily_report(
    day: date,
    orders: list[Order],
    items_by_order: dict[int, list[OrderItem]],
    *,
    hour: int = 22,
    timezone_name: str = "Europe/Moscow",
) -> bytes:
    """Build an Excel report for one business day and return its bytes."""
    ordered = sorted(orders, key=lambda order: (order.created_at, order.id))
    workbook = Workbook()
    workbook.properties.title = f"Отчёт за {day:%d.%m.%Y}"
    workbook.properties.creator = "MarketBot"

    summary_ws = workbook.active
    summary_ws.title = "Сводка"
    _build_summary_sheet(
        summary_ws,
        day=day,
        orders=ordered,
        hour=hour,
        timezone_name=timezone_name,
    )

    orders_ws = workbook.create_sheet("Заказы")
    _build_orders_sheet(
        orders_ws,
        orders=ordered,
        items_by_order=items_by_order,
        timezone_name=timezone_name,
    )

    items_ws = workbook.create_sheet("Позиции")
    _build_items_sheet(
        items_ws,
        orders=ordered,
        items_by_order=items_by_order,
        timezone_name=timezone_name,
    )

    buffer = BytesIO()
    workbook.save(buffer)
    workbook.close()
    return buffer.getvalue()
