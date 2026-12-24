"""`POST /api/conversations/{alias}/ring` and `kind:"cmd"` / `cmd.ring` (docs/PROTOCOL.md §3.2)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import cbor2
import pytest
from fastapi.testclient import TestClient
from firebase_admin import auth as fb_auth

from app import cmdlife, devauth, devcfg, jobs, ring, wirecbor
from app.db.firestore import get_db
from app.ids import new_id
from app.ingest import Ingest
from app.main import create_app
from app.routing import Routing
from app.store import allow as allow_store
from app.store import backends as backends_store
from app.store import conversations as conversations_store
from app.store import device_secrets as device_secrets_store
from app.store import devices as devices_store
from app.store import families as families_store
from app.store import messages as messages_store
from app.store import users as users_store
from app.wire import DownEnvelope, StatusEnvelope
from tests.conftest import online_status_payload, status_topic
from tests.fake_transport import FakeBrokerClient
from tests.firebase_test_utils import auth_header
from tests.test_conversations import (
    _make_family_admin_in,
    _make_family_member_in,
    _make_user,
    make_settings,
)

KEY = b"k" * 32
WORST_N = 2**53 - 1


@pytest.fixture
def broker() -> FakeBrokerClient:
    return FakeBrokerClient()


@pytest.fixture
def client(broker: FakeBrokerClient) -> Iterator[TestClient]:
    app = create_app(settings=make_settings(), broker_client=broker)
    with TestClient(app) as c:
        yield c


def _device(
    device_id: str,
    owner_uid: str,
    *,
    cmdc: int | None = 1,
    auth_mode: str = "hmac",
    backend: bool = True,
    state: str = "online",
    wire: str | None = None,
) -> None:
    devices_store.create_device(
        device_id=device_id,
        owner_uid=owner_uid,
        label="d",
        mqtt_username=device_id,
        mqtt_password_hash="x",
        auth_mode=auth_mode,  # type: ignore[arg-type]
    )
    if auth_mode == "hmac":
        device_secrets_store.create(device_id, hmac_key=KEY, mqtt_password_hash="y")
    devices_store.update_status(device_id, state=state, mode="sleep", cmdc=cmdc)
    if wire:
        get_db().collection("devices").document(device_id).set({"wire": wire}, merge=True)
    if backend:
        backends_store.create_backend(
            owner_uid, kind="pager", config={"deviceId": device_id}, enabled=True
        )


def _ring(client: TestClient, headers: dict[str, str], alias: str = "kid", **kw):
    return client.post(f"/api/conversations/{alias}/ring", headers=headers, **kw)


def _pager_msgs(broker: FakeBrokerClient) -> list[dict]:
    out = []
    for p in broker.published:
        if p.topic.endswith("/down"):
            out.append(json.loads(p.payload))
    return out


def _backdate_ring_req(device_id: str, seconds_ago: int) -> None:
    ref = get_db().collection("ringReqs").document(device_id)
    data = ref.get().to_dict()
    data["createdAt"] = datetime.now(UTC) - timedelta(seconds=seconds_ago)
    ref.set(data)


def _backdate_msg(msg_id: str, seconds_ago: int) -> None:
    get_db().collection("messages").document(msg_id).update(
        {"createdAt": datetime.now(UTC) - timedelta(seconds=seconds_ago)}
    )


def _delivery(msg_id: str):
    msg = messages_store.get_message(msg_id)
    assert msg is not None
    [d] = msg.deliveries.values()
    return msg, d


def _world(client: TestClient, **device_kw) -> dict[str, str]:
    mom = _make_user("mom", "mom")
    _make_user("kid", "kid")
    allow_store.set_edge("mom", "kid", message=True, locate=True)
    _device("pgr-ring-1", "kid", **device_kw)
    return mom


# ---- authorisation -------------------------------------------------------------------------


def test_locate_edge_holder_rings_and_the_order_is_stored_and_published(
    client: TestClient, broker: FakeBrokerClient
):
    mom = _world(client)

    resp = _ring(client, mom)

    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["coalesced"] is False and body["online"] is True
    msg, delivery = _delivery(body["requestId"])
    assert msg.kind == "cmd" and msg.cmd == {"ring": {"s": 120}} and msg.body is None
    assert msg.convKey == messages_store.conv_key("mom", "kid")
    assert msg.uids == ["kid", "mom"] and msg.pendingDeviceIds == ["pgr-ring-1"]
    assert delivery.kind == "pager" and delivery.state == "sent"
    [down] = _pager_msgs(broker)
    assert down["kind"] == "cmd" and down["from"] == "mom" and "body" not in down
    assert down["cmd"] == {"ring": {"s": 120}} and down["ack"] is None and down["id"] == msg.id
    assert devauth.verify(KEY, "pager/pgr-ring-1/down", broker.published[0].payload)[0]
    assert conversations_store.get_conversation(msg.convKey) is None


def test_owner_rings_own_pager_without_edge(client: TestClient):
    kid = _make_user("kid", "kid")
    _device("pgr-ring-1", "kid")
    assert _ring(client, kid).status_code == 202


def test_family_admin_rings_member_without_edge(client: TestClient):
    family = families_store.create_family(name="ring-fam", created_by="root-uid")
    admin = _make_family_admin_in("radm", "radm", family.id)
    _make_family_member_in("kid", "kid", family.id)
    _device("pgr-ring-1", "kid")
    assert _ring(client, admin).status_code == 202


@pytest.mark.parametrize("case", ["edge_denies_locate", "no_edge", "other_family_admin", "super"])
def test_ring_without_permission_is_403(client: TestClient, case: str):
    if case == "other_family_admin":
        fam_a = families_store.create_family(name="ring-a", created_by="root-uid")
        fam_b = families_store.create_family(name="ring-b", created_by="root-uid")
        headers = _make_family_admin_in("radm", "radm", fam_a.id)
        _make_family_member_in("kid", "kid", fam_b.id)
    elif case == "super":
        fb_auth.create_user(uid="root", email="root@example.com")
        users_store.create_user(uid="root", alias="root", display_name="root", role="super")
        fb_auth.set_custom_user_claims("root", {"role": "super", "fam": ""})
        headers = auth_header("root")
        _make_user("kid", "kid")
    else:
        headers = _make_user("mom", "mom")
        _make_user("kid", "kid")
        if case == "edge_denies_locate":
            allow_store.set_edge("mom", "kid", message=True, locate=False)
    _device("pgr-ring-1", "kid")

    resp = _ring(client, headers)

    assert resp.status_code == 403
    assert resp.json()["detail"] == "not allowed to ring this user"


def test_ring_requires_auth(client: TestClient):
    assert _ring(client, {}).status_code == 401


# ---- error responses ------------------------------------------------------------------------


def test_unknown_recipient_is_404(client: TestClient):
    mom = _make_user("mom", "mom")
    resp = _ring(client, mom, alias="nobody")
    assert resp.status_code == 404 and resp.json()["detail"] == "unknown recipient"


@pytest.mark.parametrize("s", [121, -1, 1.5, "30", True, None])
def test_s_out_of_range_is_400(client: TestClient, s: object):
    mom = _world(client)
    resp = _ring(client, mom, json={"s": s})
    assert resp.status_code == 400 and resp.json()["detail"] == "s out of range"


def test_no_non_revoked_device_is_409(client: TestClient):
    mom = _make_user("mom", "mom")
    _make_user("kid", "kid")
    allow_store.set_edge("mom", "kid", message=True, locate=True)
    resp = _ring(client, mom)
    assert resp.status_code == 409 and resp.json()["detail"] == "no ringable device"


def test_revoked_device_is_409(client: TestClient):
    mom = _world(client)
    devices_store.revoke_device("pgr-ring-1")
    resp = _ring(client, mom)
    assert resp.status_code == 409 and resp.json()["detail"] == "no ringable device"


def test_no_enabled_pager_backend_is_409(client: TestClient):
    mom = _world(client, backend=False)
    resp = _ring(client, mom)
    assert resp.status_code == 409 and resp.json()["detail"] == "no ringable device"


@pytest.mark.parametrize(
    "device_kw",
    [{"auth_mode": "password", "cmdc": 1}, {"cmdc": None}, {"cmdc": 2}],
    ids=["not_hmac", "no_cmdc", "bit0_unset"],
)
def test_pager_that_cannot_ring_is_409(client: TestClient, device_kw: dict):
    mom = _world(client, **device_kw)
    resp = _ring(client, mom)
    assert resp.status_code == 409 and resp.json()["detail"] == "pager cannot ring"


def test_cmdc_with_other_bits_set_still_rings(client: TestClient):
    mom = _world(client, cmdc=0b101)
    assert _ring(client, mom).status_code == 202


def test_lowest_non_revoked_device_is_chosen(client: TestClient, broker: FakeBrokerClient):
    mom = _world(client)
    _device("pgr-ring-0", "kid")
    devices_store.revoke_device("pgr-ring-0")
    assert _ring(client, mom).status_code == 202
    assert broker.published[0].topic == "pager/pgr-ring-1/down"


def test_offline_device_still_gets_the_order_and_online_is_false(
    client: TestClient, broker: FakeBrokerClient
):
    mom = _world(client, state="offline")
    resp = _ring(client, mom)
    assert resp.status_code == 202 and resp.json()["online"] is False
    assert len(_pager_msgs(broker)) == 1


def test_refused_publish_leaves_the_delivery_queued_and_is_still_202(
    client: TestClient, broker: FakeBrokerClient
):
    mom = _world(client)
    broker.fail_publish = True
    resp = _ring(client, mom)
    assert resp.status_code == 202
    _, delivery = _delivery(resp.json()["requestId"])
    assert delivery.state == "queued"


# ---- s ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({}, 120),
        ({"json": {}}, 120),
        ({"json": {"s": 30}}, 30),
        ({"json": {"s": 120}}, 120),
        ({"json": {"s": 0}}, 0),
    ],
    ids=["empty_body", "missing_s", "30", "120", "stop"],
)
def test_s_defaults_and_bounds(client: TestClient, broker: FakeBrokerClient, kwargs, expected):
    mom = _world(client)
    resp = _ring(client, mom, **kwargs)
    assert resp.status_code == 202, resp.text
    msg, _ = _delivery(resp.json()["requestId"])
    assert msg.cmd == {"ring": {"s": expected}}
    assert _pager_msgs(broker)[0]["cmd"] == {"ring": {"s": expected}}
    assert get_db().collection("ringReqs").document("pgr-ring-1").get().to_dict()["s"] == expected


# ---- coalescing and superseding --------------------------------------------------------------


def test_start_within_60s_coalesces_onto_the_previous_start(
    client: TestClient, broker: FakeBrokerClient
):
    mom = _world(client)
    first = _ring(client, mom).json()
    second = _ring(client, mom, json={"s": 30}).json()
    assert second["coalesced"] is True and second["requestId"] == first["requestId"]
    assert len(_pager_msgs(broker)) == 1


def test_start_after_60s_is_a_new_order(client: TestClient, broker: FakeBrokerClient):
    mom = _world(client)
    first = _ring(client, mom).json()
    _backdate_ring_req("pgr-ring-1", 61)
    second = _ring(client, mom).json()
    assert second["coalesced"] is False and second["requestId"] != first["requestId"]
    assert len(_pager_msgs(broker)) == 2


def test_a_silenced_start_does_not_coalesce(client: TestClient):
    mom = _world(client)
    first = _ring(client, mom).json()["requestId"]
    messages_store.apply_delivery_ack(first, next(iter(messages_store.get_message(first).deliveries)),
                                      "pgr-ring-1", "read", 1_700_000_000)
    second = _ring(client, mom).json()
    assert second["coalesced"] is False and second["requestId"] != first


def test_stop_between_starts_prevents_coalescing(client: TestClient, broker: FakeBrokerClient):
    mom = _world(client)
    first = _ring(client, mom).json()
    stop = _ring(client, mom, json={"s": 0}).json()
    third = _ring(client, mom).json()
    assert stop["coalesced"] is False and stop["requestId"] != first["requestId"]
    assert third["coalesced"] is False and third["requestId"] not in (
        first["requestId"],
        stop["requestId"],
    )
    assert len(_pager_msgs(broker)) == 3


def test_a_stop_is_never_coalesced(client: TestClient):
    mom = _world(client)
    a = _ring(client, mom, json={"s": 0}).json()
    b = _ring(client, mom, json={"s": 0}).json()
    assert a["requestId"] != b["requestId"] and b["coalesced"] is False


def test_start_does_not_coalesce_onto_a_failed_start(
    client: TestClient, broker: FakeBrokerClient
):
    mom = _world(client)
    first = _ring(client, mom).json()["requestId"]
    bid = next(iter(messages_store.get_message(first).deliveries))
    get_db().collection("messages").document(first).update({f"deliveries.{bid}.state": "failed"})
    second = _ring(client, mom).json()
    assert second["coalesced"] is False and second["requestId"] != first


def test_a_new_order_supersedes_a_previous_one_still_queued(
    client: TestClient, broker: FakeBrokerClient
):
    mom = _world(client)
    broker.fail_publish = True
    first = _ring(client, mom).json()["requestId"]
    broker.fail_publish = False
    # A queued start coalesces within 60 s, so a stop is what supersedes it here.
    second = _ring(client, mom, json={"s": 0}).json()["requestId"]
    msg, delivery = _delivery(first)
    assert delivery.state == "failed" and delivery.error == "superseded"
    assert msg.pendingDeviceIds == []
    assert [m["id"] for m in _pager_msgs(broker)] == [second]


def test_a_late_start_supersedes_a_queued_one(client: TestClient, broker: FakeBrokerClient):
    mom = _world(client)
    broker.fail_publish = True
    first = _ring(client, mom).json()["requestId"]
    broker.fail_publish = False
    _backdate_ring_req("pgr-ring-1", 90)
    second = _ring(client, mom).json()
    assert second["coalesced"] is False
    assert _delivery(first)[1].error == "superseded"
    assert _delivery(second["requestId"])[1].state == "sent"


def test_a_sent_previous_order_is_not_superseded(client: TestClient):
    mom = _world(client)
    first = _ring(client, mom).json()["requestId"]
    _ring(client, mom, json={"s": 0})
    assert _delivery(first)[1].state == "sent"


# ---- acks ------------------------------------------------------------------------------------


def test_shown_then_read_ack_on_a_cmd_delivery(client: TestClient, broker: FakeBrokerClient):
    mom = _world(client)
    msg_id = _ring(client, mom).json()["requestId"]
    ingest: Ingest = client.app.state.ingest
    for ack, ts in (("shown", 1_700_000_001), ("read", 1_700_000_002)):
        payload = devauth.sign_json(
            KEY,
            "pager/pgr-ring-1/up",
            {"v": 1, "id": msg_id, "ts": ts, "ack": ack, "n": 1 if ack == "shown" else 2},
        )
        ingest.handle_up("pager/pgr-ring-1/up", payload)
    msg, delivery = _delivery(msg_id)
    assert delivery.state == "read"
    assert delivery.shownTs == 1_700_000_001 and delivery.readTs == 1_700_000_002
    assert msg.pendingDeviceIds == []


# ---- lifetime --------------------------------------------------------------------------------


def test_effective_cmd_state_expires_queued_and_sent_after_5_minutes(client: TestClient):
    mom = _world(client)
    msg_id = _ring(client, mom).json()["requestId"]
    msg = messages_store.get_message(msg_id)
    assert cmdlife.effective_cmd_state(msg, "sent") == "sent"
    _backdate_msg(msg_id, 301)
    msg = messages_store.get_message(msg_id)
    assert cmdlife.effective_cmd_state(msg, "sent") == "expired"
    assert cmdlife.effective_cmd_state(msg, "queued") == "expired"
    for state in ("shown", "read", "failed"):
        assert cmdlife.effective_cmd_state(msg, state) == state


def test_tick_retries_a_fresh_queued_cmd_but_not_one_older_than_5_minutes(
    client: TestClient, broker: FakeBrokerClient
):
    mom = _world(client)
    broker.fail_publish = True
    msg_id = _ring(client, mom).json()["requestId"]
    broker.fail_publish = False
    routing: Routing = client.app.state.routing

    jobs.tick(routing, task_queue=_Inline())
    assert [m["id"] for m in _pager_msgs(broker)] == [msg_id]

    broker.clear()
    other = _ring(client, mom, json={"s": 0}).json()["requestId"]  # supersedes nothing: sent
    broker.clear()
    get_db().collection("messages").document(other).update(
        {f"deliveries.{next(iter(_delivery(other)[0].deliveries))}.state": "queued"}
    )
    _backdate_msg(other, 301)
    result = jobs.tick(routing, task_queue=_Inline())
    assert result.retriesAttempted == 0
    assert _pager_msgs(broker) == []


def test_deliver_never_publishes_an_expired_cmd(client: TestClient, broker: FakeBrokerClient):
    mom = _world(client)
    broker.fail_publish = True
    msg_id = _ring(client, mom).json()["requestId"]
    broker.fail_publish = False
    _backdate_msg(msg_id, 301)
    routing: Routing = client.app.state.routing
    routing.redeliver_pager(messages_store.get_message(msg_id), "pgr-ring-1")
    assert _pager_msgs(broker) == []


def test_online_edge_does_not_republish_a_cmd(client: TestClient, broker: FakeBrokerClient):
    mom = _world(client)
    broker.fail_publish = True
    _ring(client, mom)
    broker.fail_publish = False
    broker.clear()
    ingest: Ingest = client.app.state.ingest
    ingest.handle_status(
        status_topic("pgr-ring-1"),
        devauth.sign_json(
            KEY,
            "pager/pgr-ring-1/status",
            {
                "v": 1,
                "state": "online",
                "mode": "sleep",
                "session": "s_00000001",
                "ts": 1_700_000_000,
                "n": 1,
            },
        ),
    )
    assert [m for m in _pager_msgs(broker) if m.get("kind") == "cmd"] == []


def test_tick_clears_stale_ring_reqs(client: TestClient):
    mom = _world(client)
    _ring(client, mom)
    assert ring.clear_stale_ring_reqs() == 0
    _backdate_ring_req("pgr-ring-1", 301)
    assert ring.clear_stale_ring_reqs() == 1
    assert not get_db().collection("ringReqs").document("pgr-ring-1").get().exists


class _Inline:
    def enqueue(self, fn, *, name: str) -> None:
        fn()


# ---- wire encoding ---------------------------------------------------------------------------


def _worst_obj(s: int) -> dict:
    return {
        "v": 1,
        "id": "m_" + "a" * 14,
        "ts": 2_000_000_000,
        "kind": "cmd",
        "from": "a" * 16,
        "cmd": {"ring": {"s": s}},
        "ack": None,
    }


@pytest.mark.parametrize(("s", "json_len", "cbor_len"), [(120, 163, 80), (0, 161, 79)])
def test_signed_sizes_match_the_spec(s: int, json_len: int, cbor_len: int):
    obj = {**_worst_obj(s), "n": WORST_N}
    topic = "pager/pgr-ring-1/down"
    assert len(devauth.sign_json(KEY, topic, obj)) == json_len
    assert len(devauth.sign_cbor(KEY, topic, obj)) == cbor_len
    devcfg._assert_within_envelope_limit(_worst_obj(s))


def test_cbor_keys_and_roundtrip():
    assert wirecbor.KEYMAP["cmd"] == 82 and wirecbor.KEYMAP["cmdc"] == 83
    raw = wirecbor.encode(_worst_obj(120))
    decoded = cbor2.loads(raw)
    assert decoded[82] == {0: {0: 120}} and decoded[6] == "cmd" and 4 not in decoded
    assert wirecbor.decode(raw) == _worst_obj(120)


def test_cbor_decode_ignores_unknown_cmd_members_and_ring_keys():
    raw = cbor2.dumps({0: 1, 1: "m_aaaaaaaa", 2: 1, 6: "cmd", 3: "mom", 82: {0: {0: 5, 9: 1}, 7: {}}})
    assert wirecbor.decode(raw)["cmd"] == {"ring": {"s": 5}}


def test_cbor_device_gets_a_signed_cbor_cmd(client: TestClient, broker: FakeBrokerClient):
    mom = _world(client, wire="cbor")
    _ring(client, mom, json={"s": 7})
    payload = broker.published[0].payload
    assert wirecbor.is_cbor(payload)
    ok, unsigned = devauth.verify(KEY, "pager/pgr-ring-1/down", payload)
    assert ok
    assert wirecbor.decode(unsigned)["cmd"] == {"ring": {"s": 7}}


def test_down_envelope_accepts_a_cmd_and_rejects_a_malformed_one():
    env = DownEnvelope.model_validate(
        {"v": 1, "id": new_id("m_"), "ts": 1_700_000_000, "kind": "cmd", "from": "mom",
         "cmd": {"ring": {"s": 1}}, "ack": None}
    )
    assert env.cmd == {"ring": {"s": 1}}
    base = {"v": 1, "id": new_id("m_"), "ts": 1_700_000_000, "kind": "cmd", "from": "mom", "ack": None}
    for bad in ({}, {**base}, {**base, "cmd": {"ring": {}, "x": 1}}, {**base, "cmd": {"ring": {}}, "body": "hi"}):
        with pytest.raises(ValueError):
            DownEnvelope.model_validate(bad)


# ---- /status cmdc ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(1, 1), (3, 3), (2**32 - 1, 2**32 - 1), (0, None), (-1, None), (True, None), ("1", None), (1.0, None)],
)
def test_status_cmdc_validator(raw: object, expected: int | None):
    env = StatusEnvelope.model_validate(
        {"v": 1, "state": "online", "mode": "sleep", "session": "s_00000001", "ts": 1_700_000_000,
         "cmdc": raw}
    )
    assert env.cmdc == expected


def test_status_cmdc_is_cbor_key_83():
    raw = cbor2.dumps({0: 1, 21: "online", 22: "sleep", 25: "s_00000001", 2: 1_700_000_000, 83: 1})
    assert StatusEnvelope.model_validate(wirecbor.decode(raw)).cmdc == 1


def test_ingest_stores_cmdc_and_clears_it_when_absent():
    users_store.create_user(uid="kid", alias="kid", display_name="kid")
    devices_store.create_device(
        device_id="pgr-ring-9", owner_uid="kid", label="d", mqtt_username="pgr-ring-9",
        mqtt_password_hash="x", auth_mode="password",
    )
    ingest = Ingest(FakeBrokerClient(), None)  # type: ignore[arg-type]
    ingest.handle_status(status_topic("pgr-ring-9"), online_status_payload("s_00000001", cmdc=1))
    assert devices_store.get_device("pgr-ring-9").status.cmdc == 1
    ingest.handle_status(status_topic("pgr-ring-9"), online_status_payload("s_00000002"))
    assert devices_store.get_device("pgr-ring-9").status.cmdc is None
