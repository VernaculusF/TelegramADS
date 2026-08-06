from __future__ import annotations

from datetime import datetime, timedelta, timezone


def test_scheduler_selects_less_recent_advertiser_when_slot_allows() -> None:
    planner_module = __import__("telegram_ads.scheduler.planner", fromlist=["select_ad_for_slot"])

    slot_time = datetime(2026, 7, 3, 12, 0, tzinfo=timezone.utc)
    candidates = [
        {
            "ad_id": 1,
            "advertiser_id": 10,
            "chat_id": 100,
            "is_active": True,
            "is_archived": False,
            "advertiser_active": True,
            "weekly_ad_publications": 0,
            "weekly_advertiser_publications": 2,
            "weekly_limit": 3,
            "advertiser_weekly_limit": 5,
            "last_chat_publication_at": slot_time - timedelta(hours=3),
            "last_advertiser_publication_at": slot_time - timedelta(hours=1),
        },
        {
            "ad_id": 2,
            "advertiser_id": 20,
            "chat_id": 100,
            "is_active": True,
            "is_archived": False,
            "advertiser_active": True,
            "weekly_ad_publications": 0,
            "weekly_advertiser_publications": 1,
            "weekly_limit": 3,
            "advertiser_weekly_limit": 5,
            "last_chat_publication_at": slot_time - timedelta(hours=3),
            "last_advertiser_publication_at": slot_time - timedelta(hours=4),
        },
    ]

    selected = planner_module.select_ad_for_slot(
        candidates=candidates,
        slot_time=slot_time,
        minimum_interval_minutes=30,
    )

    assert selected is not None
    assert selected["ad_id"] == 2


def test_scheduler_skips_candidates_that_violate_limits_or_interval() -> None:
    planner_module = __import__("telegram_ads.scheduler.planner", fromlist=["select_ad_for_slot"])

    slot_time = datetime(2026, 7, 3, 12, 0, tzinfo=timezone.utc)
    candidates = [
        {
            "ad_id": 1,
            "advertiser_id": 10,
            "chat_id": 100,
            "is_active": True,
            "is_archived": False,
            "advertiser_active": True,
            "weekly_ad_publications": 3,
            "weekly_advertiser_publications": 1,
            "weekly_limit": 3,
            "advertiser_weekly_limit": 5,
            "last_chat_publication_at": slot_time - timedelta(hours=3),
            "last_advertiser_publication_at": slot_time - timedelta(hours=3),
        },
        {
            "ad_id": 2,
            "advertiser_id": 20,
            "chat_id": 100,
            "is_active": True,
            "is_archived": False,
            "advertiser_active": True,
            "weekly_ad_publications": 0,
            "weekly_advertiser_publications": 5,
            "weekly_limit": 3,
            "advertiser_weekly_limit": 5,
            "last_chat_publication_at": slot_time - timedelta(hours=3),
            "last_advertiser_publication_at": slot_time - timedelta(hours=3),
        },
        {
            "ad_id": 3,
            "advertiser_id": 30,
            "chat_id": 100,
            "is_active": True,
            "is_archived": False,
            "advertiser_active": True,
            "weekly_ad_publications": 0,
            "weekly_advertiser_publications": 0,
            "weekly_limit": 3,
            "advertiser_weekly_limit": 5,
            "last_chat_publication_at": slot_time - timedelta(minutes=10),
            "last_advertiser_publication_at": slot_time - timedelta(hours=3),
        },
    ]

    selected = planner_module.select_ad_for_slot(
        candidates=candidates,
        slot_time=slot_time,
        minimum_interval_minutes=30,
    )

    assert selected is None


def test_scheduler_avoids_same_advertiser_if_alternative_exists() -> None:
    planner_module = __import__("telegram_ads.scheduler.planner", fromlist=["select_ad_for_slot"])

    slot_time = datetime(2026, 7, 3, 12, 0, tzinfo=timezone.utc)
    candidates = [
        {
            "ad_id": 1,
            "advertiser_id": 10,
            "chat_id": 100,
            "is_active": True,
            "is_archived": False,
            "advertiser_active": True,
            "weekly_ad_publications": 0,
            "weekly_advertiser_publications": 1,
            "weekly_limit": 3,
            "advertiser_weekly_limit": 5,
            "last_chat_publication_at": slot_time - timedelta(hours=2),
            "last_advertiser_publication_at": slot_time - timedelta(minutes=20),
        },
        {
            "ad_id": 2,
            "advertiser_id": 20,
            "chat_id": 100,
            "is_active": True,
            "is_archived": False,
            "advertiser_active": True,
            "weekly_ad_publications": 0,
            "weekly_advertiser_publications": 1,
            "weekly_limit": 3,
            "advertiser_weekly_limit": 5,
            "last_chat_publication_at": slot_time - timedelta(hours=2),
            "last_advertiser_publication_at": slot_time - timedelta(hours=5),
        },
    ]

    selected = planner_module.select_ad_for_slot(
        candidates=candidates,
        slot_time=slot_time,
        minimum_interval_minutes=30,
    )

    assert selected is not None
    assert selected["advertiser_id"] == 20
