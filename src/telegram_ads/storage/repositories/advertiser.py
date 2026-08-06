"""Advertiser repository implementation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import delete, desc, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from telegram_ads.storage.models import Ad, Advertiser, PublicationLog, ScheduleEntry, ad_chat_link


@dataclass(slots=True)
class AdvertiserStats:
    """Aggregated advertiser statistics."""

    ads_count: int
    publications_count: int
    chats_count: int
    last_publication_at: datetime | None


class AdvertiserRepository:
    """CRUD operations and stats for advertisers."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        *,
        name: str,
        telegram_username: str | None = None,
        phone: str | None = None,
        email: str | None = None,
        comment: str | None = None,
        advertising_end_date: date | None = None,
        pin_ad_id: int | None = None,
    ) -> Advertiser:
        advertiser = Advertiser(
            name=name,
            telegram_username=telegram_username,
            phone=phone,
            email=email,
            comment=comment,
            advertising_end_date=advertising_end_date,
            pin_ad_id=pin_ad_id,
            is_active=True,
        )
        self._session.add(advertiser)
        await self._session.flush()
        return advertiser

    async def get_by_id(self, advertiser_id: int) -> Advertiser | None:
        result = await self._session.scalar(
            select(Advertiser)
            .options(selectinload(Advertiser.ads).selectinload(Ad.chats))
            .where(Advertiser.id == advertiser_id)
        )
        return result

    async def update(
        self,
        *,
        advertiser_id: int,
        name: str | None = None,
        telegram_username: str | None = None,
        phone: str | None = None,
        email: str | None = None,
        comment: str | None = None,
        advertising_end_date: date | None = None,
        pin_ad_id: int | None = None,
        pin_duration_days: int | None = None,
        pin_unpin_mode: str | None = None,
    ) -> Advertiser | None:
        advertiser = await self.get_by_id(advertiser_id)
        if advertiser is None:
            return None

        if name is not None:
            advertiser.name = name
        advertiser.telegram_username = telegram_username
        advertiser.phone = phone
        advertiser.email = email
        advertiser.comment = comment
        advertiser.advertising_end_date = advertising_end_date
        advertiser.pin_ad_id = pin_ad_id
        if pin_duration_days is not None:
            advertiser.pin_duration_days = pin_duration_days
        if pin_unpin_mode is not None:
            advertiser.pin_unpin_mode = pin_unpin_mode

        await self._session.flush()
        return advertiser

    async def set_active(self, *, advertiser_id: int, is_active: bool) -> Advertiser | None:
        advertiser = await self.get_by_id(advertiser_id)
        if advertiser is None:
            return None

        advertiser.is_active = is_active
        await self._session.flush()
        return advertiser

    async def soft_delete(self, advertiser_id: int) -> Advertiser | None:
        advertiser = await self.get_by_id(advertiser_id)
        if advertiser is None:
            return None

        advertiser.is_active = False
        for ad in advertiser.ads:
            ad.is_active = False

        await self._session.flush()
        return advertiser

    async def delete_crm_data(self, advertiser_id: int) -> bool:
        advertiser = await self._session.get(Advertiser, advertiser_id)
        if advertiser is None:
            return False

        ad_ids = list(
            (
                await self._session.scalars(
                    select(Ad.id).where(Ad.advertiser_id == advertiser_id),
                )
            ).all()
        )

        await self._session.execute(
            delete(PublicationLog).where(PublicationLog.advertiser_id == advertiser_id),
        )
        if ad_ids:
            await self._session.execute(delete(ScheduleEntry).where(ScheduleEntry.ad_id.in_(ad_ids)))
            await self._session.execute(delete(ad_chat_link).where(ad_chat_link.c.ad_id.in_(ad_ids)))
            await self._session.execute(delete(Ad).where(Ad.id.in_(ad_ids)))
        await self._session.delete(advertiser)
        await self._session.flush()
        return True

    async def get_stats_by_advertiser_id(self, advertiser_id: int) -> AdvertiserStats | None:
        advertiser = await self.get_by_id(advertiser_id)
        if advertiser is None:
            return None

        ads_count = await self._session.scalar(
            select(func.count(Ad.id)).where(Ad.advertiser_id == advertiser_id)
        )
        publications_count = await self._session.scalar(
            select(func.count(PublicationLog.id)).where(PublicationLog.advertiser_id == advertiser_id)
        )
        chats_count = await self._session.scalar(
            select(func.count(distinct(PublicationLog.chat_id))).where(
                PublicationLog.advertiser_id == advertiser_id
            )
        )
        last_publication_at = await self._session.scalar(
            select(PublicationLog.published_at)
            .where(PublicationLog.advertiser_id == advertiser_id)
            .order_by(desc(PublicationLog.published_at))
            .limit(1)
        )

        return AdvertiserStats(
            ads_count=int(ads_count or 0),
            publications_count=int(publications_count or 0),
            chats_count=int(chats_count or 0),
            last_publication_at=last_publication_at,
        )
