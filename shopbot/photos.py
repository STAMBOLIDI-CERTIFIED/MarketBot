from __future__ import annotations

import asyncio
import hashlib
import logging
from pathlib import Path
from typing import Sequence

from aiogram import Bot

from .models import Product

logger = logging.getLogger(__name__)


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
        for product in products:
            file_id = (product.photo_file_id or "").strip()
            if file_id:
                targets.setdefault(file_id, []).append(product.id)
        if not targets:
            return {}

        file_ids = list(targets)
        results = await asyncio.gather(
            *(self._resolve(file_id) for file_id in file_ids),
            return_exceptions=True,
        )
        mapping: dict[int, Path] = {}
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
