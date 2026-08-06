from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


@pytest.mark.asyncio
async def test_ad_repository_crud_archive_and_duplicate() -> None:
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__("telegram_ads.storage.models", fromlist=["Advertiser", "Chat"])
    repository_module = __import__("telegram_ads.storage.repositories.ad", fromlist=["AdRepository"])

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Ad Owner")
        chat = models_module.Chat(title="Ad Chat", telegram_chat_id=-100501)
        session.add_all([advertiser, chat])
        await session.commit()

    async with session_factory() as session:
        repository = repository_module.AdRepository(session)

        created = await repository.create(
            advertiser_id=1,
            text="Original Ad",
            media_type="text",
            weekly_limit=2,
            pin_enabled=True,
            pin_duration_minutes=30,
            chat_ids=[1],
        )
        await session.commit()

        assert created.text == "Original Ad"
        assert created.pin_enabled is True
        assert len(created.chats) == 1

        updated = await repository.update(
            ad_id=created.id,
            text="Updated Ad",
            weekly_limit=5,
        )
        await session.commit()

        assert updated is not None
        assert updated.text == "Updated Ad"
        assert updated.weekly_limit == 5

        duplicated = await repository.duplicate(created.id)
        await session.commit()

        assert duplicated is not None
        assert duplicated.id != created.id
        assert duplicated.text == "Updated Ad"
        assert duplicated.title == "Копия — Updated Ad"
        assert duplicated.weekly_limit == 0
        assert duplicated.pin_enabled is False
        assert duplicated.pin_duration_minutes is None
        assert duplicated.chats == []

        archived = await repository.archive(created.id)
        await session.commit()

        assert archived is not None
        assert archived.is_archived is True
        assert archived.is_active is False
    await engine.dispose()


def test_media_rules_reject_invalid_album_combinations() -> None:
    rules_module = __import__("telegram_ads.core.ad_rules", fromlist=["validate_ad_payload"])

    with pytest.raises(ValueError):
        rules_module.validate_ad_payload(
            media_type="album",
            has_location=True,
            has_document=False,
            has_audio=False,
            album_item_types=["photo", "video"],
        )

    with pytest.raises(ValueError):
        rules_module.validate_ad_payload(
            media_type="album",
            has_location=False,
            has_document=True,
            has_audio=False,
            album_item_types=["photo", "document"],
        )


def test_media_rules_accept_supported_combinations() -> None:
    rules_module = __import__("telegram_ads.core.ad_rules", fromlist=["validate_ad_payload"])

    rules_module.validate_ad_payload(
        media_type="text",
        has_location=False,
        has_document=False,
        has_audio=False,
        album_item_types=[],
    )
    rules_module.validate_ad_payload(
        media_type="album",
        has_location=False,
        has_document=False,
        has_audio=False,
        album_item_types=["photo", "video"],
    )
