"""Schedule entry repository implementation."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from telegram_ads.storage.models import ScheduleEntry

ACTIVE_PLAN_STATUSES = ("scheduled", "paused", "error")


class ScheduleRepository:
    """CRUD operations for publication schedule entries."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_all(self) -> list[ScheduleEntry]:
        result = await self._session.scalars(
            select(ScheduleEntry)
            .options(selectinload(ScheduleEntry.ad), selectinload(ScheduleEntry.chat))
            .where(ScheduleEntry.status.in_(ACTIVE_PLAN_STATUSES))
            .order_by(ScheduleEntry.scheduled_at.asc(), ScheduleEntry.id.asc())
        )
        return list(result.all())

    async def list_due(self, *, now: datetime, limit: int = 100) -> list[ScheduleEntry]:
        normalized_now = _as_utc_naive(now)
        result = await self._session.scalars(
            select(ScheduleEntry)
            .options(selectinload(ScheduleEntry.ad), selectinload(ScheduleEntry.chat))
            .where(
                ScheduleEntry.status == "scheduled",
                ScheduleEntry.scheduled_at <= normalized_now,
            )
            .order_by(ScheduleEntry.scheduled_at.asc(), ScheduleEntry.id.asc())
            .limit(limit)
        )
        return list(result.all())

    async def create(
        self,
        *,
        ad_id: int,
        chat_id: int,
        scheduled_at: datetime,
        recurrence_rule: str | None = None,
        ends_at: datetime | None = None,
        pin_enabled: bool = False,
        plan_kind: str = "publication",
        update_existing: bool = True,
    ) -> ScheduleEntry:
        normalized_scheduled_at = _as_utc_naive(scheduled_at)
        existing = await self._session.scalar(
            select(ScheduleEntry).where(
                ScheduleEntry.ad_id == ad_id,
                ScheduleEntry.chat_id == chat_id,
                ScheduleEntry.plan_kind == plan_kind,
                ScheduleEntry.scheduled_at == normalized_scheduled_at,
                ScheduleEntry.recurrence_rule == recurrence_rule,
                ScheduleEntry.status.in_(ACTIVE_PLAN_STATUSES),
            )
        )
        if existing is not None:
            if update_existing:
                existing.status = "scheduled"
                existing.retry_count = 0
                existing.last_error = None
                existing.ends_at = _as_utc_naive(ends_at) if ends_at is not None else None
                existing.pin_enabled = pin_enabled
                await self._session.flush()
            return existing

        entry = ScheduleEntry(
            ad_id=ad_id,
            chat_id=chat_id,
            scheduled_at=normalized_scheduled_at,
            recurrence_rule=recurrence_rule,
            ends_at=_as_utc_naive(ends_at) if ends_at is not None else None,
            pin_enabled=pin_enabled,
            plan_kind=plan_kind,
            status="scheduled",
        )
        self._session.add(entry)
        await self._session.flush()
        return entry

    async def reschedule(
        self,
        *,
        entry_id: int,
        scheduled_at: datetime,
        status: str = "scheduled",
    ) -> ScheduleEntry | None:
        entry = await self._session.get(ScheduleEntry, entry_id)
        if entry is None:
            return None

        entry.scheduled_at = _as_utc_naive(scheduled_at)
        entry.status = status
        entry.retry_count = 0
        entry.last_error = None
        await self._session.flush()
        return entry

    async def set_status(self, *, entry_id: int, status: str) -> ScheduleEntry | None:
        entry = await self._session.get(ScheduleEntry, entry_id)
        if entry is None:
            return None

        entry.status = status
        await self._session.flush()
        return entry

    async def update(
        self,
        *,
        entry_id: int,
        ad_id: int,
        chat_id: int,
        scheduled_at: datetime,
        recurrence_rule: str | None,
        ends_at: datetime | None,
        pin_enabled: bool,
        status: str,
    ) -> ScheduleEntry | None:
        entry = await self._session.get(ScheduleEntry, entry_id)
        if entry is None:
            return None

        entry.ad_id = ad_id
        entry.chat_id = chat_id
        entry.scheduled_at = _as_utc_naive(scheduled_at)
        entry.recurrence_rule = recurrence_rule
        entry.ends_at = _as_utc_naive(ends_at) if ends_at is not None else None
        entry.pin_enabled = pin_enabled
        entry.status = status
        entry.last_error = None
        await self._session.flush()
        return entry

    async def delete(self, entry_id: int) -> bool:
        entry = await self._session.get(ScheduleEntry, entry_id)
        if entry is None:
            return False

        await self._session.delete(entry)
        await self._session.flush()
        return True

    async def mark_error(self, *, entry_id: int, error_message: str) -> ScheduleEntry | None:
        entry = await self._session.get(ScheduleEntry, entry_id)
        if entry is None:
            return None

        entry.status = "error"
        entry.retry_count += 1
        entry.last_error = error_message
        await self._session.flush()
        return entry

    async def mark_retry(self, *, entry_id: int, error_message: str) -> ScheduleEntry | None:
        entry = await self._session.get(ScheduleEntry, entry_id)
        if entry is None:
            return None

        entry.status = "scheduled"
        entry.retry_count += 1
        entry.last_error = error_message
        await self._session.flush()
        return entry

    async def mark_skipped(self, *, entry_id: int, reason: str) -> ScheduleEntry | None:
        entry = await self._session.get(ScheduleEntry, entry_id)
        if entry is None:
            return None

        entry.status = "skipped"
        entry.last_error = reason
        await self._session.flush()
        return entry


def _as_utc_naive(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)
