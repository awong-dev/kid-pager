"""`app.devcfg` book/cfg envelope builders and push/ack/republish (PROTOCOL.md §3.1, §3.2)."""

from __future__ import annotations

import base64
import hashlib
import json
import time
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from firebase_admin import auth as fb_auth

from app import ca_resolve, devcfg, wirecbor
from app.config import Settings
from app.db.firestore import get_db
from app.ingest import Ingest
from app.main import create_app
from app.store import alerts as alerts_store
from app.store import allow as allow_store
from app.store import backends as backends_store
from app.store import contacts as contacts_store
from app.store import conversations as conversations_store
from app.store import device_secrets as device_secrets_store
from app.store import devices as devices_store
from app.store import externals as externals_store
from app.store import families as families_store
from app.store import users as users_store
from tests.conftest import (
    ack_payload,
    offline_status_payload,
    online_status_payload,
    status_topic,
    up_topic,
)
from tests.fake_transport import FakeBrokerClient
from tests.firebase_test_utils import auth_header


def _make_user(uid: str, alias: str, display_name: str | None = None) -> None:
    users_store.create_user(uid=uid, alias=alias, display_name=display_name or alias)


def _make_pager_device(
    device_id: str, owner_uid: str, *, default_to_uid: str | None = None
) -> None:
    devices_store.create_device(
        device_id=device_id,
        owner_uid=owner_uid,
        label="d",
        mqtt_username=device_id,
        mqtt_password_hash="x",
        default_to_uid=default_to_uid,
        auth_mode="password",
    )
    backends_store.create_backend(
        owner_uid, kind="pager", config={"deviceId": device_id}, enabled=True
    )


_HMAC_KEY = b"k" * 32


def _make_hmac_pager_device(
    device_id: str, owner_uid: str, *, key: bytes = _HMAC_KEY, default_to_uid: str | None = None
) -> None:
    """Device with `authMode == 'hmac'` (PROTOCOL.md §3.7 gate)."""
    devices_store.create_device(
        device_id=device_id,
        owner_uid=owner_uid,
        label="d",
        mqtt_username=device_id,
        mqtt_password_hash="x",
        default_to_uid=default_to_uid,
        auth_mode="hmac",
    )
    backends_store.create_backend(
        owner_uid, kind="pager", config={"deviceId": device_id}, enabled=True
    )
    device_secrets_store.create(device_id, hmac_key=key, mqtt_password_hash="y")


def _approve(owner_uid: str, contact_uid: str) -> None:
    allow_store.set_edge(owner_uid, contact_uid, message=True, locate=False)
    allow_store.set_edge(contact_uid, owner_uid, message=True, locate=False)


def _raw_device(device_id: str) -> dict:
    return get_db().collection("devices").document(device_id).get().to_dict() or {}


def _bump_book_version(device_id: str) -> int:
    return contacts_store.bump_book_version(device_id)


def test_build_book_basic_shape():
    _make_user("student1", "student1")
    _make_user("mom1", "mom1", "Mom")
    _make_pager_device("pgr-b-1", "student1", default_to_uid="mom1")
    _approve("student1", "mom1")
    _bump_book_version("pgr-b-1")

    obj = devcfg.build_book("pgr-b-1")

    assert obj["v"] == 1
    assert obj["kind"] == "book"
    assert obj["bv"] == 1
    assert obj["d"] == "mom1"
    assert obj["c"] == [{"a": "mom1", "n": "Mom", "t": "web"}]
    assert "p" not in obj
    assert obj["ack"] is None
    assert obj["id"].startswith("m_")

    _make_user("student2", "student2")
    _make_pager_device("pgr-b-2", "student2")
    assert "d" not in devcfg.build_book("pgr-b-2")


def test_unregistered_device_is_refused_by_build_and_every_push():
    broker = FakeBrokerClient()

    with pytest.raises(ValueError):
        devcfg.build_book("no-such-device")
    assert devcfg.push_book("no-such-device", broker) is False
    assert devcfg.push_cfg("no-such-device", {"auto": 5}, broker) is False
    assert (
        devcfg.push_ca(
            "no-such-device", pem=_CA_PEM, broker=broker, settings=_settings_with_public_base_url()
        )
        is False
    )
    assert devcfg.unpin_ca("no-such-device", broker) is False
    assert broker.published == []


