from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


class RecordingGateway:
    def __init__(self) -> None:
        self.sent_texts: list[tuple[int, dict]] = []
        self.sent_locations: list[tuple[int, dict]] = []
        self.pinned_messages: list[tuple[int, int]] = []
        self.unpinned_messages: list[tuple[int, int]] = []

    async def send_text(self, chat_id: int, payload: dict) -> int:
        self.sent_texts.append((chat_id, payload))
        return 9101

    async def send_album(self, chat_id: int, payload: dict) -> int:
        raise AssertionError("album was not expected")

    async def send_media(self, chat_id: int, payload: dict) -> int:
        raise AssertionError("media was not expected")

    async def send_location(self, chat_id: int, payload: dict) -> int:
        self.sent_locations.append((chat_id, payload))
        return 9102

    async def pin_message(self, chat_id: int, message_id: int) -> bool:
        self.pinned_messages.append((chat_id, message_id))
        return True

    async def unpin_message(self, chat_id: int, message_id: int) -> bool:
        self.unpinned_messages.append((chat_id, message_id))
        return True

    async def get_pin_state(self, chat_id: int) -> dict:
        return {"bot_pinned_message_id": None, "foreign_pin_exists": False}


class FailingGateway(RecordingGateway):
    async def send_text(self, chat_id: int, payload: dict) -> int:
        raise RuntimeError("telegram rejected message")


class ForeignPinnedGateway(RecordingGateway):
    async def get_pin_state(self, chat_id: int) -> dict:
        return {"bot_pinned_message_id": 7001, "foreign_pin_exists": True}


@pytest.mark.asyncio
async def test_publication_service_sends_ad_and_records_success() -> None:
    service_module = __import__(
        "telegram_ads.core.publication_service",
        fromlist=["PublicationService"],
    )
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Publish Advertiser")
        chat = models_module.Chat(title="Publish Chat", telegram_chat_id=-100901)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Publish me",
            media_type="text",
            is_active=True,
            is_archived=False,
        )
        ad.chats.append(chat)
        session.add_all([advertiser, chat, ad])
        await session.commit()

        gateway = RecordingGateway()
        service = service_module.PublicationService(session=session, gateway=gateway)

        result = await service.publish_ad_to_chat(ad_id=ad.id, chat_id=chat.id)
        await session.commit()

        logs = list((await session.scalars(select(models_module.PublicationLog))).all())

        assert result.success is True
        assert result.telegram_message_ids == [9101]
        assert gateway.sent_texts == [
            (-100901, {"type": "text", "text": "Publish me", "parse_mode": "HTML"})
        ]
        assert len(logs) == 1
        assert logs[0].status == "published"
        assert logs[0].telegram_message_id == 9101
        assert logs[0].pin_status == "not_pinned"
        assert gateway.pinned_messages == []
    await engine.dispose()


@pytest.mark.asyncio
async def test_publication_service_records_all_message_ids_for_composite_publication() -> None:
    service_module = __import__(
        "telegram_ads.core.publication_service",
        fromlist=["PublicationService"],
    )
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Composite Advertiser")
        chat = models_module.Chat(title="Composite Chat", telegram_chat_id=-100902)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="<b>Composite ad</b>",
            media_type="text",
            location_type="telegram_location",
            location_value="36.8121,34.6415",
            is_active=True,
            is_archived=False,
        )
        ad.chats.append(chat)
        session.add_all([advertiser, chat, ad])
        await session.commit()

        gateway = RecordingGateway()
        service = service_module.PublicationService(session=session, gateway=gateway)

        result = await service.publish_ad_to_chat(
            ad_id=ad.id,
            chat_id=chat.id,
            pin=True,
            pin_duration_days=1,
        )
        await session.commit()

        log = (await session.scalars(select(models_module.PublicationLog))).one()

        assert result.success is True
        assert result.telegram_message_ids == [9101, 9102]
        assert log.telegram_message_id == 9101
        assert log.telegram_message_ids == "[9101, 9102]"
    await engine.dispose()


