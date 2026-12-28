from __future__ import annotations

import io
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path
from threading import Lock
from typing import Any, Mapping, Sequence

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .models import Product
from .money import format_rub
from .utils import plural, truncate

CARD_W = 560
CARD_H = 680
PHOTO_H = 320
GAP = 24
MARGIN = 24
RADIUS = 26
BORDER = 4

DEFAULT_PLACEHOLDER = (
    Path(__file__).resolve().parent.parent / "assets" / "photo_placeholder.png"
)
BUNDLED_FONTS_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"

CANVAS_BG = (238, 242, 247, 255)
CARD_BG = (255, 255, 255, 255)
CARD_BORDER = (35, 54, 78, 255)
SEPARATOR = (226, 232, 240, 255)
TEXT = (20, 32, 51, 255)
MUTED = (88, 103, 124, 255)
ACCENT = (0, 111, 238, 255)
OLD_PRICE = (129, 140, 156, 255)
GOOD = (24, 128, 56, 255)
BAD = (190, 45, 45, 255)

_FONT_CANDIDATES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (
        (str(BUNDLED_FONTS_DIR / "DejaVuSans.ttf"),),
        (str(BUNDLED_FONTS_DIR / "DejaVuSans-Bold.ttf"),),
    ),
    (
        (
            "/System/Library/Fonts/Supplemental/Arial.ttf",
            "/Library/Fonts/Arial.ttf",
        ),
        (
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
            "/Library/Fonts/Arial Bold.ttf",
        ),
    ),
    (
        (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        ),
        (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ),
    ),
)


def _font_path(bold: bool) -> str | None:
    index = 1 if bold else 0
    for regular_paths, bold_paths in _FONT_CANDIDATES:
        paths = bold_paths if bold else regular_paths
        for path in paths:
            if Path(path).is_file():
                return path
    for regular_paths, bold_paths in _FONT_CANDIDATES:
        paths = bold_paths if bold else regular_paths
        fallback = paths[0] if bold else regular_paths[0]
        if Path(fallback).is_file():
            return fallback
    return None


@lru_cache(maxsize=64)
def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = _font_path(bold)
    if path:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _rounded_mask(width: int, height: int, radius: int) -> Image.Image:
    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, width - 1, height - 1),
        radius=radius,
        fill=255,
    )
    return mask


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont) -> int:
    if not text:
        return 0
    box = draw.textbbox((0, 0), text, font=font)
    return box[2] - box[0]


def _wrap_lines(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.ImageFont,
    max_width: int,
    max_lines: int,
) -> list[str]:
    normalized = " ".join((text or "").split())
    if not normalized or max_lines <= 0:
        return []

    lines: list[str] = []
    current = ""
    overflow = False

    for token in normalized.split(" "):
        if not current and len(lines) >= max_lines:
            overflow = True
            break
        candidate = f"{current} {token}".strip()
        if _text_width(draw, candidate, font) <= max_width:
            current = candidate
            continue
        if current:
            lines.append(current)
            current = ""
            if len(lines) >= max_lines:
                overflow = True
                break
        if _text_width(draw, token, font) <= max_width:
            current = token
            continue
        chunk = ""
        for char in token:
            next_chunk = chunk + char
            if chunk and _text_width(draw, next_chunk, font) > max_width:
                lines.append(chunk)
                chunk = char
                if len(lines) >= max_lines:
                    overflow = True
                    break
            else:
                chunk = next_chunk
        if overflow:
            break
        current = chunk

    if not overflow and current:
        if len(lines) < max_lines:
            lines.append(current)
        else:
            overflow = True
    if not lines:
        return []
    if overflow:
        last = lines[-1]
        ellipsis = "…"
        while last and _text_width(draw, last + ellipsis, font) > max_width:
            last = last[:-1].rstrip()
        lines[-1] = last + ellipsis
    return lines


