from __future__ import annotations

import importlib

from aiogram import Router


class FakeTestPublicationService:
    pass


def test_bot_application_builds_router_and_control_service() -> None:
    application_module = importlib.import_module("telegram_ads.bot.application")
    app = application_module.build_bot_application()

    assert isinstance(app.router, Router)
    assert app.control_service.is_paused is False


def test_bot_application_accepts_test_publication_service() -> None:
    application_module = importlib.import_module("telegram_ads.bot.application")
    service = FakeTestPublicationService()

    app = application_module.build_bot_application(test_publication_service=service)

    assert isinstance(app.router, Router)
    assert getattr(app.router, "test_publication_service") is service


def test_control_service_toggles_pause_state() -> None:
    control_module = importlib.import_module("telegram_ads.bot.services.control")
    service = control_module.PublicationControlService()

    assert service.is_paused is False
    service.pause()
    assert service.is_paused is True
    service.resume()
    assert service.is_paused is False


def test_command_text_builders_cover_required_commands() -> None:
    messages_module = importlib.import_module("telegram_ads.bot.messages")

    start_text = messages_module.build_start_text(panel_url="https://example.com/panel")
    status_text = messages_module.build_status_text(
        is_paused=False,
        active_chats_count=3,
        active_ads_count=7,
        today_slots_count=4,
        today_scheduled_count=2,
        today_published_count=1,
        today_paused_count=1,
        next_publication_text="07.07.2026 15:30 (Asia/Yekaterinburg) — Example Advertiser -> Test",
        errors_24h_count=0,
    )
    paused_text = messages_module.build_pause_text()
    resumed_text = messages_module.build_resume_text()

    assert "/status" in start_text
    assert "https://example.com/panel" in start_text
    assert "/test_publish" not in start_text
    assert "Активные чаты: 3" in status_text
    assert "Активные объявления: 7" in status_text
    assert "Слоты на сегодня: 4" in status_text
    assert "Ошибки за сутки: 0" in status_text
    assert "приостановлены" in paused_text.lower()
    assert "возобновлены" in resumed_text.lower()
