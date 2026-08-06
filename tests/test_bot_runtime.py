from __future__ import annotations

import importlib
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from telegram_ads.config.settings import Settings


class FakeTelegramBot:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    async def unpin_chat_message(self, **kwargs) -> bool:
        self.calls.append(("unpin_chat_message", kwargs))
        return True

    async def send_message(self, **kwargs):
        self.calls.append(("send_message", kwargs))
        return type("FakeMessage", (), {"message_id": 9902})()

    async def pin_chat_message(self, **kwargs) -> bool:
        self.calls.append(("pin_chat_message", kwargs))
        return True


def test_bot_runtime_wires_gateway_session_factory_and_test_publish_service() -> None:
    runtime_module = importlib.import_module("telegram_ads.bot.runtime")
    settings = Settings(
        bot_token="123456:test-token",
        database_url="sqlite+aiosqlite:///:memory:",
        app_debug=False,
    )
    telegram_bot = FakeTelegramBot()

    runtime = runtime_module.build_bot_runtime(settings=settings, telegram_bot=telegram_bot)

    assert runtime.bot is telegram_bot
    assert runtime.gateway._bot is telegram_bot
    assert runtime.session_factory is not None
    assert runtime.test_publication_service is not None
    assert runtime.delayed_unpin_runner is not None
    assert runtime.schedule_runner is not None
    assert runtime.chat_discovery_service is not None
    assert runtime.delayed_unpin_runner.interval_seconds == settings.scheduler_poll_seconds
    assert runtime.schedule_runner.interval_seconds == settings.scheduler_poll_seconds
    assert (
        getattr(runtime.application.router, "test_publication_service")
        is runtime.test_publication_service
    )
    assert (
        getattr(runtime.application.router, "chat_discovery_service")
        is runtime.chat_discovery_service
    )


@pytest.mark.asyncio
async def test_bot_runtime_delayed_unpin_runner_processes_expired_pins() -> None:
    runtime_module = importlib.import_module("telegram_ads.bot.runtime")
    database_module = importlib.import_module("telegram_ads.storage.database")
    models_module = importlib.import_module("telegram_ads.storage.models")
    settings = Settings(
        bot_token="123456:test-token",
        database_url="sqlite+aiosqlite:///:memory:",
        app_debug=False,
    )
    telegram_bot = FakeTelegramBot()
    runtime = runtime_module.build_bot_runtime(settings=settings, telegram_bot=telegram_bot)
    now = datetime(2026, 7, 4, 12, 0, tzinfo=timezone.utc)

    await database_module.init_models(runtime.engine)
    async with runtime.session_factory() as session:
        advertiser = models_module.Advertiser(name="Runtime Advertiser")
        chat = models_module.Chat(title="Runtime Chat", telegram_chat_id=-100990)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Pinned runtime ad",
            media_type="text",
            is_active=True,
            is_archived=False,
            pin_enabled=True,
            pin_duration_minutes=30,
        )
        log = models_module.PublicationLog(
            ad=ad,
            advertiser=advertiser,
            chat=chat,
            telegram_message_id=9901,
            status="published",
            pin_status="pinned",
            published_at=now - timedelta(hours=1),
            pin_expires_at=now - timedelta(minutes=1),
        )
        session.add_all([advertiser, chat, ad, log])
        await session.commit()

    result = await runtime.delayed_unpin_runner.run_once(now=now)

    async with runtime.session_factory() as session:
        logs = list((await session.scalars(select(models_module.PublicationLog))).all())

    assert result.processed == 1
    assert result.unpinned == 1
    assert telegram_bot.calls == [
        ("unpin_chat_message", {"chat_id": -100990, "message_id": 9901})
    ]
    assert logs[0].pin_status == "unpinned"
    assert logs[0].pin_unpinned_at == now.replace(tzinfo=None)
    await runtime.engine.dispose()