def test_build_book_never_lists_an_external():
    family = families_store.create_family(name="BookExt", created_by="root")
    users_store.create_user(
        uid="student3", alias="student3", display_name="student3", family_id=family.id
    )
    users_store.create_user(
        uid="mom3", alias="mom3", display_name="Mom", family_id=family.id
    )
    ext = externals_store.get_or_create(family.id, "+15550001111", "Grandma")
    _make_pager_device("pgr-b-3", "student3")
    _approve("student3", ext.uid)
    allow_store.set_edge("student3", "mom3", message=True, locate=False)

    obj = devcfg.build_book("pgr-b-3")

    assert [c["a"] for c in obj["c"]] == ["mom3"]
    assert ext.alias not in [c["a"] for c in obj["c"]]
    assert all(c["t"] != "sms" for c in obj["c"])

    allow_store.delete_edge("student3", "mom3")
    users_store.update_user("mom3", disabled=True)
    only_ext = devcfg.build_book("pgr-b-3")
    assert only_ext["c"] == []

    # An external implied by an open policy is not listed either.
    implied_family = families_store.create_family(name="BookImplied", created_by="root")
    users_store.create_user(
        uid="student3i", alias="student3i", display_name="student3i", family_id=implied_family.id
    )
    get_db().collection("users").document("student3i").update(
        {"policy": {"out": "open", "in": "any"}}
    )
    implied = externals_store.get_or_create(implied_family.id, "+15550001112", "Grandma")
    _make_pager_device("pgr-b-3i", "student3i")

    obj = devcfg.build_book("pgr-b-3i")

    assert obj["c"] == []
    assert implied.alias not in [c["a"] for c in obj["c"]]


def test_build_book_lists_owners_group_as_grp_contact():
    _make_user("student8g", "student8g")
    _make_pager_device("pgr-b-8g", "student8g")
    _make_user("groupmate8g", "groupmate8g")
    conversations_store.create_group(
        name="Family", alias="fam-book", member_uids=["student8g", "groupmate8g"], created_by="student8g"
    )

    obj = devcfg.build_book("pgr-b-8g")

    assert {"a": "fam-book", "n": "Family", "t": "grp"} in obj["c"]


def test_build_book_group_contact_not_listed_for_non_member():
    _make_user("student9g", "student9g")
    _make_pager_device("pgr-b-9g", "student9g")
    _make_user("m1-9g", "m1-9g")
    _make_user("m2-9g", "m2-9g")
    conversations_store.create_group(
        name="Others", alias="fam-not-mine", member_uids=["m1-9g", "m2-9g"], created_by="m1-9g"
    )

    obj = devcfg.build_book("pgr-b-9g")

    assert obj["c"] == []


@pytest.mark.parametrize(
    ("contacts", "groups"),
    [pytest.param(12, 0, id="contacts_only"), pytest.param(8, 4, id="including_groups")],
)
def test_build_book_caps_approved_contacts_at_ten(contacts: int, groups: int):
    _make_user("student10g", "student10g")
    _make_pager_device("pgr-b-10g", "student10g")
    for i in range(contacts):
        uid = f"contact10g_{i}"
        _make_user(uid, f"c10g{i:02d}")
        _approve("student10g", uid)
    for i in range(groups):
        mate = f"groupmate10g_{i}"
        _make_user(mate, mate)
        conversations_store.create_group(
            name=f"Group{i}",
            alias=f"grp10g{i}",
            member_uids=["student10g", mate],
            created_by="student10g",
        )

    obj = devcfg.build_book("pgr-b-10g")

    assert len(obj["c"]) == 10
    assert any(c["t"] == "grp" for c in obj["c"]) == (groups > 0)


def test_push_book_publishes_and_stores_pending():
    _make_user("student8", "student8")
    _make_pager_device("pgr-b-8", "student8")
    broker = FakeBrokerClient()

    ok = devcfg.push_book("pgr-b-8", broker)

    assert ok is True
    assert len(broker.published) == 1
    sent = json.loads(broker.published[0].payload)
    assert sent["kind"] == "book"

    raw = _raw_device("pgr-b-8")
    assert raw["pendingBook"]["id"] == sent["id"]
    assert raw["pendingBook"]["acked"] is False


