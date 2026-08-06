"""Combined Bot API and administrator MTProto deletion gateway."""

from __future__ import annotations

import logging
from typing import Any


logger = logging.getLogger(__name__)


class BotApiWithUserFallbackGateway:
    """Use the authorized administrator account when Bot API rejects deletion."""

    def __init__(self, *, primary: Any, fallback: Any) -> None:
        self._primary = primary
        self._fallback = fallback

    async def delete_message(
        self,
        chat_id: int,
        message_id: int,
        *,
        chat_username: str | None = None,
    ) -> bool:
        try:
            deleted = await self._primary.delete_message(
                chat_id,
                message_id,
                chat_username=chat_username,
            )
        except Exception as error:  # noqa: BLE001 - adapters expose API-specific errors.
            logger.warning(
                "Bot API deletion failed for message %s in chat %s; trying user MTProto: %s",
                message_id,
                chat_id,
                error,
            )
        else:
            if deleted:
                return True

        return await self._fallback.delete_message(
            chat_id,
            message_id,
            chat_username=chat_username,
        )
