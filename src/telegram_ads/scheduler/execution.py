"""Execution of due schedule entries."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from telegram_ads.core.publication_service import PublicationService
from telegram_ads.storage.models import Ad, Chat, PublicationLog, ScheduleEntry
from telegram_ads.storage.repositories.schedule import ScheduleRepository


@dataclass(slots=True)
class ScheduleExecutionResult:
    """Result of one due schedule execution pass."""

    processed: int
    published: int
    skipped: int
    failed: int


class ScheduleExecutionService:
    """Publish due scheduled entries and update their lifecycle state."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        gateway: Any,
        minimum_interval_minutes: int = 0,
        advertiser_weekly_limit: int = 0,
        max_retry_count: int = 3,
    ) -> None:
        self._session = session
        self._gateway = gateway
        self._minimum_interval_minutes = minimum_interval_minutes
        self._max_retry_count = max(max_retry_count, 1)
        self._schedule_repository = ScheduleRepository(session)
        self._publication_service = PublicationService(session=session, gateway=gateway)

    async def run_due(self, *, now: datetime, limit: int = 100) -> ScheduleExecutionResult:
        entries = await self._schedule_repository.list_due(now=now, limit=limit)
        published = 0
        skipped = 0
        failed = 0

        for entry in entries:
            if _is_after_schedule_end(now, entry.ends_at):
                await self._schedule_repository.set_status(
                    entry_id=entry.id,
                    status="completed",
                )
                skipped += 1
                continue

            skip_reason = await self._get_skip_reason(entry=entry, now=now)
            if skip_reason is not None:
                if skip_reason == "minimum_interval_not_reached":
                    await self._schedule_repository.reschedule(
                        entry_id=entry.id,
                        scheduled_at=await self._get_next_available_chat_time(
                            chat_id=entry.chat_id,
                            now=now,
                        ),
                    )
                else:
                    await self._schedule_repository.mark_skipped(
                        entry_id=entry.id,
                        reason=skip_reason,
                    )
                skipped += 1
                continue

            if await self._publish_entry(entry):
                next_scheduled_at = await self._get_next_recurrence_at(entry)
                if next_scheduled_at is None or _is_after_schedule_end(
                    next_scheduled_at,
                    entry.ends_at,
                ):
                    await self._schedule_repository.set_status(entry_id=entry.id, status="published")
                else:
                    await self._schedule_repository.reschedule(
                        entry_id=entry.id,
                        scheduled_at=next_scheduled_at,
                    )
                published += 1
            else:
                failed += 1

        return ScheduleExecutionResult(
            processed=len(entries),
            published=published,
            skipped=skipped,
            failed=failed,
        )

    async def _get_skip_reason(self, *, entry: ScheduleEntry, now: datetime) -> str | None:
        chat = await self._session.get(Chat, entry.chat_id)
        if chat is None:
            return "chat_not_found"
        if not chat.is_active:
            return "chat_inactive"

        ad = await self._session.scalar(
            select(Ad).options(selectinload(Ad.advertiser)).where(Ad.id == entry.ad_id)
        )
        if ad is None:
            return "ad_not_found"
        if not ad.is_active:
            return "ad_inactive"
        if ad.is_archived:
            return "ad_archived"
        if ad.advertiser is None:
            return "advertiser_not_found"
        if not ad.advertiser.is_active:
            return "advertiser_inactive"
        if (
            ad.advertiser.advertising_end_date is not None
            and now.date() > ad.advertiser.advertising_end_date
        ):
            return "advertiser_expired"

        if entry.plan_kind == "advertiser_pin":
            return None

        if await self._is_minimum_interval_violated(chat_id=entry.chat_id, now=now):
            return "minimum_interval_not_reached"

        return None

    async def _is_minimum_interval_violated(self, *, chat_id: int, now: datetime) -> bool:
        if self._minimum_interval_minutes <= 0:
            return False

        last_published_at = await self._get_last_publication_at(chat_id=chat_id)
        if last_published_at is None:
            return False

        normalized_last = _normalize_datetime(last_published_at, fallback=now)
        return now - normalized_last < timedelta(minutes=self._minimum_interval_minutes)

    async def _get_next_available_chat_time(self, *, chat_id: int, now: datetime) -> datetime:
        last_published_at = await self._get_last_publication_at(chat_id=chat_id)
        if last_published_at is None:
            return now + timedelta(minutes=max(self._minimum_interval_minutes, 1))
        normalized_last = _normalize_datetime(last_published_at, fallback=now)
        return max(
            now,
            normalized_last + timedelta(minutes=max(self._minimum_interval_minutes, 1)),
        )

    async def _get_last_publication_at(self, *, chat_id: int) -> datetime | None:
        return await self._session.scalar(
            select(PublicationLog.published_at)
            .where(
                PublicationLog.chat_id == chat_id,
                PublicationLog.status == "published",
            )
            .order_by(PublicationLog.published_at.desc())
            .limit(1)
        )

    async def _publish_entry(self, entry: ScheduleEntry) -> bool:
        pin_options: dict[str, bool | int | None] = {
            "pin": entry.pin_enabled,
            "pin_duration_days": None,
            "pin_until_next": entry.pin_enabled,
        }
        result = await self._publication_service.publish_ad_to_chat(
            ad_id=entry.ad_id,
            chat_id=entry.chat_id,
            **pin_options,
        )
        if result.success:
            return True

        error_message = result.error_message or "Unknown publication error."
        next_retry_count = entry.retry_count + 1
        if next_retry_count >= self._max_retry_count:
            await self._schedule_repository.mark_error(
                entry_id=entry.id,
                error_message=error_message,
            )
        else:
            await self._schedule_repository.mark_retry(
                entry_id=entry.id,
                error_message=error_message,
            )
        return False

    async def _get_next_recurrence_at(self, entry: ScheduleEntry) -> datetime | None:
        if entry.recurrence_rule is None:
            return None

        if entry.recurrence_rule == "daily":
            next_scheduled_at = entry.scheduled_at + timedelta(days=1)
        elif entry.recurrence_rule == "weekly":
            next_scheduled_at = entry.scheduled_at + timedelta(days=7)
        elif match := re.fullmatch(r"interval_days:([1-9]\d*)", entry.recurrence_rule):
            next_scheduled_at = entry.scheduled_at + timedelta(days=int(match.group(1)))
        elif match := re.fullmatch(r"interval_weeks:([1-9]\d*)", entry.recurrence_rule):
            next_scheduled_at = entry.scheduled_at + timedelta(days=7 * int(match.group(1)))
        else:
            await self._schedule_repository.mark_error(
                entry_id=entry.id,
                error_message=f"Unsupported recurrence rule: {entry.recurrence_rule}",
            )
            return None

        return next_scheduled_at


def _normalize_datetime(value: datetime, *, fallback: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=fallback.tzinfo)
    return value


def _is_after_schedule_end(value: datetime, ends_at: datetime | None) -> bool:
    if ends_at is None:
        return False

    def as_utc_naive(item: datetime) -> datetime:
        if item.tzinfo is None:
            return item
        return item.astimezone(timezone.utc).replace(tzinfo=None)

    return as_utc_naive(value) > as_utc_naive(ends_at)
