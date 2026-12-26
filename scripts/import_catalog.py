from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from openpyxl import load_workbook

from shopbot.config import Settings
from shopbot.db import Database
from shopbot.models import DeliverySize
from shopbot.money import MoneyError, parse_rub_to_kopecks
from shopbot.photos import PROJECT_ROOT
from shopbot.repository import Repository
from shopbot.utils import now_ts

DEFAULT_XLSX = (
    Path.home() / "Downloads" / "Каталог_19_товаров.xlsx"
)

GROUPS: dict[int, tuple[str, int, int]] = {
    2: ("01_umiio_18_pro_max", 1, 1),
    3: ("02_dyson_airwrap_co_anda2x", 2, 2),
    4: ("03_ray_ban_wayfarer_photochromic", 3, 6),
    5: ("04_dyson_hs09_straight_wavy", 7, 15),
    6: ("05_dyson_ht01_air_straightener", 16, 24),
    7: ("06_airpods_max_2", 25, 29),
    8: ("07_dyson_supersonic_hd15", 30, 38),
    9: ("08_dyson_v16_pro", 39, 46),
    10: ("09_oval_smart_glasses", 47, 56),
    11: ("10_airity_carbon_cases", 57, 58),
    12: ("11_remax_gl27_glass", 59, 60),
    13: ("12_hk12_ultra_4", 61, 64),
    14: ("13_airpods_5", 65, 67),
    15: ("14_apple_watch_series_11", 68, 71),
    16: ("15_hairbrush_gift_set_7_in_1", 72, 74),
    17: ("16_ps5_gamepad", 75, 75),
    18: ("17_marshall_major_v", 76, 78),
    19: ("18_airpods_pro_3_lux", 79, 82),
    20: ("19_apple_fast_charge_kit", 83, 83),
}

CATEGORIES: dict[int, str] = {
    2: "Планшеты",
    3: "Стайлеры",
    4: "Умные очки",
    5: "Стайлеры",
    6: "Стайлеры",
    7: "Наушники",
    8: "Фены",
    9: "Пылесосы",
    10: "Умные очки",
    11: "Чехлы",
    12: "Защитные стёкла",
    13: "Умные часы",
    14: "Наушники",
    15: "Умные часы",
    16: "Аксессуары",
    17: "Аксессуары",
    18: "Наушники",
    19: "Наушники",
    20: "Зарядные устройства",
}

STOCK = 10


def delivery_size_for(category: str, title: str) -> str:
    if category == "Пылесосы":
        return DeliverySize.LARGE.value
    if category in {
        "Аксессуары",
        "Защитные стёкла",
        "Чехлы",
        "Зарядные устройства",
        "Умные часы",
        "Умные очки",
    }:
        return DeliverySize.SMALL.value
    if category == "Наушники":
        lowered = title.lower()
        if any(marker in lowered for marker in ("max", "полноразмер", "накладные")):
            return DeliverySize.MEDIUM.value
        return DeliverySize.SMALL.value
    return DeliverySize.MEDIUM.value


def normalize_title(value: object) -> str:
    lines = [line.strip() for line in str(value or "").splitlines() if line.strip()]
    return " — ".join(lines)


def parse_price_variants(text: str) -> dict[str, int]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) < 2:
        return {}
    variants: dict[str, int] = {}
    for line in lines:
        match = re.match(r"^(.+?)\s*:\s*(.+?)\s*$", line)
        if match is None:
            return {}
        label = match.group(1).strip()
        raw_price = match.group(2).strip()
        if re.fullmatch(r"\d[\d\s]*(?:[.,]\d{1,2})?\s*₽?", raw_price) is None:
            return {}
        try:
            price = parse_rub_to_kopecks(raw_price)
        except MoneyError:
            return {}
        if not label or price <= 0 or label in variants:
            return {}
        variants[label] = price
    return variants


def price_kopecks(value: object) -> tuple[int, dict[str, int], str]:
    if isinstance(value, (int, float, Decimal)):
        return int(Decimal(str(value)) * 100), {}, ""
    text = str(value or "").strip()
    variants = parse_price_variants(text)
    if variants:
        return min(variants.values()), variants, ""
    return 0, {}, text


def parse_options(row: int, value: object) -> tuple[str, str, list[str]]:
    raw = str(value or "").strip()
    if not raw or "не уточнено" in raw.lower():
        return raw, "", []
    if row == 12:
        options = [part.strip() for part in raw.split("/") if part.strip()]
        return raw, "variant", options
    cleaned = re.sub(r"\s*\((?:на фото|по описанию)\)\s*$", "", raw, flags=re.IGNORECASE)
    options = [part.strip() for part in cleaned.split(",") if part.strip()]
    if len(options) <= 1:
        return raw, "", []
    return raw, "color", options


