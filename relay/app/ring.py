"""`cmd.ring` ("find my pager", docs/PROTOCOL.md §3.2): one signed `kind:"cmd"` order per request,
coalesced and superseded through the server-only `ringReqs/{deviceId}` doc in one transaction."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime

from google.cloud.firestore import (
    SERVER_TIMESTAMP,
    ArrayRemove,
    FieldFilter,
    Transaction,
)

from app.cmdlife import CMD_TTL_S
from app.db.firestore import get_db, run_transaction
from app.ids import new_id
from app.location import _age_seconds, _find_pager_backend
from app.routing import Routing
from app.store import devices as devices_store
from app.store import messages as messages_store
from app.store.messages import Message

# A start this soon after a live start coalesces onto it.
COALESCE_WINDOW_S = 60
RING_DEFAULT_S = 120
RING_MAX_S = 120
# `/status` `cmdc` bit 0.
CMDC_RING = 1


class NoRingableDevice(Exception):
    """The device is revoked or has no enabled `pager` backend."""


class CannotRing(Exception):
    """The device is not `hmac`, or its last online `/status` lacks `cmdc` bit 0."""


@dataclass(frozen=True, slots=True)
class RingOutcome:
    request_id: str
    coalesced: bool


def clear_stale_ring_reqs() -> int:
    """`/internal/tick`: delete every `ringReqs/{deviceId}` doc older than `CMD_TTL_S`."""
    cutoff = datetime.fromtimestamp(time.time() - CMD_TTL_S, tz=UTC)
    cleared = 0
    for snap in _ring_reqs().where(filter=FieldFilter("createdAt", "<", cutoff)).stream():
        snap.reference.delete()
        cleared += 1
    return cleared


def _ring_reqs():
    return get_db().collection("ringReqs")


def check_can_ring(device: devices_store.Device) -> None:
    """Raises `NoRingableDevice` / `CannotRing` per the §3.2 HTTP API."""
    if device.revokedAt is not None or _find_pager_backend(device) is None:
        raise NoRingableDevice(device.id)
    cmdc = device.status.cmdc or 0
    if device.authMode != "hmac" or not cmdc & CMDC_RING:
        raise CannotRing(device.id)


class Ring:
    """Holds a `Routing` so a new order publishes inline through `Routing.redeliver_pager`."""

    def __init__(self, routing: Routing) -> None:
        self._routing = routing

    def ring(
        self,
        *,
        requester_uid: str,
        device: devices_store.Device,
        s: int,
        ts: int | None = None,
    ) -> RingOutcome:
        check_can_ring(device)
        pager_backend = _find_pager_backend(device)
        assert pager_backend is not None
        ts = ts if ts is not None else int(time.time())
        req_ref = _ring_reqs().document(device.id)
        _, family_ids = messages_store.build_participants_and_family_ids(
            [requester_uid, device.ownerUid]
        )

        def _txn(transaction: Transaction) -> tuple[str, bool]:
            req_snap = req_ref.get(transaction=transaction)
            prev = (req_snap.to_dict() or {}) if req_snap.exists else {}
            prev_msg: Message | None = None
            if prev.get("messageId"):
                prev_snap = messages_store.messages_ref(prev["messageId"]).get(
                    transaction=transaction
                )
                if prev_snap.exists:
                    prev_msg = Message.model_validate({"id": prev_snap.id, **prev_snap.to_dict()})
            prev_bid = (
                messages_store.find_pager_delivery(prev_msg, device.id) if prev_msg else None
            )
            prev_state = prev_msg.deliveries[prev_bid].state if prev_msg and prev_bid else None

            if (
                s > 0
                and prev_msg is not None
                and int(prev.get("s") or 0) > 0
                and _age_seconds(prev.get("createdAt")) < COALESCE_WINDOW_S
                and prev_state not in (None, "failed", "expired", "read")
            ):
                return prev_msg.id, True

            meta_ref = messages_store.meta_ref()
            meta_snap = meta_ref.get(transaction=transaction)

            if prev_msg is not None and prev_bid is not None and prev_state == "queued":
                transaction.update(
                    messages_store.messages_ref(prev_msg.id),
                    {
                        f"deliveries.{prev_bid}.state": "failed",
                        f"deliveries.{prev_bid}.error": "superseded",
                        "pendingDeviceIds": ArrayRemove([device.id]),
                    },
                )

            seq = int((meta_snap.to_dict() or {}).get("seqCounter") or 0) + 1
            if meta_snap.exists:
                transaction.update(meta_ref, {"seqCounter": seq})
            else:
                transaction.set(
                    meta_ref, {"schemaVersion": 2, "lastSweepAt": None, "seqCounter": seq}
                )

            msg_id = new_id("m_")
            transaction.set(
                messages_store.messages_ref(msg_id),
                {
                    "seq": seq,
                    "convKey": messages_store.conv_key(requester_uid, device.ownerUid),
                    "uids": sorted([requester_uid, device.ownerUid]),
                    "senderUid": requester_uid,
                    "recipientUid": device.ownerUid,
                    "kind": "cmd",
                    "body": None,
                    "loc": None,
                    "cmd": {"ring": {"s": s}},
                    "wireId": None,
                    "originBackendKind": "webapp",
                    "originBackendId": None,
                    "ts": ts,
                    "createdAt": SERVER_TIMESTAMP,
                    "deliveries": {
                        pager_backend.id: {
                            "kind": "pager",
                            "state": "queued",
                            "attempts": 0,
                            "externalId": device.id,
                        }
                    },
                    "pendingDeviceIds": [device.id],
                    "familyIds": family_ids,
                },
            )
            # `conversations/{convKey}` is untouched: a command is not a thread entry.
            transaction.set(
                req_ref, {"messageId": msg_id, "s": s, "createdAt": SERVER_TIMESTAMP}
            )
            return msg_id, False

        request_id, coalesced = run_transaction(_txn)
        if not coalesced:
            msg = messages_store.get_message(request_id)
            assert msg is not None
            self._routing.redeliver_pager(msg, device.id)
        return RingOutcome(request_id=request_id, coalesced=coalesced)
