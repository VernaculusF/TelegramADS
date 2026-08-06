"""Router factory for bot commands."""

from __future__ import annotations

from aiogram import Router

from telegram_ads.bot.handlers.chat_membership import register_chat_membership_handler
from telegram_ads.bot.handlers.system import (
    BotStatusService,
    TestPublicationService,
    register_system_handlers,
)
from telegram_ads.bot.services.chat_discovery import ChatDiscoveryService
from telegram_ads.bot.services.control import PublicationControlService


def build_bot_router(
    control_service: PublicationControlService,
    status_service: BotStatusService,
    test_publication_service: TestPublicationService | None = None,
    chat_discovery_service: ChatDiscoveryService | None = None,
) -> Router:
    """Build the minimal bot router."""

    router = Router(name="telegram_ads_bot")
    setattr(router, "control_service", control_service)
    setattr(router, "status_service", status_service)
    setattr(router, "test_publication_service", test_publication_service)
    setattr(router, "chat_discovery_service", chat_discovery_service)
    register_system_handlers(
        router=router,
        control_service=control_service,
        status_service=status_service,
        panel_url="https://example.com/panel",
        test_publication_service=test_publication_service,
    )
    if chat_discovery_service is not None:
        register_chat_membership_handler(router, chat_discovery_service)
    return router
