"""Bootstrap entrypoint for TelegramADS."""

from __future__ import annotations

from dataclasses import dataclass
from logging import Logger

from telegram_ads.config.logging import configure_logging
from telegram_ads.config.settings import Settings


@dataclass(slots=True)
class RuntimeContext:
    """Minimal runtime context used by the bootstrap application entrypoint."""

    settings: Settings
    logger: Logger


def build_runtime_context(settings: Settings | None = None) -> RuntimeContext:
    """Build the minimal runtime context for the application."""

    current_settings = settings or Settings()
    logger = configure_logging()
    return RuntimeContext(settings=current_settings, logger=logger)


def build_runtime_summary(settings: Settings | None = None) -> str:
    """Return a minimal runtime summary for smoke verification."""

    context = build_runtime_context(settings)
    return (
        "TelegramADS bootstrap ready: "
        f"env={context.settings.app_env}, timezone={context.settings.app_timezone}"
    )


def main() -> None:
    """Print a basic runtime summary."""

    print(build_runtime_summary())
