from __future__ import annotations

import asyncio
import importlib
from types import SimpleNamespace

import pytest


class FakeDispatcher:
    def __init__(self) -> None:
        self.routers: list[object] = []
        self.polled_bots: list[object] = []

    def include_router(self, router: object) -> None:
        self.routers.append(router)

    async def start_polling(self, bot: object) -> None:
        self.polled_bots.append(bot)
        await asyncio.sleep(0)


class FakeDelayedUnpinRunner:
    def __init__(self) -> None:
        self.started = False
        self.stop_event: asyncio.Event | None = None

    async def run_forever(self, *, stop_event: asyncio.Event | None = None) -> None:
        self.started = True
        self.stop_event = stop_event
        if stop_event is not None:
            await stop_event.wait()


@pytest.mark.asyncio
async def test_run_bot_polling_includes_router_starts_polling_and_stops_background_runners() -> None:
    polling_module = importlib.import_module("telegram_ads.bot.polling")
    dispatcher = FakeDispatcher()
    unpin_runner = FakeDelayedUnpinRunner()
    schedule_runner = FakeDelayedUnpinRunner()
    runtime = SimpleNamespace(
        bot=object(),
        engine=object(),
        application=SimpleNamespace(router=object()),
        delayed_unpin_runner=unpin_runner,
        schedule_runner=schedule_runner,
    )

    await polling_module.run_bot_polling(
        runtime,
        dispatcher=dispatcher,
        initialize_database=False,
    )

    assert dispatcher.routers == [runtime.application.router]
    assert dispatcher.polled_bots == [runtime.bot]
    assert unpin_runner.started is True
    assert unpin_runner.stop_event is not None
    assert unpin_runner.stop_event.is_set() is True
    assert schedule_runner.started is True
    assert schedule_runner.stop_event is not None
    assert schedule_runner.stop_event.is_set() is True


def test_bot_module_entrypoint_exposes_polling_run() -> None:
    main_module = importlib.import_module("telegram_ads.bot.__main__")
    polling_module = importlib.import_module("telegram_ads.bot.polling")

    assert main_module.run is polling_module.run
