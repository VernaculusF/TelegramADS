"""Publication orchestration with Telegram sending and log recording."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urljoin

from sqlalchemy.ext.asyncio import AsyncSession

from telegram_ads.config.settings import Settings
from telegram_ads.core.pinning_service import evaluate_pinning_action
from telegram_ads.core.publication_builder import build_publication_plan
from telegram_ads.core.publication_sender import PublicationGateway, PublicationSender
from telegram_ads.storage.models import Ad, Chat
from telegram_ads.storage.repositories.publication_log import PublicationLogRepository


@dataclass(slots=True)
class PublicationServiceResult:
    """Result of a publication operation."""

    success: bool
    telegram_message_ids: list[int]
    error_message: str | None = None


class PublicationService:
    """Send one ad to one chat and persist the publication result."""

    def __init__(self, *, session: AsyncSession, gateway: PublicationGateway) -> None:
        self._session = session
        self._gateway = gateway
        self._sender = PublicationSender(gateway)
        self._log_repository = PublicationLogRepository(session)

    async def publish_ad_to_chat(
        self,
        *,
        ad_id: int,
        chat_id: int,
        pin: bool = False,
        pin_duration_days: int | None = None,
        pin_until_next: bool = False,
    ) -> PublicationServiceResult:
        ad = await self._get_required_ad(ad_id)
        chat = await self._get_required_chat(chat_id)
        media_files = self._load_media_files(ad.media_path)
        settings = Settings()
        public_media_base_url = settings.web_public_base_url.strip()

        try:
            plan = build_publication_plan(
                text=ad.text,
                media_type=ad.media_type,
                media_files=self._with_public_media_urls(
                    media_files=media_files,
                    public_base_url=public_media_base_url,
                ),
                location_type=ad.location_type,
                location_value=ad.location_value,
                parse_mode=ad.parse_mode,
            )
            send_result = await self._sender.send_plan(
                chat_id=self._get_required_telegram_chat_id(chat),
                plan=plan,
            )
            pin_status = await self._apply_pinning(
                telegram_chat_id=self._get_required_telegram_chat_id(chat),
                message_id=send_result.sent_message_ids[0],
                should_pin=pin,
            )
        except Exception as exc:
            error_message = str(exc)
            await self._log_repository.record_error(
                ad_id=ad.id,
                advertiser_id=ad.advertiser_id,
                chat_id=chat.id,
                error_message=error_message,
            )
            return PublicationServiceResult(
                success=False,
                telegram_message_ids=[],
                error_message=error_message,
            )

        await self._log_repository.record_success(
            ad_id=ad.id,
            advertiser_id=ad.advertiser_id,
            chat_id=chat.id,
            telegram_message_id=send_result.sent_message_ids[0],
            telegram_message_ids=send_result.sent_message_ids,
            pin_status=pin_status,
            pin_expires_at=self._build_pin_expires_at(
                pin_status=pin_status,
                pin_duration_days=pin_duration_days,
                pin_until_next=pin_until_next,
            ),
        )
        return PublicationServiceResult(
            success=True,
            telegram_message_ids=send_result.sent_message_ids,
        )

    async def _apply_pinning(
        self,
        *,
        telegram_chat_id: int,
        message_id: int,
        should_pin: bool,
    ) -> str:
        if not should_pin:
            return "not_pinned"

        pin_state = await self._get_pin_state(telegram_chat_id)
        decision = evaluate_pinning_action(
            should_pin=True,
            current_bot_pinned_message_id=pin_state["bot_pinned_message_id"],
            current_foreign_pin_exists=pin_state["foreign_pin_exists"],
            new_message_id=message_id,
        )
        if decision.action == "pin" and decision.pin_message_id is not None:
            await self._gateway.pin_message(telegram_chat_id, decision.pin_message_id)
            return "pinned"
        if decision.action == "replace":
            if decision.unpin_message_id is not None:
                await self._gateway.unpin_message(telegram_chat_id, decision.unpin_message_id)
            if decision.pin_message_id is not None:
                await self._gateway.pin_message(telegram_chat_id, decision.pin_message_id)
            return "pinned"
        if decision.action == "skip" and decision.reason == "foreign_pin_exists":
            return "pin_skipped_foreign"
        return "not_pinned"

    async def _get_pin_state(self, telegram_chat_id: int) -> dict[str, Any]:
        get_pin_state = getattr(self._gateway, "get_pin_state", None)
        if get_pin_state is None:
            return {"bot_pinned_message_id": None, "foreign_pin_exists": False}

        pin_state = await get_pin_state(telegram_chat_id)
        return {
            "bot_pinned_message_id": pin_state.get("bot_pinned_message_id"),
            "foreign_pin_exists": bool(pin_state.get("foreign_pin_exists")),
        }

    @staticmethod
    def _build_pin_expires_at(
        *,
        pin_status: str,
        pin_duration_days: int | None,
        pin_until_next: bool,
    ) -> datetime | None:
        if pin_status != "pinned" or pin_until_next:
            return None
        return datetime.now(timezone.utc) + timedelta(days=max(pin_duration_days or 7, 1))

    async def _get_required_ad(self, ad_id: int) -> Ad:
        ad = await self._session.get(Ad, ad_id)
        if ad is None:
            raise ValueError(f"Ad not found: {ad_id}")
        return ad

    async def _get_required_chat(self, chat_id: int) -> Chat:
        chat = await self._session.get(Chat, chat_id)
        if chat is None:
            raise ValueError(f"Chat not found: {chat_id}")
        return chat

    @staticmethod
    def _get_required_telegram_chat_id(chat: Chat) -> int:
        if chat.telegram_chat_id is None:
            raise ValueError(f"Telegram chat id is not configured for chat: {chat.id}")
        return chat.telegram_chat_id

    @staticmethod
    def _load_media_files(media_path: str | None) -> list[dict[str, Any]]:
        if not media_path:
            return []

        parsed = json.loads(media_path)
        if isinstance(parsed, list):
            return parsed
        if isinstance(parsed, dict):
            return [parsed]
        raise ValueError("Ad media_path must contain a JSON object or list.")

    @staticmethod
    def _with_public_media_urls(
        *,
        media_files: list[dict[str, Any]],
        public_base_url: str,
    ) -> list[dict[str, Any]]:
        if not public_base_url:
            return media_files

        normalized_base_url = public_base_url.rstrip("/") + "/"
        enriched_files: list[dict[str, Any]] = []
        for media_file in media_files:
            enriched_file = dict(media_file)
            if not enriched_file.get("public_url"):
                if enriched_file.get("source") == "local_upload" and enriched_file.get("path"):
                    file_name = quote(Path(str(enriched_file["path"])).name)
                    enriched_file["public_url"] = urljoin(normalized_base_url, f"media/{file_name}")
                elif str(enriched_file.get("file_id", "")).startswith(("http://", "https://")):
                    enriched_file["public_url"] = str(enriched_file["file_id"])
            enriched_files.append(enriched_file)
        return enriched_files
