from __future__ import annotations

from types import SimpleNamespace

from aiogram.enums import ChatMemberStatus, ChatType
import pytest

from telegram_ads.core.chat_connection import (
    TelegramChatConnectionError,
    TelegramChatResolver,
    parse_public_chat_username,
)


class FakeTelegramBot:
    def __init__(self, *, status: ChatMemberStatus = ChatMemberStatus.ADMINISTRATOR) -> None:
        self.status = status
        self.calls: list[tuple[str, object]] = []

    async def get_me(self):
        self.calls.append(("get_me", None))
        return SimpleNamespace(id=123456789)

    async def get_chat(self, *, chat_id: str):
        self.calls.append(("get_chat", chat_id))
        return SimpleNamespace(
            id=-1001234567890,
            type=ChatType.SUPERGROUP,
            title="Example Community",
            username="example_channel",
        )

    async def get_chat_member(self, *, chat_id: int, user_id: int):
        self.calls.append(("get_chat_member", (chat_id, user_id)))
        return SimpleNamespace(status=self.status)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://t.me/example_channel", "example_channel"),
        ("t.me/example_channel", "example_channel"),
        ("@example_channel", "example_channel"),
        ("https://t.me/s/example_channel", "example_channel"),
    ],
)
def test_parse_public_chat_username(value: str, expected: str) -> None:
    assert parse_public_chat_username(value) == expected


def test_parse_public_chat_username_explains_private_invite_limitation() -> None:
    with pytest.raises(TelegramChatConnectionError, match="появится в CRM автоматически"):
        parse_public_chat_username("https://t.me/+privateHash123")


@pytest.mark.asyncio
async def test_telegram_chat_resolver_loads_metadata_and_verifies_admin() -> None:
    bot = FakeTelegramBot()

    identity = await TelegramChatResolver(bot).resolve("https://t.me/example_channel")

    assert identity.telegram_chat_id == -1001234567890
    assert identity.title == "Example Community"
    assert identity.username == "example_channel"
    assert identity.public_link == "https://t.me/example_channel"
    assert bot.calls == [
        ("get_me", None),
        ("get_chat", "@example_channel"),
        ("get_chat_member", (-1001234567890, 123456789)),
    ]


@pytest.mark.asyncio
async def test_telegram_chat_resolver_rejects_bot_without_admin_rights() -> None:
    bot = FakeTelegramBot(status=ChatMemberStatus.MEMBER)

    with pytest.raises(TelegramChatConnectionError, match="не является администратором"):
        await TelegramChatResolver(bot).resolve("https://t.me/example_channel")
