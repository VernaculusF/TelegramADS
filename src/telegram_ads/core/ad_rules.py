"""Rules for advertisement payload validation."""

from __future__ import annotations


def validate_ad_payload(
    *,
    media_type: str,
    has_location: bool,
    has_document: bool,
    has_audio: bool,
    album_item_types: list[str],
) -> None:
    """Validate supported media combinations for an ad payload."""

    if media_type == "album":
        allowed_album_types = {"photo", "video"}
        if has_location:
            raise ValueError("Album publications cannot include location in the same payload.")
        if has_document or has_audio:
            raise ValueError("Album publications cannot include document or audio payloads.")
        invalid_items = [item for item in album_item_types if item not in allowed_album_types]
        if invalid_items:
            raise ValueError("Album can contain only photo and video items.")

