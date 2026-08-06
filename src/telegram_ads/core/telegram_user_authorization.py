"""QR authorization for a Telegram administrator account."""

from __future__ import annotations

import asyncio
import base64
import io
from collections.abc import Callable
from pathlib import Path
from typing import Any

import qrcode
from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError


class TelegramUserAuthorizationManager:
    """Keep a short-lived QR login flow and a persistent MTProto session."""

    def __init__(
        self,
        *,
        api_id: int,
        api_hash: str,
        session_path: str,
        client_factory: Callable[..., Any] = TelegramClient,
    ) -> None:
        path = Path(session_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._client = client_factory(str(path), api_id, api_hash)
        self._wait_task: asyncio.Task[None] | None = None
        self.status = "disconnected"
        self.qr_data_url: str | None = None
        self.account_label: str | None = None
        self.error: str | None = None

    async def refresh(self) -> None:
        await self._client.connect()
        if await self._client.is_user_authorized():
            await self._set_authorized()
        elif self.status == "authorized":
            self.status = "disconnected"
            self.account_label = None

    async def start(self) -> None:
        await self.refresh()
        if self.status == "authorized":
            return
        if self._wait_task is not None and not self._wait_task.done():
            self._wait_task.cancel()

        self.error = None
        qr_login = await self._client.qr_login()
        self.qr_data_url = _make_qr_data_url(qr_login.url)
        self.status = "waiting_for_scan"
        self._wait_task = asyncio.create_task(self._wait_for_login(qr_login))

    async def submit_password(self, password: str) -> None:
        if self.status != "password_required":
            raise RuntimeError("Telegram cloud password is not currently required.")
        try:
            await self._client.sign_in(password=password)
        except Exception as error:
            self.error = str(error)
            raise
        await self._set_authorized()

    async def disconnect_account(self) -> None:
        await self.refresh()
        if await self._client.is_user_authorized():
            await self._client.log_out()
        self.status = "disconnected"
        self.qr_data_url = None
        self.account_label = None
        self.error = None

    async def delete_message(
        self,
        chat_id: int,
        message_id: int,
        *,
        chat_username: str | None = None,
    ) -> bool:
        await self.refresh()
        if self.status != "authorized":
            raise RuntimeError("Telegram administrator account is not authorized.")
        if not chat_username:
            raise ValueError(f"Chat {chat_id} has no public username for MTProto deletion.")
        await self._client.delete_messages(
            f"@{chat_username.lstrip('@')}",
            [message_id],
            revoke=True,
        )
        return True

    async def close(self) -> None:
        if self._wait_task is not None and not self._wait_task.done():
            self._wait_task.cancel()
        await self._client.disconnect()

    async def _wait_for_login(self, qr_login: Any) -> None:
        try:
            await qr_login.wait(timeout=120)
        except SessionPasswordNeededError:
            self.status = "password_required"
            self.qr_data_url = None
        except TimeoutError:
            self.status = "expired"
            self.qr_data_url = None
        except Exception as error:  # noqa: BLE001 - Telethon exposes multiple RPC errors.
            self.status = "error"
            self.error = str(error)
            self.qr_data_url = None
        else:
            await self._set_authorized()

    async def _set_authorized(self) -> None:
        account = await self._client.get_me()
        username = getattr(account, "username", None)
        name = " ".join(
            part for part in (getattr(account, "first_name", None), getattr(account, "last_name", None)) if part
        ).strip()
        self.account_label = f"@{username}" if username else name or str(account.id)
        self.status = "authorized"
        self.qr_data_url = None
        self.error = None


def _make_qr_data_url(value: str) -> str:
    image = qrcode.make(value)
    output = io.BytesIO()
    image.save(output, format="PNG")
    encoded = base64.b64encode(output.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"
