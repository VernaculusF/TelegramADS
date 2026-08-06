"""Text builders for bot commands."""

from __future__ import annotations


def build_start_text(panel_url: str) -> str:
    """Build the /start response."""

    return (
        "TelegramADS CRM подключен.\n\n"
        f"Веб-панель: {panel_url}\n\n"
        "Команды:\n"
        "/status — статус системы, чаты, объявления и загрузка на сегодня.\n"
        "/pause — приостановить автоматические публикации.\n"
        "/resume — возобновить автоматические публикации."
    )


def build_status_text(
    *,
    is_paused: bool,
    active_chats_count: int,
    active_ads_count: int,
    today_slots_count: int,
    today_scheduled_count: int,
    today_published_count: int,
    today_paused_count: int,
    next_publication_text: str | None,
    errors_24h_count: int,
) -> str:
    """Build the /status response."""

    publication_status = "на паузе" if is_paused else "активны"
    next_publication = next_publication_text or "нет запланированных публикаций"
    return (
        "Статус TelegramADS\n\n"
        f"Публикации: {publication_status}\n"
        f"Активные чаты: {active_chats_count}\n"
        f"Активные объявления: {active_ads_count}\n"
        f"Слоты на сегодня: {today_slots_count} "
        f"(ожидают {today_scheduled_count}, опубликовано {today_published_count}, "
        f"пауза {today_paused_count})\n"
        f"Ближайшая публикация: {next_publication}\n"
        f"Ошибки за сутки: {errors_24h_count}"
    )


def build_pause_text() -> str:
    """Build the /pause response."""

    return "Автоматические публикации приостановлены."


def build_resume_text() -> str:
    """Build the /resume response."""

    return "Автоматические публикации возобновлены."
