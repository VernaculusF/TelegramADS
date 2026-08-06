from __future__ import annotations

import pytest


@pytest.mark.asyncio
async def test_combined_gateway_uses_user_fallback_after_bot_api_rejection() -> None:
    module = __import__(
        "telegram_ads.core.message_removal_gateway",
        fromlist=["BotApiWithUserFallbackGateway"],
    )

    class RejectingBotGateway:
        async def delete_message(self, *args, **kwargs) -> bool:
            raise RuntimeError("message can't be deleted")

    class UserGateway:
        def __init__(self) -> None:
            self.calls: list[tuple[int, int, str | None]] = []

        async def delete_message(
            self,
            chat_id: int,
            message_id: int,
            *,
            chat_username: str | None = None,
        ) -> bool:
            self.calls.append((chat_id, message_id, chat_username))
            return True

    fallback = UserGateway()
    gateway = module.BotApiWithUserFallbackGateway(
        primary=RejectingBotGateway(),
        fallback=fallback,
    )

    assert await gateway.delete_message(-100123, 777, chat_username="public_chat") is True
    assert fallback.calls == [(-100123, 777, "public_chat")]