@pytest.mark.asyncio
async def test_bot_runtime_from_settings_prefers_panel_bot_token_override(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    runtime_module = importlib.import_module("telegram_ads.bot.runtime")
    database_module = importlib.import_module("telegram_ads.storage.database")
    models_module = importlib.import_module("telegram_ads.storage.models")
    database_path = tmp_path / "runtime-token.db"
    settings = Settings(
        bot_token="123456:env-token",
        database_url=f"sqlite+aiosqlite:///{database_path.as_posix()}",
        app_debug=False,
    )
    engine = database_module.build_engine_from_settings(settings)
    await database_module.init_models(engine)

    async with database_module.build_session_factory(engine)() as session:
        session.add(
            models_module.SystemSetting(
                key="bot_token_override",
                value="987654:panel-token",
                description="Telegram BotFather token.",
            )
        )
        await session.commit()
    await engine.dispose()

    captured: dict[str, str] = {}

    def fake_build_aiogram_bot(current_settings: Settings) -> FakeTelegramBot:
        captured["bot_token"] = current_settings.bot_token
        return FakeTelegramBot()

    monkeypatch.setattr(runtime_module, "_build_aiogram_bot", fake_build_aiogram_bot)

    runtime = await runtime_module.build_bot_runtime_from_settings(settings=settings)

    assert captured["bot_token"] == "987654:panel-token"
    assert runtime.settings.bot_token == "987654:panel-token"
    await runtime.engine.dispose()


@pytest.mark.asyncio
async def test_bot_runtime_schedule_runner_processes_due_entries() -> None:
    runtime_module = importlib.import_module("telegram_ads.bot.runtime")
    database_module = importlib.import_module("telegram_ads.storage.database")
    models_module = importlib.import_module("telegram_ads.storage.models")
    settings = Settings(
        bot_token="123456:test-token",
        database_url="sqlite+aiosqlite:///:memory:",
        app_debug=False,
    )
    telegram_bot = FakeTelegramBot()
    runtime = runtime_module.build_bot_runtime(settings=settings, telegram_bot=telegram_bot)
    now = datetime(2026, 7, 4, 12, 0, tzinfo=timezone.utc)

    await database_module.init_models(runtime.engine)
    async with runtime.session_factory() as session:
        advertiser = models_module.Advertiser(name="Runtime Schedule Advertiser")
        chat = models_module.Chat(title="Runtime Schedule Chat", telegram_chat_id=-100991)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Runtime scheduled ad",
            media_type="text",
            is_active=True,
            is_archived=False,
            pin_enabled=False,
        )
        ad.chats.append(chat)
        session.add_all([advertiser, chat, ad])
        await session.flush()
        session.add(
            models_module.ScheduleEntry(
                ad_id=ad.id,
                chat_id=chat.id,
                scheduled_at=now - timedelta(minutes=1),
                status="scheduled",
            )
        )
        await session.commit()

    result = await runtime.schedule_runner.run_once(now=now)

    async with runtime.session_factory() as session:
        entries = list((await session.scalars(select(models_module.ScheduleEntry))).all())
        logs = list((await session.scalars(select(models_module.PublicationLog))).all())

    assert result.processed == 1
    assert result.published == 1
    assert telegram_bot.calls == [
        (
            "send_message",
            {"chat_id": -100991, "text": "Runtime scheduled ad", "parse_mode": "HTML"},
        )
    ]
    assert entries[0].status == "published"
    assert logs[0].telegram_message_id == 9902
    await runtime.engine.dispose()


@pytest.mark.asyncio
async def test_bot_runtime_schedule_runner_uses_database_runtime_limits() -> None:
    runtime_module = importlib.import_module("telegram_ads.bot.runtime")
    database_module = importlib.import_module("telegram_ads.storage.database")
    models_module = importlib.import_module("telegram_ads.storage.models")
    settings = Settings(
        bot_token="123456:test-token",
        database_url="sqlite+aiosqlite:///:memory:",
        app_debug=False,
    )
    telegram_bot = FakeTelegramBot()
    runtime = runtime_module.build_bot_runtime(settings=settings, telegram_bot=telegram_bot)
    now = datetime(2026, 7, 4, 12, 0, tzinfo=timezone.utc)

    await database_module.init_models(runtime.engine)
    async with runtime.session_factory() as session:
        advertiser = models_module.Advertiser(name="Runtime Limited Advertiser")
        chat = models_module.Chat(title="Runtime Limited Chat", telegram_chat_id=-100992)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Runtime limited ad",
            media_type="text",
            is_active=True,
            is_archived=False,
            pin_enabled=False,
        )
        ad.chats.append(chat)
        session.add_all([advertiser, chat, ad])
        await session.flush()
        session.add_all(
            [
                models_module.SystemSetting(
                    key="minimum_interval_minutes",
                    value="30",
                    description="test interval",
                ),
                models_module.PublicationLog(
                    ad=ad,
                    advertiser=advertiser,
                    chat=chat,
                    telegram_message_id=9903,
                    status="published",
                    pin_status="not_pinned",
                    published_at=now - timedelta(minutes=5),
                ),
                models_module.ScheduleEntry(
                    ad_id=ad.id,
                    chat_id=chat.id,
                    scheduled_at=now - timedelta(minutes=1),
                    status="scheduled",
                ),
            ]
        )
        await session.commit()

    result = await runtime.schedule_runner.run_once(now=now)

    async with runtime.session_factory() as session:
        entries = list((await session.scalars(select(models_module.ScheduleEntry))).all())
        logs = list((await session.scalars(select(models_module.PublicationLog))).all())

    assert result.processed == 1
    assert result.published == 0
    assert result.skipped == 1
    assert telegram_bot.calls == []
    assert entries[0].status == "scheduled"
    assert entries[0].last_error is None
    assert entries[0].scheduled_at == (now + timedelta(minutes=25)).replace(tzinfo=None)
    assert len(logs) == 1
    await runtime.engine.dispose()


