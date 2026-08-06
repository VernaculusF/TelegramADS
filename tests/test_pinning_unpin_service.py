from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


class RecordingUnpinGateway:
    def __init__(self) -> None:
        self.unpinned_messages: list[tuple[int, int]] = []

    async def unpin_message(self, chat_id: int, message_id: int) -> bool:
        self.unpinned_messages.append((chat_id, message_id))
        return True


@pytest.mark.asyncio
async def test_pinning_unpin_service_unpins_expired_publication_logs() -> None:
    service_module = __import__(
        "telegram_ads.core.pinning_unpin_service",
        fromlist=["PinningUnpinService"],
    )
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    now = datetime(2026, 7, 4, 12, 0, tzinfo=timezone.utc)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Unpin Advertiser")
        chat = models_module.Chat(title="Unpin Chat", telegram_chat_id=-100950)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Pinned Ad",
            media_type="text",
            is_active=True,
            is_archived=False,
            pin_enabled=True,
            pin_duration_minutes=30,
        )
        expired_log = models_module.PublicationLog(
            ad=ad,
            advertiser=advertiser,
            chat=chat,
            telegram_message_id=9501,
            status="published",
            pin_status="pinned",
            published_at=now - timedelta(hours=1),
            pin_expires_at=now - timedelta(minutes=1),
        )
        future_log = models_module.PublicationLog(
            ad=ad,
            advertiser=advertiser,
            chat=chat,
            telegram_message_id=9502,
            status="published",
            pin_status="pinned",
            published_at=now,
            pin_expires_at=now + timedelta(minutes=10),
        )
        session.add_all([advertiser, chat, ad, expired_log, future_log])
        await session.commit()

        gateway = RecordingUnpinGateway()
        service = service_module.PinningUnpinService(session=session, gateway=gateway)

        result = await service.unpin_expired(now=now)
        await session.commit()

        logs = list(
            (
                await session.scalars(
                    select(models_module.PublicationLog).order_by(models_module.PublicationLog.id)
                )
            ).all()
        )

        assert result.processed == 1
        assert result.unpinned == 1
        assert gateway.unpinned_messages == [(-100950, 9501)]
        assert logs[0].pin_status == "unpinned"
        assert logs[0].pin_unpinned_at == now
        assert logs[1].pin_status == "pinned"
        assert logs[1].pin_unpinned_at is None
    await engine.dispose()
