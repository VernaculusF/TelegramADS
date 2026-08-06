"""Mass message removal service."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from telegram_ads.storage.models import PublicationLog
from telegram_ads.storage.repositories.publication_log import PublicationLogRepository


logger = logging.getLogger(__name__)


class MessageRemovalGateway(Protocol):
    async def delete_message(
        self,
        chat_id: int,
        message_id: int,
        *,
        chat_username: str | None = None,
    ) -> bool: ...


@dataclass(slots=True)
class MessageRemovalResult:
    """Result of a mass deletion operation."""

    deleted_count: int
    failed_count: int
    failed_message_ids: list[int]


class MessageRemovalService:
    """Delete advertiser messages through a gateway and update publication logs."""

    def __init__(self, *, session: AsyncSession, gateway: MessageRemovalGateway) -> None:
        self._session = session
        self._gateway = gateway
        self._log_repository = PublicationLogRepository(session)

    async def remove_advertiser_messages(
        self,
        *,
        advertiser_id: int,
        chat_id: int | None = None,
    ) -> MessageRemovalResult:
        statement = (
            select(PublicationLog)
            .options(selectinload(PublicationLog.chat))
            .where(
                PublicationLog.advertiser_id == advertiser_id,
                PublicationLog.status == "published",
                PublicationLog.telegram_message_id.is_not(None),
            )
        )
        if chat_id is not None:
            statement = statement.where(PublicationLog.chat_id == chat_id)

        logs = list((await self._session.scalars(statement)).all())
        deleted_count = 0
        failed_message_ids: list[int] = []
        for log in logs:
            if log.chat.telegram_chat_id is None:
                continue

            message_ids = self._get_log_message_ids(log)
            if not message_ids:
                continue

            log_deleted_count = 0
            for message_id in message_ids:
                try:
                    deleted = await self._gateway.delete_message(
                        log.chat.telegram_chat_id,
                        message_id,
                        chat_username=log.chat.username,
                    )
                except Exception:
                    logger.exception(
                        "Failed to delete Telegram message %s from chat %s",
                        message_id,
                        log.chat.telegram_chat_id,
                    )
                    deleted = False
                if deleted:
                    deleted_count += 1
                    log_deleted_count += 1
                else:
                    failed_message_ids.append(message_id)

            if log_deleted_count == len(message_ids):
                await self._log_repository.mark_deleted(log.id)

        return MessageRemovalResult(
            deleted_count=deleted_count,
            failed_count=len(failed_message_ids),
            failed_message_ids=failed_message_ids,
        )

    @staticmethod
    def _get_log_message_ids(log: PublicationLog) -> list[int]:
        if log.telegram_message_ids:
            try:
                parsed = json.loads(log.telegram_message_ids)
            except json.JSONDecodeError:
                parsed = []
            if isinstance(parsed, list):
                return [int(item) for item in parsed]

        if log.telegram_message_id is None:
            return []
        return [int(log.telegram_message_id)]
