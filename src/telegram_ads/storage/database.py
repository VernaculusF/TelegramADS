"""Async database helpers for the TelegramADS project."""

from __future__ import annotations

from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from telegram_ads.config.settings import Settings
from telegram_ads.storage.base import Base
from telegram_ads.storage import models as _models  # noqa: F401


def build_engine(database_url: str, echo: bool = False) -> AsyncEngine:
    """Create an async SQLAlchemy engine."""

    return create_async_engine(database_url, echo=echo)


def build_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create an async session factory."""

    return async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


def build_engine_from_settings(settings: Settings) -> AsyncEngine:
    """Build an engine from project settings."""

    return build_engine(settings.database_url, echo=settings.app_debug)


async def init_models(engine: AsyncEngine) -> None:
    """Create all known tables."""

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await connection.run_sync(_ensure_runtime_columns)


def _ensure_runtime_columns(connection) -> None:
    """Add lightweight missing columns for deployments without Alembic."""

    inspector = inspect(connection)
    tables = set(inspector.get_table_names())
    if "ads" in tables:
        ad_columns = {column["name"] for column in inspector.get_columns("ads")}
        if "title" not in ad_columns:
            _add_column_if_missing(connection, "ALTER TABLE ads ADD COLUMN title VARCHAR(255)")
        if "parse_mode" not in ad_columns:
            _add_column_if_missing(connection, "ALTER TABLE ads ADD COLUMN parse_mode VARCHAR(32) DEFAULT 'HTML'")
        if "pin_until_next" not in ad_columns:
            _add_column_if_missing(connection, "ALTER TABLE ads ADD COLUMN pin_until_next BOOLEAN DEFAULT 0")
        connection.execute(
            text(
                "UPDATE ads SET pin_duration_minutes = NULL, pin_until_next = 1 "
                "WHERE pin_enabled = 1"
            )
        )

    if "advertisers" in tables:
        advertiser_columns = {column["name"] for column in inspector.get_columns("advertisers")}
        if "advertising_end_date" not in advertiser_columns:
            _add_column_if_missing(
                connection,
                "ALTER TABLE advertisers ADD COLUMN advertising_end_date DATE",
            )
        if "pin_ad_id" not in advertiser_columns:
            _add_column_if_missing(connection, "ALTER TABLE advertisers ADD COLUMN pin_ad_id INTEGER")
        if "pin_interval_days" not in advertiser_columns:
            _add_column_if_missing(connection, "ALTER TABLE advertisers ADD COLUMN pin_interval_days INTEGER DEFAULT 7")
        if "pin_duration_days" not in advertiser_columns:
            _add_column_if_missing(connection, "ALTER TABLE advertisers ADD COLUMN pin_duration_days INTEGER DEFAULT 7")
        if "pin_unpin_mode" not in advertiser_columns:
            _add_column_if_missing(connection, "ALTER TABLE advertisers ADD COLUMN pin_unpin_mode VARCHAR(32) DEFAULT 'duration'")
        connection.execute(
            text("UPDATE advertisers SET pin_interval_days = 7 WHERE pin_interval_days IS NULL OR pin_interval_days < 1"),
        )
        connection.execute(
            text("UPDATE advertisers SET pin_duration_days = 7 WHERE pin_duration_days IS NULL OR pin_duration_days < 1"),
        )
        connection.execute(
            text("UPDATE advertisers SET pin_unpin_mode = 'duration' WHERE pin_unpin_mode IS NULL OR pin_unpin_mode NOT IN ('duration', 'until_next')"),
        )
        connection.execute(
            text(
                "UPDATE advertisers SET pin_ad_id = NULL, pin_duration_days = 7, "
                "pin_unpin_mode = 'duration'"
            )
        )

    if "schedule_entries" in tables:
        schedule_columns = {column["name"] for column in inspector.get_columns("schedule_entries")}
        if "plan_kind" not in schedule_columns:
            _add_column_if_missing(connection, "ALTER TABLE schedule_entries ADD COLUMN plan_kind VARCHAR(32) DEFAULT 'publication'")
        if "pin_enabled" not in schedule_columns:
            _add_column_if_missing(
                connection,
                "ALTER TABLE schedule_entries ADD COLUMN pin_enabled BOOLEAN DEFAULT 0",
            )
            # Preserve the behavior of existing plans once pinning moves from Ad to ScheduleEntry.
            connection.execute(
                text(
                    "UPDATE schedule_entries SET pin_enabled = COALESCE("
                    "(SELECT ads.pin_enabled FROM ads WHERE ads.id = schedule_entries.ad_id), 0)"
                )
            )
        if "ends_at" not in schedule_columns:
            _add_column_if_missing(
                connection,
                "ALTER TABLE schedule_entries ADD COLUMN ends_at DATETIME",
            )
        connection.execute(
            text("UPDATE schedule_entries SET plan_kind = 'publication' WHERE plan_kind IS NULL OR plan_kind = ''"),
        )
        connection.execute(text("DELETE FROM schedule_entries WHERE plan_kind = 'advertiser_pin'"))

    if "publication_logs" in tables:
        log_columns = {column["name"] for column in inspector.get_columns("publication_logs")}
        if "telegram_message_ids" not in log_columns:
            _add_column_if_missing(connection, "ALTER TABLE publication_logs ADD COLUMN telegram_message_ids TEXT")

    if {"ads", "chats", "ad_chat_link"}.issubset(tables):
        # SQLite previously allowed a failed relationship flush to leave a dangling link.
        connection.execute(
            text(
                "DELETE FROM ad_chat_link "
                "WHERE ad_id NOT IN (SELECT id FROM ads) "
                "OR chat_id NOT IN (SELECT id FROM chats)",
            )
        )


def _add_column_if_missing(connection, statement: str) -> None:
    """Apply a lightweight SQLite migration safely across concurrent services."""

    try:
        connection.execute(text(statement))
    except OperationalError as exc:
        if "duplicate column name" not in str(exc).lower():
            raise