def test_push_book_supersedes_older_unacked_book():
    _make_user("student9", "student9")
    _make_pager_device("pgr-b-9", "student9")
    broker = FakeBrokerClient()

    devcfg.push_book("pgr-b-9", broker)
    first_id = _raw_device("pgr-b-9")["pendingBook"]["id"]

    devcfg.push_book("pgr-b-9", broker)
    second_id = _raw_device("pgr-b-9")["pendingBook"]["id"]

    assert first_id != second_id
    assert devcfg.ack("pgr-b-9", first_id) is False
    assert devcfg.ack("pgr-b-9", second_id) is True


def test_ack_shown_marks_book_acked_idempotently_and_an_unknown_id_is_false():
    _make_user("student10", "student10")
    _make_pager_device("pgr-b-10", "student10")
    broker = FakeBrokerClient()
    devcfg.push_book("pgr-b-10", broker)
    msg_id = _raw_device("pgr-b-10")["pendingBook"]["id"]

    assert devcfg.ack("pgr-b-10", msg_id) is True
    assert _raw_device("pgr-b-10")["pendingBook"]["acked"] is True
    assert devcfg.ack("pgr-b-10", msg_id) is True
    assert devcfg.ack("pgr-b-10", "m_doesnotexist") is False


def test_republish_pending_skips_acked_book():
    _make_user("student12", "student12")
    _make_pager_device("pgr-b-12", "student12")
    broker = FakeBrokerClient()
    devcfg.push_book("pgr-b-12", broker)
    msg_id = _raw_device("pgr-b-12")["pendingBook"]["id"]
    devcfg.ack("pgr-b-12", msg_id)
    broker.clear()

    devcfg.republish_pending("pgr-b-12", broker)

    assert broker.published == []


def test_republish_pending_resends_unacked_book_and_cfg_with_same_id():
    _make_user("student13", "student13")
    _make_pager_device("pgr-b-13", "student13")
    broker = FakeBrokerClient()
    devcfg.push_book("pgr-b-13", broker)
    devcfg.push_cfg("pgr-b-13", {"auto": 10}, broker)
    book_id = _raw_device("pgr-b-13")["pendingBook"]["id"]
    cfg_id = _raw_device("pgr-b-13")["pendingCfg"]["id"]
    broker.clear()

    devcfg.republish_pending("pgr-b-13", broker)

    assert len(broker.published) == 2
    sent_ids = {json.loads(p.payload)["id"] for p in broker.published}
    assert sent_ids == {book_id, cfg_id}


def test_push_cfg_publishes_lock_and_stores_pending():
    _make_user("student14", "student14")
    _make_pager_device("pgr-b-14", "student14")
    broker = FakeBrokerClient()

    ok = devcfg.push_cfg("pgr-b-14", {"clear": True}, broker)

    assert ok is True
    sent = json.loads(broker.published[0].payload)
    assert sent["kind"] == "cfg"
    assert sent["cfg"] == {"lock": {"clear": True}}
    assert sent["ack"] is None

    raw = _raw_device("pgr-b-14")
    assert raw["pendingCfg"]["id"] == sent["id"]
    assert raw["pendingCfg"]["acked"] is False


_CA_PEM = "-----BEGIN CERTIFICATE-----\nMIIB...FAKE...TEST...CA==\n-----END CERTIFICATE-----\n"


def _settings_with_public_base_url(public_base_url: str | None = "https://relay.example.com") -> Settings:
    return Settings(
        broker_api_url="http://emqx.test/api/v5",
        broker_api_key="k",
        broker_api_secret="s",
        webhook_key="wk",
        dev_mode=False,
        google_cloud_project=None,
        firestore_emulator_host=None,
        firebase_auth_emulator_host=None,
        public_base_url=public_base_url,
    )


def test_push_ca_publishes_pointer_and_stores_pending():
    _make_user("student19", "student19")
    _make_pager_device("pgr-ca-1", "student19")
    broker = FakeBrokerClient()

    ok = devcfg.push_ca(
        "pgr-ca-1", pem=_CA_PEM, broker=broker, settings=_settings_with_public_base_url()
    )

    assert ok is True
    sent = json.loads(broker.published[0].payload)
    assert sent["kind"] == "cfg"
    sha_hex = hashlib.sha256(_CA_PEM.encode()).hexdigest()
    assert sent["cfg"]["ca"]["url"] == f"https://relay.example.com/ca/{sha_hex}.pem"
    assert sent["cfg"]["ca"]["sha"] == base64.urlsafe_b64encode(
        bytes.fromhex(sha_hex)
    ).rstrip(b"=").decode()

    raw = _raw_device("pgr-ca-1")
    assert raw["pendingCfgCa"]["id"] == sent["id"]
    assert raw["pendingCfgCa"]["acked"] is False


