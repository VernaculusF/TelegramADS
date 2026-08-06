"""Ad repository implementation."""

from __future__ import annotations

from sqlalchemy import delete, insert, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from telegram_ads.storage.models import Ad, Chat, ScheduleEntry, ad_chat_link


class AdRepository:
    """CRUD operations for ads."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _unique_ids(values: list[int] | None) -> list[int]:
        """Keep relationship writes idempotent when a form repeats an id."""
        return list(dict.fromkeys(values or []))

    async def get_by_id(self, ad_id: int) -> Ad | None:
        return await self._session.scalar(
            select(Ad).options(selectinload(Ad.chats)).where(Ad.id == ad_id)
        )

    async def create(
        self,
        *,
        advertiser_id: int,
        title: str | None = None,
        text: str,
        media_type: str,
        media_path: str | None = None,
        parse_mode: str | None = "HTML",
        location_type: str | None = None,
        location_value: str | None = None,
        weekly_limit: int = 0,
        pin_enabled: bool = False,
        pin_duration_minutes: int | None = None,
        pin_until_next: bool = False,
        chat_ids: list[int] | None = None,
    ) -> Ad:
        ad = Ad(
            advertiser_id=advertiser_id,
            title=title,
            text=text,
            media_type=media_type,
            media_path=media_path,
            parse_mode=parse_mode,
            location_type=location_type,
            location_value=location_value,
            weekly_limit=weekly_limit,
            is_active=True,
            is_archived=False,
            pin_enabled=pin_enabled,
            pin_duration_minutes=pin_duration_minutes,
            pin_until_next=pin_until_next,
        )
        self._session.add(ad)
        # Persist the parent before adding many-to-many rows.
        await self._session.flush()

        unique_chat_ids = self._unique_ids(chat_ids)
        if unique_chat_ids:
            chats = list(
                (
                    await self._session.scalars(
                        select(Chat).where(Chat.id.in_(unique_chat_ids))
                    )
                ).all()
            )
            await self._session.execute(
                insert(ad_chat_link),
                [
                    {"ad_id": ad.id, "chat_id": chat.id}
                    for chat in chats
                ],
            )

        await self._session.flush()
        await self._session.refresh(ad, attribute_names=["chats"])
        return ad

    async def update(
        self,
        *,
        ad_id: int,
        advertiser_id: int | None = None,
        title: str | None = None,
        text: str | None = None,
        media_type: str | None = None,
        media_path: str | None = None,
        parse_mode: str | None = "HTML",
        location_type: str | None = None,
        location_value: str | None = None,
        weekly_limit: int | None = None,
        pin_enabled: bool | None = None,
        pin_duration_minutes: int | None = None,
        pin_until_next: bool | None = None,
        chat_ids: list[int] | None = None,
    ) -> Ad | None:
        ad = await self.get_by_id(ad_id)
        if ad is None:
            return None

        if advertiser_id is not None:
            ad.advertiser_id = advertiser_id
        ad.title = title
        if text is not None:
            ad.text = text
        if media_type is not None:
            ad.media_type = media_type
        ad.media_path = media_path
        ad.parse_mode = parse_mode
        ad.location_type = location_type
        ad.location_value = location_value
        if weekly_limit is not None:
            ad.weekly_limit = weekly_limit
        if pin_enabled is not None:
            ad.pin_enabled = pin_enabled
        ad.pin_duration_minutes = pin_duration_minutes
        if pin_until_next is not None:
            ad.pin_until_next = pin_until_next

        if chat_ids is not None:
            unique_chat_ids = self._unique_ids(chat_ids)
            chats = list(
                (
                    await self._session.scalars(
                        select(Chat).where(Chat.id.in_(unique_chat_ids))
                    )
                ).all()
            )
            ad.chats.clear()
            ad.chats.extend(chats)

        await self._session.flush()
        await self._session.refresh(ad, attribute_names=["chats"])
        return ad

    async def duplicate(self, ad_id: int) -> Ad | None:
        source = await self.get_by_id(ad_id)
        if source is None:
            return None

        source_title = (source.title or source.text.splitlines()[0]).strip()
        copy_title = f"Копия — {source_title}"[:255]

        duplicated = Ad(
            advertiser_id=source.advertiser_id,
            title=copy_title,
            text=source.text,
            media_type=source.media_type,
            media_path=source.media_path,
            parse_mode=source.parse_mode,
            location_type=source.location_type,
            location_value=source.location_value,
            weekly_limit=0,
            is_active=source.is_active,
            is_archived=False,
            pin_enabled=False,
            pin_duration_minutes=None,
            pin_until_next=False,
        )
        self._session.add(duplicated)
        await self._session.flush()
        await self._session.refresh(duplicated, attribute_names=["chats"])
        return duplicated

    async def archive(self, ad_id: int) -> Ad | None:
        ad = await self.get_by_id(ad_id)
        if ad is None:
            return None

        ad.is_archived = True
        ad.is_active = False
        await self._session.execute(delete(ScheduleEntry).where(ScheduleEntry.ad_id == ad.id))
        await self._session.flush()
        return ad

    async def set_active(self, *, ad_id: int, is_active: bool) -> Ad | None:
        ad = await self.get_by_id(ad_id)
        if ad is None:
            return None

        ad.is_active = is_active
        await self._session.flush()
        return ad
