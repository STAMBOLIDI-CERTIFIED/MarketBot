from __future__ import annotations

import html
import time
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def now_ts() -> int:
    return int(time.time())


def tz(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def fmt_dt(timestamp: int | None, timezone: str = "Europe/Samara") -> str:
    if not timestamp:
        return "—"
    return datetime.fromtimestamp(timestamp, tz=tz(timezone)).strftime("%d.%m.%Y %H:%M")


def fmt_date(timestamp: int | None, timezone: str = "Europe/Samara") -> str:
    if not timestamp:
        return "—"
    return datetime.fromtimestamp(timestamp, tz=tz(timezone)).strftime("%d.%m.%Y")


def fmt_time(timestamp: int | None, timezone: str = "Europe/Samara") -> str:
    if not timestamp:
        return "—"
    return datetime.fromtimestamp(timestamp, tz=tz(timezone)).strftime("%H:%M")


def minutes_left(until: int | None, now: int | None = None) -> int:
    if not until:
        return 0
    return max(0, int((until - (now or now_ts()) + 59) // 60))


def esc(value: object) -> str:
    return html.escape(str(value), quote=False)


def truncate(value: str, limit: int) -> str:
    value = (value or "").strip()
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 1)].rstrip() + "…"


def one_line(value: str) -> str:
    return " ".join((value or "").split())


def username_text(username: str | None) -> str:
    return f"@{username}" if username else "не указан"


def plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(n) % 100
    if 11 <= n <= 19:
        return many
    n %= 10
    if n == 1:
        return one
    if 2 <= n <= 4:
        return few
    return many
