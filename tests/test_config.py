from __future__ import annotations

from pathlib import Path

from shopbot.config import Settings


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


def test_delivery_size_prices_load_defaults(monkeypatch, tmp_path):
    monkeypatch.delenv("DELIVERY_CDEK_SMALL_KOPECKS", raising=False)
    monkeypatch.delenv("DELIVERY_CDEK_MEDIUM_KOPECKS", raising=False)
    monkeypatch.delenv("DELIVERY_CDEK_LARGE_KOPECKS", raising=False)
    settings = Settings.load(env_file=tmp_path / "missing.env")
    assert settings.delivery_size_prices == {
        "small": 30_000,
        "medium": 50_000,
        "large": 100_000,
    }
