"""Telegram chat membership update handler."""

from __future__ import annotations

from aiogram import Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.types import ChatMemberUpdated

from telegram_ads.bot.services.chat_discovery import ChatDiscoveryService

ACTIVE_ADMIN_STATUSES = {
    ChatMemberStatus.ADMINISTRATOR,
    ChatMemberStatus.CREATOR,
}
REMOVED_STATUSES = {
    ChatMemberStatus.LEFT,
    ChatMemberStatus.KICKED,
}


async def handle_chat_membership_update(
    event: ChatMemberUpdated,
    service: ChatDiscoveryService,
) -> None:
    """Create, refresh, or deactivate a CRM chat from a bot membership update."""

    if event.chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP, ChatType.CHANNEL}:
        return

    status = event.new_chat_member.status
    username = event.chat.username.lstrip("@").strip() if event.chat.username else None
    public_link = f"https://t.me/{username}" if username else None
    invite_link = public_link
    if invite_link is None and event.invite_link is not None:
        invite_link = event.invite_link.invite_link

    await service.synchronize(
        telegram_chat_id=event.chat.id,
        title=(event.chat.title or username or str(event.chat.id)).strip(),
        username=username,
        invite_link=invite_link,
        is_active=status in ACTIVE_ADMIN_STATUSES,
        should_create=status not in REMOVED_STATUSES,
    )


def register_chat_membership_handler(
    router: Router,
    service: ChatDiscoveryService,
) -> None:
    """Register automatic CRM chat discovery on the bot router."""

    @router.my_chat_member()
    async def _my_chat_member(event: ChatMemberUpdated) -> None:
        await handle_chat_membership_update(event, service)
