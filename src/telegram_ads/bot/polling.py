"""Polling entrypoint for local Telegram bot checks."""

from __future__ import annotations

import asyncio
from typing import Any

from aiogram import Dispatcher

from telegram_ads.bot.runtime import BotRuntime, build_bot_runtime_from_settings
from telegram_ads.config.settings import Settings
from telegram_ads.storage.database import init_models


async def run_bot_polling(
    runtime: BotRuntime,
    *,
    dispatcher: Any | None = None,
    initialize_database: bool = True,
) -> None:
    """Run Telegram polling and the delayed unpin loop together."""

    current_dispatcher = dispatcher or Dispatcher()
    current_dispatcher.include_router(runtime.application.router)

    if initialize_database:
        await init_models(runtime.engine)

    stop_event = asyncio.Event()
    delayed_unpin_task = asyncio.create_task(
        runtime.delayed_unpin_runner.run_forever(stop_event=stop_event)
    )
    schedule_task = asyncio.create_task(runtime.schedule_runner.run_forever(stop_event=stop_event))

    try:
        await current_dispatcher.start_polling(runtime.bot)
    finally:
        stop_event.set()
        await delayed_unpin_task
        await schedule_task


async def main(settings: Settings | None = None) -> None:
    """Build runtime from settings and run Telegram polling."""

    runtime = await build_bot_runtime_from_settings(settings=settings or Settings())
    await run_bot_polling(runtime, initialize_database=False)


def run() -> None:
    """Synchronous module entrypoint."""

    asyncio.run(main())
