from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


@pytest.mark.asyncio
async def test_storage_models_can_be_created_and_read_with_relationships() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__("telegram_ads.storage.models", fromlist=["Ad", "Advertiser", "Chat"])

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    await database_module.init_models(engine)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Test Advertiser", telegram_username="@test")
        chat = models_module.Chat(title="Test Chat", telegram_chat_id=-1001234567890)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Test ad text",
            media_type="text",
            weekly_limit=3,
            is_active=True,
            is_archived=False,
            pin_enabled=True,
            pin_duration_minutes=120,
        )
        ad.chats.append(chat)

        schedule_entry = models_module.ScheduleEntry(
            ad=ad,
            chat=chat,
            scheduled_at=datetime(2026, 7, 3, 12, 0, tzinfo=timezone.utc),
            recurrence_rule="daily",
            ends_at=datetime(2026, 9, 30, 20, 59, tzinfo=timezone.utc),
            pin_enabled=True,
            status="scheduled",
        )
        publication_log = models_module.PublicationLog(
            ad=ad,
            advertiser=advertiser,
            chat=chat,
            telegram_message_id=42,
            status="published",
            pin_status="pinned",
        )
        system_setting = models_module.SystemSetting(
            key="default_timezone",
            value="UTC",
            description="Default system timezone",
        )

        session.add_all([advertiser, chat, ad, schedule_entry, publication_log, system_setting])
        await session.commit()

    async with session_factory() as session:
        advertiser_result = await session.scalar(
            select(models_module.Advertiser).where(models_module.Advertiser.name == "Test Advertiser")
        )
        chat_result = await session.scalar(
            select(models_module.Chat).where(models_module.Chat.title == "Test Chat")
        )
        ad_result = await session.scalar(select(models_module.Ad).where(models_module.Ad.text == "Test ad text"))
        schedule_result = await session.scalar(select(models_module.ScheduleEntry))
        log_result = await session.scalar(select(models_module.PublicationLog))
        setting_result = await session.scalar(
            select(models_module.SystemSetting).where(models_module.SystemSetting.key == "default_timezone")
        )

        assert advertiser_result is not None
        assert chat_result is not None
        assert ad_result is not None
        assert schedule_result is not None
        assert log_result is not None
        assert setting_result is not None

        assert ad_result.advertiser_id == advertiser_result.id
        assert schedule_result.chat_id == chat_result.id
        assert schedule_result.pin_enabled is True
        assert schedule_result.ends_at is not None
        assert log_result.telegram_message_id == 42
        assert setting_result.value == "UTC"
    await engine.dispose()


@pytest.mark.asyncio
async def test_storage_models_support_status_filters() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__("telegram_ads.storage.models", fromlist=["Ad", "Advertiser", "Chat"])

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    await database_module.init_models(engine)

    async with session_factory() as session:
        active_chat = models_module.Chat(title="Active Chat", telegram_chat_id=-1001, is_active=True)
        inactive_chat = models_module.Chat(title="Inactive Chat", telegram_chat_id=-1002, is_active=False)

        active_advertiser = models_module.Advertiser(name="Active Advertiser", is_active=True)
        inactive_advertiser = models_module.Advertiser(name="Inactive Advertiser", is_active=False)

        active_ad = models_module.Ad(
            advertiser=active_advertiser,
            text="Active Ad",
            media_type="text",
            is_active=True,
            is_archived=False,
        )
        archived_ad = models_module.Ad(
            advertiser=active_advertiser,
            text="Archived Ad",
            media_type="text",
            is_active=False,
            is_archived=True,
        )

        session.add_all(
            [
                active_chat,
                inactive_chat,
                active_advertiser,
                inactive_advertiser,
                active_ad,
                archived_ad,
            ]
        )
        await session.commit()

    async with session_factory() as session:
        active_chats = list(
            (
                await session.scalars(
                    select(models_module.Chat).where(models_module.Chat.is_active.is_(True))
                )
            ).all()
        )
        active_advertisers = list(
            (
                await session.scalars(
                    select(models_module.Advertiser).where(models_module.Advertiser.is_active.is_(True))
                )
            ).all()
        )
        active_ads = list(
            (
                await session.scalars(
                    select(models_module.Ad).where(
                        models_module.Ad.is_active.is_(True),
                        models_module.Ad.is_archived.is_(False),
                    )
                )
            ).all()
        )

        assert [chat.title for chat in active_chats] == ["Active Chat"]
        assert [advertiser.name for advertiser in active_advertisers] == ["Active Advertiser"]
        assert [ad.text for ad in active_ads] == ["Active Ad"]
    await engine.dispose()


@pytest.mark.asyncio
async def test_runtime_migration_preserves_multiple_pinned_ads() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__("telegram_ads.storage.models", fromlist=["Ad", "Advertiser"])

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    await database_module.init_models(engine)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Several pinned ads")
        session.add_all(
            [
                advertiser,
                models_module.Ad(
                    advertiser=advertiser,
                    text="First pinned ad",
                    media_type="text",
                    pin_enabled=True,
                    pin_duration_minutes=60,
                ),
                models_module.Ad(
                    advertiser=advertiser,
                    text="Second pinned ad",
                    media_type="text",
                    pin_enabled=True,
                    pin_duration_minutes=120,
                ),
            ]
        )
        await session.commit()

    await database_module.init_models(engine)

    async with session_factory() as session:
        ads = list((await session.scalars(select(models_module.Ad).order_by(models_module.Ad.id))).all())

    assert [ad.pin_enabled for ad in ads] == [True, True]
    assert [ad.pin_duration_minutes for ad in ads] == [None, None]
    assert [ad.pin_until_next for ad in ads] == [True, True]
    await engine.dispose()