def _draw_wrapped(
    draw: ImageDraw.ImageDraw,
    text: str,
    xy: tuple[int, int],
    font: ImageFont.ImageFont,
    fill: tuple[int, int, int, int],
    max_width: int,
    max_lines: int,
    line_height: int,
) -> int:
    x, y = xy
    for line in _wrap_lines(draw, text, font, max_width, max_lines):
        draw.text((x, y), line, font=font, fill=fill)
        y += line_height
    return y


def _placeholder_image(width: int, height: int, placeholder_path: Path | None) -> Image.Image:
    if placeholder_path:
        try:
            with Image.open(placeholder_path) as source:
                return ImageOps.fit(
                    source.convert("RGB"),
                    (width, height),
                    method=Image.Resampling.LANCZOS,
                ).convert("RGBA")
        except OSError:
            pass
    image = Image.new("RGBA", (width, height), (232, 237, 244, 255))
    draw = ImageDraw.Draw(image)
    label = "Нет фото"
    font = _font(34, bold=True)
    box = draw.textbbox((0, 0), label, font=font)
    text_w = box[2] - box[0]
    text_h = box[3] - box[1]
    draw.text(
        ((width - text_w) // 2, (height - text_h) // 2 - box[1]),
        label,
        font=font,
        fill=(132, 145, 163, 255),
    )
    return image


def _photo_image(
    path: Path | None,
    width: int,
    height: int,
    placeholder_path: Path | None,
) -> Image.Image:
    if path:
        try:
            with Image.open(path) as source:
                return ImageOps.fit(
                    source.convert("RGB"),
                    (width, height),
                    method=Image.Resampling.LANCZOS,
                ).convert("RGBA")
        except OSError:
            pass
    return _placeholder_image(width, height, placeholder_path)


def _draw_strike(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int],
    text: str,
    font: ImageFont.ImageFont,
) -> int:
    x, y = xy
    draw.text((x, y), text, font=font, fill=OLD_PRICE)
    box = draw.textbbox((x, y), text, font=font)
    mid_y = (box[1] + box[3]) // 2
    draw.line((box[0], mid_y, box[2], mid_y), fill=OLD_PRICE, width=2)
    return box[2]


def _render_card(
    product: Product,
    photo_path: Path | None,
    placeholder_path: Path | None,
) -> Image.Image:
    card = Image.new("RGBA", (CARD_W, CARD_H), (0, 0, 0, 0))
    surface = Image.new("RGBA", (CARD_W, CARD_H), CARD_BG)
    card.alpha_composite(surface)

    inner_w = CARD_W - 2 * BORDER
    photo = _photo_image(photo_path, inner_w, PHOTO_H, placeholder_path)
    card.paste(photo, (BORDER, BORDER), photo)

    draw = ImageDraw.Draw(card)
    separator_y = BORDER + PHOTO_H
    draw.line(
        (BORDER, separator_y, CARD_W - BORDER - 1, separator_y),
        fill=SEPARATOR,
        width=2,
    )

    x = BORDER + 22
    max_width = CARD_W - 2 * (BORDER + 22)
    y = separator_y + 16
    category = (product.category_title or "").strip().upper()
    if category:
        y = _draw_wrapped(
            draw,
            category,
            (x, y),
            _font(19, bold=True),
            MUTED,
            max_width,
            1,
            24,
        )
        y += 5

    y = _draw_wrapped(
        draw,
        product.title,
        (x, y),
        _font(32, bold=True),
        TEXT,
        max_width,
        2,
        40,
    )
    y += 10

    if not product.has_price:
        y = _draw_wrapped(
            draw,
            "Цена по запросу",
            (x, y),
            _font(29, bold=True),
            ACCENT,
            max_width,
            1,
            36,
        )
        y += 2
        y = _draw_wrapped(
            draw,
            "Наличие уточняйте",
            (x, y),
            _font(23),
            MUTED,
            max_width,
            1,
            28,
        )
    else:
        if product.has_option_prices:
            price_text = f"от {format_rub(product.min_unit_price)}"
            if product.discount_percent > 0:
                price_text += f"  −{product.discount_percent}%"
        else:
            if product.discount_percent > 0:
                old_font = _font(23)
                old_text = format_rub(product.price_kopecks)
                end_x = _draw_strike(draw, (x, y + 4), old_text, old_font)
                discount = f"  −{product.discount_percent}%"
                draw.text((end_x, y + 4), discount, font=old_font, fill=ACCENT)
                y += 32
            price_text = format_rub(product.unit_price)
        y = _draw_wrapped(
            draw,
            price_text,
            (x, y),
            _font(32, bold=True),
            TEXT,
            max_width,
            1,
            38,
        )
        y += 2
        if product.available <= 0:
            stock_text = "Нет в наличии"
            stock_color = BAD
        else:
            stock_text = (
                f"В наличии: {product.available} "
                f"{plural(product.available, 'шт.', 'шт.', 'шт.')}"
            )
            stock_color = GOOD
        y = _draw_wrapped(
            draw,
            stock_text,
            (x, y),
            _font(23),
            stock_color,
            max_width,
            1,
            28,
        )

    if product.description:
        y += 6
        _draw_wrapped(
            draw,
            truncate(product.description, 160),
            (x, y),
            _font(22),
            MUTED,
            max_width,
            2,
            28,
        )

    card.putalpha(_rounded_mask(CARD_W, CARD_H, RADIUS))
    ImageDraw.Draw(card).rounded_rectangle(
        (2, 2, CARD_W - 3, CARD_H - 3),
        radius=RADIUS,
        outline=CARD_BORDER,
        width=BORDER,
    )
    return card


