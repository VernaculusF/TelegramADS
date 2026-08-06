"""Execution of normalized publication plans via an abstract gateway."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from telegram_ads.core.publication_builder import PublicationPlan


class PublicationGateway(Protocol):
    async def send_text(self, chat_id: int, payload: dict[str, Any]) -> int: ...
    async def send_rich_message(self, chat_id: int, payload: dict[str, Any]) -> int: ...
    async def send_album(self, chat_id: int, payload: dict[str, Any]) -> int: ...
    async def send_media(self, chat_id: int, payload: dict[str, Any]) -> int: ...
    async def send_location(self, chat_id: int, payload: dict[str, Any]) -> int: ...
    async def pin_message(self, chat_id: int, message_id: int) -> bool: ...
    async def unpin_message(self, chat_id: int, message_id: int) -> bool: ...


@dataclass(slots=True)
class PublicationSendResult:
    """Result of publication plan execution."""

    sent_message_ids: list[int]


class PublicationSender:
    """Send a publication plan through a gateway implementation."""

    def __init__(self, gateway: PublicationGateway) -> None:
        self._gateway = gateway

    async def send_plan(self, *, chat_id: int, plan: PublicationPlan) -> PublicationSendResult:
        sent_message_ids: list[int] = []

        for message in plan.messages:
            message_type = message["type"]
            if message_type == "text":
                message_id = await self._gateway.send_text(chat_id, message)
            elif message_type == "rich":
                message_id = await self._gateway.send_rich_message(chat_id, message)
            elif message_type == "album":
                message_id = await self._gateway.send_album(chat_id, message)
            elif message_type in {"photo", "video", "document", "audio", "map_link"}:
                message_id = await self._gateway.send_media(chat_id, message)
            elif message_type == "telegram_location":
                message_id = await self._gateway.send_location(chat_id, message)
            else:
                raise ValueError(f"Unsupported publication message type: {message_type}")

            sent_message_ids.append(message_id)

        return PublicationSendResult(sent_message_ids=sent_message_ids)
