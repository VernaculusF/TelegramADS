"""Telegram API gateway for normalized publication messages."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
import urllib.error
import urllib.request

from aiogram.types import FSInputFile, InputMediaPhoto, InputMediaVideo


class TelegramGateway:
    """Adapter between publication sender and aiogram Bot methods."""

    def __init__(self, bot: Any) -> None:
        self._bot = bot

    async def send_text(self, chat_id: int, payload: dict[str, Any]) -> int:
        message = await self._bot.send_message(
            chat_id=chat_id,
            text=payload["text"],
            parse_mode=payload.get("parse_mode"),
        )
        return int(message.message_id)

    async def send_rich_message(self, chat_id: int, payload: dict[str, Any]) -> int:
        token = getattr(self._bot, "token", None)
        if not token:
            raise ValueError("Bot token is required for sendRichMessage.")

        response_payload = await asyncio.to_thread(
            self._send_rich_message_request,
            token,
            chat_id,
            payload["html"],
        )
        return int(response_payload["result"]["message_id"])

    async def send_media(self, chat_id: int, payload: dict[str, Any]) -> int:
        message_type = payload["type"]

        if message_type == "map_link":
            message = await self._bot.send_message(chat_id=chat_id, text=payload["value"])
            return int(message.message_id)

        media_file = self._build_media_file(payload["file"])
        caption = payload.get("caption")
        parse_mode = payload.get("parse_mode")

        if message_type == "photo":
            message = await self._bot.send_photo(
                chat_id=chat_id,
                photo=media_file,
                caption=caption,
                parse_mode=parse_mode,
            )
        elif message_type == "video":
            message = await self._bot.send_video(
                chat_id=chat_id,
                video=media_file,
                caption=caption,
                parse_mode=parse_mode,
            )
        elif message_type == "document":
            message = await self._bot.send_document(
                chat_id=chat_id,
                document=media_file,
                caption=caption,
                parse_mode=parse_mode,
            )
        elif message_type == "audio":
            message = await self._bot.send_audio(
                chat_id=chat_id,
                audio=media_file,
                caption=caption,
                parse_mode=parse_mode,
            )
        else:
            raise ValueError(f"Unsupported Telegram media type: {message_type}")

        return int(message.message_id)

    async def send_album(self, chat_id: int, payload: dict[str, Any]) -> int:
        media = []
        caption = payload.get("caption")

        for index, item in enumerate(payload["items"]):
            item_caption = caption if index == 0 else None
            if item["type"] == "photo":
                media.append(
                    InputMediaPhoto(
                        media=self._build_media_file(item),
                        caption=item_caption,
                        parse_mode=payload.get("parse_mode") if index == 0 else None,
                    )
                )
            elif item["type"] == "video":
                media.append(
                    InputMediaVideo(
                        media=self._build_media_file(item),
                        caption=item_caption,
                        parse_mode=payload.get("parse_mode") if index == 0 else None,
                    )
                )
            else:
                raise ValueError(f"Unsupported Telegram album item type: {item['type']}")

        messages = await self._bot.send_media_group(chat_id=chat_id, media=media)
        if not messages:
            raise RuntimeError("Telegram returned an empty media group response")

        return int(messages[0].message_id)

    async def send_location(self, chat_id: int, payload: dict[str, Any]) -> int:
        latitude, longitude = self._parse_location(payload["value"])
        message = await self._bot.send_location(
            chat_id=chat_id,
            latitude=latitude,
            longitude=longitude,
        )
        return int(message.message_id)

    async def delete_message(
        self,
        chat_id: int,
        message_id: int,
        *,
        chat_username: str | None = None,
    ) -> bool:
        return bool(await self._bot.delete_message(chat_id=chat_id, message_id=message_id))

    async def pin_message(self, chat_id: int, message_id: int) -> bool:
        return bool(
            await self._bot.pin_chat_message(
                chat_id=chat_id,
                message_id=message_id,
                disable_notification=True,
            )
        )

    async def unpin_message(self, chat_id: int, message_id: int) -> bool:
        return bool(await self._bot.unpin_chat_message(chat_id=chat_id, message_id=message_id))

    async def get_pin_state(self, chat_id: int) -> dict[str, object]:
        chat = await self._bot.get_chat(chat_id=chat_id)
        pinned_message = getattr(chat, "pinned_message", None)
        if pinned_message is None:
            return {"bot_pinned_message_id": None, "foreign_pin_exists": False}

        pinned_from = getattr(pinned_message, "from_user", None)
        bot_user = await self._bot.get_me()
        if pinned_from is not None and getattr(pinned_from, "id", None) == getattr(bot_user, "id", None):
            return {
                "bot_pinned_message_id": int(pinned_message.message_id),
                "foreign_pin_exists": False,
            }

        return {"bot_pinned_message_id": None, "foreign_pin_exists": True}

    @staticmethod
    def _parse_location(value: str) -> tuple[float, float]:
        latitude_raw, longitude_raw = value.split(",", maxsplit=1)
        return float(latitude_raw.strip()), float(longitude_raw.strip())

    @staticmethod
    def _build_media_file(payload: dict[str, Any]) -> str | FSInputFile:
        if payload.get("source") == "local_upload":
            return FSInputFile(Path(payload["path"]))
        return str(payload["file_id"])

    @staticmethod
    def _send_rich_message_request(token: str, chat_id: int, html: str) -> dict[str, Any]:
        body = json.dumps(
            {
                "chat_id": chat_id,
                "rich_message": {"html": html},
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendRichMessage",
            data=body,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            payload = json.loads(error.read().decode("utf-8"))
            raise RuntimeError(payload.get("description", str(error))) from error

        if not payload.get("ok"):
            raise RuntimeError(payload.get("description", "sendRichMessage failed."))
        return payload