@pytest.mark.asyncio
async def test_bot_runtime_schedule_runner_skips_work_when_publications_are_paused() -> None:
    runtime_module = importlib.import_module("telegram_ads.bot.runtime")
    database_module = importlib.import_module("telegram_ads.storage.database")
    models_module = importlib.import_module("telegram_ads.storage.models")
    settings = Settings(
        bot_token="123456:test-token",
        database_url="sqlite+aiosqlite:///:memory:",
        app_debug=False,
    )
    telegram_bot = FakeTelegramBot()
    runtime = runtime_module.build_bot_runtime(settings=settings, telegram_bot=telegram_bot)
    now = datetime(2026, 7, 4, 12, 0, tzinfo=timezone.utc)

    await database_module.init_models(runtime.engine)
    async with runtime.session_factory() as session:
        advertiser = models_module.Advertiser(name="Paused Runtime Advertiser")
        chat = models_module.Chat(title="Paused Runtime Chat", telegram_chat_id=-100993)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Paused runtime ad",
            media_type="text",
            is_active=True,
            is_archived=False,
            pin_enabled=False,
        )
        ad.chats.append(chat)
        session.add_all([advertiser, chat, ad])
        await session.flush()
        session.add_all(
            [
                models_module.SystemSetting(
                    key="publications_paused",
                    value="true",
                    description="pause flag",
                ),
                models_module.ScheduleEntry(
                    ad_id=ad.id,
                    chat_id=chat.id,
                    scheduled_at=now - timedelta(minutes=1),
                    status="scheduled",
                ),
            ]
        )
        await session.commit()

    try:
        result = await runtime.schedule_runner.run_once(now=now)

        async with runtime.session_factory() as session:
            entries = list((await session.scalars(select(models_module.ScheduleEntry))).all())
            logs = list((await session.scalars(select(models_module.PublicationLog))).all())

        assert result.processed == 0
        assert result.published == 0
        assert result.skipped == 0
        assert telegram_bot.calls == []
        assert entries[0].status == "scheduled"
        assert logs == []
    finally:
        await runtime.engine.dispose()


@pytest.mark.asyncio
async def test_bot_runtime_control_service_persists_pause_flag() -> None:
    runtime_module = importlib.import_module("telegram_ads.bot.runtime")
    database_module = importlib.import_module("telegram_ads.storage.database")
    models_module = importlib.import_module("telegram_ads.storage.models")
    handlers_module = importlib.import_module("telegram_ads.bot.handlers.system")
    settings = Settings(
        bot_token="123456:test-token",
        database_url="sqlite+aiosqlite:///:memory:",
        app_debug=False,
    )
    telegram_bot = FakeTelegramBot()
    runtime = runtime_module.build_bot_runtime(settings=settings, telegram_bot=telegram_bot)

    await database_module.init_models(runtime.engine)
    try:
        pause_text = await handlers_module.handle_pause(
            control_service=runtime.application.control_service,
        )
        status_after_pause = await handlers_module.handle_status(
            status_service=runtime.application.status_service,
        )

        async with runtime.session_factory() as session:
            paused_setting = await session.scalar(
                select(models_module.SystemSetting).where(
                    models_module.SystemSetting.key == "publications_paused"
                )
            )

        resume_text = await handlers_module.handle_resume(
            control_service=runtime.application.control_service,
        )
        status_after_resume = await handlers_module.handle_status(
            status_service=runtime.application.status_service,
        )

        async with runtime.session_factory() as session:
            resumed_setting = await session.scalar(
                select(models_module.SystemSetting).where(
                    models_module.SystemSetting.key == "publications_paused"
                )
            )

        assert "приостановлены" in pause_text.lower()
        assert "на паузе" in status_after_pause.lower()
        assert paused_setting is not None
        assert paused_setting.value == "true"
        assert "возобновлены" in resume_text.lower()
        assert "активны" in status_after_resume.lower()
        assert resumed_setting is not None
        assert resumed_setting.value == "false"
    finally:
        await runtime.engine.dispose()


