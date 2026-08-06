"""Pinning decision logic for published messages."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class PinningDecision:
    """Normalized pinning action result."""

    action: str
    reason: str | None = None
    pin_message_id: int | None = None
    unpin_message_id: int | None = None


def evaluate_pinning_action(
    *,
    should_pin: bool,
    current_bot_pinned_message_id: int | None,
    current_foreign_pin_exists: bool,
    new_message_id: int,
) -> PinningDecision:
    """Pin a new publication without removing any older pinned messages."""

    if not should_pin:
        return PinningDecision(action="none")

    return PinningDecision(
        action="pin",
        reason=(
            "keep_existing_pins"
            if current_bot_pinned_message_id is not None or current_foreign_pin_exists
            else None
        ),
        pin_message_id=new_message_id,
    )
