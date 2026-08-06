from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


class FakeRemovalGateway:
    def __init__(
        self,
        failing_message_ids: set[int] | None = None,
        raising_message_ids: set[int] | None = None,
    ) -> None:
        self.failing_message_ids = failing_message_ids or set()
        self.raising_message_ids = raising_message_ids or set()
        self.deleted: list[tuple[int, int]] = []

    async def delete_message(
        self,
        chat_id: int,
        message_id: int,
        *,
        chat_username: str | None = None,
    ) -> bool:
        if message_id in self.raising_message_ids:
            raise RuntimeError("Telegram rejected message deletion")
        if message_id in self.failing_message_ids:
            return False
        self.deleted.append((chat_id, message_id))
        return True


@pytest.mark.asyncio
async def test_message_removal_service_deletes_advertiser_messages_and_marks_logs() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog"],
    )
    service_module = __import__(
        "telegram_ads.core.message_removal",
        fromlist=["MessageRemovalService"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Removal Advertiser")
        chat = models_module.Chat(title="Removal Chat", telegram_chat_id=-100901)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Removal Ad",
            media_type="text",
            is_active=True,
            is_archived=False,
        )
        session.add_all(
            [
                advertiser,
                chat,
                ad,
                models_module.PublicationLog(
                    ad=ad,
                    advertiser=advertiser,
                    chat=chat,
                    telegram_message_id=3001,
                    status="published",
                    pin_status="not_pinned",
                ),
                models_module.PublicationLog(
                    ad=ad,
                    advertiser=advertiser,
                    chat=chat,
                    telegram_message_id=3002,
                    status="published",
                    pin_status="pinned",
                ),
            ]
        )
        await session.commit()

    async with session_factory() as session:
        gateway = FakeRemovalGateway()
        service = service_module.MessageRemovalService(session=session, gateway=gateway)

        result = await service.remove_advertiser_messages(advertiser_id=1)
        await session.commit()

        assert result.deleted_count == 2
        assert result.failed_count == 0
        assert gateway.deleted == [(-100901, 3001), (-100901, 3002)]
    await engine.dispose()


@pytest.mark.asyncio
async def test_message_removal_service_continues_after_gateway_exception() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog"],
    )
    service_module = __import__(
        "telegram_ads.core.message_removal",
        fromlist=["MessageRemovalService"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Exception Advertiser")
        chat = models_module.Chat(title="Exception Chat", telegram_chat_id=-100904)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Exception Ad",
            media_type="text",
            is_active=True,
            is_archived=False,
        )
        session.add_all(
            [
                advertiser,
                chat,
                ad,
                models_module.PublicationLog(
                    ad=ad,
                    advertiser=advertiser,
                    chat=chat,
                    telegram_message_id=6001,
                    status="published",
                    pin_status="not_pinned",
                ),
                models_module.PublicationLog(
                    ad=ad,
                    advertiser=advertiser,
                    chat=chat,
                    telegram_message_id=6002,
                    status="published",
                    pin_status="not_pinned",
                ),
            ]
        )
        await session.commit()

    async with session_factory() as session:
        gateway = FakeRemovalGateway(raising_message_ids={6001})
        service = service_module.MessageRemovalService(session=session, gateway=gateway)

        result = await service.remove_advertiser_messages(advertiser_id=1)
        await session.commit()

        logs = list((await session.scalars(select(models_module.PublicationLog))).all())
        assert result.deleted_count == 1
        assert result.failed_count == 1
        assert result.failed_message_ids == [6001]
        assert gateway.deleted == [(-100904, 6002)]
        assert [log.status for log in logs] == ["published", "deleted"]
    await engine.dispose()


@pytest.mark.asyncio
async def test_message_removal_service_tracks_failed_deletions() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog"],
    )
    service_module = __import__(
        "telegram_ads.core.message_removal",
        fromlist=["MessageRemovalService"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Partial Removal Advertiser")
        chat = models_module.Chat(title="Partial Removal Chat", telegram_chat_id=-100902)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Partial Removal Ad",
            media_type="text",
            is_active=True,
            is_archived=False,
        )
        session.add_all(
            [
                advertiser,
                chat,
                ad,
                models_module.PublicationLog(
                    ad=ad,
                    advertiser=advertiser,
                    chat=chat,
                    telegram_message_id=4001,
                    status="published",
                    pin_status="not_pinned",
                ),
                models_module.PublicationLog(
                    ad=ad,
                    advertiser=advertiser,
                    chat=chat,
                    telegram_message_id=4002,
                    status="published",
                    pin_status="not_pinned",
                ),
            ]
        )
        await session.commit()

    async with session_factory() as session:
        gateway = FakeRemovalGateway(failing_message_ids={4002})
        service = service_module.MessageRemovalService(session=session, gateway=gateway)

        result = await service.remove_advertiser_messages(advertiser_id=1)
        await session.commit()

        assert result.deleted_count == 1
        assert result.failed_count == 1
        assert result.failed_message_ids == [4002]
    await engine.dispose()


@pytest.mark.asyncio
async def test_message_removal_service_deletes_all_message_ids_from_composite_log() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog"],
    )
    service_module = __import__(
        "telegram_ads.core.message_removal",
        fromlist=["MessageRemovalService"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Composite Removal Advertiser")
        chat = models_module.Chat(title="Composite Removal Chat", telegram_chat_id=-100903)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Composite Removal Ad",
            media_type="text",
            is_active=True,
            is_archived=False,
        )
        session.add_all(
            [
                advertiser,
                chat,
                ad,
                models_module.PublicationLog(
                    ad=ad,
                    advertiser=advertiser,
                    chat=chat,
                    telegram_message_id=5001,
                    telegram_message_ids="[5001, 5002]",
                    status="published",
                    pin_status="not_pinned",
                ),
            ]
        )
        await session.commit()

    async with session_factory() as session:
        gateway = FakeRemovalGateway()
        service = service_module.MessageRemovalService(session=session, gateway=gateway)

        result = await service.remove_advertiser_messages(advertiser_id=1)
        await session.commit()

        log = (await session.scalars(select(models_module.PublicationLog))).one()

        assert result.deleted_count == 2
        assert result.failed_count == 0
        assert gateway.deleted == [(-100903, 5001), (-100903, 5002)]
        assert log.status == "deleted"
    await engine.dispose()
