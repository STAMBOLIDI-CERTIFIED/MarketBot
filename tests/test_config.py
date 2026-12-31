from __future__ import annotations

from pathlib import Path

from shopbot.config import Settings


def test_owner_contact_url_prefers_username_then_support_then_user_id():
    assert (
        Settings(owner_username="seller", support_url="https://example.com/support").owner_contact_url()
        == "https://t.me/seller"
    )
    assert (
        Settings(support_url="https://example.com/support", owner_id=42).owner_contact_url()
        == "https://example.com/support"
    )
    assert Settings(owner_id=42).owner_contact_url() == "tg://user?id=42"
    assert Settings().owner_contact_url() == ""


def test_owner_contact_url_for_user():
    settings = Settings()
    assert settings.owner_contact_url_for_user(42, "@buyer") == "https://t.me/buyer"
    assert settings.owner_contact_url_for_user(42, "") == "tg://user?id=42"


def test_bot_link_requires_username():
    assert Settings(bot_username="shopbot").bot_link() == "https://t.me/shopbot?start=continue"
    assert Settings().bot_link() == ""


def test_payment_configured():
    assert Settings(payment_recipient="ИП", payment_card="1234").payment_configured()
    assert not Settings().payment_configured()


def test_payment_details_have_defaults_when_env_missing(monkeypatch, tmp_path):
    for key in ("PAYMENT_BANK", "PAYMENT_RECIPIENT", "PAYMENT_CARD", "PAYMENT_PHONE"):
        monkeypatch.delenv(key, raising=False)
    settings = Settings.load(env_file=tmp_path / "missing.env")
    assert settings.payment_bank == "Сбер"
    assert settings.payment_recipient == "Джонибек Турдиев"
    assert settings.payment_phone == "+79396915050"
    assert settings.payment_card == ""
    assert settings.payment_configured() is True


def test_data_dir_sets_default_db_path(monkeypatch, tmp_path):
    monkeypatch.delenv("DB_PATH", raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    settings = Settings.load(env_file=tmp_path / "missing.env")
    assert settings.db_path == tmp_path / "shop.db"


def test_db_path_overrides_data_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DB_PATH", str(tmp_path / "custom.db"))
    settings = Settings.load(env_file=tmp_path / "missing.env")
    assert settings.db_path == tmp_path / "custom.db"


def test_banner_paths_load_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("MENU_BANNER_PATH", "assets/menu_banner.png")
    monkeypatch.setenv("CATALOG_BANNER_PATH", "assets/catalog_banner.png")
    settings = Settings.load(env_file=tmp_path / "missing.env")
    assert settings.menu_banner_path == Path("assets/menu_banner.png")
    assert settings.catalog_banner_path == Path("assets/catalog_banner.png")


def test_database_url_loads_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", " postgresql://user@localhost:5432/shop ")
    settings = Settings.load(env_file=tmp_path / "missing.env")
    assert settings.database_url == "postgresql://user@localhost:5432/shop"


def test_daily_report_settings_default(monkeypatch, tmp_path):
    for key in (
        "REPORT_DIR",
        "DAILY_REPORT_ENABLED",
        "DAILY_REPORT_TIMEZONE",
        "DAILY_REPORT_HOUR",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    settings = Settings.load(env_file=tmp_path / "missing.env")
    assert settings.daily_report_enabled is True
    assert settings.daily_report_timezone == "Europe/Moscow"
    assert settings.daily_report_hour == 22
    assert settings.daily_report_dir == tmp_path / "reports"


def test_daily_report_settings_load_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("DAILY_REPORT_ENABLED", "false")
    monkeypatch.setenv("DAILY_REPORT_TIMEZONE", "Europe/Moscow")
    monkeypatch.setenv("DAILY_REPORT_HOUR", "21")
    monkeypatch.setenv("REPORT_DIR", str(tmp_path / "custom"))
    settings = Settings.load(env_file=tmp_path / "missing.env")
    assert settings.daily_report_enabled is False
    assert settings.daily_report_timezone == "Europe/Moscow"
    assert settings.daily_report_hour == 21
    assert settings.daily_report_dir == tmp_path / "custom"


def test_delivery_size_prices_load_defaults(monkeypatch, tmp_path):
    for key in (
        "DELIVERY_SMALL_KOPECKS",
        "DELIVERY_MEDIUM_KOPECKS",
        "DELIVERY_LARGE_KOPECKS",
        "DELIVERY_CDEK_SMALL_KOPECKS",
        "DELIVERY_CDEK_MEDIUM_KOPECKS",
        "DELIVERY_CDEK_LARGE_KOPECKS",
    ):
        monkeypatch.delenv(key, raising=False)
    settings = Settings.load(env_file=tmp_path / "missing.env")
    assert settings.delivery_size_prices == {
        "small": 30_000,
        "medium": 50_000,
        "large": 100_000,
    }


def test_delivery_size_prices_load_from_new_env(monkeypatch, tmp_path):
    monkeypatch.setenv("DELIVERY_SMALL_KOPECKS", "31000")
    monkeypatch.setenv("DELIVERY_MEDIUM_KOPECKS", "51000")
    monkeypatch.setenv("DELIVERY_LARGE_KOPECKS", "101000")
    settings = Settings.load(env_file=tmp_path / "missing.env")
    assert settings.delivery_size_prices == {
        "small": 31_000,
        "medium": 51_000,
        "large": 101_000,
    }


def test_delivery_size_prices_fall_back_to_old_cdek_env(monkeypatch, tmp_path):
    for key in (
        "DELIVERY_SMALL_KOPECKS",
        "DELIVERY_MEDIUM_KOPECKS",
        "DELIVERY_LARGE_KOPECKS",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("DELIVERY_CDEK_SMALL_KOPECKS", "32000")
    monkeypatch.setenv("DELIVERY_CDEK_MEDIUM_KOPECKS", "52000")
    monkeypatch.setenv("DELIVERY_CDEK_LARGE_KOPECKS", "102000")
    settings = Settings.load(env_file=tmp_path / "missing.env")
    assert settings.delivery_size_prices == {
        "small": 32_000,
        "medium": 52_000,
        "large": 102_000,
    }
