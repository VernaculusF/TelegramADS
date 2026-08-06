from __future__ import annotations


def test_publication_builder_creates_text_and_location_sequence() -> None:
    builder_module = __import__(
        "telegram_ads.core.publication_builder",
        fromlist=["build_publication_plan"],
    )

    plan = builder_module.build_publication_plan(
        text="Transfer 24/7",
        media_type="text",
        media_files=[],
        location_type="telegram_location",
        location_value="36.8000,34.6333",
    )

    assert len(plan.messages) == 2
    assert plan.messages[0]["type"] == "text"
    assert plan.messages[0]["parse_mode"] == "HTML"
    assert plan.messages[1]["type"] == "telegram_location"


def test_publication_builder_converts_markdown_links_to_telegram_html() -> None:
    builder_module = __import__(
        "telegram_ads.core.publication_builder",
        fromlist=["build_publication_plan"],
    )

    plan = builder_module.build_publication_plan(
        text="📍 [Наша локация](https://maps.example/place)",
        media_type="text",
        media_files=[],
        location_type=None,
        location_value=None,
    )

    assert plan.messages == [
        {
            "type": "text",
            "text": '📍 <a href="https://maps.example/place">Наша локация</a>',
            "parse_mode": "HTML",
        }
    ]


def test_publication_builder_preserves_supported_telegram_formatting_safely() -> None:
    builder_module = __import__(
        "telegram_ads.core.publication_builder",
        fromlist=["build_publication_plan"],
    )

    plan = builder_module.build_publication_plan(
        text='<b>bold</b> <i>italic</i> <u>underline</u> <s>strike</s> <code>code</code> <a href="https://example.com">link</a> <script>unsafe</script>',
        media_type="text",
        media_files=[],
        location_type=None,
        location_value=None,
    )

    assert plan.messages[0]["text"] == (
        "<b>bold</b> <i>italic</i> <u>underline</u> <s>strike</s> "
        "<code>code</code> <a href=\"https://example.com\">link</a> &lt;script&gt;unsafe&lt;/script&gt;"
    )

def test_publication_builder_creates_album_payload() -> None:
    builder_module = __import__(
        "telegram_ads.core.publication_builder",
        fromlist=["build_publication_plan"],
    )

    plan = builder_module.build_publication_plan(
        text="Photo set",
        media_type="album",
        media_files=[
            {"type": "photo", "file_id": "photo_1"},
            {"type": "video", "file_id": "video_1"},
        ],
        location_type=None,
        location_value=None,
    )

    assert len(plan.messages) == 1
    assert plan.messages[0]["type"] == "album"
    assert len(plan.messages[0]["items"]) == 2


def test_publication_builder_splits_long_media_caption_into_text_and_media() -> None:
    builder_module = __import__(
        "telegram_ads.core.publication_builder",
        fromlist=["build_publication_plan"],
    )
    long_text = "Example Advertiser " + ("long text " * 140)

    plan = builder_module.build_publication_plan(
        text=long_text,
        media_type="photo",
        media_files=[{"type": "photo", "file_id": "photo_1"}],
        location_type=None,
        location_value=None,
    )

    assert [message["type"] for message in plan.messages] == ["text", "photo"]
    assert plan.messages[0]["text"].startswith("Example Advertiser")
    assert plan.messages[1]["caption"] is None
    assert plan.messages[1]["parse_mode"] is None


def test_publication_builder_splits_long_album_caption_into_text_and_album() -> None:
    builder_module = __import__(
        "telegram_ads.core.publication_builder",
        fromlist=["build_publication_plan"],
    )
    long_text = "Album " + ("long text " * 140)

    plan = builder_module.build_publication_plan(
        text=long_text,
        media_type="album",
        media_files=[
            {"type": "photo", "file_id": "photo_1"},
            {"type": "video", "file_id": "video_1"},
        ],
        location_type=None,
        location_value=None,
    )

    assert [message["type"] for message in plan.messages] == ["text", "album"]
    assert plan.messages[1]["caption"] is None
    assert plan.messages[1]["parse_mode"] is None


def test_publication_builder_uses_rich_message_for_long_album_with_public_urls() -> None:
    builder_module = __import__(
        "telegram_ads.core.publication_builder",
        fromlist=["build_publication_plan"],
    )
    long_text = "Album " + ("long text " * 140)

    plan = builder_module.build_publication_plan(
        text=long_text,
        media_type="album",
        media_files=[
            {"type": "photo", "file_id": "photo_1", "public_url": "http://example.test/a.jpg"},
            {"type": "photo", "file_id": "photo_2", "public_url": "http://example.test/b.jpg"},
        ],
        location_type=None,
        location_value=None,
    )

    assert [message["type"] for message in plan.messages] == ["rich"]
    assert "<tg-collage>" in plan.messages[0]["html"]
    assert 'src="http://example.test/a.jpg"' in plan.messages[0]["html"]
    assert "Album long text" in plan.messages[0]["html"]


def test_publication_builder_uses_native_album_for_large_long_album_without_public_urls() -> None:
    builder_module = __import__(
        "telegram_ads.core.publication_builder",
        fromlist=["build_publication_plan"],
    )
    long_text = "Album " + ("long text " * 140)
    media_files = [
        {
            "type": "photo",
            "file_id": f"photo_{index}",
        }
        for index in range(10)
    ]

    plan = builder_module.build_publication_plan(
        text=long_text,
        media_type="album",
        media_files=media_files,
        location_type=None,
        location_value=None,
    )

    assert [message["type"] for message in plan.messages] == ["text", "album"]
    assert len(plan.messages[1]["items"]) == 10
    assert plan.messages[1]["caption"] is None


def test_publication_builder_keeps_ten_photos_in_one_rich_message() -> None:
    builder_module = __import__(
        "telegram_ads.core.publication_builder",
        fromlist=["build_publication_plan"],
    )
    plan = builder_module.build_publication_plan(
        text="Long ad " + ("content " * 180),
        media_type="album",
        media_files=[
            {
                "type": "photo",
                "public_url": f"https://files.example/{index}.jpg",
            }
            for index in range(10)
        ],
        location_type=None,
        location_value=None,
    )

    assert [message["type"] for message in plan.messages] == ["rich"]
    assert plan.messages[0]["html"].count("<img ") == 10


def test_publication_builder_keeps_nine_photos_and_video_in_one_rich_message() -> None:
    builder_module = __import__(
        "telegram_ads.core.publication_builder",
        fromlist=["build_publication_plan"],
    )
    plan = builder_module.build_publication_plan(
        text="Long ad " + ("content " * 180),
        media_type="album",
        media_files=[
            *[
                {
                    "type": "photo",
                    "public_url": f"https://files.example/{index}.jpg",
                }
                for index in range(9)
            ],
            {"type": "video", "public_url": "https://files.example/demo.mp4"},
        ],
        location_type=None,
        location_value=None,
    )

    assert [message["type"] for message in plan.messages] == ["rich"]
    assert plan.messages[0]["html"].count("<img ") == 9
    assert "<video " in plan.messages[0]["html"]


def test_publication_builder_rejects_unsupported_payload() -> None:
    builder_module = __import__(
        "telegram_ads.core.publication_builder",
        fromlist=["build_publication_plan"],
    )

    try:
        builder_module.build_publication_plan(
            text="Bad payload",
            media_type="album",
            media_files=[
                {"type": "document", "file_id": "doc_1"},
            ],
            location_type=None,
            location_value=None,
        )
    except ValueError:
        pass
    else:
        raise AssertionError("Expected unsupported payload to raise ValueError")
