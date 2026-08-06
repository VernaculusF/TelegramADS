"""Pure planning helpers for publication slot selection."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any


def _normalize_datetime(value: datetime | None, fallback_tz: datetime) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=fallback_tz.tzinfo or UTC)
    return value


def _is_chat_interval_valid(
    *,
    slot_time: datetime,
    last_chat_publication_at: datetime | None,
    minimum_interval_minutes: int,
) -> bool:
    normalized_last_publication = _normalize_datetime(last_chat_publication_at, slot_time)
    if normalized_last_publication is None:
        return True
    return slot_time - normalized_last_publication >= timedelta(minutes=minimum_interval_minutes)


def _is_candidate_valid(candidate: dict[str, Any], slot_time: datetime, minimum_interval_minutes: int) -> bool:
    if not candidate["is_active"] or candidate["is_archived"] or not candidate["advertiser_active"]:
        return False
    advertiser_end_date = candidate.get("advertiser_end_date")
    if advertiser_end_date is not None and slot_time.date() > advertiser_end_date:
        return False

    weekly_limit = int(candidate["weekly_limit"] or 0)
    advertiser_weekly_limit = int(candidate["advertiser_weekly_limit"] or 0)

    if weekly_limit and int(candidate["weekly_ad_publications"]) >= weekly_limit:
        return False
    if advertiser_weekly_limit and int(candidate["weekly_advertiser_publications"]) >= advertiser_weekly_limit:
        return False

    return _is_chat_interval_valid(
        slot_time=slot_time,
        last_chat_publication_at=candidate.get("last_chat_publication_at"),
        minimum_interval_minutes=minimum_interval_minutes,
    )


def select_ad_for_slot(
    *,
    candidates: list[dict[str, Any]],
    slot_time: datetime,
    minimum_interval_minutes: int,
) -> dict[str, Any] | None:
    """Select the best ad candidate for a publication slot."""

    valid_candidates = [
        candidate
        for candidate in candidates
        if _is_candidate_valid(
            candidate,
            slot_time=slot_time,
            minimum_interval_minutes=minimum_interval_minutes,
        )
    ]
    if not valid_candidates:
        return None

    def sort_key(candidate: dict[str, Any]) -> tuple[int, datetime]:
        return (
            int(candidate["weekly_advertiser_publications"]),
            _normalize_datetime(
                candidate.get("last_advertiser_publication_at"),
                slot_time,
            )
            or datetime.min.replace(tzinfo=slot_time.tzinfo),
        )

    valid_candidates.sort(key=sort_key)
    return valid_candidates[0]