@pytest.mark.asyncio
async def test_publication_service_pins_published_message_when_ad_requires_pin() -> None:
    service_module = __import__(
        "telegram_ads.core.publication_service",
        fromlist=["PublicationService"],
    )
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Pinned Advertiser")
        chat = models_module.Chat(title="Pinned Chat", telegram_chat_id=-100903)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Pin me",
            media_type="text",
            is_active=True,
            is_archived=False,
            pin_enabled=True,
            pin_duration_minutes=60,
        )
        ad.chats.append(chat)
        session.add_all([advertiser, chat, ad])
        await session.commit()

        gateway = RecordingGateway()
        service = service_module.PublicationService(session=session, gateway=gateway)

        result = await service.publish_ad_to_chat(
            ad_id=ad.id,
            chat_id=chat.id,
            pin=True,
            pin_duration_days=1,
        )
        await session.commit()

        logs = list((await session.scalars(select(models_module.PublicationLog))).all())

        assert result.success is True
        assert result.telegram_message_ids == [9101]
        assert gateway.pinned_messages == [(-100903, 9101)]
        assert len(logs) == 1
        assert logs[0].status == "published"
        assert logs[0].telegram_message_id == 9101
        assert logs[0].pin_status == "pinned"
        assert logs[0].pin_expires_at is not None
    await engine.dispose()


@pytest.mark.asyncio
async def test_publication_service_does_not_pin_selected_advertiser_material_without_pin_plan() -> None:
    service_module = __import__(
        "telegram_ads.core.publication_service",
        fromlist=["PublicationService"],
    )
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Weekly Pin Advertiser")
        chat = models_module.Chat(title="Weekly Pin Chat", telegram_chat_id=-100905)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Weekly pinned material",
            media_type="text",
            is_active=True,
            is_archived=False,
        )
        ad.chats.append(chat)
        session.add_all([advertiser, chat, ad])
        await session.flush()
        advertiser.pin_ad_id = ad.id
        await session.commit()

        gateway = RecordingGateway()
        service = service_module.PublicationService(session=session, gateway=gateway)

        result = await service.publish_ad_to_chat(ad_id=ad.id, chat_id=chat.id)
        await session.commit()

        logs = list(
            (await session.scalars(select(models_module.PublicationLog).order_by(models_module.PublicationLog.id))).all()
        )

        assert result.success is True
        assert gateway.pinned_messages == []
        assert [log.pin_status for log in logs] == ["not_pinned"]
    await engine.dispose()


@pytest.mark.asyncio
async def test_publication_service_pins_over_foreign_pin() -> None:
    service_module = __import__(
        "telegram_ads.core.publication_service",
        fromlist=["PublicationService"],
    )
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Foreign Pin Advertiser")
        chat = models_module.Chat(title="Foreign Pin Chat", telegram_chat_id=-100904)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Do not steal pin",
            media_type="text",
            is_active=True,
            is_archived=False,
            pin_enabled=True,
            pin_duration_minutes=60,
        )
        ad.chats.append(chat)
        session.add_all([advertiser, chat, ad])
        await session.commit()

        gateway = ForeignPinnedGateway()
        service = service_module.PublicationService(session=session, gateway=gateway)

        result = await service.publish_ad_to_chat(
            ad_id=ad.id,
            chat_id=chat.id,
            pin=True,
            pin_until_next=True,
        )
        await session.commit()

        logs = list((await session.scalars(select(models_module.PublicationLog))).all())

        assert result.success is True
        assert result.telegram_message_ids == [9101]
        assert gateway.pinned_messages == [(-100904, 9101)]
        assert gateway.unpinned_messages == []
        assert len(logs) == 1
        assert logs[0].status == "published"
        assert logs[0].pin_status == "pinned"
        assert logs[0].pin_expires_at is None
    await engine.dispose()


@pytest.mark.asyncio
async def test_publication_service_records_error_when_gateway_fails() -> None:
    service_module = __import__(
        "telegram_ads.core.publication_service",
        fromlist=["PublicationService"],
    )
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Error Advertiser")
        chat = models_module.Chat(title="Error Chat", telegram_chat_id=-100902)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Fail me",
            media_type="text",
            is_active=True,
            is_archived=False,
        )
        ad.chats.append(chat)
        session.add_all([advertiser, chat, ad])
        await session.commit()

        service = service_module.PublicationService(session=session, gateway=FailingGateway())

        result = await service.publish_ad_to_chat(ad_id=ad.id, chat_id=chat.id)
        await session.commit()

        logs = list((await session.scalars(select(models_module.PublicationLog))).all())

        assert result.success is False
        assert result.telegram_message_ids == []
        assert result.error_message == "telegram rejected message"
        assert len(logs) == 1
        assert logs[0].status == "error"
        assert logs[0].telegram_message_id is None
        assert logs[0].error_message == "telegram rejected message"
    await engine.dispose()