def test_push_ca_without_public_base_url_raises():
    _make_user("student20", "student20")
    _make_pager_device("pgr-ca-2", "student20")
    broker = FakeBrokerClient()
    settings = Settings(
        broker_api_url="http://emqx.test/api/v5",
        broker_api_key="k",
        broker_api_secret="s",
        webhook_key="wk",
        dev_mode=False,
        google_cloud_project=None,
        firestore_emulator_host=None,
        firebase_auth_emulator_host=None,
        public_base_url=None,
    )
    with pytest.raises(ca_resolve.PublicBaseUrlRequired):
        devcfg.push_ca("pgr-ca-2", pem=_CA_PEM, broker=broker, settings=settings)
    assert broker.published == []


def test_unpin_ca_publishes_empty_url_no_sha():
    _make_user("student21", "student21")
    _make_pager_device("pgr-ca-3", "student21")
    broker = FakeBrokerClient()

    ok = devcfg.unpin_ca("pgr-ca-3", broker)

    assert ok is True
    sent = json.loads(broker.published[0].payload)
    assert sent["cfg"]["ca"] == {"url": ""}
    assert "sha" not in sent["cfg"]["ca"]


def test_pending_cfg_lock_and_pending_cfg_ca_do_not_clobber_each_other():
    _make_user("student22", "student22")
    _make_pager_device("pgr-ca-4", "student22")
    broker = FakeBrokerClient()

    devcfg.push_cfg("pgr-ca-4", {"auto": 5}, broker)
    devcfg.push_ca(
        "pgr-ca-4", pem=_CA_PEM, broker=broker, settings=_settings_with_public_base_url()
    )
    lock_id = _raw_device("pgr-ca-4")["pendingCfg"]["id"]
    ca_id = _raw_device("pgr-ca-4")["pendingCfgCa"]["id"]
    assert lock_id != ca_id
    broker.clear()

    devcfg.republish_pending("pgr-ca-4", broker)

    assert len(broker.published) == 2
    sent_ids = {json.loads(p.payload)["id"] for p in broker.published}
    assert sent_ids == {lock_id, ca_id}

    assert devcfg.ack("pgr-ca-4", lock_id) is True
    assert _raw_device("pgr-ca-4")["pendingCfgCa"]["acked"] is False
    assert devcfg.ack("pgr-ca-4", ca_id) is True
    assert _raw_device("pgr-ca-4")["pendingCfg"]["acked"] is True
    assert _raw_device("pgr-ca-4")["pendingCfgCa"]["acked"] is True


@pytest.mark.parametrize(
    ("bumps", "pushed_bv"),
    [pytest.param(2, 2, id="behind_pushes_book"), pytest.param(1, None, id="caught_up_pushes_nothing")],
)
def test_status_bv_behind_the_book_version_pushes_the_book(bumps: int, pushed_bv: int | None):
    _make_user("student15", "student15")
    _make_pager_device("pgr-b-15", "student15")
    for _ in range(bumps):
        _bump_book_version("pgr-b-15")
    broker = FakeBrokerClient()
    ingest = Ingest(broker)

    ingest.handle_status(
        status_topic("pgr-b-15"), online_status_payload("s_00000001", bv=1)
    )

    if pushed_bv is None:
        assert broker.published == []
        return
    books = [
        json.loads(p.payload) for p in broker.published if json.loads(p.payload).get("kind") == "book"
    ]
    assert len(books) == 1
    assert books[0]["bv"] == pushed_bv


def test_up_ack_shown_for_book_id_is_handled_by_devcfg_not_dropped():
    _make_user("student17", "student17")
    _make_pager_device("pgr-b-17", "student17")
    broker = FakeBrokerClient()
    devcfg.push_book("pgr-b-17", broker)
    book_id = _raw_device("pgr-b-17")["pendingBook"]["id"]
    ingest = Ingest(broker)

    ingest.handle_up(up_topic("pgr-b-17"), ack_payload(book_id, "shown"))

    assert _raw_device("pgr-b-17")["pendingBook"]["acked"] is True


