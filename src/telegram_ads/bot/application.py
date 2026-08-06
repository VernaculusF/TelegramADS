"""Bot application bootstrap."""

from __future__ import annotations

from dataclasses import dataclass

from aiogram import Router

from telegram_ads.bot.handlers.system import BotStatusService, TestPublicationService
from telegram_ads.bot.router import build_bot_router
from telegram_ads.bot.services.chat_discovery import ChatDiscoveryService
from telegram_ads.bot.services.control import PublicationControlService
from telegram_ads.bot.services.status import ControlOnlyBotStatusService


@dataclass(slots=True)
class BotApplication:
    """Container for bot runtime parts."""

    router: Router
    control_service: PublicationControlService
    status_service: BotStatusService
    chat_discovery_service: ChatDiscoveryService | None


def build_bot_application(
    control_service: PublicationControlService | None = None,
    status_service: BotStatusService | None = None,
    test_publication_service: TestPublicationService | None = None,
    chat_discovery_service: ChatDiscoveryService | None = None,
) -> BotApplication:
    """Build the minimal bot application container."""

    control_service = control_service or PublicationControlService()
    status_service = status_service or ControlOnlyBotStatusService(control_service)
    router = build_bot_router(
        control_service=control_service,
        status_service=status_service,
        test_publication_service=test_publication_service,
        chat_discovery_service=chat_discovery_service,
    )
    return BotApplication(
        router=router,
        control_service=control_service,
        status_service=status_service,
        chat_discovery_service=chat_discovery_service,
    )
