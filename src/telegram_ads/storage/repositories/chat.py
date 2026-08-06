"""Chat repository implementation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_ads.storage.models import Chat, PublicationLog, ScheduleEntry, ad_chat_link


@dataclass(slots=True)
class ChatStats:
    """Aggregated chat publication statistics."""

    published_messages_count: int
    last_publication_at: datetime | None


class ChatRepository:
    """CRUD operations and basic stats for chats."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        *,
        title: str,
        username: str | None,
        invite_link: str | None,
        telegram_chat_id: int | None,
    ) -> Chat:
        chat = Chat(
            title=title,
            username=username,
            invite_link=invite_link,
            telegram_chat_id=telegram_chat_id,
            is_active=True,
        )
        self._session.add(chat)
        await self._session.flush()
        return chat

    async def get_by_id(self, chat_id: int) -> Chat | None:
        return await self._session.get(Chat, chat_id)

    async def get_by_telegram_chat_id(self, telegram_chat_id: int) -> Chat | None:
        return await self._session.scalar(
            select(Chat).where(Chat.telegram_chat_id == telegram_chat_id)
        )

    async def upsert_from_telegram(
        self,
        *,
        telegram_chat_id: int,
        title: str,
        username: str | None,
        invite_link: str | None,
        is_active: bool = True,
    ) -> Chat:
        chat = await self.get_by_telegram_chat_id(telegram_chat_id)
        if chat is None:
            chat = await self.create(
                title=title,
                username=username,
                invite_link=invite_link,
                telegram_chat_id=telegram_chat_id,
            )
            chat.is_active = is_active
            await self._session.flush()
            return chat

        chat.title = title
        chat.username = username
        chat.invite_link = invite_link
        chat.is_active = is_active
        await self._session.flush()
        return chat

    async def list_all(self) -> list[Chat]:
        result = await self._session.scalars(select(Chat).order_by(Chat.title.asc()))
        return list(result.all())

    async def list_active(self) -> list[Chat]:
        result = await self._session.scalars(
            select(Chat).where(Chat.is_active.is_(True)).order_by(Chat.title.asc())
        )
        return list(result.all())

    async def update(
        self,
        *,
        chat_id: int,
        title: str | None = None,
        username: str | None = None,
        invite_link: str | None = None,
        telegram_chat_id: int | None = None,
    ) -> Chat | None:
        chat = await self.get_by_id(chat_id)
        if chat is None:
            return None

        if title is not None:
            chat.title = title
        chat.username = username
        chat.invite_link = invite_link
        chat.telegram_chat_id = telegram_chat_id

        await self._session.flush()
        return chat

    async def set_active(self, *, chat_id: int, is_active: bool) -> Chat | None:
        chat = await self.get_by_id(chat_id)
        if chat is None:
            return None

        chat.is_active = is_active
        await self._session.flush()
        return chat

    async def delete(self, chat_id: int) -> bool:
        chat = await self.get_by_id(chat_id)
        if chat is None:
            return False

        await self._session.execute(delete(ScheduleEntry).where(ScheduleEntry.chat_id == chat_id))
        await self._session.execute(delete(PublicationLog).where(PublicationLog.chat_id == chat_id))
        await self._session.execute(delete(ad_chat_link).where(ad_chat_link.c.chat_id == chat_id))
        await self._session.delete(chat)
        await self._session.flush()
        return True

    async def get_stats_by_chat_id(self, chat_id: int) -> ChatStats | None:
        chat = await self.get_by_id(chat_id)
        if chat is None:
            return None

        count_result = await self._session.scalar(
            select(func.count(PublicationLog.id)).where(PublicationLog.chat_id == chat_id)
        )
        last_publication_at = await self._session.scalar(
            select(PublicationLog.published_at)
            .where(PublicationLog.chat_id == chat_id)
            .order_by(desc(PublicationLog.published_at))
            .limit(1)
        )

        return ChatStats(
            published_messages_count=int(count_result or 0),
            last_publication_at=last_publication_at,
        )