def test_online_edge_republishes_unacked_book():
    _make_user("student18", "student18")
    _make_pager_device("pgr-b-18", "student18")
    broker = FakeBrokerClient()
    # bookVersion starts at 0; any online /status bumps it to 1 (PROTOCOL.md §5.3).
    _bump_book_version("pgr-b-18")
    devcfg.push_book("pgr-b-18", broker)
    book_id = _raw_device("pgr-b-18")["pendingBook"]["id"]
    ingest = Ingest(broker)

    ingest.handle_status(status_topic("pgr-b-18"), offline_status_payload("s_x"))
    broker.clear()
    ingest.handle_status(status_topic("pgr-b-18"), online_status_payload("s_00000003"))

    books = [
        json.loads(p.payload) for p in broker.published if json.loads(p.payload).get("kind") == "book"
    ]
    assert len(books) == 1
    assert books[0]["id"] == book_id


def make_settings(**overrides: object) -> Settings:
    defaults = {
        "broker_api_url": "http://unused.invalid/api/v5",
        "broker_api_key": None,
        "broker_api_secret": None,
        "webhook_key": "test-webhook-key",
        "dev_mode": True,
        "google_cloud_project": None,
        "firestore_emulator_host": None,
        "firebase_auth_emulator_host": None,
    }
    defaults.update(overrides)
    return Settings(**defaults)


@pytest.fixture
def broker() -> FakeBrokerClient:
    return FakeBrokerClient()


@pytest.fixture
def client(broker: FakeBrokerClient) -> Iterator[TestClient]:
    app = create_app(settings=make_settings(), broker_client=broker)
    with TestClient(app) as c:
        yield c


@pytest.fixture
def admin_headers() -> dict[str, str]:
    auth_user = fb_auth.create_user(email="devcfg-admin@example.com")
    users_store.create_user(
        uid=auth_user.uid, alias="devcfgadmin", display_name="Admin", role="super"
    )
    fb_auth.set_custom_user_claims(auth_user.uid, {"role": "super", "fam": ""})
    return auth_header(auth_user.uid)


def test_admin_push_cfg_endpoint(
    client: TestClient, admin_headers: dict[str, str], broker: FakeBrokerClient
):
    _make_user("student19", "student19")
    _make_pager_device("pgr-b-19", "student19")

    resp = client.post(
        "/api/admin/devices/pgr-b-19/cfg",
        json={"lock": {"clear": True, "auto": 5}},
        headers=admin_headers,
    )

    assert resp.status_code == 200, resp.text
    assert resp.json() == {"ok": True}
    sent = json.loads(broker.published[0].payload)
    assert sent["kind"] == "cfg"
    assert sent["cfg"] == {"lock": {"clear": True, "auto": 5}}


def test_admin_push_cfg_unknown_device_404(client: TestClient, admin_headers: dict[str, str]):
    resp = client.post(
        "/api/admin/devices/no-such-device/cfg",
        json={"lock": {"clear": True}},
        headers=admin_headers,
    )
    assert resp.status_code == 404


def _ca_client(broker: FakeBrokerClient, **settings_overrides: object) -> TestClient:
    app = create_app(settings=make_settings(**settings_overrides), broker_client=broker)
    return TestClient(app)


def test_admin_push_ca_endpoint(admin_headers: dict[str, str], broker: FakeBrokerClient):
    _make_user("student-ca-1", "student-ca-1")
    _make_pager_device("pgr-adminca-1", "student-ca-1")

    with _ca_client(
        broker, broker_ca_pem=_CA_PEM, public_base_url="https://relay.example.com"
    ) as client:
        resp = client.post(
            "/api/admin/devices/pgr-adminca-1/ca", json={"action": "push"}, headers=admin_headers
        )

    assert resp.status_code == 200, resp.text
    assert resp.json() == {"ok": True}
    sent = json.loads(broker.published[0].payload)
    assert sent["kind"] == "cfg"
    sha_hex = hashlib.sha256(_CA_PEM.encode()).hexdigest()
    assert sent["cfg"]["ca"]["url"] == f"https://relay.example.com/ca/{sha_hex}.pem"


