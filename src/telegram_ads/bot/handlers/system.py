"""System command handlers for the Telegram bot."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from telegram_ads.bot.messages import (
    build_pause_text,
    build_resume_text,
    build_start_text,
)
from telegram_ads.bot.services.control import PublicationControlService


class TestPublicationService(Protocol):
    async def publish_ad_to_chat(self, *, ad_id: int, chat_id: int): ...


class BotStatusService(Protocol):
    async def build_status_text(self, *, now: datetime | None = None) -> str: ...


async def handle_start(panel_url: str) -> str:
    """Return the /start response text."""

    return build_start_text(panel_url=panel_url)


async def handle_status(
    status_service: BotStatusService,
    *,
    now: datetime | None = None,
) -> str:
    """Return the /status response text."""

    return await status_service.build_status_text(now=now)


async def handle_pause(control_service: PublicationControlService) -> str:
    """Pause publications and return the response text."""

    await control_service.pause_publications()
    return build_pause_text()


async def handle_resume(control_service: PublicationControlService) -> str:
    """Resume publications and return the response text."""

    await control_service.resume_publications()
    return build_resume_text()


async def handle_test_publish(
    *,
    command_text: str,
    publication_service: TestPublicationService,
) -> str:
    """Run a manual test publication from a Telegram command."""

    parts = command_text.split()
    if len(parts) != 3:
        return "Usage: /test_publish <ad_id> <chat_id>"

    try:
        ad_id = int(parts[1])
        chat_id = int(parts[2])
    except ValueError:
        return "Usage: /test_publish <ad_id> <chat_id>"

    result = await publication_service.publish_ad_to_chat(ad_id=ad_id, chat_id=chat_id)
    if not result.success:
        return f"Test publication failed: {result.error_message or 'unknown error'}"

    message_ids = ", ".join(str(message_id) for message_id in result.telegram_message_ids)
    return f"Test publication sent. Telegram message ids: {message_ids}"


def register_system_handlers(
    router: Router,
    control_service: PublicationControlService,
    status_service: BotStatusService,
    panel_url: str,
    test_publication_service: TestPublicationService | None = None,
) -> None:
    """Register minimal system command handlers on the provided router."""

    @router.message(Command("start"))
    async def _start(message: Message) -> None:
        await message.answer(await handle_start(panel_url=panel_url))

    @router.message(Command("status"))
    async def _status(message: Message) -> None:
        await message.answer(await handle_status(status_service=status_service))

    @router.message(Command("pause"))
    async def _pause(message: Message) -> None:
        await message.answer(await handle_pause(control_service=control_service))

    @router.message(Command("resume"))
    async def _resume(message: Message) -> None:
        await message.answer(await handle_resume(control_service=control_service))

    if test_publication_service is not None:

        @router.message(Command("test_publish"))
        async def _test_publish(message: Message) -> None:
            await message.answer(
                await handle_test_publish(
                    command_text=message.text or "",
                    publication_service=test_publication_service,
                )
            )
