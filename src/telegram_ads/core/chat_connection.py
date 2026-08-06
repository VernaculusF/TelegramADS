"""Resolve public Telegram chat links through the configured bot."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote, urlparse

from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.exceptions import TelegramAPIError


class TelegramChatConnectionError(ValueError):
    """A public chat link cannot be connected safely."""


@dataclass(frozen=True, slots=True)
class TelegramChatIdentity:
    """Telegram metadata stored after a successful chat connection."""

    telegram_chat_id: int
    title: str
    username: str | None
    public_link: str | None


class TelegramChatResolver:
    """Resolve a public chat and verify that the bot is its administrator."""

    def __init__(self, bot: Any) -> None:
        self._bot = bot

    async def resolve(self, telegram_link: str) -> TelegramChatIdentity:
        username = parse_public_chat_username(telegram_link)
        try:
            bot_user = await self._bot.get_me()
            chat = await self._bot.get_chat(chat_id=f"@{username}")
            membership = await self._bot.get_chat_member(chat_id=chat.id, user_id=bot_user.id)
        except TelegramAPIError as error:
            raise TelegramChatConnectionError(
                "Telegram не смог открыть этот чат. Проверьте ссылку и добавьте бота "
                "администратором перед подключением."
            ) from error

        if chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP, ChatType.CHANNEL}:
            raise TelegramChatConnectionError(
                "Ссылка должна вести на Telegram-группу или канал, а не на личный профиль."
            )
        if membership.status not in {
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.CREATOR,
        }:
            raise TelegramChatConnectionError(
                "Бот найден, но не является администратором этого чата. "
                "Выдайте ему права на сообщения, медиа, закрепление и удаление сообщений."
            )

        resolved_username = (chat.username or username).lstrip("@").strip() or None
        title = (chat.title or resolved_username or str(chat.id)).strip()
        public_link = f"https://t.me/{resolved_username}" if resolved_username else None
        return TelegramChatIdentity(
            telegram_chat_id=chat.id,
            title=title,
            username=resolved_username,
            public_link=public_link,
        )


def parse_public_chat_username(value: str) -> str:
    """Return a username from a public Telegram link or an @username value."""

    cleaned = value.strip()
    if not cleaned:
        raise TelegramChatConnectionError("Укажите публичную ссылку на Telegram-чат.")

    if cleaned.startswith("@"):
        username = cleaned[1:]
    elif re.fullmatch(r"[A-Za-z0-9_]+", cleaned):
        username = cleaned
    else:
        parsed = urlparse(cleaned if "://" in cleaned else f"https://{cleaned}")
        if parsed.hostname not in {"t.me", "www.t.me", "telegram.me", "www.telegram.me"}:
            raise TelegramChatConnectionError(
                "Укажите ссылку формата https://t.me/channel_name."
            )
        path_parts = [unquote(part) for part in parsed.path.split("/") if part]
        if path_parts and path_parts[0].lower() == "s":
            path_parts = path_parts[1:]
        if not path_parts:
            raise TelegramChatConnectionError(
                "Укажите ссылку формата https://t.me/channel_name."
            )
        if path_parts[0].startswith("+") or path_parts[0].lower() == "joinchat":
            raise TelegramChatConnectionError(
                "Приватную ссылку-приглашение Telegram нельзя раскрыть через Bot API. "
                "Просто добавьте бота в этот чат администратором: чат появится в CRM автоматически."
            )
        username = path_parts[0]

    if not re.fullmatch(r"[A-Za-z0-9_]{5,32}", username):
        raise TelegramChatConnectionError(
            "В публичной Telegram-ссылке указан некорректный username."
        )
    return username
