"""Project settings module."""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


BOT_TOKEN_OVERRIDE_KEY = "bot_token_override"


class Settings(BaseSettings):
    """Application settings loaded from environment variables and defaults."""

    app_env: str = "development"
    app_debug: bool = True
    app_timezone: str = "UTC"

    bot_token: str = ""
    admin_chat_id: str = ""
    telegram_api_id: int | None = None
    telegram_api_hash: str = ""
    telegram_user_session: str = "data/telegram-admin"

    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/telegram_ads"

    web_host: str = "127.0.0.1"
    web_port: int = 8000
    web_public_base_url: str = ""
    media_storage_dir: str = "data/media"

    scheduler_enabled: bool = True
    scheduler_poll_seconds: int = 60

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )
