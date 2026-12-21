from __future__ import annotations

import asyncio
import hashlib
import logging
from pathlib import Path
from typing import Sequence

from aiogram import Bot

from .models import Product

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def resolve_local_photo(relative_path: str) -> Path | None:
    candidate = (PROJECT_ROOT / relative_path).resolve()
    try:
        candidate.relative_to(PROJECT_ROOT.resolve())
    except ValueError:
        return None
    if candidate.is_file() and candidate.stat().st_size > 0:
        return candidate
    return None


def first_local_photo(product: Product) -> Path | None:
    for relative_path in product.photo_paths:
        path = resolve_local_photo(relative_path)
        if path is not None:
            return path
    return None


class PhotoCache:
    """Download Telegram product photos to a local cache for card rendering."""

    def __init__(self, bot: Bot, directory: Path) -> None:
        self.bot = bot
        self.directory = directory

    def _path_for(self, file_id: str) -> Path:
        digest = hashlib.sha256(file_id.encode("utf-8")).hexdigest()
        return self.directory / f"{digest}.img"

    async def paths(self, products: Sequence[Product]) -> dict[int, Path]:
        targets: dict[str, list[int]] = {}
        mapping: dict[int, Path] = {}
        for product in products:
            file_id = (product.photo_file_id or "").strip()
            if file_id:
                targets.setdefault(file_id, []).append(product.id)
                continue
            local = first_local_photo(product)
            if local is not None:
                mapping[product.id] = local
        if not targets:
            return mapping

        file_ids = list(targets)
        results = await asyncio.gather(
            *(self._resolve(file_id) for file_id in file_ids),
            return_exceptions=True,
        )
        for file_id, result in zip(file_ids, results):
            if isinstance(result, Exception):
                logger.warning("product photo cache failed: %s", result)
                continue
            if result is None:
                continue
            for product_id in targets[file_id]:
                mapping[product_id] = result
        return mapping

    async def _resolve(self, file_id: str) -> Path | None:
        target = self._path_for(file_id)
        if target.is_file() and target.stat().st_size > 0:
            return target

        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            telegram_file = await self.bot.get_file(file_id)
            if not telegram_file.file_path:
                logger.warning("product photo has no downloadable file_path")
                return None
            temp = target.with_name(f".{target.name}.{id(self)}.{asyncio.current_task().get_name()}.tmp")
            try:
                await self.bot.download_file(
                    telegram_file.file_path,
                    destination=temp,
                )
                if not temp.is_file() or temp.stat().st_size == 0:
                    logger.warning("product photo download produced an empty file")
                    return None
                temp.replace(target)
            finally:
                if temp.exists():
                    temp.unlink()
            return target
        except Exception as exc:  # asset failure must not break the catalog
            logger.warning("cannot download product photo: %s", exc)
            return None