def test_admin_push_ca_endpoint_unpin(admin_headers: dict[str, str], broker: FakeBrokerClient):
    _make_user("student-ca-2", "student-ca-2")
    _make_pager_device("pgr-adminca-2", "student-ca-2")

    with _ca_client(broker) as client:
        resp = client.post(
            "/api/admin/devices/pgr-adminca-2/ca", json={"action": "unpin"}, headers=admin_headers
        )

    assert resp.status_code == 200, resp.text
    assert resp.json() == {"ok": True}
    sent = json.loads(broker.published[0].payload)
    assert sent["cfg"]["ca"] == {"url": ""}


def test_admin_push_ca_no_ca_configured_is_400(admin_headers: dict[str, str], broker: FakeBrokerClient):
    _make_user("student-ca-3", "student-ca-3")
    _make_pager_device("pgr-adminca-3", "student-ca-3")

    with _ca_client(broker, public_base_url="https://relay.example.com") as client:
        resp = client.post(
            "/api/admin/devices/pgr-adminca-3/ca", json={"action": "push"}, headers=admin_headers
        )
    assert resp.status_code == 400


def test_admin_push_ca_without_public_base_url_is_500(
    admin_headers: dict[str, str], broker: FakeBrokerClient
):
    _make_user("student-ca-4", "student-ca-4")
    _make_pager_device("pgr-adminca-4", "student-ca-4")

    with _ca_client(broker, broker_ca_pem=_CA_PEM) as client:
        resp = client.post(
            "/api/admin/devices/pgr-adminca-4/ca", json={"action": "push"}, headers=admin_headers
        )
    assert resp.status_code == 500


def test_admin_push_ca_unknown_device_404(admin_headers: dict[str, str], broker: FakeBrokerClient):
    with _ca_client(broker) as client:
        resp = client.post(
            "/api/admin/devices/no-such-device/ca", json={"action": "unpin"}, headers=admin_headers
        )
    assert resp.status_code == 404


@pytest.mark.parametrize(
    ("route", "body"),
    [
        pytest.param("cfg", {"lock": {"clear": True}}, id="cfg"),
        pytest.param("ca", {"action": "unpin"}, id="ca"),
    ],
)
def test_admin_push_requires_admin(broker: FakeBrokerClient, route: str, body: dict):
    fb_auth.create_user(uid="nonadmin2", email="nonadmin2@example.com")
    users_store.create_user(uid="nonadmin2", alias="nonadmin2", display_name="NA")
    with _ca_client(broker) as client:
        resp = client.post(
            f"/api/admin/devices/pgr-b-x/{route}", json=body, headers=auth_header("nonadmin2")
        )
    assert resp.status_code == 403


