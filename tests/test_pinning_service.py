from __future__ import annotations


def test_pinning_service_pins_over_foreign_pin() -> None:
    service_module = __import__(
        "telegram_ads.core.pinning_service",
        fromlist=["evaluate_pinning_action"],
    )

    result = service_module.evaluate_pinning_action(
        should_pin=True,
        current_bot_pinned_message_id=None,
        current_foreign_pin_exists=True,
        new_message_id=5001,
    )

    assert result.action == "pin"
    assert result.reason == "keep_existing_pins"
    assert result.pin_message_id == 5001
    assert result.unpin_message_id is None


def test_pinning_service_keeps_previous_bot_pin() -> None:
    service_module = __import__(
        "telegram_ads.core.pinning_service",
        fromlist=["evaluate_pinning_action"],
    )

    result = service_module.evaluate_pinning_action(
        should_pin=True,
        current_bot_pinned_message_id=4001,
        current_foreign_pin_exists=False,
        new_message_id=5002,
    )

    assert result.action == "pin"
    assert result.reason == "keep_existing_pins"
    assert result.unpin_message_id is None
    assert result.pin_message_id == 5002


def test_pinning_service_returns_none_when_ad_does_not_require_pin() -> None:
    service_module = __import__(
        "telegram_ads.core.pinning_service",
        fromlist=["evaluate_pinning_action"],
    )

    result = service_module.evaluate_pinning_action(
        should_pin=False,
        current_bot_pinned_message_id=4001,
        current_foreign_pin_exists=False,
        new_message_id=5003,
    )

    assert result.action == "none"
