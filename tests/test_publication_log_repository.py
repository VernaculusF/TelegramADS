from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


@pytest.mark.asyncio
async def test_publication_log_repository_records_success_error_and_deletion() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat"],
    )
    repository_module = __import__(
        "telegram_ads.storage.repositories.publication_log",
        fromlist=["PublicationLogRepository"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    published_at = datetime(2026, 7, 4, 13, 0, tzinfo=timezone.utc)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Log Advertiser")
        chat = models_module.Chat(title="Log Chat", telegram_chat_id=-100801)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Log Ad",
            media_type="text",
            is_active=True,
            is_archived=False,
        )
        ad.chats.append(chat)
        session.add_all([advertiser, chat, ad])
        await session.commit()

    async with session_factory() as session:
        repository = repository_module.PublicationLogRepository(session)
        success_log = await repository.record_success(
            ad_id=1,
            advertiser_id=1,
            chat_id=1,
            telegram_message_id=9001,
            pin_status="not_pinned",
            published_at=published_at,
        )
        error_log = await repository.record_error(
            ad_id=1,
            advertiser_id=1,
            chat_id=1,
            error_message="telegram timeout",
            published_at=published_at,
        )
        await session.commit()

        assert success_log.status == "published"
        assert success_log.telegram_message_id == 9001
        assert error_log.status == "error"
        assert error_log.error_message == "telegram timeout"

        deleted = await repository.mark_deleted(success_log.id, deleted_at=published_at)
        await session.commit()

        assert deleted is not None
        assert deleted.status == "deleted"
        assert deleted.deleted_at == published_at
    await engine.dispose()


@pytest.mark.asyncio
async def test_publication_log_repository_returns_summary_counts() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat"],
    )
    repository_module = __import__(
        "telegram_ads.storage.repositories.publication_log",
        fromlist=["PublicationLogRepository"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Summary Advertiser")
        chat = models_module.Chat(title="Summary Chat", telegram_chat_id=-100802)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Summary Ad",
            media_type="text",
            is_active=True,
            is_archived=False,
        )
        ad.chats.append(chat)
        session.add_all([advertiser, chat, ad])
        await session.commit()

    async with session_factory() as session:
        repository = repository_module.PublicationLogRepository(session)
        await repository.record_success(
            ad_id=1,
            advertiser_id=1,
            chat_id=1,
            telegram_message_id=1,
            pin_status="pinned",
        )
        await repository.record_success(
            ad_id=1,
            advertiser_id=1,
            chat_id=1,
            telegram_message_id=2,
            pin_status="not_pinned",
        )
        await repository.record_error(
            ad_id=1,
            advertiser_id=1,
            chat_id=1,
            error_message="failed",
        )
        await session.commit()

        summary = await repository.get_summary()

        assert summary.total == 3
        assert summary.published == 2
        assert summary.errors == 1
    await engine.dispose()


@pytest.mark.asyncio
async def test_publication_log_repository_returns_grouped_statistics() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog"],
    )
    repository_module = __import__(
        "telegram_ads.storage.repositories.publication_log",
        fromlist=["PublicationLogRepository"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    try:
        async with session_factory() as session:
            advertiser = models_module.Advertiser(name="Grouped Advertiser")
            chat = models_module.Chat(title="Grouped Chat", telegram_chat_id=-100803)
            ad = models_module.Ad(
                advertiser=advertiser,
                text="Grouped Ad",
                media_type="text",
                is_active=True,
                is_archived=False,
            )
            ad.chats.append(chat)
            session.add_all([advertiser, chat, ad])
            await session.flush()
            session.add_all(
                [
                    models_module.PublicationLog(
                        ad=ad,
                        advertiser=advertiser,
                        chat=chat,
                        telegram_message_id=1001,
                        status="published",
                        pin_status="not_pinned",
                    ),
                    models_module.PublicationLog(
                        ad=ad,
                        advertiser=advertiser,
                        chat=chat,
                        telegram_message_id=None,
                        status="error",
                        pin_status="not_pinned",
                        error_message="failed",
                    ),
                    models_module.PublicationLog(
                        ad=ad,
                        advertiser=advertiser,
                        chat=chat,
                        telegram_message_id=1002,
                        status="deleted",
                        pin_status="unpinned",
                    ),
                ]
            )
            await session.commit()

        async with session_factory() as session:
            repository = repository_module.PublicationLogRepository(session)

            by_advertiser = await repository.get_stats_by_advertiser()
            by_chat = await repository.get_stats_by_chat()
            by_ad = await repository.get_stats_by_ad()

        assert [(row.name, row.total, row.published, row.errors, row.deleted) for row in by_advertiser] == [
            ("Grouped Advertiser", 3, 1, 1, 1)
        ]
        assert [(row.name, row.total, row.published, row.errors, row.deleted) for row in by_chat] == [
            ("Grouped Chat", 3, 1, 1, 1)
        ]
        assert [(row.name, row.total, row.published, row.errors, row.deleted) for row in by_ad] == [
            ("Grouped Ad", 3, 1, 1, 1)
        ]
    finally:
        await engine.dispose()
