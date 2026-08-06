from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import datetime, timezone
from typing import Any

from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.types import (
    Chat,
    ChatMemberAdministrator,
    ChatMemberLeft,
    ChatMemberUpdated,
    Message,
    Update,
    User,
)
import pytest


class RecordingTelegramSession(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.requests: list[Any] = []

    async def close(self) -> None:
        return None

    async def make_request(
        self,
        bot: Bot,
        method: Any,
        timeout: int | None = None,
    ) -> Any:
        self.requests.append(method)
        if method.__class__.__name__ == "SendMessage":
            return Message(
                message_id=9001,
                date=0,
                chat=Chat(id=123456, type="private"),
                text=method.text,
            )
        return True

    async def stream_content(
        self,
        url: str,
        headers: dict[str, Any] | None = None,
        timeout: int = 30,
        chunk_size: int = 65536,
        raise_for_status: bool = True,
    ) -> AsyncGenerator[bytes, None]:
        if False:
            yield b""


class RecordingChatDiscoveryService:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def synchronize(self, **kwargs: Any) -> None:
        self.calls.append(kwargs)


async def _feed_command(dispatcher: Dispatcher, bot: Bot, command: str, update_id: int) -> None:
    message = Message(
        message_id=update_id,
        date=0,
        chat=Chat(id=123456, type="private"),
        from_user=User(id=654321, is_bot=False, first_name="Tester"),
        text=command,
    )
    await dispatcher.feed_update(bot, Update(update_id=update_id, message=message))


@pytest.mark.asyncio
async def test_bot_router_dispatches_system_commands_through_aiogram() -> None:
    application_module = __import__(
        "telegram_ads.bot.application",
        fromlist=["build_bot_application"],
    )
    app = application_module.build_bot_application()
    dispatcher = Dispatcher()
    dispatcher.include_router(app.router)
    session = RecordingTelegramSession()
    bot = Bot(token="123456:test-token", session=session)

    await _feed_command(dispatcher, bot, "/start", 1)
    await _feed_command(dispatcher, bot, "/status", 2)
    await _feed_command(dispatcher, bot, "/pause", 3)
    await _feed_command(dispatcher, bot, "/status", 4)
    await _feed_command(dispatcher, bot, "/resume", 5)
    await _feed_command(dispatcher, bot, "/status", 6)

    sent_texts = [request.text for request in session.requests]

    assert len(sent_texts) == 6
    assert "TelegramADS CRM подключен" in sent_texts[0]
    assert "/test_publish" not in sent_texts[0]
    assert "активны" in sent_texts[1].lower()
    assert "приостановлены" in sent_texts[2].lower()
    assert "на паузе" in sent_texts[3].lower()
    assert "возобновлены" in sent_texts[4].lower()
    assert "активны" in sent_texts[5].lower()


@pytest.mark.asyncio
async def test_bot_router_dispatches_chat_membership_updates() -> None:
    application_module = __import__(
        "telegram_ads.bot.application",
        fromlist=["build_bot_application"],
    )
    discovery_service = RecordingChatDiscoveryService()
    app = application_module.build_bot_application(
        chat_discovery_service=discovery_service,
    )
    dispatcher = Dispatcher()
    dispatcher.include_router(app.router)
    bot_user = User(id=123456789, is_bot=True, first_name="ReklamO1")
    actor = User(id=654321, is_bot=False, first_name="Owner")
    event = ChatMemberUpdated(
        chat=Chat(
            id=-1001234567890,
            type="supergroup",
            title="Example Community",
            username="example_channel",
        ),
        from_user=actor,
        date=datetime.now(timezone.utc),
        old_chat_member=ChatMemberLeft(user=bot_user),
        new_chat_member=ChatMemberAdministrator(
            user=bot_user,
            can_be_edited=False,
            is_anonymous=False,
            can_manage_chat=True,
            can_delete_messages=True,
            can_manage_video_chats=False,
            can_restrict_members=False,
            can_promote_members=False,
            can_change_info=False,
            can_invite_users=True,
            can_post_stories=False,
            can_edit_stories=False,
            can_delete_stories=False,
            can_pin_messages=True,
        ),
    )
    bot = Bot(token="123456:test-token", session=RecordingTelegramSession())

    await dispatcher.feed_update(bot, Update(update_id=7, my_chat_member=event))

    assert "my_chat_member" in dispatcher.resolve_used_update_types()
    assert discovery_service.calls[0]["telegram_chat_id"] == -1001234567890
    assert discovery_service.calls[0]["is_active"] is True