def test_approve_contact_publishes_book(
    client: TestClient, admin_headers: dict[str, str], broker: FakeBrokerClient
):
    family = families_store.create_family(name="Devcfg20", created_by="root-devcfg20")
    users_store.create_user(
        uid="student20", alias="student20", display_name="student20", family_id=family.id
    )
    get_db().collection("users").document("student20").update(
        {"policy": {"out": "people_sms", "in": "people"}}
    )
    _make_pager_device("pgr-b-20", "student20")
    ingest = Ingest(broker)
    ingest.handle_up(
        up_topic("pgr-b-20"),
        json.dumps(
            {
                "v": 1,
                "id": "u_b20",
                "ts": int(time.time()),
                "kind": "contact_req",
                "name": "Grandma",
                "ph": "+15550009999",
                "ack": None,
            },
            separators=(",", ":"),
        ).encode("utf-8"),
    )
    assert devices_store.get_device("pgr-b-20").smsContacts == []
    broker.clear()

    alert = alerts_store.list_alerts(family.id, "open")[0]
    assert alert.kind == "contact_request"
    resp = client.post(
        f"/api/family/alerts/{alert.id}/approve",
        params={"family": family.id},
        json={},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text

    books = [
        json.loads(p.payload) for p in broker.published if json.loads(p.payload).get("kind") == "book"
    ]
    assert len(books) == 1
    assert books[0]["bv"] == 2  # the add's bump, then the approval's
    _uid, alias = externals_store.contact_ids(family.id, "+15550009999")
    assert alias not in [c["a"] for c in books[0]["c"]]
    cfgs = [
        json.loads(p.payload)
        for p in broker.published
        if json.loads(p.payload).get("kind") == "cfg"
    ]
    assert [c["cfg"] for c in cfgs if "sms" in c["cfg"]] == [
        {"sms": [{"n": "Grandma", "p": "+15550009999"}]}
    ]


@pytest.mark.parametrize(
    ("hmac", "bpull", "base_url", "nudge"),
    [
        pytest.param(True, False, True, False, id="bpull_absent_sends_full_book"),
        pytest.param(True, True, True, True, id="bpull_and_hmac_and_base_url_sends_nudge"),
        pytest.param(True, True, False, False, id="bpull_without_base_url_falls_back_to_full_book"),
        pytest.param(False, True, True, False, id="bpull_but_not_hmac_sends_full_book"),
    ],
)
def test_push_book_gate(hmac: bool, bpull: bool, base_url: bool, nudge: bool):
    _make_user("student-gate1", "student-gate1")
    make_device = _make_hmac_pager_device if hmac else _make_pager_device
    make_device("pgr-gate-1", "student-gate1")
    if bpull:
        devices_store.update_status("pgr-gate-1", bpull=1)
    broker = FakeBrokerClient()
    settings = _settings_with_public_base_url("https://relay.example.com" if base_url else None)

    ok = devcfg.push_book("pgr-gate-1", broker, settings=settings)

    assert ok is True
    sent = json.loads(broker.published[0].payload)
    assert sent["kind"] == "book"
    if nudge:
        assert sent["url"] == "https://relay.example.com/api/device/book"
        assert not {"c", "p", "d", "more"} & set(sent)
    else:
        assert "c" in sent
        assert "url" not in sent


def test_nudge_size_under_640():
    _make_user("student-nudge1", "student-nudge1")
    _make_hmac_pager_device("pgr-nudge-1", "student-nudge1")
    # bv at its max (2**32-1) per PROTOCOL.md §3.3; set directly because bump counts by one.
    get_db().collection("devices").document("pgr-nudge-1").set(
        {"bookVersion": 2**32 - 1}, merge=True
    )
    prefix = "https://"
    suffix = ".example.com/api/device/book"
    url = prefix + "x" * (200 - len(prefix) - len(suffix)) + suffix
    assert len(url) == 200

    obj = devcfg.build_nudge("pgr-nudge-1", url)

    assert obj["kind"] == "book"
    assert obj["url"] == url
    assert obj["bv"] == 2**32 - 1


@pytest.mark.parametrize(
    ("contacts", "served", "more"),
    [
        pytest.param(0, 0, False, id="no_contacts"),
        pytest.param(20, 20, False, id="serves_20_contacts_no_more"),
        pytest.param(40, 32, True, id="truncates_at_32_sets_more"),
    ],
)
def test_build_book_body_shape(contacts: int, served: int, more: bool):
    _make_user("student-body1", "student-body1")
    _make_pager_device("pgr-body-1", "student-body1")
    for i in range(contacts):
        uid = f"bodycontact_{i}"
        _make_user(uid, f"bc{i:03d}")
        _approve("student-body1", uid)

    body = devcfg.build_book_body("pgr-body-1")

    assert "id" not in body
    assert "ack" not in body
    assert body["kind"] == "book"
    assert len(body["c"]) == served
    if more:
        assert body["more"] is True
    else:
        assert "more" not in body


def test_build_book_body_default_first_then_groups_then_people():
    _make_user("student-body4", "student-body4")
    _make_user("zzz-mom", "zzz-mom", "Zzz Mom")
    _make_pager_device("pgr-body-4", "student-body4", default_to_uid="zzz-mom")
    _approve("student-body4", "zzz-mom")
    _make_user("aaa-friend", "aaa-friend", "Aaa Friend")
    _approve("student-body4", "aaa-friend")
    conversations_store.create_group(
        name="Bbb Group",
        alias="bbb-grp-body4",
        member_uids=["student-body4", "aaa-friend"],
        created_by="student-body4",
    )

    body = devcfg.build_book_body("pgr-body-4")

    assert body["d"] == "zzz-mom"
    aliases_in_order = [c["a"] for c in body["c"]]
    assert aliases_in_order[0] == "zzz-mom"
    assert aliases_in_order[1] == "bbb-grp-body4"  # the group, despite sorting after "aaa-friend"
    assert aliases_in_order[2] == "aaa-friend"


_STALE_BOOK = {
    "v": 1, "id": "m_stale001", "ts": 1, "kind": "book", "bv": 1, "d": "x",
    "c": [{"a": "a", "n": "A", "t": "web"}], "p": [{"n": "Q", "s": "pend"}], "ack": None,
}
_NUDGE = {"v": 1, "id": "m_nudge001", "ts": 2, "kind": "book", "bv": 2, "url": "https://x/y", "ack": None}
_CFG_LOCK = {"v": 1, "id": "m_cfg00001", "kind": "cfg", "cfg": {"lock": {"clear": True}}, "ack": None}
_CFG_OTA = {"v": 1, "id": "m_cfg00002", "kind": "cfg", "cfg": {"ota": {"u": "x"}}, "ack": None}


@pytest.mark.parametrize(
    ("slot", "stored", "newer"),
    [
        pytest.param("pendingBook", _STALE_BOOK, _NUDGE, id="nudge_replaces_stored_full_book"),
        pytest.param("pendingCfg", _CFG_LOCK, _CFG_OTA, id="pending_cfg_replaced"),
    ],
)
def test_set_pending_replaces_the_stored_envelope_wholesale(slot: str, stored: dict, newer: dict):
    _make_user("student-pw1", "student-pw1")
    _make_pager_device("pgr-pw-1", "student-pw1")
    devcfg._set_pending("pgr-pw-1", slot, stored)

    devcfg._set_pending("pgr-pw-1", slot, newer)

    obj = _raw_device("pgr-pw-1")[slot]["obj"]
    assert obj == newer
    assert not {"c", "p", "d"} & set(obj)


def test_hybrid_stored_nudge_is_republished_clean():
    _make_user("student-pw2", "student-pw2")
    _make_pager_device("pgr-pw-2", "student-pw2")
    hybrid = {
        "v": 1, "id": "m_hybrid01", "ts": 2, "kind": "book", "bv": 2, "url": "https://x/y",
        "d": "x", "c": [{"a": "a", "n": "A", "t": "web"}], "p": [], "more": True, "ack": None,
    }
    get_db().collection("devices").document("pgr-pw-2").set(
        {"pendingBook": {"id": hybrid["id"], "obj": hybrid, "acked": False}, "bookVersion": 2},
        merge=True,
    )
    broker = FakeBrokerClient()

    devcfg.republish_pending("pgr-pw-2", broker)

    (sent,) = [json.loads(m.payload) for m in broker.published]
    assert sent["id"] == "m_hybrid01" and sent["url"] == "https://x/y"
    assert not {"c", "p", "d", "more"} & set(sent)


def _owner_with_number(uid: str, device_id: str, number: str | None) -> None:
    _make_user(uid, uid)
    _make_pager_device(device_id, uid)
    if number is not None:
        users_store.set_sms_number(uid, number)


def test_book_body_carries_num_only_with_a_number():
    _owner_with_number("num-a", "pgr-num-a", "+15551230001")
    _owner_with_number("num-b", "pgr-num-b", None)

    assert devcfg.build_book_body("pgr-num-a")["num"] == "+15551230001"
    assert "num" not in devcfg.build_book_body("pgr-num-b")


def test_num_encodes_under_cbor_key_81():
    body = {"kind": "book", "num": "+15551230001"}
    assert wirecbor.KEYMAP["num"] == 81
    assert wirecbor.decode(wirecbor.encode(body)) == body


def test_legacy_book_includes_num_only_when_it_fits(monkeypatch: pytest.MonkeyPatch):
    _owner_with_number("num-c", "pgr-num-c", "+15551230003")
    with_num = devcfg.build_book("pgr-num-c")
    assert with_num["num"] == "+15551230003"

    # Smallest limit the book fits without `num`: with it the book no longer fits.
    for limit in range(1, devcfg.MAX_ENVELOPE_BYTES):
        monkeypatch.setattr(devcfg, "MAX_ENVELOPE_BYTES", limit)
        try:
            obj = devcfg.build_book("pgr-num-c")
        except AssertionError:
            continue
        assert "num" not in obj
        return
    pytest.fail("book never fit")
