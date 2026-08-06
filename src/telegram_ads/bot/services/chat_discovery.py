"""Synchronize bot chat membership updates with the CRM database."""

from __future__ import annotations

from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from telegram_ads.storage.models import Chat
from telegram_ads.storage.repositories.chat import ChatRepository


class ChatDiscoveryService(Protocol):
    """Persist Telegram chat membership state received by the bot."""

    async def synchronize(
        self,
        *,
        telegram_chat_id: int,
        title: str,
        username: str | None,
        invite_link: str | None,
        is_active: bool,
        should_create: bool,
    ) -> Chat | None: ...


class DatabaseChatDiscoveryService:
    """Use a short database transaction for each membership update."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def synchronize(
        self,
        *,
        telegram_chat_id: int,
        title: str,
        username: str | None,
        invite_link: str | None,
        is_active: bool,
        should_create: bool,
    ) -> Chat | None:
        async with self._session_factory() as session:
            repository = ChatRepository(session)
            chat = await repository.get_by_telegram_chat_id(telegram_chat_id)
            if chat is None and not should_create:
                return None
            chat = await repository.upsert_from_telegram(
                telegram_chat_id=telegram_chat_id,
                title=title,
                username=username,
                invite_link=invite_link,
                is_active=is_active,
            )
            await session.commit()
            return chat
