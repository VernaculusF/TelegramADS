"""Scheduler orchestration service backed by the data layer."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from telegram_ads.scheduler.planner import select_ad_for_slot
from telegram_ads.storage.models import Ad, PublicationLog


class SchedulerService:
    """Load scheduler candidates from the database and select one for a slot."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def select_ad_for_chat_slot(
        self,
        *,
        chat_id: int,
        slot_time: datetime,
        minimum_interval_minutes: int,
        advertiser_weekly_limit: int,
    ) -> Ad | None:
        ads = list(
            (
                await self._session.scalars(
                    select(Ad)
                    .options(selectinload(Ad.advertiser), selectinload(Ad.chats))
                    .join(Ad.chats)
                    .where(
                        Ad.is_active.is_(True),
                        Ad.is_archived.is_(False),
                        Ad.chats.any(id=chat_id),
                    )
                )
            ).all()
        )
        if not ads:
            return None

        week_start = slot_time - timedelta(days=7)
        candidates: list[dict[str, object]] = []

        for ad in ads:
            weekly_ad_publications = await self._session.scalar(
                select(func.count(PublicationLog.id)).where(
                    PublicationLog.ad_id == ad.id,
                    PublicationLog.published_at >= week_start,
                )
            )
            weekly_advertiser_publications = await self._session.scalar(
                select(func.count(PublicationLog.id)).where(
                    PublicationLog.advertiser_id == ad.advertiser_id,
                    PublicationLog.published_at >= week_start,
                )
            )
            last_chat_publication_at = await self._session.scalar(
                select(PublicationLog.published_at)
                .where(PublicationLog.chat_id == chat_id)
                .order_by(PublicationLog.published_at.desc())
                .limit(1)
            )
            last_advertiser_publication_at = await self._session.scalar(
                select(PublicationLog.published_at)
                .where(PublicationLog.advertiser_id == ad.advertiser_id)
                .order_by(PublicationLog.published_at.desc())
                .limit(1)
            )

            candidates.append(
                {
                    "ad_id": ad.id,
                    "advertiser_id": ad.advertiser_id,
                    "chat_id": chat_id,
                    "is_active": ad.is_active,
                    "is_archived": ad.is_archived,
                    "advertiser_active": ad.advertiser.is_active,
                    "advertiser_end_date": ad.advertiser.advertising_end_date,
                    "weekly_ad_publications": int(weekly_ad_publications or 0),
                    "weekly_advertiser_publications": int(weekly_advertiser_publications or 0),
                    "weekly_limit": ad.weekly_limit,
                    "advertiser_weekly_limit": advertiser_weekly_limit,
                    "last_chat_publication_at": last_chat_publication_at,
                    "last_advertiser_publication_at": last_advertiser_publication_at,
                }
            )

        selected = select_ad_for_slot(
            candidates=candidates,
            slot_time=slot_time,
            minimum_interval_minutes=minimum_interval_minutes,
        )
        if selected is None:
            return None

        return await self._session.get(Ad, int(selected["ad_id"]))