_CARD_CACHE: "OrderedDict[tuple[Any, ...], bytes]" = OrderedDict()
_CARD_CACHE_LOCK = Lock()
_CARD_CACHE_SIZE = 48


def _path_stamp(path: Path | None) -> tuple[str, int, int] | None:
    if path is None:
        return None
    try:
        stat = path.stat()
    except OSError:
        return (str(path), 0, 0)
    return (str(path), stat.st_mtime_ns, stat.st_size)


def _card_fingerprint(
    product: Product,
    photo_path: Path | None,
    placeholder_path: Path | None,
) -> tuple[Any, ...]:
    return (
        product.id,
        product.title,
        product.category_title,
        product.description,
        product.price_kopecks,
        product.discount_percent,
        product.stock,
        product.reserved,
        tuple(sorted(product.option_prices.items())),
        _path_stamp(photo_path),
        _path_stamp(placeholder_path),
    )


def render_pair_cards(
    products: Sequence[Product],
    *,
    photo_paths: Mapping[int, Path] | None = None,
    placeholder_path: Path | None = None,
) -> bytes:
    """Render one or two products as one cached JPEG card with a framed photo."""
    pair = list(products)[:2]
    if not pair:
        raise ValueError("at least one product is required")
    paths = photo_paths or {}
    if placeholder_path is None and DEFAULT_PLACEHOLDER.is_file():
        placeholder_path = DEFAULT_PLACEHOLDER
    key = tuple(
        _card_fingerprint(product, paths.get(product.id), placeholder_path)
        for product in pair
    )
    with _CARD_CACHE_LOCK:
        cached = _CARD_CACHE.get(key)
        if cached is not None:
            _CARD_CACHE.move_to_end(key)
            return cached

    width = MARGIN * 2 + len(pair) * CARD_W + max(0, len(pair) - 1) * GAP
    height = CARD_H + MARGIN * 2
    canvas = Image.new("RGBA", (width, height), CANVAS_BG)
    for index, product in enumerate(pair):
        card = _render_card(product, paths.get(product.id), placeholder_path)
        canvas.alpha_composite(
            card,
            (MARGIN + index * (CARD_W + GAP), MARGIN),
        )
    buffer = io.BytesIO()
    canvas.convert("RGB").save(buffer, format="JPEG", quality=88)
    data = buffer.getvalue()
    with _CARD_CACHE_LOCK:
        _CARD_CACHE[key] = data
        _CARD_CACHE.move_to_end(key)
        while len(_CARD_CACHE) > _CARD_CACHE_SIZE:
            _CARD_CACHE.popitem(last=False)
    return data