@pytest.mark.asyncio
async def test_bot_runtime_status_service_reports_system_load_from_database() -> None:
    runtime_module = importlib.import_module("telegram_ads.bot.runtime")
    database_module = importlib.import_module("telegram_ads.storage.database")
    models_module = importlib.import_module("telegram_ads.storage.models")
    handlers_module = importlib.import_module("telegram_ads.bot.handlers.system")
    settings = Settings(
        bot_token="123456:test-token",
        database_url="sqlite+aiosqlite:///:memory:",
        app_debug=False,
        app_timezone="Asia/Yekaterinburg",
    )
    telegram_bot = FakeTelegramBot()
    runtime = runtime_module.build_bot_runtime(settings=settings, telegram_bot=telegram_bot)
    now_utc = datetime(2026, 7, 7, 8, 0, tzinfo=timezone.utc)

    await database_module.init_models(runtime.engine)
    try:
        async with runtime.session_factory() as session:
            advertiser = models_module.Advertiser(name="Example Advertiser")
            chat = models_module.Chat(
                title="Test",
                username="test_chat",
                telegram_chat_id=-1009001,
                is_active=True,
            )
            inactive_chat = models_module.Chat(
                title="Inactive",
                telegram_chat_id=-1009002,
                is_active=False,
            )
            ad = models_module.Ad(
                advertiser=advertiser,
                title="Летняя площадка",
                text="Example Advertiser ad",
                media_type="text",
                is_active=True,
                is_archived=False,
            )
            archived_ad = models_module.Ad(
                advertiser=advertiser,
                title="Архив",
                text="Old ad",
                media_type="text",
                is_active=False,
                is_archived=True,
            )
            ad.chats.append(chat)
            session.add_all([advertiser, chat, inactive_chat, ad, archived_ad])
            await session.flush()
            session.add_all(
                [
                    models_module.ScheduleEntry(
                        ad_id=ad.id,
                        chat_id=chat.id,
                        scheduled_at=now_utc.replace(tzinfo=None) + timedelta(minutes=30),
                        status="scheduled",
                    ),
                    models_module.ScheduleEntry(
                        ad_id=ad.id,
                        chat_id=chat.id,
                        scheduled_at=now_utc.replace(tzinfo=None) - timedelta(hours=1),
                        status="published",
                    ),
                    models_module.PublicationLog(
                        ad=ad,
                        advertiser=advertiser,
                        chat=chat,
                        status="error",
                        pin_status="not_pinned",
                        error_message="Telegram error",
                        published_at=now_utc.replace(tzinfo=None) - timedelta(hours=2),
                    ),
                ]
            )
            await session.commit()

        status_text = await handlers_module.handle_status(
            status_service=runtime.application.status_service,
            now=now_utc,
        )

        assert "Публикации: активны" in status_text
        assert "Активные чаты: 1" in status_text
        assert "Активные объявления: 1" in status_text
        assert "Слоты на сегодня: 2" in status_text
        assert "ожидают 1" in status_text
        assert "опубликовано 1" in status_text
        assert "Ближайшая публикация: 07.07.2026 13:30 (Asia/Yekaterinburg)" in status_text
        assert "Летняя площадка -> Test" in status_text
        assert "Ошибки за сутки: 1" in status_text
    finally:
        await runtime.engine.dispose()


def test_bot_runtime_requires_token_when_bot_is_not_injected() -> None:
    runtime_module = importlib.import_module("telegram_ads.bot.runtime")
    settings = Settings(bot_token="", database_url="sqlite+aiosqlite:///:memory:")

    with pytest.raises(ValueError, match="bot token"):
        runtime_module.build_bot_runtime(settings=settings)
