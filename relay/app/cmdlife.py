"""The 5-minute lifetime of a `kind:"cmd"` order (docs/PROTOCOL.md §3.2), derived at read time."""

from __future__ import annotations

from datetime import UTC, datetime

from app.store.messages import Message

# A command is wrong when it arrives late: a delivery still `queued`/`sent` this long after
# creation is `expired`.
CMD_TTL_S = 5 * 60


def cmd_expired(msg: Message) -> bool:
    """A `cmd` message at least `CMD_TTL_S` old (a missing `createdAt` counts as stale)."""
    if msg.kind != "cmd":
        return False
    if msg.createdAt is None:
        return True
    return (datetime.now(UTC) - msg.createdAt).total_seconds() >= CMD_TTL_S


def effective_cmd_state(msg: Message, delivery_state: str) -> str:
    """A `cmd` delivery still `queued` or `sent` past its lifetime reads as `expired`; never written."""
    if delivery_state in ("queued", "sent") and cmd_expired(msg):
        return "expired"
    return delivery_state