def extract_photos(xlsx: Path, assets_root: Path) -> dict[int, list[str]]:
    assets_root = assets_root.resolve()
    assets_root.mkdir(parents=True, exist_ok=True)
    result: dict[int, list[str]] = {}
    with zipfile.ZipFile(xlsx) as archive:
        for row, (folder, start, end) in GROUPS.items():
            target = assets_root / folder
            target.mkdir(parents=True, exist_ok=True)
            paths: list[str] = []
            for number in range(start, end + 1):
                data = archive.read(f"xl/media/image{number}.jpeg")
                output = target / f"{number:02d}.jpg"
                output.write_bytes(data)
                paths.append(output.relative_to(PROJECT_ROOT).as_posix())
            result[row] = paths
    expected = sum(end - start + 1 for _folder, start, end in GROUPS.values())
    total = sum(len(paths) for paths in result.values())
    if total != expected:
        raise RuntimeError(f"expected {expected} photos, extracted {total}")
    return result


def existing_product_id(
    database: Any,
    title: str,
    photo_paths: list[str],
    *,
    match_photo: bool,
) -> int | None:
    row = database.fetchone(
        "SELECT id FROM products WHERE title = ? ORDER BY id LIMIT 1",
        (title,),
    )
    if row is not None:
        return int(row["id"])
    if not match_photo or not photo_paths:
        return None
    first_photo = photo_paths[0]
    rows = database.fetchall(
        "SELECT id, photo_paths FROM products WHERE is_active = 1 ORDER BY id"
    )
    for candidate in rows:
        try:
            paths = json.loads(candidate["photo_paths"] or "[]")
        except (TypeError, ValueError):
            continue
        if isinstance(paths, list) and paths and paths[0] == first_photo:
            return int(candidate["id"])
    return None


def ensure_category(repo: Repository, title: str) -> int:
    row = repo.db.fetchone("SELECT id FROM categories WHERE title = ?", (title,))
    if row is not None:
        repo.db.execute("UPDATE categories SET is_active = 1 WHERE id = ?", (int(row["id"]),))
        return int(row["id"])
    return repo.add_category(title).id


def import_catalog(
    xlsx: Path,
    assets_root: Path,
    *,
    use_postgres: bool,
    append: bool = False,
) -> None:
    if not xlsx.is_file():
        raise FileNotFoundError(xlsx)
    photos = extract_photos(xlsx, assets_root)
    workbook = load_workbook(xlsx, data_only=True)
    sheet = workbook["Товары"]

    settings = Settings.load()
    database = Database(
        settings.db_path,
        database_url=settings.database_url if use_postgres else "",
    )
    database.initialize()
    repo = Repository(database)
    now = now_ts()
    imported: list[tuple[int, str, int, int, int]] = []

    try:
        skipped = 0
        with database.transaction():
            if not append:
                database.execute(
                    "UPDATE products SET is_active = 0, updated_at = ? WHERE is_active = 1",
                    (now,),
                )
            for row_number in range(2, sheet.max_row + 1):
                title = normalize_title(sheet.cell(row_number, 1).value)
                if not title:
                    continue
                description = str(sheet.cell(row_number, 3).value or "").strip()
                colors_note, option_kind, option_choices = parse_options(
                    row_number, sheet.cell(row_number, 4).value
                )
                price, option_prices, price_note = price_kopecks(
                    sheet.cell(row_number, 5).value
                )
                if price_note:
                    description = f"Цены:\n{price_note}\n\n{description}".strip()
                if option_prices:
                    option_kind = "variant"
                    option_choices = list(option_prices)
                product_id = existing_product_id(
                    database,
                    title,
                    photos[row_number],
                    match_photo=append,
                )
                if append and product_id is not None:
                    skipped += 1
                    continue
                category_id = ensure_category(repo, CATEGORIES[row_number])
                fields = {
                    "category_id": category_id,
                    "description": description,
                    "price_kopecks": price,
                    "discount_percent": 0,
                    "stock": STOCK,
                    "photo_file_id": None,
                    "colors_note": colors_note,
                    "option_kind": option_kind,
                    "option_choices": option_choices,
                    "option_prices": option_prices,
                    "photo_paths": photos[row_number],
                    "delivery_size": delivery_size_for(
                        CATEGORIES[row_number], title
                    ),
                    "is_active": 1,
                }
                if product_id is not None:
                    product = repo.update_product(product_id, **fields)
                else:
                    create_fields = {
                        key: value for key, value in fields.items() if key != "is_active"
                    }
                    product = repo.create_product(
                        title=title,
                        **create_fields,
                    )
                imported.append(
                    (
                        product.id,
                        product.title,
                        product.price_kopecks,
                        len(product.option_choices),
                        len(product.photo_paths),
                    )
                )
    finally:
        database.close()

    target = "PostgreSQL" if use_postgres else f"SQLite {settings.db_path}"
    suffix = f", skipped {skipped} existing" if append else ""
    print(f"Imported {len(imported)} products{suffix} into {target}")
    for product_id, title, price, options, photos_count in imported:
        print(
            f"  #{product_id} {title} | price={price / 100:.2f} RUB | "
            f"options={options} | photos={photos_count}"
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--xlsx", type=Path, default=DEFAULT_XLSX)
    parser.add_argument("--assets", type=Path, default=PROJECT_ROOT / "assets" / "products")
    parser.add_argument("--postgres", action="store_true")
    parser.add_argument(
        "--append",
        action="store_true",
        help="добавить только отсутствующие товары, не изменяя существующие",
    )
    args = parser.parse_args()
    import_catalog(
        args.xlsx,
        args.assets,
        use_postgres=args.postgres,
        append=args.append,
    )


if __name__ == "__main__":
    main()
