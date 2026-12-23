from __future__ import annotations

from datetime import date, datetime
from io import BytesIO
from zoneinfo import ZoneInfo

from openpyxl import load_workbook

from shopbot import reports
from shopbot.models import OrderStatus


def test_business_day_bounds_use_moscow_22_cutoff():
    zone = ZoneInfo("Europe/Moscow")
    start, end = reports.business_day_bounds(date(2026, 12, 23))
    assert datetime.fromtimestamp(start, zone) == datetime(
        2026, 12, 22, 22, 0, tzinfo=zone
    )
    assert datetime.fromtimestamp(end, zone) == datetime(
        2026, 12, 23, 22, 0, tzinfo=zone
    )


def test_report_schedule_uses_moscow_22():
    zone = ZoneInfo("Europe/Moscow")
    before = datetime(2026, 12, 23, 21, 59, tzinfo=zone)
    at_cutoff = datetime(2026, 12, 23, 22, 0, tzinfo=zone)
    assert reports.last_closed_report_day(before) == date(2026, 12, 22)
    assert reports.last_closed_report_day(at_cutoff) == date(2026, 12, 23)
    assert reports.next_report_at(before) == at_cutoff
    assert reports.next_report_at(at_cutoff) == datetime(
        2026, 12, 24, 22, 0, tzinfo=zone
    )


def test_order_at_22_moscow_belongs_to_next_day(shop, make_order):
    repo, _service, _settings, db = shop
    first, _first_product, _ = make_order(user_id=1, token="boundary-1")
    second, _second_product, _ = make_order(user_id=2, token="boundary-2")
    zone = ZoneInfo("Europe/Moscow")
    first_ts = int(datetime(2026, 12, 23, 21, 59, tzinfo=zone).timestamp())
    second_ts = int(datetime(2026, 12, 23, 22, 0, tzinfo=zone).timestamp())
    db.execute(
        "UPDATE orders SET created_at = ? WHERE id = ?",
        (first_ts, first.id),
    )
    db.execute(
        "UPDATE orders SET created_at = ? WHERE id = ?",
        (second_ts, second.id),
    )

    day_start, day_end = reports.business_day_bounds(date(2026, 12, 23))
    assert [order.id for order in repo.get_orders_between(day_start, day_end)] == [first.id]
    next_start, next_end = reports.business_day_bounds(date(2026, 12, 24))
    assert [order.id for order in repo.get_orders_between(next_start, next_end)] == [second.id]


def test_build_daily_report_has_summary_orders_and_items(shop, make_order):
    repo, _service, _settings, db = shop
    first, _first_product, _ = make_order(user_id=1, qty=2, token="report-1")
    second, _second_product, _ = make_order(user_id=2, token="report-2")
    db.execute(
        "UPDATE orders SET status = ? WHERE id = ?",
        (OrderStatus.CANCELLED.value, second.id),
    )
    second = repo.get_order(second.id)
    items = {
        order.id: repo.get_order_items(order.id) for order in (first, second)
    }
    content = reports.build_daily_report(date(2026, 12, 23), [first, second], items)
    workbook = load_workbook(BytesIO(content))

    assert workbook.sheetnames == ["Сводка", "Заказы", "Позиции"]
    summary = workbook["Сводка"]
    assert summary["A1"].value == "Отчёт за 23.12.2026"
    assert "22:00" in summary["A3"].value
    summary_rows = {
        summary.cell(row, 1).value: (
            summary.cell(row, 2).value,
            summary.cell(row, 3).value,
        )
        for row in range(1, summary.max_row + 1)
    }
    total_sum = (first.total_kopecks + second.total_kopecks) / 100
    assert summary_rows["Всего заказов (включая отменённые)"] == (2, total_sum)
    assert summary_rows["Отменённые"] == (1, second.total_kopecks / 100)
    assert summary_rows["Сумма без отменённых"] == (1, first.total_kopecks / 100)

    orders_ws = workbook["Заказы"]
    assert orders_ws.max_row == 4
    assert orders_ws["A2"].value == first.public_number
    assert orders_ws["A3"].value == second.public_number
    assert orders_ws["A4"].value == "ИТОГО"
    assert orders_ws["N4"].value == total_sum
    assert items[first.id][0].display_title in orders_ws["J2"].value

    items_ws = workbook["Позиции"]
    assert items_ws.max_row == 3
    first_item = items[first.id][0]
    assert items_ws["A2"].value == first.public_number
    assert items_ws["D2"].value == first_item.title
    assert items_ws["F2"].value == first_item.price_kopecks / 100
    assert items_ws["I2"].value == first_item.qty
    assert items_ws["J2"].value == first_item.line_total_kopecks / 100
