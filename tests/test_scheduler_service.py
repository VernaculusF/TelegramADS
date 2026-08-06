from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


class FakeScheduleGateway:
    def __init__(self) -> None:
        self.sent_texts: list[tuple[int, str]] = []
        self.pinned: list[tuple[int, int]] = []

    async def send_text(self, chat_id: int, payload: dict[str, object]) -> int:
        self.sent_texts.append((chat_id, str(payload["text"])))
        return 9001

    async def pin_message(self, chat_id: int, message_id: int) -> bool:
        self.pinned.append((chat_id, message_id))
        return True


class FailingScheduleGateway(FakeScheduleGateway):
    async def send_text(self, chat_id: int, payload: dict[str, object]) -> int:
        raise RuntimeError("telegram unavailable")


@pytest.mark.asyncio
async def test_due_slots_for_two_chats_publish_independently_at_the_same_time() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "ScheduleEntry"],
    )
    service_module = __import__(
        "telegram_ads.scheduler.execution",
        fromlist=["ScheduleExecutionService"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    now = datetime(2026, 7, 13, 10, 0, tzinfo=timezone.utc)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Two Chat Advertiser")
        first_chat = models_module.Chat(title="First", telegram_chat_id=-100701)
        second_chat = models_module.Chat(title="Second", telegram_chat_id=-100702)
        ad = models_module.Ad(advertiser=advertiser, text="One material", media_type="text")
        ad.chats.extend([first_chat, second_chat])
        session.add_all([advertiser, first_chat, second_chat, ad])
        await session.flush()
        session.add_all(
            [
                models_module.ScheduleEntry(
                    ad_id=ad.id,
                    chat_id=first_chat.id,
                    scheduled_at=now.replace(tzinfo=None),
                    status="scheduled",
                ),
                models_module.ScheduleEntry(
                    ad_id=ad.id,
                    chat_id=second_chat.id,
                    scheduled_at=now.replace(tzinfo=None),
                    status="scheduled",
                ),
            ]
        )
        await session.commit()

    gateway = FakeScheduleGateway()
    async with session_factory() as session:
        result = await service_module.ScheduleExecutionService(
            session=session,
            gateway=gateway,
            minimum_interval_minutes=90,
        ).run_due(now=now)
        await session.commit()

    assert result.processed == 2
    assert result.published == 2
    assert result.skipped == 0
    assert result.failed == 0
    assert gateway.sent_texts == [(-100701, "One material"), (-100702, "One material")]
    await engine.dispose()


@pytest.mark.asyncio
async def test_advertiser_pin_plan_is_separate_from_regular_ad_plan() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog", "ScheduleEntry"],
    )
    service_module = __import__(
        "telegram_ads.scheduler.execution",
        fromlist=["ScheduleExecutionService"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    now = datetime(2026, 7, 13, 12, 0, tzinfo=timezone.utc)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(
            name="Independent Pin Advertiser",
            pin_duration_days=3,
            pin_unpin_mode="duration",
        )
        chat = models_module.Chat(title="Independent Pin Chat", telegram_chat_id=-100706)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Independent material",
            media_type="text",
            weekly_limit=1,
        )
        ad.chats.append(chat)
        session.add_all([advertiser, chat, ad])
        await session.flush()
        advertiser.pin_ad_id = ad.id
        session.add_all(
            [
                models_module.ScheduleEntry(
                    ad_id=ad.id,
                    chat_id=chat.id,
                    scheduled_at=now - timedelta(minutes=1),
                    recurrence_rule=None,
                    plan_kind="publication",
                    status="scheduled",
                ),
                    models_module.ScheduleEntry(
                        ad_id=ad.id,
                        chat_id=chat.id,
                        scheduled_at=now,
                        recurrence_rule="weekly",
                        pin_enabled=True,
                        plan_kind="advertiser_pin",
                        status="scheduled",
                ),
            ]
        )
        await session.commit()

    gateway = FakeScheduleGateway()
    async with session_factory() as session:
        result = await service_module.ScheduleExecutionService(session=session, gateway=gateway).run_due(now=now)
        await session.commit()
        entries = list((await session.scalars(select(models_module.ScheduleEntry))).all())
        logs = list((await session.scalars(select(models_module.PublicationLog))).all())

    assert result.published == 2
    assert gateway.sent_texts == [(-100706, "Independent material"), (-100706, "Independent material")]
    assert gateway.pinned == [(-100706, 9001)]
    assert {log.pin_status for log in logs} == {"not_pinned", "pinned"}
    pin_log = next(log for log in logs if log.pin_status == "pinned")
    assert pin_log.pin_expires_at is None
    pin_entry = next(entry for entry in entries if entry.plan_kind == "advertiser_pin")
    assert pin_entry.scheduled_at == now.replace(tzinfo=None) + timedelta(days=7)
    await engine.dispose()


@pytest.mark.asyncio
async def test_regular_ad_schedule_pins_every_enabled_ad_publication() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog", "ScheduleEntry"],
    )
    service_module = __import__(
        "telegram_ads.scheduler.execution",
        fromlist=["ScheduleExecutionService"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    now = datetime(2026, 7, 13, 12, 0, tzinfo=timezone.utc)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Multiple Ads Advertiser")
        chat = models_module.Chat(title="Multiple Ads Chat", telegram_chat_id=-100707)
        pinned_ad = models_module.Ad(
            advertiser=advertiser,
            text="Pinned candidate",
            media_type="text",
            weekly_limit=2,
            pin_enabled=True,
            pin_duration_minutes=7 * 24 * 60,
        )
        second_pinned_ad = models_module.Ad(
            advertiser=advertiser,
            text="Ordinary candidate",
            media_type="text",
            weekly_limit=3,
            pin_enabled=True,
        )
        pinned_ad.chats.append(chat)
        second_pinned_ad.chats.append(chat)
        session.add_all([
            advertiser,
            chat,
            pinned_ad,
            second_pinned_ad,
                models_module.ScheduleEntry(
                    ad=pinned_ad,
                    chat=chat,
                    scheduled_at=now,
                    recurrence_rule=None,
                    pin_enabled=True,
                    status="scheduled",
                ),
            models_module.ScheduleEntry(
                ad=second_pinned_ad,
                    chat=chat,
                    scheduled_at=now,
                    recurrence_rule=None,
                    pin_enabled=True,
                    status="scheduled",
            ),
        ])
        await session.commit()

    gateway = FakeScheduleGateway()
    async with session_factory() as session:
        result = await service_module.ScheduleExecutionService(
            session=session,
            gateway=gateway,
        ).run_due(now=now)
        await session.commit()
        logs = list((await session.scalars(select(models_module.PublicationLog))).all())

    assert result.published == 2
    assert gateway.pinned == [(-100707, 9001), (-100707, 9001)]
    assert [log.pin_status for log in logs] == ["pinned", "pinned"]
    await engine.dispose()


@pytest.mark.asyncio
async def test_scheduler_service_selects_best_ad_for_chat_slot() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog"],
    )
    service_module = __import__(
        "telegram_ads.scheduler.service",
        fromlist=["SchedulerService"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    slot_time = datetime(2026, 7, 4, 12, 0, tzinfo=timezone.utc)

    async with session_factory() as session:
        chat = models_module.Chat(title="Main Chat", telegram_chat_id=-100601)
        advertiser_one = models_module.Advertiser(name="Advertiser One")
        advertiser_two = models_module.Advertiser(name="Advertiser Two")
        ad_one = models_module.Ad(
            advertiser=advertiser_one,
            text="Ad One",
            media_type="text",
            weekly_limit=3,
            is_active=True,
            is_archived=False,
        )
        ad_two = models_module.Ad(
            advertiser=advertiser_two,
            text="Ad Two",
            media_type="text",
            weekly_limit=3,
            is_active=True,
            is_archived=False,
        )
        ad_one.chats.append(chat)
        ad_two.chats.append(chat)
        session.add_all(
            [
                chat,
                advertiser_one,
                advertiser_two,
                ad_one,
                ad_two,
                models_module.PublicationLog(
                    ad=ad_one,
                    advertiser=advertiser_one,
                    chat=chat,
                    telegram_message_id=1001,
                    status="published",
                    pin_status="not_pinned",
                    published_at=slot_time - timedelta(hours=1),
                ),
                models_module.PublicationLog(
                    ad=ad_two,
                    advertiser=advertiser_two,
                    chat=chat,
                    telegram_message_id=1002,
                    status="published",
                    pin_status="not_pinned",
                    published_at=slot_time - timedelta(hours=5),
                ),
            ]
        )
        await session.commit()

    async with session_factory() as session:
        service = service_module.SchedulerService(session)
        selected = await service.select_ad_for_chat_slot(
            chat_id=1,
            slot_time=slot_time,
            minimum_interval_minutes=30,
            advertiser_weekly_limit=5,
        )

        assert selected is not None
        assert selected.id == 2
    await engine.dispose()


@pytest.mark.asyncio
async def test_scheduler_service_returns_none_when_no_valid_candidate_exists() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog"],
    )
    service_module = __import__(
        "telegram_ads.scheduler.service",
        fromlist=["SchedulerService"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    slot_time = datetime(2026, 7, 4, 12, 0, tzinfo=timezone.utc)

    async with session_factory() as session:
        chat = models_module.Chat(title="Busy Chat", telegram_chat_id=-100602)
        advertiser = models_module.Advertiser(name="Busy Advertiser")
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Busy Ad",
            media_type="text",
            weekly_limit=1,
            is_active=True,
            is_archived=False,
        )
        ad.chats.append(chat)
        session.add_all(
            [
                chat,
                advertiser,
                ad,
                models_module.PublicationLog(
                    ad=ad,
                    advertiser=advertiser,
                    chat=chat,
                    telegram_message_id=2001,
                    status="published",
                    pin_status="not_pinned",
                    published_at=slot_time - timedelta(minutes=10),
                ),
            ]
        )
        await session.commit()

    async with session_factory() as session:
        service = service_module.SchedulerService(session)
        selected = await service.select_ad_for_chat_slot(
            chat_id=1,
            slot_time=slot_time,
            minimum_interval_minutes=30,
            advertiser_weekly_limit=5,
        )

        assert selected is None
    await engine.dispose()


@pytest.mark.asyncio
async def test_schedule_execution_service_publishes_due_entry_and_moves_recurring_plan() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog", "ScheduleEntry"],
    )
    service_module = __import__(
        "telegram_ads.scheduler.execution",
        fromlist=["ScheduleExecutionService"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    now = datetime(2026, 7, 4, 12, 0, tzinfo=timezone.utc)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Scheduled Advertiser")
        chat = models_module.Chat(title="Scheduled Chat", telegram_chat_id=-100700)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Scheduled text",
            media_type="text",
            pin_enabled=True,
            pin_duration_minutes=15,
        )
        ad.chats.append(chat)
        session.add_all([advertiser, chat, ad])
        await session.flush()
        advertiser.pin_ad_id = ad.id
        session.add(
            models_module.ScheduleEntry(
                ad_id=ad.id,
                chat_id=chat.id,
                scheduled_at=datetime(2026, 7, 4, 11, 55, tzinfo=timezone.utc),
                recurrence_rule="daily",
                pin_enabled=True,
                plan_kind="advertiser_pin",
                status="scheduled",
            )
        )
        await session.commit()

    gateway = FakeScheduleGateway()
    async with session_factory() as session:
        service = service_module.ScheduleExecutionService(session=session, gateway=gateway)
        result = await service.run_due(now=now)
        await session.commit()

    assert result.processed == 1
    assert result.published == 1
    assert result.failed == 0
    assert gateway.sent_texts == [(-100700, "Scheduled text")]
    assert gateway.pinned == [(-100700, 9001)]

    async with session_factory() as session:
        entries = list(
            (
                await session.scalars(
                    select(models_module.ScheduleEntry).order_by(models_module.ScheduleEntry.id)
                )
            ).all()
        )
        logs = list((await session.scalars(select(models_module.PublicationLog))).all())

    assert len(entries) == 1
    assert entries[0].status == "scheduled"
    assert entries[0].scheduled_at == datetime(2026, 7, 5, 11, 55)
    assert entries[0].recurrence_rule == "daily"
    assert len(logs) == 1
    assert logs[0].status == "published"
    assert logs[0].telegram_message_id == 9001
    await engine.dispose()


@pytest.mark.asyncio
async def test_schedule_execution_service_moves_custom_interval_plan() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "ScheduleEntry"],
    )
    service_module = __import__(
        "telegram_ads.scheduler.execution",
        fromlist=["ScheduleExecutionService"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    now = datetime(2026, 7, 4, 12, 0, tzinfo=timezone.utc)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Custom Interval Advertiser")
        chat = models_module.Chat(title="Custom Interval Chat", telegram_chat_id=-100702)
        ad = models_module.Ad(advertiser=advertiser, text="Custom interval text", media_type="text")
        ad.chats.append(chat)
        session.add_all([advertiser, chat, ad])
        await session.flush()
        session.add(
            models_module.ScheduleEntry(
                ad_id=ad.id,
                chat_id=chat.id,
                scheduled_at=datetime(2026, 7, 4, 11, 55, tzinfo=timezone.utc),
                recurrence_rule="interval_days:3",
                status="scheduled",
            )
        )
        await session.commit()

    async with session_factory() as session:
        service = service_module.ScheduleExecutionService(session=session, gateway=FakeScheduleGateway())
        result = await service.run_due(now=now)
        await session.commit()

    assert result.published == 1

    async with session_factory() as session:
        entries = list(
            (
                await session.scalars(
                    select(models_module.ScheduleEntry).order_by(models_module.ScheduleEntry.id)
                )
            ).all()
        )

    assert len(entries) == 1
    assert entries[0].status == "scheduled"
    assert entries[0].recurrence_rule == "interval_days:3"
    assert entries[0].scheduled_at == datetime(2026, 7, 7, 11, 55)
    await engine.dispose()


@pytest.mark.asyncio
async def test_schedule_execution_service_skips_due_entry_when_chat_interval_is_too_short() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog", "ScheduleEntry"],
    )
    service_module = __import__(
        "telegram_ads.scheduler.execution",
        fromlist=["ScheduleExecutionService"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    now = datetime(2026, 7, 4, 12, 0, tzinfo=timezone.utc)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Interval Advertiser")
        chat = models_module.Chat(title="Interval Chat", telegram_chat_id=-100701)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Interval text",
            media_type="text",
            weekly_limit=3,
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
                    telegram_message_id=8001,
                    status="published",
                    pin_status="not_pinned",
                    published_at=now - timedelta(minutes=10),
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

    gateway = FakeScheduleGateway()
    async with session_factory() as session:
        service = service_module.ScheduleExecutionService(
            session=session,
            gateway=gateway,
            minimum_interval_minutes=30,
            advertiser_weekly_limit=5,
        )
        result = await service.run_due(now=now)
        await session.commit()

    async with session_factory() as session:
        entries = list((await session.scalars(select(models_module.ScheduleEntry))).all())
        logs = list((await session.scalars(select(models_module.PublicationLog))).all())

    assert result.processed == 1
    assert result.published == 0
    assert result.skipped == 1
    assert result.failed == 0
    assert gateway.sent_texts == []
    assert entries[0].status == "scheduled"
    assert entries[0].last_error is None
    assert entries[0].scheduled_at == (now + timedelta(minutes=20)).replace(tzinfo=None)
    assert len(logs) == 1
    await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("inactive_target", "expected_reason"),
    [
        ("chat", "chat_inactive"),
        ("ad", "ad_inactive"),
        ("archived_ad", "ad_archived"),
        ("advertiser", "advertiser_inactive"),
    ],
)
async def test_schedule_execution_service_skips_inactive_entities(
    inactive_target: str,
    expected_reason: str,
) -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog", "ScheduleEntry"],
    )
    service_module = __import__(
        "telegram_ads.scheduler.execution",
        fromlist=["ScheduleExecutionService"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    now = datetime(2026, 7, 4, 12, 0, tzinfo=timezone.utc)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(
            name="Inactive Entity Advertiser",
            is_active=inactive_target != "advertiser",
        )
        chat = models_module.Chat(
            title="Inactive Entity Chat",
            telegram_chat_id=-100705,
            is_active=inactive_target != "chat",
        )
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Should not be published",
            media_type="text",
            is_active=inactive_target != "ad",
            is_archived=inactive_target == "archived_ad",
            weekly_limit=3,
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

    gateway = FakeScheduleGateway()
    async with session_factory() as session:
        service = service_module.ScheduleExecutionService(session=session, gateway=gateway)
        result = await service.run_due(now=now)
        await session.commit()

    async with session_factory() as session:
        entries = list((await session.scalars(select(models_module.ScheduleEntry))).all())
        logs = list((await session.scalars(select(models_module.PublicationLog))).all())

    assert result.processed == 1
    assert result.published == 0
    assert result.skipped == 1
    assert result.failed == 0
    assert gateway.sent_texts == []
    assert entries[0].status == "skipped"
    assert entries[0].last_error == expected_reason
    assert logs == []
    await engine.dispose()


@pytest.mark.asyncio
async def test_schedule_execution_service_interval_skip_uses_other_chat_publication_without_publishing_candidate() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog", "ScheduleEntry"],
    )
    service_module = __import__(
        "telegram_ads.scheduler.execution",
        fromlist=["ScheduleExecutionService"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    now = datetime(2026, 7, 4, 12, 0, tzinfo=timezone.utc)

    try:
        async with session_factory() as session:
            advertiser = models_module.Advertiser(name="Interval Isolation Advertiser")
            chat = models_module.Chat(title="Interval Isolation Chat", telegram_chat_id=-100704)
            baseline_ad = models_module.Ad(
                advertiser=advertiser,
                text="Already published baseline ad",
                media_type="text",
                weekly_limit=3,
            )
            candidate_ad = models_module.Ad(
                advertiser=advertiser,
                text="Should not be sent interval candidate",
                media_type="text",
                weekly_limit=3,
            )
            baseline_ad.chats.append(chat)
            candidate_ad.chats.append(chat)
            session.add_all([advertiser, chat, baseline_ad, candidate_ad])
            await session.flush()
            session.add_all(
                [
                    models_module.PublicationLog(
                        ad=baseline_ad,
                        advertiser=advertiser,
                        chat=chat,
                        telegram_message_id=8201,
                        status="published",
                        pin_status="not_pinned",
                        published_at=now - timedelta(minutes=5),
                    ),
                    models_module.ScheduleEntry(
                        ad_id=candidate_ad.id,
                        chat_id=chat.id,
                        scheduled_at=now - timedelta(minutes=1),
                        status="scheduled",
                    ),
                ]
            )
            await session.commit()

        gateway = FakeScheduleGateway()
        async with session_factory() as session:
            service = service_module.ScheduleExecutionService(
                session=session,
                gateway=gateway,
                minimum_interval_minutes=30,
                advertiser_weekly_limit=5,
            )
            result = await service.run_due(now=now)
            await session.commit()

        async with session_factory() as session:
            entries = list((await session.scalars(select(models_module.ScheduleEntry))).all())
            logs = list((await session.scalars(select(models_module.PublicationLog))).all())

        assert result.processed == 1
        assert result.published == 0
        assert result.skipped == 1
        assert result.failed == 0
        assert gateway.sent_texts == []
        assert entries[0].status == "scheduled"
        assert entries[0].last_error is None
        assert entries[0].scheduled_at == (now + timedelta(minutes=25)).replace(tzinfo=None)
        assert len(logs) == 1
        assert logs[0].ad_id != entries[0].ad_id
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_schedule_execution_stops_expired_series_without_publication() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "ScheduleEntry"],
    )
    service_module = __import__(
        "telegram_ads.scheduler.execution",
        fromlist=["ScheduleExecutionService"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    now = datetime(2026, 7, 20, 12, 0, tzinfo=timezone.utc)
    try:
        async with session_factory() as session:
            advertiser = models_module.Advertiser(name="Expired advertiser")
            chat = models_module.Chat(title="Expired chat", telegram_chat_id=-100799)
            ad = models_module.Ad(advertiser=advertiser, text="Expired ad", media_type="text")
            session.add_all([advertiser, chat, ad])
            await session.flush()
            session.add(
                models_module.ScheduleEntry(
                    ad_id=ad.id,
                    chat_id=chat.id,
                    scheduled_at=now - timedelta(minutes=5),
                    recurrence_rule="weekly",
                    ends_at=now - timedelta(days=1),
                    pin_enabled=True,
                    status="scheduled",
                )
            )
            await session.commit()

        gateway = FakeScheduleGateway()
        async with session_factory() as session:
            result = await service_module.ScheduleExecutionService(
                session=session,
                gateway=gateway,
            ).run_due(now=now)
            await session.commit()

        async with session_factory() as session:
            entry = (await session.scalars(select(models_module.ScheduleEntry))).one()

        assert result.processed == 1
        assert result.published == 0
        assert result.skipped == 1
        assert gateway.sent_texts == []
        assert gateway.pinned == []
        assert entry.status == "completed"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_schedule_execution_stops_after_advertiser_end_date() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "ScheduleEntry"],
    )
    service_module = __import__(
        "telegram_ads.scheduler.execution",
        fromlist=["ScheduleExecutionService"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    now = datetime(2026, 7, 20, 12, 0, tzinfo=timezone.utc)
    try:
        async with session_factory() as session:
            advertiser = models_module.Advertiser(
                name="Advertiser with end date",
                advertising_end_date=now.date() - timedelta(days=1),
            )
            chat = models_module.Chat(title="Expired advertiser chat", telegram_chat_id=-100797)
            ad = models_module.Ad(advertiser=advertiser, text="Expired advertiser ad", media_type="text")
            session.add_all([advertiser, chat, ad])
            await session.flush()
            session.add(
                models_module.ScheduleEntry(
                    ad_id=ad.id,
                    chat_id=chat.id,
                    scheduled_at=now - timedelta(minutes=5),
                    recurrence_rule="weekly",
                    status="scheduled",
                )
            )
            await session.commit()

        gateway = FakeScheduleGateway()
        async with session_factory() as session:
            result = await service_module.ScheduleExecutionService(
                session=session,
                gateway=gateway,
            ).run_due(now=now)
            await session.commit()

        async with session_factory() as session:
            entry = (await session.scalars(select(models_module.ScheduleEntry))).one()

        assert result.processed == 1
        assert result.published == 0
        assert result.skipped == 1
        assert gateway.sent_texts == []
        assert entry.status == "skipped"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_schedule_entry_controls_pinning_independently_from_ad() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog", "ScheduleEntry"],
    )
    service_module = __import__(
        "telegram_ads.scheduler.execution",
        fromlist=["ScheduleExecutionService"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    now = datetime(2026, 7, 20, 12, 0, tzinfo=timezone.utc)
    try:
        async with session_factory() as session:
            advertiser = models_module.Advertiser(name="Per slot pin advertiser")
            chat = models_module.Chat(title="Per slot pin chat", telegram_chat_id=-100798)
            legacy_pinned_ad = models_module.Ad(
                advertiser=advertiser,
                text="Legacy pin ignored",
                media_type="text",
                pin_enabled=True,
            )
            slot_pinned_ad = models_module.Ad(
                advertiser=advertiser,
                text="Slot pin enabled",
                media_type="text",
                pin_enabled=False,
            )
            session.add_all([advertiser, chat, legacy_pinned_ad, slot_pinned_ad])
            await session.flush()
            session.add_all(
                [
                    models_module.ScheduleEntry(
                        ad_id=legacy_pinned_ad.id,
                        chat_id=chat.id,
                        scheduled_at=now,
                        pin_enabled=False,
                        status="scheduled",
                    ),
                    models_module.ScheduleEntry(
                        ad_id=slot_pinned_ad.id,
                        chat_id=chat.id,
                        scheduled_at=now,
                        pin_enabled=True,
                        status="scheduled",
                    ),
                ]
            )
            await session.commit()

        gateway = FakeScheduleGateway()
        async with session_factory() as session:
            result = await service_module.ScheduleExecutionService(
                session=session,
                gateway=gateway,
            ).run_due(now=now)
            await session.commit()
            logs = list(
                (
                    await session.scalars(
                        select(models_module.PublicationLog).order_by(
                            models_module.PublicationLog.id
                        )
                    )
                ).all()
            )

        assert result.published == 2
        assert gateway.pinned == [(-100798, 9001)]
        assert [log.pin_status for log in logs] == ["not_pinned", "pinned"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_schedule_execution_service_uses_schedule_instead_of_rolling_weekly_limit() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog", "ScheduleEntry"],
    )
    service_module = __import__(
        "telegram_ads.scheduler.execution",
        fromlist=["ScheduleExecutionService"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    now = datetime(2026, 7, 4, 12, 0, tzinfo=timezone.utc)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Weekly Advertiser")
        chat = models_module.Chat(title="Weekly Chat", telegram_chat_id=-100702)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Weekly text",
            media_type="text",
            weekly_limit=1,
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
                    telegram_message_id=8101,
                    status="published",
                    pin_status="not_pinned",
                    published_at=now - timedelta(days=1),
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

    gateway = FakeScheduleGateway()
    async with session_factory() as session:
        service = service_module.ScheduleExecutionService(
            session=session,
            gateway=gateway,
            minimum_interval_minutes=0,
            advertiser_weekly_limit=5,
        )
        result = await service.run_due(now=now)
        await session.commit()

    async with session_factory() as session:
        entries = list((await session.scalars(select(models_module.ScheduleEntry))).all())
        logs = list((await session.scalars(select(models_module.PublicationLog))).all())

    assert result.processed == 1
    assert result.published == 1
    assert result.skipped == 0
    assert result.failed == 0
    assert gateway.sent_texts == [(-100702, "Weekly text")]
    assert entries[0].status == "published"
    assert entries[0].last_error is None
    assert len(logs) == 2
    await engine.dispose()


@pytest.mark.asyncio
async def test_schedule_execution_service_retries_failed_publication_before_error_status() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog", "ScheduleEntry"],
    )
    service_module = __import__(
        "telegram_ads.scheduler.execution",
        fromlist=["ScheduleExecutionService"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    now = datetime(2026, 7, 4, 12, 0, tzinfo=timezone.utc)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Retry Advertiser")
        chat = models_module.Chat(title="Retry Chat", telegram_chat_id=-100703)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Retry text",
            media_type="text",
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

    try:
        gateway = FailingScheduleGateway()
        async with session_factory() as session:
            service = service_module.ScheduleExecutionService(
                session=session,
                gateway=gateway,
                max_retry_count=2,
            )
            first_result = await service.run_due(now=now)
            await session.commit()

        async with session_factory() as session:
            first_entry = (await session.scalars(select(models_module.ScheduleEntry))).one()
            first_logs = list((await session.scalars(select(models_module.PublicationLog))).all())

        assert first_result.processed == 1
        assert first_result.failed == 1
        assert first_entry.status == "scheduled"
        assert first_entry.retry_count == 1
        assert first_entry.last_error == "telegram unavailable"
        assert len(first_logs) == 1
        assert first_logs[0].status == "error"

        async with session_factory() as session:
            service = service_module.ScheduleExecutionService(
                session=session,
                gateway=gateway,
                max_retry_count=2,
            )
            second_result = await service.run_due(now=now)
            await session.commit()

        async with session_factory() as session:
            second_entry = (await session.scalars(select(models_module.ScheduleEntry))).one()
            second_logs = list((await session.scalars(select(models_module.PublicationLog))).all())

        assert second_result.processed == 1
        assert second_result.failed == 1
        assert second_entry.status == "error"
        assert second_entry.retry_count == 2
        assert second_entry.last_error == "telegram unavailable"
        assert len(second_logs) == 2
    finally:
        await engine.dispose()
