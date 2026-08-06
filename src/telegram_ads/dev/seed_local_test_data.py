"""Seed minimal local data for manual test publications."""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from telegram_ads.config.settings import Settings
from telegram_ads.storage.database import build_engine_from_settings, build_session_factory, init_models
from telegram_ads.storage.models import Ad, Advertiser, Chat

DEFAULT_ADVERTISER_NAME = "Local Test Advertiser"
DEFAULT_CHAT_TITLE = "Local Test Chat"
DEFAULT_AD_TEXT = (
    "Test ad for TelegramADS\n\n"
    "This is local seed data for /test_publish.\n"
    "Delete or edit it after manual verification."
)


@dataclass(slots=True)
class LocalSeedResult:
    advertiser_id: int
    chat_id: int
    ad_id: int
    telegram_chat_id: int

    def as_command(self) -> str:
        return f"/test_publish {self.ad_id} {self.chat_id}"


def validate_telegram_chat_id(value: int) -> int:
    if value == 0:
        raise ValueError("telegram_chat_id must not be zero.")
    return value


async def seed_local_test_publication(
    *,
    session: AsyncSession,
    telegram_chat_id: int,
    advertiser_name: str = DEFAULT_ADVERTISER_NAME,
    chat_title: str = DEFAULT_CHAT_TITLE,
    ad_text: str = DEFAULT_AD_TEXT,
) -> LocalSeedResult:
    telegram_chat_id = validate_telegram_chat_id(telegram_chat_id)

    advertiser = await _get_or_create_advertiser(session, advertiser_name)
    chat = await _get_or_create_chat(session, chat_title, telegram_chat_id)
    ad = await _get_or_create_ad(session, advertiser, chat, ad_text)

    return LocalSeedResult(
        advertiser_id=advertiser.id,
        chat_id=chat.id,
        ad_id=ad.id,
        telegram_chat_id=telegram_chat_id,
    )


async def _get_or_create_advertiser(session: AsyncSession, name: str) -> Advertiser:
    advertiser = await session.scalar(select(Advertiser).where(Advertiser.name == name))
    if advertiser is not None:
        return advertiser

    advertiser = Advertiser(name=name, comment="Created by local seed helper.", is_active=True)
    session.add(advertiser)
    await session.flush()
    return advertiser


async def _get_or_create_chat(
    session: AsyncSession,
    title: str,
    telegram_chat_id: int,
) -> Chat:
    chat = await session.scalar(select(Chat).where(Chat.telegram_chat_id == telegram_chat_id))
    if chat is not None:
        return chat

    chat = Chat(title=title, telegram_chat_id=telegram_chat_id, is_active=True)
    session.add(chat)
    await session.flush()
    return chat


async def _get_or_create_ad(
    session: AsyncSession,
    advertiser: Advertiser,
    chat: Chat,
    text: str,
) -> Ad:
    ad = await session.scalar(
        select(Ad)
        .options(selectinload(Ad.chats))
        .where(
            Ad.advertiser_id == advertiser.id,
            Ad.text == text,
            Ad.media_type == "text",
        )
    )
    if ad is None:
        ad = Ad(
            advertiser_id=advertiser.id,
            text=text,
            media_type="text",
            is_active=True,
            is_archived=False,
            pin_enabled=True,
            pin_duration_minutes=30,
        )
        session.add(ad)
        await session.flush()
        await session.refresh(ad, attribute_names=["chats"])

    if chat not in ad.chats:
        ad.chats.append(chat)
        await session.flush()

    return ad


async def async_main(argv: list[str] | None = None) -> LocalSeedResult:
    parser = argparse.ArgumentParser(description="Seed local TelegramADS test publication data.")
    parser.add_argument("--telegram-chat-id", type=int, required=True)
    args = parser.parse_args(argv)

    settings = Settings()
    engine = build_engine_from_settings(settings)
    await init_models(engine)
    session_factory = build_session_factory(engine)

    async with session_factory() as session:
        result = await seed_local_test_publication(
            session=session,
            telegram_chat_id=args.telegram_chat_id,
        )
        await session.commit()

    print(
        "Local test seed ready: "
        f"advertiser_id={result.advertiser_id}, "
        f"chat_id={result.chat_id}, "
        f"ad_id={result.ad_id}, "
        f"telegram_chat_id={result.telegram_chat_id}, "
        f"command='{result.as_command()}'"
    )
    return result


def main() -> None:
    asyncio.run(async_main())


if __name__ == "__main__":
    main()
