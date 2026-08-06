from __future__ import annotations

import pytest


class FakeTelegramMessage:
    def __init__(self, message_id: int, from_user: object | None = None) -> None:
        self.message_id = message_id
        self.from_user = from_user


class FakeUser:
    def __init__(self, user_id: int) -> None:
        self.id = user_id


class FakeChat:
    def __init__(self, pinned_message: FakeTelegramMessage | None = None) -> None:
        self.pinned_message = pinned_message


class FakeTelegramBot:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self._message_id = 500
        self.me = FakeUser(42)
        self.chat = FakeChat()

    def _next_message(self) -> FakeTelegramMessage:
        self._message_id += 1
        return FakeTelegramMessage(self._message_id)

    async def send_message(self, **kwargs) -> FakeTelegramMessage:
        self.calls.append(("send_message", kwargs))
        return self._next_message()

    async def send_photo(self, **kwargs) -> FakeTelegramMessage:
        self.calls.append(("send_photo", kwargs))
        return self._next_message()

    async def send_video(self, **kwargs) -> FakeTelegramMessage:
        self.calls.append(("send_video", kwargs))
        return self._next_message()

    async def send_document(self, **kwargs) -> FakeTelegramMessage:
        self.calls.append(("send_document", kwargs))
        return self._next_message()

    async def send_audio(self, **kwargs) -> FakeTelegramMessage:
        self.calls.append(("send_audio", kwargs))
        return self._next_message()

    async def send_media_group(self, **kwargs) -> list[FakeTelegramMessage]:
        self.calls.append(("send_media_group", kwargs))
        return [self._next_message(), self._next_message()]

    async def send_location(self, **kwargs) -> FakeTelegramMessage:
        self.calls.append(("send_location", kwargs))
        return self._next_message()

    async def delete_message(self, **kwargs) -> bool:
        self.calls.append(("delete_message", kwargs))
        return True

    async def pin_chat_message(self, **kwargs) -> bool:
        self.calls.append(("pin_chat_message", kwargs))
        return True

    async def unpin_chat_message(self, **kwargs) -> bool:
        self.calls.append(("unpin_chat_message", kwargs))
        return True

    async def get_chat(self, **kwargs) -> FakeChat:
        self.calls.append(("get_chat", kwargs))
        return self.chat

    async def get_me(self) -> FakeUser:
        self.calls.append(("get_me", {}))
        return self.me


@pytest.mark.asyncio
async def test_telegram_gateway_sends_text_media_album_location_and_deletes() -> None:
    gateway_module = __import__(
        "telegram_ads.bot.telegram_gateway",
        fromlist=["TelegramGateway"],
    )
    bot = FakeTelegramBot()
    gateway = gateway_module.TelegramGateway(bot)

    text_id = await gateway.send_text(-1001, {"type": "text", "text": "Hello"})
    photo_id = await gateway.send_media(
        -1001,
        {"type": "photo", "caption": "Photo", "file": {"file_id": "photo_1"}},
    )
    album_id = await gateway.send_album(
        -1001,
        {
            "type": "album",
            "caption": "Album",
            "items": [
                {"type": "photo", "file_id": "photo_1"},
                {"type": "video", "file_id": "video_1"},
            ],
        },
    )
    location_id = await gateway.send_location(
        -1001,
        {"type": "telegram_location", "value": "36.8,34.63"},
    )
    deleted = await gateway.delete_message(-1001, 777)
    pinned = await gateway.pin_message(-1001, 501)
    unpinned = await gateway.unpin_message(-1001, 501)

    assert [text_id, photo_id, album_id, location_id] == [501, 502, 503, 505]
    assert deleted is True
    assert pinned is True
    assert unpinned is True
    assert [call[0] for call in bot.calls] == [
        "send_message",
        "send_photo",
        "send_media_group",
        "send_location",
        "delete_message",
        "pin_chat_message",
        "unpin_chat_message",
    ]
    assert bot.calls[-2][1] == {
        "chat_id": -1001,
        "message_id": 501,
        "disable_notification": True,
    }


@pytest.mark.asyncio
async def test_telegram_gateway_sends_parse_mode_and_local_uploads(tmp_path) -> None:
    gateway_module = __import__(
        "telegram_ads.bot.telegram_gateway",
        fromlist=["TelegramGateway"],
    )
    bot = FakeTelegramBot()
    gateway = gateway_module.TelegramGateway(bot)
    upload = tmp_path / "photo.jpg"
    upload.write_bytes(b"fake-image-bytes")

    await gateway.send_text(
        -1001,
        {"type": "text", "text": "<b>Example Advertiser</b>", "parse_mode": "HTML"},
    )
    await gateway.send_media(
        -1001,
        {
            "type": "photo",
            "caption": "<b>Photo caption</b>",
            "parse_mode": "HTML",
            "file": {"source": "local_upload", "path": str(upload)},
        },
    )

    text_call = bot.calls[0][1]
    photo_call = bot.calls[1][1]

    assert text_call["parse_mode"] == "HTML"
    assert photo_call["parse_mode"] == "HTML"
    assert str(photo_call["photo"].path) == str(upload)


@pytest.mark.asyncio
async def test_telegram_gateway_sends_map_link_as_text() -> None:
    gateway_module = __import__(
        "telegram_ads.bot.telegram_gateway",
        fromlist=["TelegramGateway"],
    )
    bot = FakeTelegramBot()
    gateway = gateway_module.TelegramGateway(bot)

    message_id = await gateway.send_media(
        -1001,
        {"type": "map_link", "value": "https://maps.example/location"},
    )

    assert message_id == 501
    assert bot.calls[0][0] == "send_message"
    assert bot.calls[0][1]["text"] == "https://maps.example/location"


@pytest.mark.asyncio
async def test_telegram_gateway_reads_pin_state() -> None:
    gateway_module = __import__(
        "telegram_ads.bot.telegram_gateway",
        fromlist=["TelegramGateway"],
    )
    bot = FakeTelegramBot()
    gateway = gateway_module.TelegramGateway(bot)

    bot.chat = FakeChat()
    no_pin = await gateway.get_pin_state(-1001)

    bot.chat = FakeChat(FakeTelegramMessage(777, from_user=FakeUser(999)))
    foreign_pin = await gateway.get_pin_state(-1001)

    bot.chat = FakeChat(FakeTelegramMessage(778, from_user=FakeUser(42)))
    bot_pin = await gateway.get_pin_state(-1001)

    assert no_pin == {"bot_pinned_message_id": None, "foreign_pin_exists": False}
    assert foreign_pin == {"bot_pinned_message_id": None, "foreign_pin_exists": True}
    assert bot_pin == {"bot_pinned_message_id": 778, "foreign_pin_exists": False}
