"""Status report service for Telegram bot commands."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from telegram_ads.bot.messages import build_status_text
from telegram_ads.bot.services.control import PublicationControlService
from telegram_ads.storage.models import Ad, Chat, PublicationLog, ScheduleEntry


@dataclass(slots=True)
class BotStatusSnapshot:
    """Aggregated runtime state shown by /status."""

    is_paused: bool
    active_chats_count: int
    active_ads_count: int
    today_slots_count: int
    today_scheduled_count: int
    today_published_count: int
    today_paused_count: int
    next_publication_text: str | None
    errors_24h_count: int


class ControlOnlyBotStatusService:
    """Fallback status service used by unit-level bot construction."""

    def __init__(self, control_service: PublicationControlService) -> None:
        self._control_service = control_service

    async def build_status_text(self, *, now: datetime | None = None) -> str:
        return build_status_text(
            is_paused=await self._control_service.get_is_paused(),
            active_chats_count=0,
            active_ads_count=0,
            today_slots_count=0,
            today_scheduled_count=0,
            today_published_count=0,
            today_paused_count=0,
            next_publication_text=None,
            errors_24h_count=0,
        )


class DatabaseBotStatusService:
    """Build a live /status report from the runtime database."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        control_service: PublicationControlService,
        timezone_name: str,
    ) -> None:
        self._session_factory = session_factory
        self._control_service = control_service
        self._timezone_name = timezone_name

    async def get_snapshot(self, *, now: datetime | None = None) -> BotStatusSnapshot:
        report_now = _as_utc(now or datetime.now(UTC))
        timezone = _load_timezone(self._timezone_name)
        start_utc, end_utc = _today_bounds_utc_naive(report_now, timezone)
        now_utc_naive = report_now.replace(tzinfo=None)
        day_ago_utc_naive = (report_now - timedelta(hours=24)).replace(tzinfo=None)

        async with self._session_factory() as session:
            active_chats_count = int(
                await session.scalar(
                    select(func.count(Chat.id)).where(Chat.is_active.is_(True))
                )
                or 0
            )
            active_ads_count = int(
                await session.scalar(
                    select(func.count(Ad.id)).where(
                        Ad.is_active.is_(True),
                        Ad.is_archived.is_(False),
                    )
                )
                or 0
            )
            today_slots_count = await _count_today_slots(
                session,
                start_utc=start_utc,
                end_utc=end_utc,
            )
            today_scheduled_count = await _count_today_slots(
                session,
                start_utc=start_utc,
                end_utc=end_utc,
                status="scheduled",
            )
            today_published_count = await _count_today_slots(
                session,
                start_utc=start_utc,
                end_utc=end_utc,
                status="published",
            )
            today_paused_count = await _count_today_slots(
                session,
                start_utc=start_utc,
                end_utc=end_utc,
                status="paused",
            )
            errors_24h_count = int(
                await session.scalar(
                    select(func.count(PublicationLog.id)).where(
                        PublicationLog.status == "error",
                        PublicationLog.published_at >= day_ago_utc_naive,
                    )
                )
                or 0
            )
            next_publication = await session.scalar(
                select(ScheduleEntry)
                .options(selectinload(ScheduleEntry.ad), selectinload(ScheduleEntry.chat))
                .where(
                    ScheduleEntry.status == "scheduled",
                    ScheduleEntry.scheduled_at >= now_utc_naive,
                )
                .order_by(ScheduleEntry.scheduled_at.asc(), ScheduleEntry.id.asc())
                .limit(1)
            )

        return BotStatusSnapshot(
            is_paused=await self._control_service.get_is_paused(),
            active_chats_count=active_chats_count,
            active_ads_count=active_ads_count,
            today_slots_count=today_slots_count,
            today_scheduled_count=today_scheduled_count,
            today_published_count=today_published_count,
            today_paused_count=today_paused_count,
            next_publication_text=_format_next_publication(
                next_publication,
                timezone=timezone,
                timezone_name=self._timezone_name,
            ),
            errors_24h_count=errors_24h_count,
        )

    async def build_status_text(self, *, now: datetime | None = None) -> str:
        snapshot = await self.get_snapshot(now=now)
        return build_status_text(
            is_paused=snapshot.is_paused,
            active_chats_count=snapshot.active_chats_count,
            active_ads_count=snapshot.active_ads_count,
            today_slots_count=snapshot.today_slots_count,
            today_scheduled_count=snapshot.today_scheduled_count,
            today_published_count=snapshot.today_published_count,
            today_paused_count=snapshot.today_paused_count,
            next_publication_text=snapshot.next_publication_text,
            errors_24h_count=snapshot.errors_24h_count,
        )


async def _count_today_slots(
    session: AsyncSession,
    *,
    start_utc: datetime,
    end_utc: datetime,
    status: str | None = None,
) -> int:
    statement = select(func.count(ScheduleEntry.id)).where(
        ScheduleEntry.scheduled_at >= start_utc,
        ScheduleEntry.scheduled_at < end_utc,
    )
    if status is not None:
        statement = statement.where(ScheduleEntry.status == status)
    return int(await session.scalar(statement) or 0)


def _format_next_publication(
    entry: ScheduleEntry | None,
    *,
    timezone: ZoneInfo,
    timezone_name: str,
) -> str | None:
    if entry is None:
        return None
    scheduled_at = _as_utc(entry.scheduled_at).astimezone(timezone)
    ad_title = entry.ad.title or _shorten(entry.ad.text)
    chat_title = entry.chat.title
    return f"{scheduled_at:%d.%m.%Y %H:%M} ({timezone_name}) — {ad_title} -> {chat_title}"


def _shorten(value: str, limit: int = 32) -> str:
    cleaned = " ".join(value.split())
    if len(cleaned) <= limit:
        return cleaned
    return f"{cleaned[: limit - 1]}..."


def _today_bounds_utc_naive(now_utc: datetime, timezone: ZoneInfo) -> tuple[datetime, datetime]:
    local_now = now_utc.astimezone(timezone)
    local_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    local_end = local_start + timedelta(days=1)
    return (
        local_start.astimezone(UTC).replace(tzinfo=None),
        local_end.astimezone(UTC).replace(tzinfo=None),
    )


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _load_timezone(timezone_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")
