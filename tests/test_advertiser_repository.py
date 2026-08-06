from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


@pytest.mark.asyncio
async def test_advertiser_repository_crud_and_status_toggle() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    repository_module = __import__(
        "telegram_ads.storage.repositories.advertiser",
        fromlist=["AdvertiserRepository"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        repository = repository_module.AdvertiserRepository(session)
        created = await repository.create(
            name="Test Advertiser",
            telegram_username="@test",
            phone="+9000000000",
            email="test@example.com",
            comment="First advertiser",
            advertising_end_date=date(2026, 8, 1),
        )
        await session.commit()

        assert created.name == "Test Advertiser"
        assert created.is_active is True
        assert created.advertising_end_date == date(2026, 8, 1)

        updated = await repository.update(
            advertiser_id=created.id,
            name="Updated Advertiser",
            telegram_username="@updated",
            phone=None,
            email="updated@example.com",
            comment="Updated comment",
            advertising_end_date=date(2026, 8, 15),
        )
        await session.commit()

        assert updated is not None
        assert updated.name == "Updated Advertiser"
        assert updated.phone is None
        assert updated.comment == "Updated comment"
        assert updated.advertising_end_date == date(2026, 8, 15)

        disabled = await repository.set_active(advertiser_id=created.id, is_active=False)
        await session.commit()
        assert disabled is not None
        assert disabled.is_active is False

        enabled = await repository.set_active(advertiser_id=created.id, is_active=True)
        await session.commit()
        assert enabled is not None
        assert enabled.is_active is True

        fetched = await repository.get_by_id(created.id)
        assert fetched is not None
        assert fetched.email == "updated@example.com"
    await engine.dispose()


@pytest.mark.asyncio
async def test_advertiser_repository_returns_stats() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog"],
    )
    repository_module = __import__(
        "telegram_ads.storage.repositories.advertiser",
        fromlist=["AdvertiserRepository"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Stats Advertiser")
        first_chat = models_module.Chat(title="Chat One", telegram_chat_id=-100401)
        second_chat = models_module.Chat(title="Chat Two", telegram_chat_id=-100402)
        first_ad = models_module.Ad(
            advertiser=advertiser,
            text="First Ad",
            media_type="text",
            is_active=True,
            is_archived=False,
        )
        second_ad = models_module.Ad(
            advertiser=advertiser,
            text="Second Ad",
            media_type="text",
            is_active=True,
            is_archived=False,
        )
        first_ad.chats.append(first_chat)
        second_ad.chats.append(second_chat)
        session.add_all(
            [
                advertiser,
                first_chat,
                second_chat,
                first_ad,
                second_ad,
                models_module.PublicationLog(
                    ad=first_ad,
                    advertiser=advertiser,
                    chat=first_chat,
                    telegram_message_id=11,
                    status="published",
                    pin_status="not_pinned",
                    published_at=datetime(2026, 7, 3, 10, 0, tzinfo=timezone.utc),
                ),
                models_module.PublicationLog(
                    ad=second_ad,
                    advertiser=advertiser,
                    chat=second_chat,
                    telegram_message_id=12,
                    status="published",
                    pin_status="pinned",
                    published_at=datetime(2026, 7, 3, 11, 0, tzinfo=timezone.utc),
                ),
            ]
        )
        await session.commit()

    async with session_factory() as session:
        repository = repository_module.AdvertiserRepository(session)
        stats = await repository.get_stats_by_advertiser_id(1)

        assert stats is not None
        assert stats.ads_count == 2
        assert stats.publications_count == 2
        assert stats.chats_count == 2
        assert stats.last_publication_at is not None
    await engine.dispose()


@pytest.mark.asyncio
async def test_advertiser_repository_soft_delete_deactivates_related_ads() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__("telegram_ads.storage.models", fromlist=["Ad", "Advertiser"])
    repository_module = __import__(
        "telegram_ads.storage.repositories.advertiser",
        fromlist=["AdvertiserRepository"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Delete Advertiser", is_active=True)
        active_ad = models_module.Ad(
            advertiser=advertiser,
            text="Active Ad",
            media_type="text",
            is_active=True,
            is_archived=False,
        )
        second_ad = models_module.Ad(
            advertiser=advertiser,
            text="Second Ad",
            media_type="text",
            is_active=True,
            is_archived=False,
        )
        session.add_all([advertiser, active_ad, second_ad])
        await session.commit()

    async with session_factory() as session:
        repository = repository_module.AdvertiserRepository(session)
        deleted = await repository.soft_delete(1)
        await session.commit()

        assert deleted is not None
        assert deleted.is_active is False

        refreshed = await repository.get_by_id(1)
        assert refreshed is not None
        assert all(ad.is_active is False for ad in refreshed.ads)
    await engine.dispose()
