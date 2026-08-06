from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


@pytest.mark.asyncio
async def test_chat_repository_crud_and_status_toggle() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["build_session_factory", "init_models"])
    repository_module = __import__("telegram_ads.storage.repositories.chat", fromlist=["ChatRepository"])

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        repository = repository_module.ChatRepository(session)

        created = await repository.create(
            title="Mersin Chat",
            username="mersin_chat",
            invite_link=None,
            telegram_chat_id=-100111,
        )
        await session.commit()

        assert created.title == "Mersin Chat"
        assert created.is_active is True

        updated = await repository.update(
            chat_id=created.id,
            title="Updated Mersin Chat",
            username=None,
            invite_link="https://t.me/updated_chat",
            telegram_chat_id=-100222,
        )
        await session.commit()

        assert updated is not None
        assert updated.title == "Updated Mersin Chat"
        assert updated.invite_link == "https://t.me/updated_chat"

        disabled = await repository.set_active(chat_id=created.id, is_active=False)
        await session.commit()
        assert disabled is not None
        assert disabled.is_active is False

        enabled = await repository.set_active(chat_id=created.id, is_active=True)
        await session.commit()
        assert enabled is not None
        assert enabled.is_active is True

        fetched = await repository.get_by_id(created.id)
        assert fetched is not None
        assert fetched.username is None
        assert fetched.telegram_chat_id == -100222

        deleted = await repository.delete(created.id)
        await session.commit()
        assert deleted is True
        assert await repository.get_by_id(created.id) is None
    await engine.dispose()


@pytest.mark.asyncio
async def test_chat_repository_upserts_telegram_discovery_without_duplicates() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    repository_module = __import__(
        "telegram_ads.storage.repositories.chat",
        fromlist=["ChatRepository"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        repository = repository_module.ChatRepository(session)
        created = await repository.upsert_from_telegram(
            telegram_chat_id=-1001234567890,
            title="Old title",
            username="example_channel",
            invite_link="https://t.me/example_channel",
            is_active=True,
        )
        refreshed = await repository.upsert_from_telegram(
            telegram_chat_id=-1001234567890,
            title="Example Community",
            username="example_channel",
            invite_link="https://t.me/example_channel",
            is_active=False,
        )
        await session.commit()

        rows = await repository.list_all()
        assert refreshed.id == created.id
        assert len(rows) == 1
        assert rows[0].title == "Example Community"
        assert rows[0].is_active is False

    await engine.dispose()


@pytest.mark.asyncio
async def test_chat_repository_returns_publication_stats() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog"],
    )
    repository_module = __import__("telegram_ads.storage.repositories.chat", fromlist=["ChatRepository"])

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        chat = models_module.Chat(title="Stats Chat", telegram_chat_id=-100222)
        advertiser = models_module.Advertiser(name="Stats Advertiser")
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Stats Ad",
            media_type="text",
            is_active=True,
            is_archived=False,
        )
        chat.ads.append(ad)
        older_log = models_module.PublicationLog(
            ad=ad,
            advertiser=advertiser,
            chat=chat,
            telegram_message_id=1,
            status="published",
            pin_status="not_pinned",
            published_at=datetime.now(timezone.utc) - timedelta(days=1),
        )
        newer_log = models_module.PublicationLog(
            ad=ad,
            advertiser=advertiser,
            chat=chat,
            telegram_message_id=2,
            status="published",
            pin_status="pinned",
            published_at=datetime.now(timezone.utc),
        )
        session.add_all([chat, advertiser, ad, older_log, newer_log])
        await session.commit()

    async with session_factory() as session:
        repository = repository_module.ChatRepository(session)
        stats = await repository.get_stats_by_chat_id(1)

        assert stats is not None
        assert stats.published_messages_count == 2
        assert stats.last_publication_at is not None
    await engine.dispose()


@pytest.mark.asyncio
async def test_chat_repository_lists_all_and_active_chats() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    repository_module = __import__("telegram_ads.storage.repositories.chat", fromlist=["ChatRepository"])

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        repository = repository_module.ChatRepository(session)
        await repository.create(
            title="Active Chat One",
            username="active_one",
            invite_link=None,
            telegram_chat_id=-100301,
        )
        second = await repository.create(
            title="Inactive Chat",
            username="inactive_chat",
            invite_link=None,
            telegram_chat_id=-100302,
        )
        await repository.set_active(chat_id=second.id, is_active=False)
        await repository.create(
            title="Active Chat Two",
            username="active_two",
            invite_link=None,
            telegram_chat_id=-100303,
        )
        await session.commit()

    async with session_factory() as session:
        repository = repository_module.ChatRepository(session)
        all_chats = await repository.list_all()
        active_chats = await repository.list_active()

        assert [chat.title for chat in all_chats] == [
            "Active Chat One",
            "Active Chat Two",
            "Inactive Chat",
        ]
        assert [chat.title for chat in active_chats] == [
            "Active Chat One",
            "Active Chat Two",
        ]
    await engine.dispose()
