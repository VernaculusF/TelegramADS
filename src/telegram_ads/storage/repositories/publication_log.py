"""Publication log repository implementation."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from telegram_ads.storage.models import Ad, Advertiser, Chat, PublicationLog


@dataclass(slots=True)
class PublicationLogSummary:
    """Aggregated publication log counters."""

    total: int
    published: int
    errors: int
    deleted: int


@dataclass(slots=True)
class PublicationStatsRow:
    """Grouped publication statistics row."""

    name: str
    total: int
    published: int
    errors: int
    deleted: int


class PublicationLogRepository:
    """Record publication results and summarize log state."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record_success(
        self,
        *,
        ad_id: int,
        advertiser_id: int,
        chat_id: int,
        telegram_message_id: int,
        telegram_message_ids: list[int] | None = None,
        pin_status: str,
        pin_expires_at: datetime | None = None,
        published_at: datetime | None = None,
    ) -> PublicationLog:
        log = PublicationLog(
            ad_id=ad_id,
            advertiser_id=advertiser_id,
            chat_id=chat_id,
            telegram_message_id=telegram_message_id,
            telegram_message_ids=json.dumps(telegram_message_ids or [telegram_message_id]),
            status="published",
            pin_status=pin_status,
            pin_expires_at=pin_expires_at,
            published_at=published_at or datetime.now(timezone.utc),
        )
        self._session.add(log)
        await self._session.flush()
        return log

    async def list_expired_pinned(self, *, now: datetime) -> list[PublicationLog]:
        statement = (
            select(PublicationLog)
            .join(Chat, PublicationLog.chat_id == Chat.id)
            .options(selectinload(PublicationLog.chat))
            .where(
                PublicationLog.status == "published",
                PublicationLog.pin_status == "pinned",
                PublicationLog.pin_expires_at.is_not(None),
                PublicationLog.pin_expires_at <= now,
                PublicationLog.telegram_message_id.is_not(None),
            )
            .order_by(PublicationLog.pin_expires_at, PublicationLog.id)
        )
        return list((await self._session.scalars(statement)).all())

    async def has_recent_advertiser_pin(
        self,
        *,
        advertiser_id: int,
        chat_id: int,
        since: datetime,
    ) -> bool:
        """Return whether this advertiser already occupied the weekly pin in this chat."""

        statement = select(PublicationLog.id).where(
            PublicationLog.advertiser_id == advertiser_id,
            PublicationLog.chat_id == chat_id,
            PublicationLog.status == "published",
            PublicationLog.pin_status.in_(("pinned", "unpinned")),
            PublicationLog.published_at >= since,
        ).limit(1)
        return (await self._session.scalar(statement)) is not None

    async def mark_unpinned(
        self,
        publication_log_id: int,
        *,
        unpinned_at: datetime | None = None,
    ) -> PublicationLog | None:
        log = await self._session.get(PublicationLog, publication_log_id)
        if log is None:
            return None

        log.pin_status = "unpinned"
        log.pin_unpinned_at = unpinned_at or datetime.now(timezone.utc)
        await self._session.flush()
        return log

    async def record_error(
        self,
        *,
        ad_id: int,
        advertiser_id: int,
        chat_id: int,
        error_message: str,
        published_at: datetime | None = None,
    ) -> PublicationLog:
        log = PublicationLog(
            ad_id=ad_id,
            advertiser_id=advertiser_id,
            chat_id=chat_id,
            telegram_message_id=None,
            status="error",
            pin_status="not_pinned",
            error_message=error_message,
            published_at=published_at or datetime.now(timezone.utc),
        )
        self._session.add(log)
        await self._session.flush()
        return log

    async def mark_deleted(
        self,
        publication_log_id: int,
        *,
        deleted_at: datetime | None = None,
    ) -> PublicationLog | None:
        log = await self._session.get(PublicationLog, publication_log_id)
        if log is None:
            return None

        log.status = "deleted"
        log.deleted_at = deleted_at or datetime.now(timezone.utc)
        await self._session.flush()
        return log

    async def get_summary(self) -> PublicationLogSummary:
        total = await self._count_by_status()
        published = await self._count_by_status("published")
        errors = await self._count_by_status("error")
        deleted = await self._count_by_status("deleted")
        return PublicationLogSummary(
            total=total,
            published=published,
            errors=errors,
            deleted=deleted,
        )

    async def list_recent(
        self,
        *,
        status: str | None = None,
        advertiser_id: int | None = None,
        chat_id: int | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        limit: int = 100,
    ) -> list[PublicationLog]:
        statement = (
            select(PublicationLog)
            .options(
                selectinload(PublicationLog.ad),
                selectinload(PublicationLog.advertiser),
                selectinload(PublicationLog.chat),
            )
            .order_by(PublicationLog.published_at.desc(), PublicationLog.id.desc())
            .limit(limit)
        )
        if status:
            statement = statement.where(PublicationLog.status == status)
        if advertiser_id is not None:
            statement = statement.where(PublicationLog.advertiser_id == advertiser_id)
        if chat_id is not None:
            statement = statement.where(PublicationLog.chat_id == chat_id)
        if date_from is not None:
            statement = statement.where(PublicationLog.published_at >= date_from)
        if date_to is not None:
            statement = statement.where(PublicationLog.published_at <= date_to)
        return list((await self._session.scalars(statement)).all())

    async def get_stats_by_advertiser(self) -> list[PublicationStatsRow]:
        statement = (
            self._stats_select(Advertiser.name)
            .join(Advertiser, PublicationLog.advertiser_id == Advertiser.id)
            .group_by(Advertiser.id, Advertiser.name)
            .order_by(func.count(PublicationLog.id).desc(), Advertiser.name.asc())
        )
        return [_stats_row_from_result(row) for row in (await self._session.execute(statement)).all()]

    async def get_stats_by_chat(self) -> list[PublicationStatsRow]:
        statement = (
            self._stats_select(Chat.title)
            .join(Chat, PublicationLog.chat_id == Chat.id)
            .group_by(Chat.id, Chat.title)
            .order_by(func.count(PublicationLog.id).desc(), Chat.title.asc())
        )
        return [_stats_row_from_result(row) for row in (await self._session.execute(statement)).all()]

    async def get_stats_by_ad(self) -> list[PublicationStatsRow]:
        statement = (
            self._stats_select(Ad.text)
            .join(Ad, PublicationLog.ad_id == Ad.id)
            .group_by(Ad.id, Ad.text)
            .order_by(func.count(PublicationLog.id).desc(), Ad.text.asc())
        )
        return [_stats_row_from_result(row) for row in (await self._session.execute(statement)).all()]

    async def _count_by_status(self, status: str | None = None) -> int:
        statement = select(func.count(PublicationLog.id))
        if status is not None:
            statement = statement.where(PublicationLog.status == status)
        return int(await self._session.scalar(statement) or 0)

    @staticmethod
    def _stats_select(name_column):
        return select(
            name_column,
            func.count(PublicationLog.id),
            func.sum(case((PublicationLog.status == "published", 1), else_=0)),
            func.sum(case((PublicationLog.status == "error", 1), else_=0)),
            func.sum(case((PublicationLog.status == "deleted", 1), else_=0)),
        )


def _stats_row_from_result(row: tuple[str, int, int | None, int | None, int | None]) -> PublicationStatsRow:
    return PublicationStatsRow(
        name=row[0],
        total=int(row[1] or 0),
        published=int(row[2] or 0),
        errors=int(row[3] or 0),
        deleted=int(row[4] or 0),
    )
