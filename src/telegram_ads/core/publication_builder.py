"""Helpers for building publication payload plans."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import Any

from telegram_ads.core.ad_rules import validate_ad_payload

TELEGRAM_CAPTION_LIMIT = 1024
RICH_MEDIA_ITEM_LIMIT = 3
_SAFE_TELEGRAM_HTML_TAG = re.compile(
    r"</?(?:b|strong|i|em|u|s|strike|del|code|pre|blockquote|tg-spoiler)>|</a>"
)
_SAFE_TELEGRAM_HTML_LINK = re.compile(r'<a\s+href="(https?://[^"\s<>]+)">')


@dataclass(slots=True)
class PublicationPlan:
    """Normalized publication plan before sending to Telegram."""

    messages: list[dict[str, Any]]


def build_publication_plan(
    *,
    text: str,
    media_type: str,
    media_files: list[dict[str, Any]],
    location_type: str | None,
    location_value: str | None,
    parse_mode: str | None = "HTML",
) -> PublicationPlan:
    """Build a normalized sequence of publication messages."""

    has_location = bool(location_type and location_value)
    has_document = any(item.get("type") == "document" for item in media_files)
    has_audio = any(item.get("type") == "audio" for item in media_files)
    album_item_types = [str(item.get("type")) for item in media_files]

    validate_ad_payload(
        media_type=media_type,
        has_location=has_location,
        has_document=has_document,
        has_audio=has_audio,
        album_item_types=album_item_types,
    )

    messages: list[dict[str, Any]] = []
    formatted_text = format_telegram_html(text) if parse_mode == "HTML" else text
    use_media_caption = len(formatted_text) <= TELEGRAM_CAPTION_LIMIT

    if media_type == "text":
        messages.append({"type": "text", "text": formatted_text, "parse_mode": parse_mode})
    elif media_type == "album":
        if not use_media_caption and _can_build_rich_media_message(
            media_type=media_type,
            media_files=media_files,
        ):
            messages.append({"type": "rich", "html": _build_rich_media_html(formatted_text, media_files)})
        elif not use_media_caption:
            messages.append({"type": "text", "text": formatted_text, "parse_mode": parse_mode})
            messages.append(
                {
                    "type": "album",
                    "caption": None,
                    "items": media_files,
                    "parse_mode": None,
                }
            )
        else:
            messages.append(
                {
                    "type": "album",
                    "caption": formatted_text,
                    "items": media_files,
                    "parse_mode": parse_mode,
                }
            )
    elif media_type in {"photo", "video", "document", "audio"}:
        if len(media_files) != 1:
            raise ValueError(f"{media_type} publication must contain exactly one media file.")
        if not use_media_caption and _can_build_rich_media_message(
            media_type=media_type,
            media_files=media_files,
        ):
            messages.append({"type": "rich", "html": _build_rich_media_html(formatted_text, media_files)})
        elif not use_media_caption:
            messages.append({"type": "text", "text": formatted_text, "parse_mode": parse_mode})
            messages.append(
                {
                    "type": media_type,
                    "caption": None,
                    "file": media_files[0],
                    "parse_mode": None,
                }
            )
        else:
            messages.append(
                {
                    "type": media_type,
                    "caption": formatted_text,
                    "file": media_files[0],
                    "parse_mode": parse_mode,
                }
            )
    else:
        raise ValueError(f"Unsupported media type: {media_type}")

    if has_location:
        if location_type == "telegram_location":
            messages.append({"type": "telegram_location", "value": location_value})
        else:
            messages.append({"type": "map_link", "value": location_value})

    return PublicationPlan(messages=messages)


def format_telegram_html(text: str) -> str:
    """Escape arbitrary input and preserve supported Telegram formatting."""

    markdown_links: list[tuple[str, str]] = []
    html_tags: list[str] = []

    def replace_html_link(match: re.Match[str]) -> str:
        html_tags.append(f'<a href="{html.escape(match.group(1), quote=True)}">')
        return f"@@TG_TAG_{len(html_tags) - 1}@@"

    def replace_html_tag(match: re.Match[str]) -> str:
        html_tags.append(match.group(0))
        return f"@@TG_TAG_{len(html_tags) - 1}@@"

    def replace_link(match: re.Match[str]) -> str:
        markdown_links.append((match.group(1), match.group(2)))
        return f"@@TG_LINK_{len(markdown_links) - 1}@@"

    protected = _SAFE_TELEGRAM_HTML_LINK.sub(replace_html_link, text)
    protected = _SAFE_TELEGRAM_HTML_TAG.sub(replace_html_tag, protected)
    protected = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", replace_link, protected)
    escaped = html.escape(protected, quote=False)

    for index, (label, url) in enumerate(markdown_links):
        link = f'<a href="{html.escape(url, quote=True)}">{html.escape(label, quote=False)}</a>'
        escaped = escaped.replace(f"@@TG_LINK_{index}@@", link)

    for index, tag in enumerate(html_tags):
        escaped = escaped.replace(f"@@TG_TAG_{index}@@", tag)

    return escaped


def _can_build_rich_media_message(*, media_type: str, media_files: list[dict[str, Any]]) -> bool:
    if media_type not in {"album", "photo", "video"}:
        return False
    if not media_files:
        return False
    # Large local sets still use Telegram's native album fallback. Once files
    # have public URLs, rich-message delivery keeps the whole ad in one post.
    if len(media_files) > RICH_MEDIA_ITEM_LIMIT and not all(item.get("public_url") for item in media_files):
        return False
    return all(item.get("type") in {"photo", "video"} and item.get("public_url") for item in media_files)


def _build_rich_media_html(formatted_text: str, media_files: list[dict[str, Any]]) -> str:
    media_html = "".join(_build_rich_media_tag(item) for item in media_files)
    if len(media_files) > 1:
        media_html = f"<tg-collage>{media_html}</tg-collage>"

    text_html = f"<p>{formatted_text.replace(chr(10), '<br/>')}</p>"
    return f"{media_html}{text_html}"


def _build_rich_media_tag(item: dict[str, Any]) -> str:
    public_url = html.escape(str(item["public_url"]), quote=True)
    if item["type"] == "photo":
        return f'<img src="{public_url}"/>'
    if item["type"] == "video":
        return f'<video src="{public_url}"></video>'
    raise ValueError(f"Unsupported rich media item type: {item['type']}")
