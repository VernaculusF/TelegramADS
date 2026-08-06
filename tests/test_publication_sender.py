from __future__ import annotations

import pytest


class FakeGateway:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int, dict]] = []
        self._message_id = 100

    async def send_text(self, chat_id: int, payload: dict) -> int:
        self.calls.append(("text", chat_id, payload))
        self._message_id += 1
        return self._message_id

    async def send_rich_message(self, chat_id: int, payload: dict) -> int:
        self.calls.append(("rich", chat_id, payload))
        self._message_id += 1
        return self._message_id

    async def send_album(self, chat_id: int, payload: dict) -> int:
        self.calls.append(("album", chat_id, payload))
        self._message_id += 1
        return self._message_id

    async def send_media(self, chat_id: int, payload: dict) -> int:
        self.calls.append((payload["type"], chat_id, payload))
        self._message_id += 1
        return self._message_id

    async def send_location(self, chat_id: int, payload: dict) -> int:
        self.calls.append(("telegram_location", chat_id, payload))
        self._message_id += 1
        return self._message_id


@pytest.mark.asyncio
async def test_publication_sender_executes_text_and_location_plan() -> None:
    builder_module = __import__(
        "telegram_ads.core.publication_builder",
        fromlist=["build_publication_plan"],
    )
    sender_module = __import__(
        "telegram_ads.core.publication_sender",
        fromlist=["PublicationSender"],
    )

    plan = builder_module.build_publication_plan(
        text="Transfer 24/7",
        media_type="text",
        media_files=[],
        location_type="telegram_location",
        location_value="36.8,34.63",
    )
    gateway = FakeGateway()
    sender = sender_module.PublicationSender(gateway=gateway)

    result = await sender.send_plan(chat_id=-100700, plan=plan)

    assert result.sent_message_ids == [101, 102]
    assert gateway.calls[0][0] == "text"
    assert gateway.calls[1][0] == "telegram_location"


@pytest.mark.asyncio
async def test_publication_sender_executes_album_plan() -> None:
    builder_module = __import__(
        "telegram_ads.core.publication_builder",
        fromlist=["build_publication_plan"],
    )
    sender_module = __import__(
        "telegram_ads.core.publication_sender",
        fromlist=["PublicationSender"],
    )

    plan = builder_module.build_publication_plan(
        text="Album post",
        media_type="album",
        media_files=[
            {"type": "photo", "file_id": "photo_1"},
            {"type": "video", "file_id": "video_1"},
        ],
        location_type=None,
        location_value=None,
    )
    gateway = FakeGateway()
    sender = sender_module.PublicationSender(gateway=gateway)

    result = await sender.send_plan(chat_id=-100701, plan=plan)

    assert result.sent_message_ids == [101]
    assert gateway.calls[0][0] == "album"


@pytest.mark.asyncio
async def test_publication_sender_executes_rich_message_plan() -> None:
    sender_module = __import__(
        "telegram_ads.core.publication_sender",
        fromlist=["PublicationSender"],
    )
    builder_module = __import__(
        "telegram_ads.core.publication_builder",
        fromlist=["PublicationPlan"],
    )

    plan = builder_module.PublicationPlan(
        messages=[{"type": "rich", "html": "<tg-collage></tg-collage><p>Text</p>"}]
    )
    gateway = FakeGateway()
    sender = sender_module.PublicationSender(gateway=gateway)

    result = await sender.send_plan(chat_id=-100703, plan=plan)

    assert result.sent_message_ids == [101]
    assert gateway.calls == [("rich", -100703, plan.messages[0])]


@pytest.mark.asyncio
async def test_publication_sender_rejects_unknown_message_type() -> None:
    sender_module = __import__(
        "telegram_ads.core.publication_sender",
        fromlist=["PublicationSender", "PublicationSendResult"],
    )
    builder_module = __import__(
        "telegram_ads.core.publication_builder",
        fromlist=["PublicationPlan"],
    )

    gateway = FakeGateway()
    sender = sender_module.PublicationSender(gateway=gateway)
    plan = builder_module.PublicationPlan(messages=[{"type": "weird", "value": "x"}])

    with pytest.raises(ValueError):
        await sender.send_plan(chat_id=-100702, plan=plan)
