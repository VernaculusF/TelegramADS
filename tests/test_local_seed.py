from __future__ import annotations

import importlib

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


@pytest.mark.asyncio
async def test_local_seed_creates_test_chat_advertiser_and_ad_once() -> None:
    seed_module = importlib.import_module("telegram_ads.dev.seed_local_test_data")
    database_module = importlib.import_module("telegram_ads.storage.database")
    models_module = importlib.import_module("telegram_ads.storage.models")

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        first_result = await seed_module.seed_local_test_publication(
            session=session,
            telegram_chat_id=-100777,
        )
        await session.commit()

    async with session_factory() as session:
        second_result = await seed_module.seed_local_test_publication(
            session=session,
            telegram_chat_id=-100777,
        )
        await session.commit()

        chats = list((await session.scalars(select(models_module.Chat))).all())
        advertisers = list((await session.scalars(select(models_module.Advertiser))).all())
        ads = list((await session.scalars(select(models_module.Ad))).all())

    assert first_result.chat_id == second_result.chat_id
    assert first_result.advertiser_id == second_result.advertiser_id
    assert first_result.ad_id == second_result.ad_id
    assert first_result.telegram_chat_id == -100777
    assert first_result.as_command() == f"/test_publish {first_result.ad_id} {first_result.chat_id}"
    assert len(chats) == 1
    assert len(advertisers) == 1
    assert len(ads) == 1
    assert ads[0].pin_enabled is True
    assert ads[0].pin_duration_minutes == 30
    await engine.dispose()


def test_local_seed_rejects_zero_telegram_chat_id() -> None:
    seed_module = importlib.import_module("telegram_ads.dev.seed_local_test_data")

    with pytest.raises(ValueError, match="telegram_chat_id"):
        seed_module.validate_telegram_chat_id(0)
