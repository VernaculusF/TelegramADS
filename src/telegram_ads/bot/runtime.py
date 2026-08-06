"""Runtime wiring for the Telegram bot."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from aiogram import Bot
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from telegram_ads.bot.application import BotApplication, build_bot_application
from telegram_ads.bot.services.chat_discovery import DatabaseChatDiscoveryService
from telegram_ads.bot.services.control import (
    DatabasePublicationControlService,
    PUBLICATIONS_PAUSED_KEY,
)
from telegram_ads.bot.services.status import DatabaseBotStatusService
from telegram_ads.bot.telegram_gateway import TelegramGateway
from telegram_ads.config.settings import BOT_TOKEN_OVERRIDE_KEY, Settings
from telegram_ads.core.pinning_unpin_service import PinningUnpinResult, PinningUnpinService
from telegram_ads.core.publication_service import PublicationService, PublicationServiceResult
from telegram_ads.scheduler.execution import ScheduleExecutionResult, ScheduleExecutionService
from telegram_ads.storage.database import build_engine_from_settings, build_session_factory, init_models
from telegram_ads.storage.repositories.system_setting import SystemSettingRepository


class RuntimeTestPublicationService:
    """Open a fresh database session for each manual test publication command."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        gateway: TelegramGateway,
    ) -> None:
        self._session_factory = session_factory
        self._gateway = gateway

    async def publish_ad_to_chat(self, *, ad_id: int, chat_id: int) -> PublicationServiceResult:
        async with self._session_factory() as session:
            service = PublicationService(session=session, gateway=self._gateway)
            result = await service.publish_ad_to_chat(ad_id=ad_id, chat_id=chat_id)
            await session.commit()
            return result


class RuntimeDelayedUnpinRunner:
    """Run delayed pin unpin checks against the runtime database."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        gateway: TelegramGateway,
        interval_seconds: int,
    ) -> None:
        self._session_factory = session_factory
        self._gateway = gateway
        self.interval_seconds = interval_seconds

    async def run_once(self, *, now: datetime | None = None) -> PinningUnpinResult:
        async with self._session_factory() as session:
            service = PinningUnpinService(session=session, gateway=self._gateway)
            result = await service.unpin_expired(now=now or datetime.now(timezone.utc))
            await session.commit()
            return result

    async def run_forever(self, *, stop_event: asyncio.Event | None = None) -> None:
        while stop_event is None or not stop_event.is_set():
            await self.run_once()
            try:
                if stop_event is None:
                    await asyncio.sleep(self.interval_seconds)
                else:
                    await asyncio.wait_for(stop_event.wait(), timeout=self.interval_seconds)
            except TimeoutError:
                continue


class RuntimeScheduleRunner:
    """Run due schedule checks against the runtime database."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        gateway: TelegramGateway,
        interval_seconds: int,
    ) -> None:
        self._session_factory = session_factory
        self._gateway = gateway
        self.interval_seconds = interval_seconds

    async def run_once(self, *, now: datetime | None = None) -> ScheduleExecutionResult:
        async with self._session_factory() as session:
            settings = SystemSettingRepository(session)
            if await _get_bool_setting(settings, PUBLICATIONS_PAUSED_KEY):
                return ScheduleExecutionResult(processed=0, published=0, skipped=0, failed=0)

            service = ScheduleExecutionService(
                session=session,
                gateway=self._gateway,
                minimum_interval_minutes=await _get_int_setting(
                    settings,
                    "minimum_interval_minutes",
                ),
                advertiser_weekly_limit=await _get_int_setting(
                    settings,
                    "advertiser_weekly_limit",
                ),
                max_retry_count=await _get_int_setting(
                    settings,
                    "schedule_max_retry_count",
                    default=3,
                ),
            )
            result = await service.run_due(now=now or datetime.now(timezone.utc))
            await session.commit()
            return result

    async def run_forever(self, *, stop_event: asyncio.Event | None = None) -> None:
        while stop_event is None or not stop_event.is_set():
            await self.run_once()
            try:
                if stop_event is None:
                    await asyncio.sleep(self.interval_seconds)
                else:
                    await asyncio.wait_for(stop_event.wait(), timeout=self.interval_seconds)
            except TimeoutError:
                continue


