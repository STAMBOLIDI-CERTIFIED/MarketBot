from __future__ import annotations

import asyncio
import hashlib
import html
import logging
import re

from aiogram import Bot
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.types import (
    BufferedInputFile,
    InputMediaPhoto,
    InputRichBlockPhoto,
    InputRichMessage,
    Message,
    RichBlockPhoto,
)

from .config import Settings
from .models import Order
from .money import format_rub
from .ui import Screen

logger = logging.getLogger(__name__)

_TAG_RE = re.compile(r"<[^>]+>")


def plain_from_html(text: str) -> str:
    return html.unescape(_TAG_RE.sub("", text or ""))


class Renderer:
    """Sends rich messages with a plain HTML fallback.

    Buttons are always passed as an inline keyboard, both for rich and
    fallback messages, so a failed rich render keeps a working UI.
    """

    def __init__(self, bot: Bot, settings: Settings) -> None:
        self.bot = bot
        self.settings = settings
        self._media_file_ids: dict[str, str] = {}

    @staticmethod
    def _media_digest(media: object) -> str | None:
        if isinstance(media, BufferedInputFile):
            return hashlib.sha256(media.data).hexdigest()
        return None

    def _prepare_rich_message(
        self, screen: Screen
    ) -> tuple[InputRichMessage, dict[int, str], int]:
        """Replace already uploaded media with Telegram file_id to skip re-upload."""
        rich = screen.rich_message()
        blocks: list[object] = []
        uploads: dict[int, str] = {}
        photo_count = 0
        for block in rich.blocks:
            if isinstance(block, InputRichBlockPhoto):
                digest = self._media_digest(block.photo.media)
                cached = self._media_file_ids.get(digest) if digest else None
                if cached is not None:
                    blocks.append(
                        InputRichBlockPhoto(
                            photo=InputMediaPhoto(media=cached),
                            caption=block.caption,
                        )
                    )
                else:
                    if digest is not None:
                        uploads[photo_count] = digest
                    blocks.append(block)
                photo_count += 1
            else:
                blocks.append(block)
        return (
            InputRichMessage(blocks=blocks, is_rtl=rich.is_rtl),
            uploads,
            photo_count,
        )

    def _remember_media(
        self,
        result: object,
        uploads: dict[int, str],
        photo_count: int,
    ) -> None:
        if not uploads or not isinstance(result, Message):
            return
        rich = getattr(result, "rich_message", None)
        if rich is None:
            return
        photos = [block for block in rich.blocks if isinstance(block, RichBlockPhoto)]
        if len(photos) != photo_count:
            return
        for index, digest in uploads.items():
            sizes = photos[index].photo
            if sizes:
                self._media_file_ids[digest] = sizes[-1].file_id

    async def send_screen(
        self,
        chat_id: int,
        topic_id: int | None,
        screen: Screen,
    ) -> Message | None:
        if screen.plain_only:
            return await self._send_fallback(chat_id, topic_id, screen)
        for attempt in range(2):
            rich, uploads, photo_count = self._prepare_rich_message(screen)
            try:
                result = await self.bot.send_rich_message(
                    chat_id=chat_id,
                    direct_messages_topic_id=topic_id,
                    rich_message=rich,
                    reply_markup=screen.reply_markup(),
                )
                self._remember_media(result, uploads, photo_count)
                return result
            except TelegramRetryAfter as exc:
                logger.warning("flood control: retry after %s s", exc.retry_after)
                await asyncio.sleep(exc.retry_after)
            except TelegramBadRequest as exc:
                logger.warning("rich message was rejected: %s", exc.message)
                break
            except TelegramForbiddenError:
                logger.warning("bot cannot write to chat %s", chat_id)
                return None
            except Exception:
                logger.exception("failed to send rich message")
                break
        return await self._send_fallback(chat_id, topic_id, screen)

    async def _send_fallback(
        self,
        chat_id: int,
        topic_id: int | None,
        screen: Screen,
    ) -> Message | None:
        text = screen.plain_text()
        markup = screen.fallback_markup()
        try:
            return await self.bot.send_message(
                chat_id=chat_id,
                direct_messages_topic_id=topic_id,
                text=text,
                parse_mode="HTML",
                reply_markup=markup,
            )
        except TelegramBadRequest as exc:
            logger.warning("html fallback was rejected: %s", exc.message)
        except TelegramForbiddenError:
            logger.warning("bot cannot write to chat %s", chat_id)
            return None
        except Exception:
            logger.exception("failed to send fallback message")
        try:
            return await self.bot.send_message(
                chat_id=chat_id,
                direct_messages_topic_id=topic_id,
                text=plain_from_html(text),
                reply_markup=markup,
            )
        except TelegramBadRequest as exc:
            logger.warning("plain fallback was rejected: %s", exc.message)
        except TelegramForbiddenError:
            logger.warning("bot cannot write to chat %s", chat_id)
        except Exception:
            logger.exception("failed to send plain message")
        return None

    async def edit_screen(self, chat_id: int, message_id: int, screen: Screen) -> bool:
        if screen.plain_only:
            return await self._edit_fallback(chat_id, message_id, screen)
        markup = screen.reply_markup()
        for attempt in range(2):
            rich, uploads, photo_count = self._prepare_rich_message(screen)
            try:
                result = await self.bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=message_id,
                    rich_message=rich,
                    reply_markup=markup,
                )
                self._remember_media(result, uploads, photo_count)
                return True
            except TelegramRetryAfter as exc:
                logger.warning("flood control: retry after %s s", exc.retry_after)
                await asyncio.sleep(exc.retry_after)
            except TelegramBadRequest as exc:
                text = exc.message.lower()
                if "message is not modified" in text:
                    return True
                if "message to edit not found" in text or "message can't be edited" in text:
                    return False
                logger.warning("rich edit was rejected: %s", exc.message)
                break
            except TelegramForbiddenError:
                logger.warning("bot cannot edit message in chat %s", chat_id)
                return False
            except Exception:
                logger.exception("failed to edit rich message")
                break
        return await self._edit_fallback(chat_id, message_id, screen)

    async def _edit_fallback(self, chat_id: int, message_id: int, screen: Screen) -> bool:
        markup = screen.fallback_markup()
        try:
            await self.bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=screen.plain_text(),
                parse_mode="HTML",
                reply_markup=markup,
            )
            return True
        except TelegramBadRequest as exc:
            text = exc.message.lower()
            if "message is not modified" in text:
                return True
            logger.warning("html edit was rejected: %s", exc.message)
        except TelegramForbiddenError:
            logger.warning("bot cannot edit message in chat %s", chat_id)
            return False
        except Exception:
            logger.exception("failed to edit message")
        try:
            await self.bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=plain_from_html(screen.plain_text()),
                reply_markup=markup,
            )
            return True
        except TelegramBadRequest as exc:
            text = exc.message.lower()
            if "message is not modified" in text:
                return True
            logger.warning("plain edit was rejected: %s", exc.message)
        except Exception:
            logger.exception("failed to edit plain message")
        return False

    async def delete_message(self, chat_id: int, message_id: int) -> bool:
        try:
            await self.bot.delete_message(chat_id=chat_id, message_id=message_id)
            return True
        except TelegramBadRequest as exc:
            logger.debug("delete message failed: %s", exc.message)
            return False
        except TelegramForbiddenError:
            logger.warning("bot cannot delete message in chat %s", chat_id)
            return False
        except Exception:
            logger.exception("failed to delete message")
            return False

    async def notify_owner(self, screen: Screen) -> Message | None:
        if not self.settings.owner_id:
            return None
        return await self.send_screen(self.settings.owner_id, None, screen)

    async def notify_order(self, order: Order, screen: Screen) -> Message | None:
        return await self.send_screen(order.chat_id, order.topic_id, screen)

    async def send_owner_document(
        self,
        filename: str,
        content: bytes,
        caption: str,
    ) -> bool:
        if not self.settings.owner_id:
            return False
        try:
            await self.bot.send_document(
                chat_id=self.settings.owner_id,
                document=BufferedInputFile(content, filename=filename),
                caption=caption,
            )
            return True
        except (TelegramBadRequest, TelegramForbiddenError) as exc:
            logger.warning("failed to send owner document: %s", exc)
        except Exception:
            logger.exception("failed to send owner document")
        return False

    async def forward_receipt(self, order: Order, file_id: str, file_type: str) -> bool:
        if not self.settings.owner_id:
            return False
        payer = order.payer_full_name or "не указан"
        if order.payer_full_name:
            payer += (
                " (ФИО совпадает с получателем)"
                if order.payer_matches_recipient
                else " (другое лицо)"
            )
        caption = "\n".join(
            [
                f"Скрин оплаты по заказу {order.public_number}",
                f"Сумма: {format_rub(order.total_kopecks)}",
                f"Плательщик: {payer}",
                f"Получатель: {order.customer_name}",
                f"Телефон: {order.phone}",
            ]
        )
        try:
            if file_type == "photo":
                await self.bot.send_photo(
                    chat_id=self.settings.owner_id,
                    photo=file_id,
                    caption=caption,
                )
            else:
                await self.bot.send_document(
                    chat_id=self.settings.owner_id,
                    document=file_id,
                    caption=caption,
                )
            return True
        except (TelegramBadRequest, TelegramForbiddenError) as exc:
            logger.warning("failed to forward receipt: %s", exc)
        except Exception:
            logger.exception("failed to forward receipt")
        return False
