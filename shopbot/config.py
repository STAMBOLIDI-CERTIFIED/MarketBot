from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

from dotenv import load_dotenv


def _env_int(env: Mapping[str, str], key: str, default: int) -> int:
    raw = (env.get(key) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{key} must be an integer") from exc


def _env_bool(env: Mapping[str, str], key: str, default: bool) -> bool:
    raw = (env.get(key) or "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def _env_path(env: Mapping[str, str], key: str) -> Path | None:
    raw = (env.get(key) or "").strip()
    return Path(raw) if raw else None


@dataclass(slots=True)
class Settings:
    bot_token: str = ""
    owner_id: int = 0
    owner_username: str = ""
    channel_id: str = ""
    shop_name: str = "Магазин техники"
    bot_username: str = ""
    db_path: Path = Path("data/shop.db")
    database_url: str = ""
    timezone: str = "Europe/Samara"
    log_level: str = "INFO"
    reserve_minutes: int = 30
    delivery_small_kopecks: int = 30_000
    delivery_medium_kopecks: int = 50_000
    delivery_large_kopecks: int = 100_000
    free_delivery_from_kopecks: int = 0
    payment_bank: str = ""
    payment_recipient: str = ""
    payment_card: str = ""
    payment_phone: str = ""
    privacy_url: str = ""
    consent_version: str = "1"
    support_url: str = ""
    menu_banner_file_id: str = ""
    catalog_banner_file_id: str = ""
    menu_banner_path: Path | None = None
    catalog_banner_path: Path | None = None
    admin_in_private_only: bool = True
    seed_demo: bool = True
    expiry_check_seconds: int = 30
    daily_report_enabled: bool = True
    daily_report_timezone: str = "Europe/Moscow"
    daily_report_hour: int = 22
    daily_report_dir: Path = Path("data/reports")

    delivery_size_prices: dict[str, int] = field(default_factory=dict)

    @classmethod
    def load(cls, env_file: str | Path = ".env") -> "Settings":
        load_dotenv(env_file)
        env = os.environ
        raw_db_path = (env.get("DB_PATH") or "").strip()
        data_dir = Path((env.get("DATA_DIR") or "data").strip())
        db_path = Path(raw_db_path) if raw_db_path else data_dir / "shop.db"
        report_dir = _env_path(env, "REPORT_DIR") or data_dir / "reports"
        settings = cls(
            bot_token=(env.get("BOT_TOKEN") or "").strip(),
            owner_id=_env_int(env, "OWNER_ID", 0),
            owner_username=(env.get("OWNER_USERNAME") or "").strip().lstrip("@"),
            channel_id=(env.get("CHANNEL_ID") or "").strip(),
            shop_name=(env.get("SHOP_NAME") or "Магазин техники").strip(),
            bot_username=(env.get("BOT_USERNAME") or "").strip().lstrip("@"),
            db_path=db_path,
            database_url=(env.get("DATABASE_URL") or "").strip(),
            timezone=(env.get("TIMEZONE") or "Europe/Samara").strip(),
            log_level=(env.get("LOG_LEVEL") or "INFO").strip().upper(),
            reserve_minutes=max(1, _env_int(env, "RESERVE_MINUTES", 30)),
            delivery_small_kopecks=max(
                0,
                _env_int(
                    env,
                    "DELIVERY_SMALL_KOPECKS",
                    _env_int(env, "DELIVERY_CDEK_SMALL_KOPECKS", 30_000),
                ),
            ),
            delivery_medium_kopecks=max(
                0,
                _env_int(
                    env,
                    "DELIVERY_MEDIUM_KOPECKS",
                    _env_int(env, "DELIVERY_CDEK_MEDIUM_KOPECKS", 50_000),
                ),
            ),
            delivery_large_kopecks=max(
                0,
                _env_int(
                    env,
                    "DELIVERY_LARGE_KOPECKS",
                    _env_int(env, "DELIVERY_CDEK_LARGE_KOPECKS", 100_000),
                ),
            ),
            free_delivery_from_kopecks=max(0, _env_int(env, "FREE_DELIVERY_FROM_KOPECKS", 0)),
            payment_bank=(env.get("PAYMENT_BANK") or "Сбер").strip(),
            payment_recipient=(env.get("PAYMENT_RECIPIENT") or "Джонибек Турдиев").strip(),
            payment_card=(env.get("PAYMENT_CARD") or "").strip(),
            payment_phone=(env.get("PAYMENT_PHONE") or "+79396915050").strip(),
            privacy_url=(env.get("PRIVACY_URL") or "").strip(),
            consent_version=(env.get("CONSENT_VERSION") or "1").strip(),
            support_url=(env.get("SUPPORT_URL") or "").strip(),
            menu_banner_file_id=(env.get("MENU_BANNER_FILE_ID") or "").strip(),
            catalog_banner_file_id=(env.get("CATALOG_BANNER_FILE_ID") or "").strip(),
            menu_banner_path=_env_path(env, "MENU_BANNER_PATH"),
            catalog_banner_path=_env_path(env, "CATALOG_BANNER_PATH"),
            admin_in_private_only=_env_bool(env, "ADMIN_IN_PRIVATE_ONLY", True),
            seed_demo=_env_bool(env, "SEED_DEMO", True),
            expiry_check_seconds=max(5, _env_int(env, "EXPIRY_CHECK_SECONDS", 30)),
            daily_report_enabled=_env_bool(env, "DAILY_REPORT_ENABLED", True),
            daily_report_timezone=(
                env.get("DAILY_REPORT_TIMEZONE") or "Europe/Moscow"
            ).strip(),
            daily_report_hour=min(23, max(0, _env_int(env, "DAILY_REPORT_HOUR", 22))),
            daily_report_dir=report_dir,
        )
        settings.delivery_size_prices = {
            "small": settings.delivery_small_kopecks,
            "medium": settings.delivery_medium_kopecks,
            "large": settings.delivery_large_kopecks,
        }
        return settings

    def require_runtime(self) -> None:
        if not self.bot_token:
            raise RuntimeError("BOT_TOKEN is empty. Fill .env before starting the bot.")
        if not self.owner_id:
            raise RuntimeError("OWNER_ID is empty. Fill .env before starting the bot.")
        if ":" not in self.bot_token:
            raise RuntimeError("BOT_TOKEN does not look like a Telegram bot token.")

    def owner_contact_url(self) -> str:
        if self.owner_username:
            return f"https://t.me/{self.owner_username}"
        if self.support_url:
            return self.support_url
        if self.owner_id:
            return f"tg://user?id={self.owner_id}"
        return ""

    def owner_contact_url_for_user(self, user_id: int, username: str | None) -> str:
        """Link the seller can use to message the buyer."""
        nick = (username or "").lstrip("@").strip()
        if nick:
            return f"https://t.me/{nick}"
        if user_id:
            return f"tg://user?id={user_id}"
        return ""

    def bot_link(self, payload: str = "continue") -> str:
        if not self.bot_username:
            return ""
        return f"https://t.me/{self.bot_username}?start={payload}"

    def payment_configured(self) -> bool:
        return bool(self.payment_recipient and (self.payment_card or self.payment_phone))