@dataclass(slots=True)
class BotRuntime:
    """Concrete runtime dependencies for the Telegram bot."""

    settings: Settings
    bot: Any
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    gateway: TelegramGateway
    test_publication_service: RuntimeTestPublicationService
    delayed_unpin_runner: RuntimeDelayedUnpinRunner
    schedule_runner: RuntimeScheduleRunner
    chat_discovery_service: DatabaseChatDiscoveryService
    application: BotApplication


def build_bot_runtime(
    *,
    settings: Settings,
    telegram_bot: Any | None = None,
) -> BotRuntime:
    """Build the real bot runtime without starting network polling."""

    engine = build_engine_from_settings(settings)
    session_factory = build_session_factory(engine)
    return _build_bot_runtime(
        settings=settings,
        engine=engine,
        session_factory=session_factory,
        telegram_bot=telegram_bot,
    )


async def build_bot_runtime_from_settings(
    *,
    settings: Settings,
    telegram_bot: Any | None = None,
    initialize_database: bool = True,
) -> BotRuntime:
    """Build the bot runtime after applying database-backed settings."""

    engine = build_engine_from_settings(settings)
    session_factory = build_session_factory(engine)
    if initialize_database:
        await init_models(engine)
    bot_token = await resolve_bot_token(settings=settings, session_factory=session_factory)
    runtime_settings = settings.model_copy(update={"bot_token": bot_token})
    return _build_bot_runtime(
        settings=runtime_settings,
        engine=engine,
        session_factory=session_factory,
        telegram_bot=telegram_bot,
    )


async def resolve_bot_token(
    *,
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
) -> str:
    """Return panel BotFather token override when it exists, otherwise env token."""

    async with session_factory() as session:
        repository = SystemSettingRepository(session)
        override = await repository.get_value(BOT_TOKEN_OVERRIDE_KEY)
    cleaned_override = (override or "").strip()
    if cleaned_override:
        return cleaned_override
    return settings.bot_token


def _build_bot_runtime(
    *,
    settings: Settings,
    engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
    telegram_bot: Any | None = None,
) -> BotRuntime:
    bot = telegram_bot or _build_aiogram_bot(settings)
    gateway = TelegramGateway(bot)
    test_publication_service = RuntimeTestPublicationService(
        session_factory=session_factory,
        gateway=gateway,
    )
    delayed_unpin_runner = RuntimeDelayedUnpinRunner(
        session_factory=session_factory,
        gateway=gateway,
        interval_seconds=settings.scheduler_poll_seconds,
    )
    schedule_runner = RuntimeScheduleRunner(
        session_factory=session_factory,
        gateway=gateway,
        interval_seconds=settings.scheduler_poll_seconds,
    )
    control_service = DatabasePublicationControlService(session_factory=session_factory)
    status_service = DatabaseBotStatusService(
        session_factory=session_factory,
        control_service=control_service,
        timezone_name=settings.app_timezone,
    )
    chat_discovery_service = DatabaseChatDiscoveryService(session_factory)
    application = build_bot_application(
        control_service=control_service,
        status_service=status_service,
        test_publication_service=test_publication_service,
        chat_discovery_service=chat_discovery_service,
    )

    return BotRuntime(
        settings=settings,
        bot=bot,
        engine=engine,
        session_factory=session_factory,
        gateway=gateway,
        test_publication_service=test_publication_service,
        delayed_unpin_runner=delayed_unpin_runner,
        schedule_runner=schedule_runner,
        chat_discovery_service=chat_discovery_service,
        application=application,
    )


def _build_aiogram_bot(settings: Settings) -> Bot:
    if not settings.bot_token:
        raise ValueError("Telegram bot token is required to build bot runtime.")
    return Bot(token=settings.bot_token)


async def _get_int_setting(
    repository: SystemSettingRepository,
    key: str,
    *,
    default: int = 0,
) -> int:
    value = await repository.get_value(key)
    if value is None:
        return default
    try:
        parsed = int(value)
    except ValueError:
        return default
    return max(parsed, 0)


async def _get_bool_setting(repository: SystemSettingRepository, key: str) -> bool:
    value = await repository.get_value(key)
    if value is None:
        return False
    return value.strip().lower() in {"1", "true", "yes", "on"}
