"""Delayed unpinning workflow for pinned publication logs."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from telegram_ads.storage.models import PublicationLog
from telegram_ads.storage.repositories.publication_log import PublicationLogRepository


class UnpinGateway(Protocol):
    async def unpin_message(self, chat_id: int, message_id: int) -> bool: ...


@dataclass(slots=True)
class PinningUnpinResult:
    processed: int
    unpinned: int
    failed: int


class PinningUnpinService:
    """Unpin expired Telegram pins and persist the result in publication logs."""

    def __init__(self, *, session: AsyncSession, gateway: UnpinGateway) -> None:
        self._gateway = gateway
        self._log_repository = PublicationLogRepository(session)

    async def unpin_expired(self, *, now: datetime) -> PinningUnpinResult:
        logs = await self._log_repository.list_expired_pinned(now=now)
        unpinned = 0
        failed = 0

        for log in logs:
            if await self._unpin_one(log):
                await self._log_repository.mark_unpinned(log.id, unpinned_at=now)
                unpinned += 1
            else:
                failed += 1

        return PinningUnpinResult(
            processed=len(logs),
            unpinned=unpinned,
            failed=failed,
        )

    async def _unpin_one(self, log: PublicationLog) -> bool:
        if log.chat.telegram_chat_id is None or log.telegram_message_id is None:
            return False

        try:
            return await self._gateway.unpin_message(
                log.chat.telegram_chat_id,
                log.telegram_message_id,
            )
        except Exception:
            return False
