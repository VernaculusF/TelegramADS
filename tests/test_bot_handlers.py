from __future__ import annotations

import importlib
from types import SimpleNamespace

from aiogram.enums import ChatMemberStatus, ChatType
import pytest


class FakePublicationResult:
    def __init__(
        self,
        *,
        success: bool,
        telegram_message_ids: list[int],
        error_message: str | None = None,
    ) -> None:
        self.success = success
        self.telegram_message_ids = telegram_message_ids
        self.error_message = error_message


class FakeTestPublishService:
    def __init__(self, result: FakePublicationResult) -> None:
        self.result = result
        self.calls: list[tuple[int, int]] = []

    async def publish_ad_to_chat(self, *, ad_id: int, chat_id: int) -> FakePublicationResult:
        self.calls.append((ad_id, chat_id))
        return self.result


class FakeStatusService:
    def __init__(self, text: str) -> None:
        self.text = text
        self.calls = 0

    async def build_status_text(self, *, now=None) -> str:
        self.calls += 1
        return self.text


class FakeChatDiscoveryService:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def synchronize(self, **kwargs):
        self.calls.append(kwargs)
        return None


@pytest.mark.asyncio
async def test_command_handlers_return_expected_texts_and_toggle_state() -> None:
    handlers_module = importlib.import_module("telegram_ads.bot.handlers.system")
    control_module = importlib.import_module("telegram_ads.bot.services.control")

    service = control_module.PublicationControlService()
    status_service = FakeStatusService(
        "Статус TelegramADS\n"
        "Публикации: активны\n"
        "Активные чаты: 2\n"
        "Активные объявления: 5\n"
        "Слоты на сегодня: 4\n"
        "Ближайшая публикация: 07.07.2026 15:30\n"
        "Ошибки за сутки: 0"
    )

    start_text = await handlers_module.handle_start(
        panel_url="https://example.com/panel",
    )
    status_before = await handlers_module.handle_status(status_service=status_service)
    pause_text = await handlers_module.handle_pause(control_service=service)
    resume_text = await handlers_module.handle_resume(control_service=service)

    assert "https://example.com/panel" in start_text
    assert "/status" in start_text
    assert "/pause" in start_text
    assert "/resume" in start_text
    assert "/test_publish" not in start_text
    assert "Активные чаты: 2" in status_before
    assert "Активные объявления: 5" in status_before
    assert "Слоты на сегодня: 4" in status_before
    assert "Ближайшая публикация" in status_before
    assert "Ошибки за сутки: 0" in status_before
    assert "приостановлены" in pause_text.lower()
    assert "возобновлены" in resume_text.lower()
    assert status_service.calls == 1


@pytest.mark.asyncio
async def test_test_publish_handler_sends_ad_to_requested_chat() -> None:
    handlers_module = importlib.import_module("telegram_ads.bot.handlers.system")
    service = FakeTestPublishService(
        FakePublicationResult(success=True, telegram_message_ids=[9101]),
    )

    text = await handlers_module.handle_test_publish(
        command_text="/test_publish 11 22",
        publication_service=service,
    )

    assert service.calls == [(11, 22)]
    assert "test publication sent" in text.lower()
    assert "9101" in text


@pytest.mark.asyncio
async def test_test_publish_handler_reports_invalid_arguments() -> None:
    handlers_module = importlib.import_module("telegram_ads.bot.handlers.system")
    service = FakeTestPublishService(
        FakePublicationResult(success=True, telegram_message_ids=[9101]),
    )

    text = await handlers_module.handle_test_publish(
        command_text="/test_publish bad",
        publication_service=service,
    )

    assert service.calls == []
    assert "usage" in text.lower()


@pytest.mark.asyncio
async def test_test_publish_handler_reports_publication_error() -> None:
    handlers_module = importlib.import_module("telegram_ads.bot.handlers.system")
    service = FakeTestPublishService(
        FakePublicationResult(
            success=False,
            telegram_message_ids=[],
            error_message="telegram rejected message",
        ),
    )

    text = await handlers_module.handle_test_publish(
        command_text="/test_publish 11 22",
        publication_service=service,
    )

    assert service.calls == [(11, 22)]
    assert "test publication failed" in text.lower()
    assert "telegram rejected message" in text


@pytest.mark.asyncio
async def test_chat_membership_handler_registers_admin_chat_automatically() -> None:
    handlers_module = importlib.import_module("telegram_ads.bot.handlers.chat_membership")
    service = FakeChatDiscoveryService()
    event = SimpleNamespace(
        chat=SimpleNamespace(
            id=-1001234567890,
            type=ChatType.SUPERGROUP,
            title="Example Community",
            username="example_channel",
        ),
        new_chat_member=SimpleNamespace(status=ChatMemberStatus.ADMINISTRATOR),
        invite_link=None,
    )

    await handlers_module.handle_chat_membership_update(event, service)

    assert service.calls == [
        {
            "telegram_chat_id": -1001234567890,
            "title": "Example Community",
            "username": "example_channel",
            "invite_link": "https://t.me/example_channel",
            "is_active": True,
            "should_create": True,
        }
    ]


@pytest.mark.asyncio
async def test_chat_membership_handler_deactivates_removed_chat_without_creating_it() -> None:
    handlers_module = importlib.import_module("telegram_ads.bot.handlers.chat_membership")
    service = FakeChatDiscoveryService()
    event = SimpleNamespace(
        chat=SimpleNamespace(
            id=-1001234567890,
            type=ChatType.SUPERGROUP,
            title="Example Community",
            username=None,
        ),
        new_chat_member=SimpleNamespace(status=ChatMemberStatus.LEFT),
        invite_link=None,
    )

    await handlers_module.handle_chat_membership_update(event, service)

    assert service.calls[0]["is_active"] is False
    assert service.calls[0]["should_create"] is False
