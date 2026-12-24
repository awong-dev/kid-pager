# PROTOCOL.md — Kid Pager wire contract

**Status:** authoritative. The relay, the test client, the web app and the firmware
(`net.cpp`/`modes.c`/`msg.c`) MUST all conform to this document. Any topic or schema change edits
this file *first*, then the code — including anything `docs/SERVER_PLAN.md` implies, whose wire
changes are all recorded here.

**Scope:** a text and location relay, **plus** (§3.6/§7.3) an
audited device-direct SMS path to a parent-managed allow-list. Geofences and schedule-based mode
switching are still out of scope; §11 records where the contract leaves room for them.

**Compatibility.** Payloads carry an explicit schema version (`v`, §3.1) and every field added
since the first release is optional, so a device that ignores all of them stays conformant and a
`v: 1` payload stays valid. Where a rule exists only to preserve that property, it says so.

**Conventions used below**
- `(see rationale)` in a table cell = a choice this document makes rather than inherits, with a
  one-line reason. None of them moves the §3.3 byte limit, changes a QoS or retained flag, or adds
  a device subscription.
- `NEEDS HUMAN DECISION` = would require a paid service, a firmware dependency beyond
  `walter-modem` / `esp_timer` / a display driver, or a GPIO change. Not decided here. Collected in §12.
- `Not verified` = a hardware or vendor-library fact this document assumes but cannot confirm; each
  one names the cheapest experiment that settles it.
- Power numbers are labelled `(estimate)`, `(vendor)` or `(TBD — hardware measurement)`. `(vendor)`
  means a figure documented by DPTechnics in the `walter-modem` source; everything else is an
  estimate unless it is stated as measured. See `firmware/README.md` for the measurement checklists.
- Assumptions settled by reading `dptechnics/walter-modem` **v1.5.0** at
  `firmware/components/dptechnics__walter-modem/` are stated as facts with their source line
  references. Those references are against that version; re-check them if the component is upgraded.
  v1.5.0 rewrote the MQTT API (event-driven receive, `mqttReceive()`, `mqttDidRing()` deprecated) — do
  not read conclusions drawn against older releases into this document.
---

## 1. Identifiers

| Thing | Format | Max len | Notes |
|---|---|---|---|
| `device_id` | `^[a-z0-9][a-z0-9-]{2,23}$` | 24 | lowercase; example `pgr-3fa9c01e`; issued by the relay at create time (`pgr-` + 8 hex), never typed by a human; `label` is the display name *(bounds max topic length to 37 bytes so device-side topic buffers are static)* |
| MQTT client id (device) | exactly `device_id` | 24 | *(stable across reboots is required for `cleanSession=false` session resumption; see §6)* |
| MQTT client id (relay) | `relay-1` | — | *(fixed id so the relay also resumes a persistent session and does not miss `/up` while restarting.)* *(the relay holds no MQTT session at all; see §2's transport note. The id is retained only for whatever short-lived client the relay or a test harness opens, and nothing on the device depends on it.)* |
| Message id (relay-originated, down) | `m_` + 8 lowercase hex | 10 | 32 bits of `os.urandom`; UNIQUE in the relay store, regenerate on collision |
| Message id (device-originated, up) | `u_` + 8 lowercase hex | 10 | from `esp_random()` |
| Location id (device-originated, `/loc`) | `l_` + 8 lowercase hex | 10 | from `esp_random()` *(a distinct prefix so a `/loc` envelope is identifiable in logs without its topic; it is still just an `id` per the rule below.)* |
| Session id | `s_` + 8 lowercase hex | 10 | per **cold boot**, not per deep-sleep wake; lives in RTC memory (§9) |
| Move id (relay-originated, `cfg.mv`) | `mv_` + 12 lowercase hex | 15 | `os.urandom`, one per server move, never reused; the HKDF salt of §14.8 *(one id names the whole move, so a re-sent order is recognisably the same order; validators accept §1's `id` regex `^[a-z0-9_]{3,16}$`)* |

`id` is opaque to every consumer. Validators accept `^[a-z0-9_]{3,16}$` so a future generator can
change the prefix scheme without a protocol version bump.

---

## 2. Topics

Three topics, one subscription on the device. QoS and retained flags are decided here.

| Topic | Direction | QoS | Retained | Publisher | Subscriber |
|---|---|---|---|---|---|
| `pager/{device_id}/down` | relay → device | 1 | **false** (fixed) | relay | device only (`pager/{own_id}/down`) |
| `pager/{device_id}/up` | device → relay | 1 | **false** *(a retained reply would be redelivered to the relay on every relay reconnect and double-post to the thread)* | device | relay (`pager/+/up`) |
| `pager/{device_id}/status` | device → relay | **1** *(QoS 0 can silently lose the `online` edge that triggers re-publish of unacked messages)* | **true** (fixed) | device, and broker on LWT | relay (`pager/+/status`) |
| `pager/{device_id}/loc` | device → relay | **1** when `req` is non-null, **0** otherwise *(an answer to a location request is something a human is waiting on and must not be silently lost; an unsolicited periodic fix is superseded by the next one, so QoS 0 is right and cheaper)* | **false** *(a retained fix would be redelivered to the relay on every relay reconnect and re-post a stale position)* | device | relay (`pager/+/loc`) |
| `pager/boot/{bid}/down` | relay → device | 1 | **true** | relay | device only (setup mode) |
| `pager/boot/{bid}/up` | device → relay | 1 | **false** | device (setup mode) | relay |

- The device subscribes to **exactly one** topic per session: in normal operation, `pager/{own_id}/down`
  (QoS 1); in setup mode, `pager/boot/{bid}/down` (QoS 1). No wildcards on the device *(a wildcard
  subscription on a metered link is an unbounded data risk)*.
  `/loc` is a **publish**, and location requests arrive on `/down` as a
  `kind` (§3.2), not on a second subscription.
- **Byte limit**: The `pager/{device_id}/…` namespace is subject to the 640-byte limit (§3.3).
  The `pager/boot/{bid}/…` namespace carries the encrypted provisioning bundle and has its own
  **4 kB limit** per message.
- The relay receives `pager/+/up`, `pager/+/status` and `pager/+/loc`. It originally received
  them as an MQTT subscriber at QoS 1; the broker now pushes them to the relay (see the
  transport note in §2).
- Broker ACLs: device credentials may publish **only** to `pager/{own_id}/up`,
  `pager/{own_id}/status` and `pager/{own_id}/loc`, and subscribe **only** to
  `pager/{own_id}/down`. The `relay` credential gets the mirror image. Enforced at the broker, not
  just in code.
- Reserved-but-unused: `pager/{device_id}/cfg`, `/evt` (§11). Devices MUST NOT subscribe to them.

**Relay transport (the relay must not require a long-lived process).** The relay's
*role* is unchanged: it is the authoritative endpoint for `/up`, `/status` and `/loc`, and the only
publisher to `/down`. Its *transport* changes. Instead of holding a persistent MQTT session as
`relay-1`, the relay is reached by the broker's **rule engine**, which matches `pager/+/up`,
`pager/+/status` and `pager/+/loc` (including broker-generated LWTs) and POSTs each message to an
authenticated HTTPS endpoint on the relay; the relay publishes `/down` through the broker's **REST
publish API** at QoS 1, retained false. Consequences, and only these:
- `sent` (§4) means *the broker's publish API accepted the QoS 1 message* — the same fact
  PUBACK reported, reported over a different channel. Every state, rule and timing in §4 is unchanged.
- The offline→online re-publish of §5.3 is triggered by the `/status` push rather than by a
  subscriber callback.
- The push is at-least-once: a broker rule may retry a POST it did not get a 2xx for, so ingest of
  `/up`, `/status` and `/loc` MUST be idempotent, which it already is — §4.1 rule 1 for acks,
  §4.2's transactional `id` dedup for up messages, §13.2's for `/loc`. This replaces QoS 1
  redelivery as the duplicate source; it does not add a new one.
- Nothing the device sees changes: topics, QoS, retained flags, ACLs, the §3.3 byte limit and the
  envelope schema are all identical, and a v1 device cannot tell the two transports apart. A relay
  that still runs as an MQTT subscriber remains conformant; this is a deployment choice.

---

## 3. Message schema (JSON or CBOR)

Payloads are **minified UTF-8 JSON objects or CBOR definite-length maps with integer keys** (§10),
no BOM, no trailing newline, no whitespace between tokens. One JSON object or CBOR map per MQTT
payload. Devices **SHOULD** emit CBOR; the relay accepts both on inbound topics and dispatches on
the first byte (`0x7B` = JSON `{`, `0xA0–0xBF` = CBOR map). The relay answers each device in the
encoding of its last `/status` (recorded as `devices/{d}.wire`). Values are identical in both
encodings — same strings, same enums, same numbers (`lat`/`lon` as float64) — only keys differ
(text vs integer), and `sig` is the one field whose type changes (byte string in CBOR, base64url
text in JSON). **`v` does not bump on an encoding-only change.**

Base envelope:

```json
{"v":1,"id":"m_7f3a","ts":1757700000,"from":"parent","body":"Pickup at 3:15 by the gym","ack":null}
```

### 3.1 Fields

| Field | Type | Required | Range / max | Meaning |
|---|---|---|---|---|
| `v` | int | no (default `1`) | `1` | Schema version. *(a one-key, 6-byte cost that makes §10 migration possible; absent MUST be read as `1`.)* |
| `id` | string | **yes** | `^[a-z0-9_]{3,16}$` | Message id (§1). On an ack, this is the **down message's** id. |
| `ts` | int | **yes** | 0 or 1×10⁹…2×10⁹ | Unix epoch **seconds, UTC**. Set by the publisher. |
| `from` | string | yes on content messages, **absent** on acks | `^[a-z0-9][a-z0-9_-]{0,15}$` **or** the literal `system`, ≤16 chars | Author's **alias**. *(a deployment has named users rather than one parent and one student, so `from` carries the sender's alias rather than a two-value enum. `parent` and `student` are ordinary aliases, so an older two-value payload is still valid. **Firmware impact: none** — `msg.c` accepts any 1–16 byte string and renders it verbatim.)* |
| `body` | string | yes on content messages, **absent** on acks | ≤ **1024 UTF-8 bytes**, **no code-point cap** *(1024 bytes is 1024 Latin characters or about 340 Chinese characters. The byte cap is what firmware sizes its buffers by, and the modem library's 1540-byte receive buffer is what sets the number (§3.3). Anything longer is the **relay's** job: it splits a long text into consecutive messages per recipient, §3.3.)* | Message text. |
| `ack` | string \| null | yes; `null` on content messages | `shown` \| `read` | Ack state being reported. |
| `kind` | string | no (default `msg`) | `msg` \| `loc_req` \| `contact_req` \| `book` \| `cfg` \| `sms_log`; `/down`: `msg`/`loc_req`/`book`/`cfg`/`rcpt`; `/up`: `msg`/`contact_req`/`sms_log` | What the message *is* (§3.2). Absent MUST be read as `msg`. *(`/up` also `grp_req`, §3.8.)* *(`/down` also `cmd`, §3.2 `kind:"cmd"`.)* |
| `to` | string | no; `/up` content messages only | same regex as `from` | Recipient alias chosen by the device. Absent → the relay uses the device's configured default recipient, or broadcasts to every user the owner may message. *(the device can address one of several users; optional, so a device that never sets it works unchanged.)* |
| `sndr` | string | no; `/down` `msg` in a **group** conversation only | same regex as `from`, ≤16 chars | Author's alias when `from` names a **conversation** rather than a person: in a group chat the relay sets `from` = the group's alias (the thread the device replies to with `to`) and `sndr` = the alias of the member who wrote the message. **Absent on every one-to-one page, so existing pages are byte-identical**, and absent MUST be read as "`from` is the author" (the rule). A receiver that does not know this field ignores it under §3.1's unknown-field rule and still threads and replies correctly — it only loses the author's name. *(A group needs both a thread identity and an author identity. Prefixing the author into `body` would spend up to 18 characters of `body` on every group page and make the author unrecoverable by a parser. Costs 26 bytes at §3.3's ceiling, which that section carries. Never sent on `/up`: a device replies to a conversation, and the relay knows which member's device it is.)* |
| `n` | uint | no; signed envelopes only | 0…2⁵³-1 *(widened from a 32-bit counter; see rationale)* | Per-device, per-direction replay counter (§2.4, §2.5, §14.2). Strictly increasing per publisher. |
| `sig` | bstr(8) in CBOR / base64url(8) in JSON | no; signed envelopes only | — | HMAC-SHA256 tag, truncated to 64 bits, MUST be the last pair (§2.4). |
| `bv` | int | `/status` only | 0…2³²-1 | Book version (`DEVICE_PLAN.md` §4.3; §5.1 here). *(Also carried by the `/down` `book` nudge and the fetch response, §3.7; it is the whole content of the nudge.)* |
| `name` | string | `contact_req` only | ≤16 code points, ≤48 UTF-8 bytes | Contact display name (§4.2). *(Also the group's display name on `/up` `grp_req`, §3.8, same bounds — one name rule for both requests.)* |
| `ph` | string | `contact_req` only | E.164 or absent | Phone number `+…` or alias reference (§4.2). *(A `contact_req` with `ph` adds the entry at once, §3.2; the digits-only rule is unchanged.)* |
| `d` | string | `book` only | same regex as `from` | Default recipient alias (`DEVICE_PLAN.md` §4.3). |
| `c` | array of objects | `book` only | ≤10 contacts | Approved contacts; each has `a` (alias), `n` (name ≤16 cp), `t` (type: `web`/`sms`/`chat`/`grp`, the last for a group conversation, or `fed` for a contact on a federated relay, `docs/FEDERATION_DESIGN.md`) (`DEVICE_PLAN.md` §4.3). *(Firmware: `t` is kept verbatim in a 4-byte field and only `grp` changes behaviour; `fed` is an ordinary peer to the device, plus the bridged tags of §3.2 `rcpt`. A `t` of 5 or more bytes would be rejected, with the whole book, so a new type must stay within 4 bytes.)* *(An owner who holds an `smsNumber` (`users.smsNumber`) gets their SMS contacts in `c[]` with `t:"sms"` and an empty `cfg.sms`; otherwise they arrive as `cfg.sms`.)* *(A bridged Google Chat DM is also `t:"chat"` (docs/BRIDGE_PHONE_DESIGN.md); a bridged group is an ordinary `t:"grp"` group.)* |
| `p` | array of objects | `book` only | ≤4 pending requests | Pending `contact_req`; each has `n` (name), `s` (status: `pend`/`no`) (`DEVICE_PLAN.md` §4.3). *(Not sent, §3.2; an absent `p` is empty.)* |
| `more` | bool | `book` only | — | Reserved for chunking if the cap moves (`DEVICE_PLAN.md` §4.3). |
| `cfg` | object | `/down` `cfg` kind only | — | Configuration map carrying `lock` (object with `clear` bool and `auto` int minutes; full shape in `DEVICE_PLAN.md` §5.8), `ca` (`V02_DESIGN.md` §4.4), and `sms` (§3.6 — the SMS contact allow-list). *(CFG key 3, formerly `wifi`, is retired and never reused, §10.)* *(Also `loc`, §3.2 `cfg.loc`, §10 — `{gnss}`, the GNSS enable flag.)* *(Also `mv`, §3.2 `cfg.mv`, §10 — a server move: order, cancel or proof.)* |
| `cmd` | object | `/down` `cmd` kind only | exactly one member | A one-shot order to the device, one member per command; today only `ring` (`{s}`, §3.2 `cmd.ring`). Unknown members are ignored. CBOR key 82. *(a command must neither expire a pending `cfg` nor be replayed on an online edge, so it cannot be a `cfg` member.)* |
| `peer` | string | `sms_log` only | E.164 | The other party's phone number (§3.6). |
| `dir` | string | `sms_log` only | `out` \| `in` | Direction of the SMS this entry audits (§3.6). |
| `st` | string | `sms_log` and `/down` `rcpt` | `sms_log`: `sent` \| `failed` \| `recv` \| `blocked`; `rcpt`: `sent` \| `failed` | Outcome of the SMS this entry audits (§3.6); on a `rcpt`, what the bridge did with the up page `ref` names (§3.2). |
| `sms_ts` | int | `sms_log` only | ≥ 0, epoch s | When the SMS itself was sent/received, which may differ from the envelope's own `ts` if the pager was offline and queued the audit entry (§3.6). |
| `m` | array of strings | `grp_req` only | 1…8 distinct aliases, each the alias regex above | Requested group members, not including the requesting device's owner (§3.8). *(the group request names people by the aliases the device already holds in its book.)* |
| `url` | string | `/down` `book` nudge only | `https://host[:port]/path`, ≤200 bytes | Where the device fetches the full book (§3.7). *(The device holds no relay URL: its bootstrap bundle names only the broker, and a signed nudge is the one place it can learn one without re-provisioning.)* |
| `ref` | string | `/down` `rcpt` only | the `/up` wire id, ≤ 16 bytes | The up message a delivery receipt is about (§3.2). CBOR key 74. |
| `rsn` | string | `/down` `rcpt` with `st:"failed"` only | ≤ 16 bytes | Why the bridge could not deliver (§3.2). CBOR key 75. *(Also `moving`: a server frozen for a move refused the up message, §3.2 `rcpt`.)* |

Additional rules:
- `body` MUST NOT contain Unicode control characters `U+0000`–`U+001F` or `U+007F`. Relay strips
  them on ingest from the parent API and rejects if the result is empty. *(keeps
  JSON escaping bounded, and the e-paper renderer has no control-char handling.)*
- `body` MUST NOT be empty on a content message.
- **Unknown fields MUST be ignored, not rejected.** This is the forward-compatibility rule that
  makes §11 additive.
- Whether a device accepts a 1024-byte body is declared by its online `/status` key `mb` (§5.1, CBOR key 76), the maximum body in bytes. A device that has never reported `mb` is treated as the previous generation: bodies of at most 160 code points and 320 bytes (§3.3). The same key gates `rcpt` receipts (§3.2) and book type `fed` (`FEDERATION_DESIGN.md`).
- Field order is unspecified; a receiver MUST NOT depend on it. Publishers SHOULD emit
  `v,id,ts,kind,from,to,sndr,body,ack,…,n,sig` in that order to keep logs diffable (`sndr`
  only ever appears on a `/down msg` and takes the slot `to` would occupy on an up
  envelope — the two never appear together on the same envelope). **`sig` MUST be
  the last pair** (§2.4).
- A publisher SHOULD omit `kind` when it is `msg` and omit `to` when it has no recipient to name;
  both defaults are defined precisely so the common payload does not grow.
- `system` matches the alias regex, so it is a **reserved alias**: the relay MUST NOT issue it to a
  user *(§11's `system` enum headroom is only headroom if nothing else can claim it,
  and a user able to publish as `system` could forge relay notices)*. A `to` of `system` is an
  unknown recipient and takes §4.2's drop path. *(the reservation needs a matching
  inbound rule or it does not achieve what its rationale claims.)* `from:"system"` is **shape-valid
  on the wire** — wire-format validation checks shape only — but the relay MUST NOT attribute a
  stored message to `system` on the strength of a device-supplied `from`. Attribution of an `/up`
  message is the relay's decision from the device→user mapping, never the device's claim; a
  `from` that disagrees with that mapping is logged as a **security event** (same class as §4.1
  rule 4's wrong-device ack). This is a relay-side rule; it is deliberately *not* a reason to
  reject the envelope, so nothing the device sees changes.

### 3.2 Message kinds

| Kind | Topic | Shape | Notes |
|---|---|---|---|
| Down message (sender → device) | `/down` | `{"v":1,"id":"m_7f3a","ts":…,"from":"parent","body":"…","ack":null}` — **99 bytes** for the example above | Thread entry, rendered and acked. |
| Location request | `/down` | `{"v":1,"id":"m_7f3a","ts":…,"kind":"loc_req","from":"mom","ack":null}` — **78 bytes**; no `body` | Not a thread entry; device answers on `/loc` (§13.2). |
| Delivery receipt (relay → device) | `/down` | `{"v":1,"id":"m_0a1b2c3d","ts":…,"kind":"rcpt","ref":"u_91c0aa11","st":"failed","rsn":"sms_timeout","ack":null,"n":…,"sig":"…"}` — **146 bytes** signed JSON (124 with `st:"sent"` and no `rsn`), ≤ 90 bytes signed CBOR (62–78 typical); no `from`, no `body` | Not a thread entry, never shown/read-acked, QoS 1 with the persistent session only, not re-published (§5.3). Reports what the **bridge** did with an up page: the device's one chat-row tag, not a message (below). |
| Contact request (device → relay) | `/up` | `{"v":1,"id":"u_2b7c…","ts":…,"kind":"contact_req","name":"Grandma","ph":"+15551234567","ack":null,"n":…,"sig":"…"}` — ≈140 bytes; no `from`, no `body` | Adds a contact (§4.2); rate-limited and deduped on `id`. *(An add, not an approval request; see the paragraph below the table.)* |
| Book (relay → device) | `/down` | `{"v":1,"id":"m_…","ts":…,"kind":"book","bv":7,"d":"mom","c":[{"a":"mom","n":"Mom","t":"web"},…],"p":[{"n":"Uncle Bob","s":"pend"},…],"ack":null,"n":…,"sig":"…"}` — ≈590 bytes max | Not a thread entry; acked `shown` on apply (`DEVICE_PLAN.md` §4.3); only newest re-published. |
| Book nudge (relay → device) | `/down` | `{"v":1,"id":"m_…","ts":…,"kind":"book","bv":7,"url":"https://…/api/device/book","ack":null,"n":…,"sig":"…"}` — ≤338 bytes signed JSON; no `d`/`c`/`p`/`more` | A `book` with no `c` and no `p`. Sent only to a device whose `/status` carries `bpull:1`; the device fetches the book over HTTPS and acks `shown` once it is applied (§3.7); only newest re-published. *(A full book lists every allowed user and group, which no longer fits the 640-byte legacy envelope, §3.7.)* |
| Group request (device → relay) | `/up` | `{"v":1,"id":"u_…","ts":…,"kind":"grp_req","name":"Cousins","m":["mom","carol"],"ack":null,"n":…,"sig":"…"}` — ≤380 bytes signed JSON, ≤250 signed CBOR; no `from`/`to`/`body` | Asks the relay to create a group with the owner as creator (§3.8); deduped on `id`, 1 per minute per device; no reply on the wire. *(See `docs/CHAT_UI_DESIGN.md`.)* **Not implemented:** no firmware sends it, and the relay has no handler, so it is dropped as an unknown `kind` (§3.4). |
| Config (relay → device) | `/down` | `{"v":1,"id":"m_…","ts":…,"kind":"cfg","cfg":{"lock":{"clear":true,"auto":5}},"ack":null,"n":…,"sig":"…"}` | Not a thread entry; carries device settings; acked `shown` on apply (the `lock` shape is in `DEVICE_PLAN.md` §5.8); only newest re-published. |
| Config, OTA job (relay → device) | `/down` | `{"v":1,"id":"m_…","ts":…,"kind":"cfg","cfg":{"ota":{"img":"<64 hex>","isz":685168,"url":"https://storage.googleapis.com/<bucket>/fw/<id16>/full.z","osz":338784,"osha":"<64 hex>","fmt":"full"}},"ack":null,"n":…,"sig":"…"}` — ≤523 bytes signed JSON, ≤296 signed CBOR with the default bucket name (§3.3) | A `cfg` carrying `ota` (below). Sent only to a device whose last online `/status` carried `ota:1`; acked `shown` on acceptance **or** rejection; progress travels in `/status` (§5.1), not in acks. *(OTA firmware update, `docs/OTA_DESIGN.md`.)* |
| Config, GNSS disable (relay → device) | `/down` | `{"v":1,"id":"m_…","ts":…,"kind":"cfg","cfg":{"loc":{"gnss":false}},"ack":null,"n":…,"sig":"…"}` — ≤141 bytes signed JSON | A `cfg` carrying `loc` (below). Applied and acked `shown` at once, like `lock`; the device's resulting state travels in `/status` `gnss` (§5.1). *(GNSS disable, `docs/GNSS_DISABLE_DESIGN.md`.)* |
| Config, server move (relay → device) | `/down` | `{"v":1,"id":"m_…","ts":…,"kind":"cfg","cfg":{"mv":{"id":"mv_0123456789ab","host":"home.example","port":8883,"ca":{"url":"https://home.example/kid-pager/ca/<64 hex>.pem","sha":"<43 b64url>"}}},"ack":null,"n":…,"sig":"…"}` — ≤563 bytes signed JSON (§3.3) | A `cfg` carrying `mv` (below): an order or a cancel from the server the device is on, or a proof from the server it is moving to. Sent only to a device whose last online `/status` carried `mvc:1`; outcomes travel in `/status` `mv` (§5.1). *(Server move over the air, `docs/MOVE_DESIGN.md`.)* |
| Command, ring (relay → device) | `/down` | `{"v":1,"id":"m_7f3a91c0","ts":…,"kind":"cmd","from":"mom","cmd":{"ring":{"s":120}},"ack":null,"n":…,"sig":"…"}` — **163 bytes** signed JSON, ≤ 80 signed CBOR at the maxima; no `body` | Not a thread entry; plays the locate tune (below). Always signed; sent only to a device whose last online `/status` carried `cmdc` bit 0; acked `shown` on start, `read` when a key silences it; expires 5 min after creation; never re-published (§5.3). |
| Ack (device → relay) | `/up` | `{"v":1,"id":"m_7f3a","ts":…,"ack":"shown"}` — **51 bytes**; no `from`, no `body` | — |
| Up message (device reply) | `/up` | `{"v":1,"id":"u_91c0","ts":…,"from":"student","body":"ok coming","ack":null}` — **84 bytes** | Thread entry, routed to default recipient. |
| Up message, addressed | `/up` | `{"v":1,"id":"u_91c0","ts":…,"from":"student","to":"mom","body":"ok coming","ack":null}` — **95 bytes** | Thread entry, routed to named recipient. |
| SMS log (device → relay) | `/up` | `{"v":1,"id":"s_1a2b3c4d","ts":…,"kind":"sms_log","peer":"+12065550100","dir":"out","st":"sent","body":"On my way","sms_ts":…,"n":…,"sig":"…"}` — **170 bytes** signed JSON, **88 bytes** signed CBOR | Not a thread entry, not routed to anyone; audits the pager's own direct SMS send/receive (§3.6). QoS 1, deduped on `id` like any other up message. |
| Location | `/loc` | §13 | — |

A receiver distinguishes an ack from a content message by `ack !== null`. A payload with both a
non-null `ack` and a non-empty `body` is **malformed** (§3.4).

**`kind:"loc_req"` (see §13 for the answer it asks for).** A location request is a
down message with `kind:"loc_req"`, **no `body`**, `ack:null`, and `from` set to the requesting
user's alias. It is a request for a fix, not a message:

- The device MUST NOT `shown`- or `read`-ack it, and MUST NOT render it in the message thread. It
  is not a thread entry and it does not wake active mode. A redelivered `loc_req` (QoS 1 duplicate)
  MUST NOT cost a second fix: it is suppressed either by the §4.1 rule 7 dedup ring or by the
  rate limit of §13.3, both of which reach that outcome. There is no ack to re-send.
- The device answers on `pager/{own_id}/loc` (§13) with `req` set to **this message's `id`**,
  subject to the device-side rate limit in §13.3.
- Relay-side lifecycle: `queued → sent → fulfilled` (a `/loc` carrying a matching `req` arrived) or
  `expired`. Like §4's `expired`, `fulfilled`/`expired` are **derived at read time**; the expiry is
  **15 minutes** after creation *(a location answer that is a quarter of an hour late
  answers a question nobody is still asking; it is also short enough that a derived state needs no
  timer)*.
- A `loc_req` is **not** re-published on an online edge (§5.3) — a stale location request is
  worthless, and re-asking is one API call for the requester.
- **Firmware note:** current firmware treats a body-less down message as malformed and drops it
  *without acking* (§3.4). That is exactly the right behaviour for a device that predates this
  field: the request is never answered, it simply expires, and no message state moves backwards.
  Parsing `kind` is a firmware follow-up, not a prerequisite for the rest of the contract.

**`kind:"rcpt"` (relay → device; delivery receipts, `docs/BRIDGE_RECEIPT_DESIGN.md`).**
An up page whose delivery is **outbox-backed** (the recipient is reached through a bridge phone or a
federated relay: a book contact of type `sms`, `chat` or `fed`) is not delivered when the relay stores it,
so the device's PUBACK would say "sent" long before it is true. The relay therefore tells the device what
happened, once per transition of that delivery out of `queued`:

| Field | Value |
|---|---|
| `kind` | `rcpt` |
| `ref` (CBOR key **74**) | the up message's wire `id` (`u_…`, ≤ 16 bytes) |
| `st` (key **46**, shared with `sms_log`) | `sent` (the bridge reports the page left the phone / reached the peer relay) or `failed` |
| `rsn` (key **75**) | only with `st:"failed"`, ≤ 16 bytes: the stored delivery error (`sms_timeout`, `bridge_offline`, `no_link`, `unpaired`, `reassigned`, `paused`, `sms_<code>`, `peer_offline`, …); an unknown value is shown verbatim |
| `id` | `m_` + sha256(`rcpt:{deviceId}:{wireId}:{bid}:{st}`)[:8], so a retried ack or a tick re-run re-publishes the same id |

Rules a receiver MUST follow:
- **Not a thread entry.** Never inserted, never shown or read-acked, never counted by the dedup ring. It has no `from` and no
  `body` (the device intercepts it before the content path, like `cfg`/`book`/`loc_req`).
- **Idempotent and monotonic** on the up row named by `ref`: `sent` moves SENT → DELIVERED (a row still pending is first treated as confirmed) and nothing else; `failed` moves SENT
  or DELIVERED (or a still-pending row) → FAILED (`failed` always wins: a group copy can report both) and stores `rsn`; every other combination is a
  no-op, so a re-delivered receipt changes nothing and alerts nothing. A `ref` that no longer matches a thread entry is logged
  and dropped (cosmetic; the 32-deep thread is the bound).
- **A failure gets attention, not a row.** A `failed` receipt that changes a row raises the standard new-message alert once
  (buzz/LED, the peer's Home row marked unread until the tag is seen) and the row's own tag carries the failure. No synthetic
  chat row is inserted.
- **QoS 1 with the persistent session, never acked, never re-published** (the same durability as the §4.2 case-3 reply and
  `loc_req`). A lost receipt leaves the row at "relayed"; the web is the source of truth. *(an acked, re-published receipt would
  cost an up publish per page, the exact cost §4.2 refused; receipts are an indicator, not an audit.)*
- **Gate = `mb`.** A device whose last online `/status` carried `mb` (§5.1, CBOR key 76) gets `rcpt`; a device that did not gets
  the phase-1 fallback instead: a `system` down message `to <name> <h:mm>: not delivered (<reason>)` on failure and nothing on
  success.

The pager renders an up row's tag from the peer's book type `t` and the row state. For `t` in {`sms`, `chat`, `fed`}: PENDING "…",
SENT "relayed" (the broker has it, §4.2), DELIVERED "sent", FAILED "FAILED <rsn>". For every other peer the tags are the
long-standing "...", "sent" on the broker's PUBACK, "FAILED" (a receipt that arrives anyway still applies, and a failure
then reads "FAILED <rsn>"). A bridged page is written to the device's `msghist` three times: at insert, at SENT, and
once more when a receipt moves it (record version 3 adds `rsn`).

**`rsn:"moving"` (a server frozen for a move refuses a text).** *(a frozen server's `system` reply let the pager mark the
text sent while the server dropped it, so the text was lost; a receipt the pager can act on lets it send the text again to
the server it moves to, `docs/MOVE_DESIGN.md` §12.5.)* While a relay is frozen for a server move, it answers an up message
with no `kind` or `kind:"msg"` from a device whose last online `/status` carried `mb` with a receipt for that message, of
**any** recipient type, and does not store the message:

```
{"v":1,"id":"m_<8 hex>","ts":…,"kind":"rcpt","ref":"u_91c0aa11","st":"failed","rsn":"moving","ack":null,"n":…,"sig":"…"}
```

- `ref` is the refused envelope's `id` exactly; `id` = `m_` + sha256(`rcpt:{deviceId}:{ref}:moving:failed`)[:8], so a re-sent
  text gets the same receipt id. Signed, QoS 1 and never re-published like every `rcpt`. 161 bytes signed JSON at the
  maxima (§3.3).
- `moving` is the one `rsn` that does not end the row: the device re-queues the text under the **same** `id` and `to` and
  holds it until its move commits or is cancelled, or for 24 h if it holds no move order, then tries once more on its
  current server (at most once a day). A device that cannot re-queue it (no free reply slot, body no longer held) applies
  the receipt as an ordinary failure: the row reads `FAILED moving` with the failure alert. Every other `rsn` keeps the
  rules above. *(the refusing server never stored the text, so the next server sees the id once.)*
- A device without `mb` gets the `system` reply `moving servers, try later` instead, as before. A `contact_req` keeps its
  `system` reply; an `sms_log` is dropped.

**`kind:"contact_req"` (device → relay).** A contact request is an up message with
`kind:"contact_req"`, `ack:null`, and either `ph` (E.164 phone number) or neither `ph` nor `body`
(for an alias reference — use `name` as a display name and the relay infers the alias from context
or returns an error). Fields: `name` is required (1–16 code points, ≤48 UTF-8 bytes); `ph` is
optional (E.164 or absent). The device includes `n` and `sig` as with any `/up` from an `hmac`
device. The request is deduped on `id` like any up message. A request whose `ph` or implied alias matches an existing book contact is a no-op.
A `ph` of digits only is a phone number, never an alias: 10 digits are read as `+1` and the
digits, 11 digits starting with `1` as `+` and the digits, any other digit string is rejected. A
request rejected at ingest (bad number, blocked number, or an alias neither in the owner's book
nor a person with a `message` edge to the owner) is answered by one `system` down message naming
the request's `name` and the reason; a request the book already satisfies is answered
`<name>: already in your book` and not recorded.

A request is an **add**, not a request for approval: the relay
adds the entry at once (a phone becomes the owner's family SMS contact; an alias resolves only to
a same-family person or a person with a `message` edge to the owner, and any other alias gets
the one `no contact` reply), and it appears in the next book's `c[]` whether or not the owner may
message it. Whether a message to it delivers is §4.2's decision. Adds are limited to
at most 10 per device per hour (`too many adds; try later`) and 32 added entries per
owner (`<name>: address book full`). An owner without an SMS number whose policy does not allow
the number yet gets `<name>: added; needs a parent's OK to text` or `<name>: added; settings
don't allow texting`, and the number stays off `cfg.sms` until allowed. *(Membership and permission
are separate; docs/BOOK_ADD_ANYONE_DESIGN.md.)*

**`kind:"book"` (relay → device).** An address book is a down message with `kind:"book"`, `ack:null`,
carrying the approved contacts and pending requests for this device:
- **Not a thread entry:** the device MUST NOT render it in the message thread, and MUST NOT `shown`-
  or `read`-ack it in the normal sense. Instead, the device acks with `shown` **once the book has
  been applied** (atomically written to NVS), which is what signals to the relay that the book has
  landed.
- **Newest only:** the relay expires any older unacked `book` when it creates a new one. Re-publish
  on an online edge (§5.3) includes `book`.
- The payload carries `bv` (book version), `d` (default recipient alias), `c[]` (approved contacts,
  max 10), `p[]` (pending requests from §4.2, max 4, each with status `pend` or `no`), and `more`
  (reserved for chunking).
  *(The relay does not send `p`. A full book always carries `c`,
  possibly empty, so it is never read as a §3.7 nudge; a receiver MUST treat an absent `p` as
  empty.)* *(An add creates the entry, so there is nothing to list as pending.)*
- A `/down book` is signed by the relay (§2.4, §2.6), carrying `n` and `sig`.

**`kind:"cfg"` (relay → device).** A configuration message is a down message with `kind:"cfg"`,
`ack:null`, carrying device settings that only the relay can modify (passcode lock, auto-lock
timing, CA trust, the SMS contact allow-list, etc.). Fields: `cfg` is an object that currently
holds `lock` (see `DEVICE_PLAN.md` §5.8 for structure), `ca` (`V02_DESIGN.md` §4.4), `sms` (§3.6/§10 — an array of
`{n, p}` objects, the device's *whole* SMS contact allow-list, replaced wholesale on every push;
`[]` is a legal push meaning "no SMS contacts"). Unknown members of `cfg` are ignored, making
this the home for future settings. *(CFG key 3, formerly `wifi`, is retired and never reused, §10.)*
- **Not a thread entry:** the device MUST NOT render it in the message thread, and MUST NOT
  `shown`- or `read`-ack it in the normal sense. Instead, the device acks with `shown` **once the
  config has been applied**.
- **Newest only:** the relay expires any older unacked `cfg` when it creates a new one. Re-publish
  on an online edge (§5.3) includes `cfg`.
- A `/down cfg` is signed by the relay, carrying `n` and `sig`.

**`cfg.ota` (relay → device, OTA firmware update).** *(an image is named by the SHA-256 esptool
appends to it, so the object can come straight from a public bucket and the signed `cfg` alone
authorises the update; `docs/OTA_DESIGN.md`.)* A fifth `cfg` member, CFG key 4 (§10),
holding either a job or a cancel:
- Full-image job: `{"img":"<64 hex>","isz":685168,"url":"https://storage.googleapis.com/<bucket>/fw/<id16>/full.z","osz":338784,"osha":"<64 hex>","fmt":"full"}`.
  `img` is the target's image id (the appended SHA-256), `isz` its size in bytes, `url` the
  absolute `https://` URL of the object (one direct GET, `Range` resume allowed), `osz` and `osha`
  the object's size and SHA-256 as downloaded, `fmt` `full` (zlib).
- Delta job: the same plus `"fmt":"delta"`, `"base":"<64 hex>"` (the image id the patch applies
  to) and `"psz"` (detools patch bytes after inflation).
- Cancel: `{"cancel":true}` aborts any stored job; no other member.
- Encoding: in CBOR `img`, `osha` and `base` are bstr(32) and `fmt` is `0` (full) or `1` (delta).
  In JSON the three hashes are **64 lowercase hex characters, not base64url**, an exception to
  §10's JSON note *(the relay's JSON form emits hex, `relay/app/firmware.py` `build_cfg_ota`)*.
  `isz` and `osz` are 1…2097152.
- Relay: only a super admin pushes a job or a cancel, and a job only to a device whose last online
  `/status` carried `ota:1` (§5.1). The relay sends a delta whose `base` matches the device's
  reported `img`, otherwise the full object. *(Server move: an image that predates moves would boot
  the identity the device left, `docs/MOVE_DESIGN.md` §12.3.)* The firmware index entry of a
  move-capable build carries `caps: ["mv"]`, written by `tools/fwpub.py` from the `KPCAPS1:mv;` tag
  embedded in the image and never by hand; the relay never sends a job for a build without `mv` to
  a device that has committed a server move (§3.2 `cfg.mv`).
- Device: ack `shown` once the job is stored in NVS, or once it is rejected. It is rejected for a
  `base` that is not the running image, a running image still pending verify, no rollback
  bootloader, `img` already running, `img` on the device's failed list, `isz` larger than the OTA
  slot, or a `url` that is not `https://`. Once the device has committed a server move, it also
  refuses to install a downloaded image whose `KPCAPS1:` tag does not list `mv` (checked after the
  download verifies, before the boot partition is switched): `ota_st:"fail"`, `ota_err:"caps"`. A rejection still reports `ota_st:"fail"` with an
  `ota_err` (§5.1). A newer `cfg.ota` replaces the stored job. In airplane mode the job stays
  parked and costs nothing. Newest only and re-published on an online edge like any `cfg`.

**`cfg.ast` (relay → device, font OTA).** *(`docs/ASSETS_OTA_DESIGN.md` §3; the font image
goes to the `assets_ota` partition, never to `assets`.)* A seventh `cfg` member, CFG key 6 (§10),
the same shape as `cfg.ota` (full image only) plus a required `fv`:
`{"img":"<64 hex>","isz":736237,"url":"https://storage.googleapis.com/<bucket>/as/<id16>/full.z","osz":379008,"osha":"<64 hex>","fmt":"full","fv":1}`
(`fv` = the image's format version, uint 1…255, OTA sub-key 9). `img` is the SHA-256 of the whole
font image; the other members are as `cfg.ota`. `{"cancel":true}` cancels a stored font job only.
- Device: ack `shown` once the job is stored, or once it is rejected. Rejected with `ota_err`
  `nopart` (no `assets_ota` partition), `fmt` (`fv` above the firmware's maximum, a delta, or a
  missing `fv`), `size` (`isz` above partition size − 4 KiB) or `run` (`img` already active).
  The app-only gates (`nobl`, `pv`, `bad`) do not apply. Firmware without font OTA skips key 6
  and does not ack it. Progress is the ordinary `ota_t`/`ota_st`/`ota_pct`/`ota_err` (§5.1);
  states are `wait`, `dl`, `ok`, `fail` (no reboot).
- Relay: only to a device whose last online `/status` carried `ast` 1 or 2; one job (app or
  font) at a time. Own pending slot `pendingCfgAst`, re-published on the online edge, dropped
  when an online `/status` lacks `ast`.

**`cfg.loc` (relay → device, GNSS disable).** *(a module with a damaged GNSS antenna must be able
to stop powering the receiver while location keeps working from the serving cell;
`docs/GNSS_DISABLE_DESIGN.md`.)* A sixth `cfg` member, CFG key 5 (§10), a map `{gnss}`:
- `gnss` (bool): `false` stops the device from ever powering its GNSS receiver; `true` re-enables
  it. Absent means no change, so `{}` is a legal no-op. Unknown sub-keys are ignored.
- Device: persist the flag, then ack `shown` immediately, like `lock`. While it is
  `false`, every location attempt (on-demand `loc_req` or scheduled) skips GNSS and sends a cell
  report (§13.2), and the scheduled GNSS-while-moving attempt never starts; `loc_move_s` (§5.1) is
  still reported as configured. A device that has never received `cfg.loc` behaves as `gnss:true`.
- Relay: newest only and re-published on an online edge like any `cfg`. The device's current
  value is reported back as `/status` `gnss` (§5.1).

**`cfg.mv` (relay → device, server move).** *(a whole deployment moves to another server with every
pager following a signed message instead of a typed setup code; `docs/MOVE_DESIGN.md`,
`docs/MOVE_FIRMWARE_DESIGN.md`.)* An eighth `cfg` member, CFG key 7 (§10), a map in one of three
shapes. The **source** is the server the device is on; the **target** is the one it moves to.

| Sub-key | Name | Type | In |
|---|---|---|---|
| 0 | `id` | tstr, the move id (§1), `^[a-z0-9_]{3,16}$` | all |
| 1 | `host` | tstr, 1–127 bytes, hostname or IP literal: the target's broker | order |
| 2 | `port` | uint, 1–65535 | order |
| 3 | `ca` | map, the `cfg.ca` sub-map `{url, sha}` (§10): the target's CA pointer, `https://`, ≤ 200 bytes, under the target's public base URL (which may carry a path) | order, optional; absent = an unpinned target |
| 4 | `cancel` | bool, `true` | cancel |
| 5 | `ok` | uint, 0…2⁵³−1 | proof |

- **Order** `{id, host, port[, ca]}`, neither `cancel` nor `ok`. From the source, signed under the
  device's key `k` (§14.5). The device derives `k'` and `pw'` (§14.8), stores a pending identity
  (target host, port, CA, `pw'`, `k'`) and acks `shown` once it is stored **or** refused; the
  outcome travels in `/status` `mv` (§5.1). Refused (`rsn` `rej`) when the device does not sign,
  runs an image pending verify, or the host is malformed; also (`rsn` `rej`) by firmware that cannot
  run a move, which then stores nothing *(an image without the move trials reports no `mvc`, but an
  order queued while an earlier image reported it can still arrive)*; refused (`rsn` `down`) when `ca` is absent
  and the active identity is pinned, or the device is on the Beam bearer *(no trust downgrade by a
  push; from Beam, an unpinned direct trial would hand `pw'` to whoever answers an unvalidated TLS
  session)*. Deferred without an ack while an OTA or font download, a CA fetch or a CA apply runs,
  or a `cfg.br` request is `try`. The device fetches the CA before it
  disconnects from the source. On the direct bearer a failed fetch is reported (`st` `fail`, `rsn`
  `ca`) but the order stays stored, and the pending identity is not used to connect until the CA
  has been fetched. A device on the Beam bearer handles an order the same way and makes the move over
  the direct bearer (below). An order whose `id`
  is the device's current move id, or one it has finished, is acked and otherwise ignored, so the
  source may re-send it freely.
- **Cancel** `{id, cancel:true}`, nothing else. From the source, signed under `k`. Ends an unsettled
  move with that `id` (`st` `cxl`); acked once applied. *(a device holding an unsettled order keeps
  retrying the target, so abandoning a move must say so.)*
- **Proof** `{id, ok:N}`, nothing else. From the target, on the target's broker, signed under `k'`.
  The device, connected to the target with `pw'`, publishes `/status` signed under `k'` carrying
  `mv{id, st:"try"}`; the target answers each such `/status` with a proof whose `N` is that
  `/status`'s `n`. The device commits only when `N` ≥ the first `n` it drew in this trial, then acks
  the proof `shown`. *(CONNACK alone does not show the target is genuine; only a holder of `k'` can
  sign the proof.)*
- Any other combination is malformed: dropped, not acked, counted.
- Relay: sent only to a device whose last online `/status` carried `mvc:1`. Own pending slot,
  newest only, re-published on an online edge like any `cfg`. One move id for the whole move: a
  device that fails is never sent a new id; it retries by itself and from its Device screen.
- **A device on the Beam bearer moves over the direct bearer.** Beam's group decides which broker a
  Beam session reaches, so a pager cannot follow an order through Beam by itself. It therefore
  runs the same trial as a direct pager: TLS from the modem to the order's `host`:`port` with the
  order's CA. On commit it stores the bearer choice `direct` with the new identity; on a failed
  trial it goes back to Beam and the source. Nobody has to touch the Soracom group for the move,
  and the target's admin can bring the pager back to Beam afterwards (`cfg.br`, below).
- Device trial schedule, reverts and commit are in `docs/MOVE_FIRMWARE_DESIGN.md`
  §5. The wire consequence a relay relies on: after a commit the device accepts nothing signed under
  `k` and talks only to the target.
- Encoding: `ca.sha` is bstr(32) in CBOR, base64url without padding in JSON, as `cfg.ca`.

**`cfg.br` (relay → device, bearer change).** *(a pager that moved to this server over the direct
bearer is told to try Soracom Beam again, once the admin has pointed a Beam group at this server.)*
A ninth `cfg` member, CFG key 8 (§10), a map in one of two shapes, both signed under the device's
key like every `cfg`.

| Sub-key | Name | Type | In |
|---|---|---|---|
| 0 | `id` | tstr, `br_` + 12 lowercase hex, `^[a-z0-9_]{3,16}$` | both |
| 1 | `b` | tstr, `beam` | try |
| 2 | `ok` | bool, `true` | proof |

- **Try** `{id, b:"beam"}`. The device acks `shown` once it has stored or settled the request; the
  outcome travels in `/status` `br` (§5.1).
  - `na`: the SIM's carrier preset has no Beam bearer. Nothing changes.
  - `ok` at once: the device is already on Beam.
  - Otherwise the device stores the request, leaves its direct session and connects through Beam
    with the **same** login and key. On that session it publishes `/status` carrying
    `br{id, st:"try"}` (and `tls:"proxy"`). When the proof arrives it keeps Beam as its bearer
    (`st` `ok`).
  - A refused or failed connect, no usable Beam session within 180 s, or no proof within 180 s of
    the session becoming usable is a failed attempt; the device spends 60 s on the direct bearer
    between attempts. After 3 failed attempts, counted across restarts, the device goes back to the
    direct bearer for good and reports `st` `fail` with `rsn` `conn` (no session), `auth` (login
    refused: the Beam group still points at another server) or `proof`; an attempt cut short by a
    reset counts as `conn`. *(a pager must never be left on a bearer that does not reach its
    server.)*
  - Deferred without an ack while a server move is unsettled, a move trial runs, or an OTA or font
    download, a CA fetch or a CA apply runs. A try whose `id` is the stored one is acked and
    otherwise ignored; a different `id` replaces a settled request and is deferred while one is `try`.
- **Proof** `{id, ok:true}`. The relay answers every `/status` that carries `br{id, st:"try"}` for
  the id it issued **and** `tls:"proxy"` with a proof *(between attempts the device reports `try`
  from the direct bearer, where a proof would be dropped)*. The device accepts it only on a Beam
  session, only for the stored id and only while an attempt waits for it, then acks it `shown`; a
  proof it does not accept is dropped without an ack and not counted as malformed. *(the login already tells the servers apart, since only this server's broker
  accepts it; the signed proof also shows the relay behind the broker is reading the pager.)*
- Any other combination is malformed: dropped, not acked, counted.
- Relay: sent only to a device whose last online `/status` carried `brc:1`. Own pending slot, newest
  only, re-published on an online edge like any `cfg`. Firmware that cannot run a move ignores
  `cfg.br` like an unknown `cfg` member and reports neither `brc` nor `br`.
- The bearer choice survives a new setup code and a factory reset, like the carrier: a pager that
  moved off Beam stays on the direct bearer and dials the code's host itself.

**`kind:"cmd"` (relay → device; one-shot commands).** *(a `cfg` is a setting with newest-only
semantics and is re-published on every online edge, while a command is an action that is wrong
when it arrives late; a separate kind keeps each from disturbing the other.)* A command is a down
message with `kind:"cmd"`, `ack:null`, **no `body`**, `from` set to the requesting user's alias,
and `cmd` (key 82), a map holding **exactly one** member, the command. Rules every command follows:
- **Signed only.** The relay sends `cmd` only to an `hmac` device (§14.5); a device that is not
  provisioned with `req_sig` drops a `cmd` unparsed and does not ack it. *(an unsigned order that
  makes a pager ring is a nuisance anyone on the broker path could replay.)*
- **Not a thread entry.** Never rendered in the thread, never counted by the §4.1 rule 7 dedup
  ring; intercepted before the content path like `cfg`/`book`/`loc_req`/`rcpt`. Applied in every
  lock state and mode.
- **Fresh only.** The relay's lifetime for a command is **5 minutes** after creation: a delivery
  still `queued` or `sent` then is `expired`, **derived at read time** like a `loc_req` (§3.2),
  and the relay never publishes (first send or retry) a command older than that. The device
  enforces the same bound from `ts`: it applies a command only when its network clock is known
  (§3.5) and `|now − ts| ≤ 300 s`; otherwise it counts the command, drops it and does not ack it.
  *(the broker holds a QoS 1 message for an offline persistent session for hours, and a pager
  that rings in class an hour after the search ended is worse than one that never rings.)*
- **Never re-published** on an online edge (§5.3), and not counted against its cap.
- **Members.** Unknown members of `cmd` are ignored. A `cmd` in which the device applies no member
  (all unknown, or the known one malformed) is dropped and **not acked**, so the relay sees it
  expire *(the same outcome as an unknown `kind`, §3.4, so a newer command never needs a new kind)*.
  The relay sends one member per envelope, so one ack answers one command.
- **Gate.** Each command has a bit in `/status` `cmdc` (§5.1, key 83); the relay sends a command
  only while the device's last online `/status` carried its bit. Firmware that predates `cmd`
  reads it as a body-less message and drops it without an ack (§3.4), so nothing moves backwards.

**`cmd.ring` (relay → device, "find my pager").** CMD key 0 (§10), a map `{s}`; `cmdc` bit 0.
- `s` (uint): `1`…`120` starts the locate tune, repeating, for `s` seconds (a larger value is
  clamped to 120); `0` stops it. Absent, negative or not a uint is malformed: dropped, not acked.
- **Start.** The device starts the tune (it ignores every per-chat mute), may show a "press any
  key" screen, and acks `shown` once the tune has started. A start that arrives while a ring is
  playing restarts the timer with the new `s` and is acked `shown`.
- **Silenced by a key.** The first key or button press while it rings stops the tune and is
  consumed (it does nothing else); the device then acks the start order `read`. A ring that runs
  its `s` seconds out ends with no further ack. *(`read` already means "a person acted on it",
  so a parent learns the pager was found without a new ack state.)*
- **Stop** (`s:0`): stops a playing ring, or does nothing; acked `shown` once applied either way.
  The start order it silenced keeps the state it had reached.
- **Once per order.** The device keeps the `id` and `ts` of the last ring order it applied, and
  whether a key silenced it, in RTC memory (§9.3). An order with that `id` is re-acked (`read` if a
  key silenced it, else `shown`) and changes nothing, so a redelivered start never restarts a ring
  a key stopped. An order whose `ts` is older than the stored `ts` is acked `shown` and changes
  nothing. *(a retried publish is re-signed with a new `n`, so the replay window alone does not
  recognise it.)*
- **Relay.** The requester must be allowed to `/locate` the device's owner (§13.3 item 7, as the
  relay applies it: the owner, a holder of a `locate` edge from the requester to the owner, or a
  family admin of the owner's family; super gets no bypass by role), checked server-side at the
  API; the device is not the gate. The order is stored as a `messages` doc
  `kind:"cmd"` with `cmd:{ring:{s}}` and one pager delivery, in the requester↔owner conversation
  but never updating `conversations/{convKey}`, so its read rule is the existing `messages` rule
  and delivery uses §4's states: `queued → sent → shown → read`, plus the derived `expired`. A new
  ring order supersedes the device's previous one: a previous delivery still `queued` is moved to
  `failed` with `error:"superseded"` in the same transaction that stores the new order, and is
  never published. A start within 60 s of a previous start that is not `failed`, `expired` or `read`
  (silenced by a key), with no stop since, is coalesced onto it (no new order). The device is chosen as for `/locate`: the
  owner's lowest non-revoked device id.
- **HTTP API** (the web's entry point, named like `/locate`):
  `POST /api/conversations/{alias}/ring`, body `{"s":120}` (uint 0…120; absent body or `s` means
  120; `0` stops). Responses: `202 {"requestId":"m_…","coalesced":bool,"online":bool}` (`online`
  is the device's last `/status` state; an offline device's order is still stored and sent, and
  expires unless the pager reconnects within the 5 minutes); `400` `s` out of range; `404 unknown
  recipient`; `403 not allowed to ring this user`; `409 no ringable device` (no non-revoked device
  or no enabled pager backend); `409 pager cannot ring` (the device is not `hmac`, or its last
  online `/status` lacks `cmdc` bit 0). A publish the broker refuses leaves the delivery `queued`
  for the tick's retry inside the 5 minutes; the response is still `202`.

### 3.3 Envelope size limit

**Hard limit: 1280 bytes** for the `pager/{device_id}/…` namespace. Any payload larger than
1280 bytes MUST be dropped unparsed by both relay and device. The ceiling is the 1024-byte body
(§3.1) plus the envelope; it stays well under the modem library's 1540-byte receive buffer, which is
what cannot be raised cheaply (8× the increase in internal RAM, `docs/GOTCHAS.md`). A device
that has not reported `mb` (§5.1) still applies the old 160-code-point / 320-byte body cap and the
relay still sends it nothing longer; the 1280-byte envelope limit is only ever reached by a device
that did. 
Worst case, with every field at its maximum and JSON escaping expanding `"` and `\` to two bytes.
**This table is a deliberately conservative per-field ceiling, not a payload that can exist**: it
sums each field's independent maximum, and several of those maxima are mutually exclusive.

**JSON, unsigned (v1):**
```
{} 2
"v":1, 6
"id":"<=16>", 24
"ts":1757700000, 16
"from":"<=16>", 26
"body":"<=1024>", 1034  
"ack":"<=8>", 16
  ----
  1124 v1 down msg, text fields only  

"sndr":"<=16>", 26   (`/down` group page only, §3.1)
  ----
  1150 v1 down msg in a group  

"to":"<=16>", 24
  ----
  1148 up msg with to  

"sig":"<11 base64url chars>", 20   (the tag is 8 bytes, §3.1, which is 11 base64url characters)
  ----
  1168 up msg with to and sig (signed)  
```

**JSON, signed (with `n` and `sig`):**
```
"n":9007199254740991, 19  (n's max grew from 2^32-1 (10 digits) to 2^53-1 (16 digits), +6 B)
"sig":"<11 base64url>", 20
  ----
  1153 down msg, signed  
  1179 down msg in a group, signed (+26 for `sndr`)  
  
  ----
  1129 up msg without to, signed  
```

**CBOR, signed (with `n` and `sig`):**
- Down message 75 B, up message 55 B, `/status` ≈78 B, location ≈105 B — roughly 25% smaller than
  signed JSON. A group down message adds `sndr` (key 51, §10): +19 B with a 16-character alias
  (≈94 B), +6 B at a typical 3-character alias. *(stated because a two-byte integer key plus a
  string head is not the same +26 the JSON form pays.)*

*(Counted from the CBOR encoding that a device and the relay both use.)* The largest content envelope is a **group `/down` message with a 1024-byte body**: signed CBOR ≈ **1114 bytes** (map head 1, `v` 2, `id` 18, `ts` 6, `from` 18, `body` 1028 — a 1024-byte text string has a 3-byte head — `ack` 2, `sndr` 19, `n` ≤10, `sig` 10); an addressed `/up` message is ≈ **1104 bytes**. Headroom under 1280 is **≥ 166 bytes**. The signed **JSON** form with a worst-case body is larger (each `"` and `\` costs two bytes, and a non-ASCII body written as `\uXXXX` costs six per character, §3.3's raw-UTF-8 rule): a publisher that encodes JSON MUST check the encoded length against 1280 before it publishes and MUST NOT send an envelope over it. The pager encodes CBOR only, so this binds the relay (`devcfg._assert_within_envelope_limit`'s equivalent for messages). Every other payload in this section (OTA `cfg` 523/547 bytes, `/status` ≤ 625 JSON) is unchanged and has 600 or more bytes of headroom under 1280.

The two new envelopes sit
well inside the limit: a maximal `/down` book nudge (§3.7, `url` at 200 bytes, `bv` and `n` at
their maxima) is **338 bytes** signed JSON; a maximal `/up` `grp_req` (§3.8, `id` 16, `name` 48
bytes with every byte JSON-escaped, 8 aliases of 16) is **380 bytes** signed JSON and ≈250 bytes
signed CBOR. Both are well under the 1280-byte limit. `/status`'s `bpull` (§5.1) adds 10 bytes to a payload that is under 250. The §3.7 fetch
response is an HTTPS body, not an MQTT payload, and is **not** subject to this limit; its own
bound is §3.7's 4096 bytes.

*(The one escaping assumption the limit depends on.)* Publishers MUST serialise non-ASCII `body` characters as **raw UTF-8, not `\uXXXX`
escapes**. §3's "minified UTF-8 JSON" already implies this, but the consequence is load-bearing:
a legal 1024-byte non-ASCII `body` (340 CJK characters) emitted with `\u` escaping is about 2040 bytes and would be
dropped unparsed by every receiver. The relay and the device both emit raw UTF-8.

*(OTA, contact-request replies and battery stats; measured with the relay's own
encoder so the worst case stays a number in this section.)* A maximal `/down` `cfg.ota` delta job
(hex hashes, both sizes at 2 MiB, `n` at its maximum) is **523 bytes** signed JSON and 296 signed
CBOR with the default bucket name (`<project>-pager-fw`, ≤ 39 characters, `url` 115 bytes), and
**547 / 320** with a 63-character bucket name. That makes it the largest signed JSON payload
here, so the headroom figure above becomes **≥ 93 bytes** (≥ 117 with the default bucket). The
relay checks both encodings against the legacy 640-byte limit before it publishes a `cfg`
(`devcfg._assert_within_envelope_limit`), so a longer `url` fails at push time and never reaches
a device. A cancel is 136 / 55. A §3.2 `contact_req` rejection reply is a `system` down message
whose `body` is ≤ 90 bytes (a 48-byte name plus the longest reason, 42 bytes). An online
`/status` with every §5.1 field at its maximum is 448 bytes JSON / 215 CBOR; the OTA fields (keys
62–67) bring it to 559 / 278, and `bs` (key 68) brings the CBOR form to 327 with a one-hour
window's typical counters and 399 with every counter at 2³²−1. The JSON form with `bs` is 695–858
bytes, over the limit, so **`bs` is CBOR-only: a device that encodes `/status` as JSON MUST omit
`bs`** *(the firmware emits `/status` only in CBOR, so this costs nothing today and keeps the
JSON form legal)*.

*(A §4.2 refused-send reply, `<n>: needs a parent's OK; resend once approved`, is up to 48 + 43 = 91 bytes, one over the 90 quoted above; the envelope limit is unaffected.)*

*(GNSS disable, stated so the worst case stays a number in this section.)* A maximal
`/down` `cfg.loc` (`id` 16, `n` at its maximum) is **141 bytes** signed JSON. `/status` `gnss`
(key 69, §5.1) adds 9 bytes JSON / 3 CBOR, so the every-field online `/status` becomes 568 / 281
bytes (402 CBOR with `bs` at its maximum); the headroom figures above stand.

*(Soracom bearer, stated so the worst case stays a number in this section.)* `/status`
`car` (key 70, §5.1) at 24 characters adds 33 bytes JSON (57 if every character were escaped) / 28
CBOR, so the every-field online `/status` becomes 625 / 309 bytes (430 CBOR with `bs` at its
maximum); `tls:"proxy"` is shorter than `unpinned`, so it adds nothing. Still within the §3.3 limit.

*(Server move, stated so the worst case stays a number in this section.)* A maximal `/down`
`cfg.mv` order (`id` 16, `host` 127, `port` 65535, `ca.url` 200, `n` at its maximum) is **563
bytes** signed JSON and ≈ 445 signed CBOR; a typical one (`pager.example.net`, a 107-byte CA URL
under `/kid-pager`) is 358 bytes JSON. A cancel is 159 bytes, a proof with `ok` at its maximum 167,
a `rcpt` with `rsn:"moving"` 161 (all signed JSON). The relay checks `cfg.mv` against the legacy
640-byte limit like every `cfg` (`devcfg._assert_within_envelope_limit`). `/status` `mvc` (key 77)
adds 8 bytes JSON / 3 CBOR, so the every-field online `/status` becomes 633 bytes JSON. `/status`
`mv` (key 78) is up to 67 bytes JSON, which would take that over 640, so **`mv` is CBOR-only: a
device that encodes `/status` as JSON MUST omit `mv`** *(the firmware emits `/status` only in CBOR,
so this costs nothing)*; in CBOR it adds ≤ 40 bytes, so the every-field online `/status` becomes
352 bytes CBOR (473 with `bs` at its maximum).

*(Commands, stated so the worst case stays a number in this section.)* A maximal `/down`
`cmd.ring` (`id` 16, `from` 16, `ts` 2×10⁹, `s` 120, `n` at its maximum) is **163 bytes** signed
JSON and **80** signed CBOR (74 with a realistic `n` below 2¹⁶); a stop is 161 / 79. A future
command member must keep its whole envelope under the legacy 640 bytes; the relay checks a `cmd`
like a `cfg` (`devcfg._assert_within_envelope_limit`). `/status` `cmdc` (key 83) adds 3 bytes
CBOR, so the every-field online `/status` becomes 355 bytes CBOR (476 with `bs` at its maximum).
In JSON it would add 9 bytes and take the 633-byte every-field form over 640, so **`cmdc` is
CBOR-only: a device that encodes `/status` as JSON MUST omit it** *(the firmware emits `/status`
only in CBOR, so this costs nothing; a JSON-only device simply never gets a command)*.

### 3.4 Malformed payload handling

A payload is malformed if it is >1280 bytes, not valid UTF-8, not a JSON or CBOR object, missing
`id`/`ts`/`ack`, has an out-of-range field, violates a `body` rule, sets both `ack` and `body`,
or (for a device-originated envelope on an `hmac`-authenticated device) lacks a valid `sig` or
falls outside the replay window. The one exception: an unsigned `/status` with `state:"offline"` is
accepted **only** from the broker-generated LWT, never from a device publishing an up message.

*(unknown **values** need the same rule as unknown fields, or the enum additions in
§3.1 are not additive after all.)* A `kind` the receiver does not recognise is handled exactly like
`loc_req` is handled by text-only firmware as: **do not render, do not ack, count it, drop it.** The message
then expires at the relay, which is the visible, correct outcome. This is the only place a newer
receiver may treat a well-formed envelope as undeliverable; it is deliberately the same code path
as §3.4's malformed handling below.

- **Device:** log, increment a counter, **do not ack**, do not render, do not reboot. The message
  stays `sent` at the relay and the parent UI shows it as undelivered.
- **Relay:** log with the topic and first 64 bytes, drop. Never crash the ingest path on a parse
  error — one bad payload must not take down ingest, and must not fail the
  broker's webhook request either: the relay logs it, drops it, and still answers 2xx, or the
  broker will redeliver the same bad payload forever. Never auto-reply on MQTT. *(one exception, and
  the only one: an up message whose `to` names an unknown or disallowed recipient is answered with
  one `system` down message — see §4.2. That is a routing failure of a well-formed payload, not a
  parse failure.)*
- The relay's HTTP API rejects oversize/invalid bodies with `400` **before** anything is stored, so
  a malformed message never reaches the air interface.

### 3.5 Clock

The device sets `ts` from the LTE network clock obtained at attach (NITZ / modem RTC via
`walter-modem`). If no network time is available yet, the device publishes `ts: 0` and the relay
substitutes its own receive time. *(avoids adding an SNTP/`esp_netif` code path
purely for timestamps; the relay is already authoritative for thread ordering.)*
Thread order in the parent UI is the relay's insertion order (SQLite rowid), **not** `ts`.

### 3.6 `kind:"sms_log"` (device-direct SMS)

The pager may send and receive SMS **directly
through its own modem**, to a phone-number allow-list the device's owner (or an admin) manages in
the web app — a delivery path that works without the relay, for exactly the case the relay itself
cannot cover (the relay and the broker are both down, or the parent's own phone has no data). The pager has **no UI of its own** to add, edit or remove an allow-list entry — only the parent, in
the web app, can.

- **The allow-list itself is not a wire message.** It travels as `/down cfg.sms` (§3.2's `cfg` kind,
  §10's `cfg.sms[]` sub-map): an array of `{n, p}` (name, E.164 phone), the *whole* list every time,
  newest-wins exactly like `cfg.lock`/`cfg.ca`, acked `shown` once the device has written it to NVS.
  Max 8 entries. The relay's own name-length cap for this list (24 UTF-8 bytes, tighter than
  `book`/`contact_req`'s 48-byte name cap) exists purely so 8 maximal entries always fit under the
  envelope limit in *both* wire encodings (§3.3); a future revision that widens the name cap back to 48 bytes would
  first have to either shrink the entry cap or move to CBOR-only delivery for this one kind. *(the relay derives the list: the member's approved contacts plus, when their outbound policy allows any number, every family contact; names are unique per family because the pager matches by name.)* *(An owner who holds an `smsNumber` gets their SMS contacts in `c[]` instead; see §3.2.)*
- **Sending.** A message to an SMS contact goes out through the modem's own `smsSend()`, never
  through `/down`/`/up` at all — the relay is not in this path.
- **Receiving.** An inbound SMS from a listed number is inserted into the on-device thread and
  alerts like any other message; from an unlisted number, it is **never shown** to the student —
  only logged.
- **The audit trail, non-negotiable:** every SMS in either direction — sent, failed, received, or
  blocked — produces exactly one signed `/up` envelope, `kind:"sms_log"`, id `s_` + 8 hex, QoS 1,
  deduped on `id` exactly like any other up message (redelivery-safe). Fields, beyond the base
  envelope's `id`/`ts`/`n`/`sig`:

  | Field | Type | Range | Meaning |
  |---|---|---|---|
  | `peer` | string | `^\+[1-9]\d{6,14}$` (E.164) | The other party's phone number. |
  | `dir` | string | `out` \| `in` | Direction of the SMS this entry audits. |
  | `st` | string | `sent` \| `failed` \| `recv` \| `blocked` | Outcome: `sent`/`failed` for `dir:"out"`; `recv`/`blocked` for `dir:"in"` (`blocked` = sender not on the allow-list, never shown). |
  | `body` | string | ≤160 Unicode code points; **empty allowed** | The SMS text. Unlike an ordinary content message's `body` (§3.1), an empty `body` is legal here — some real handsets/gateways deliver a body-less SMS, and this is an audit record of what happened, not a thing a human reads on the pager's screen. |
  | `sms_ts` | int | ≥ 0, epoch s | When the SMS itself was sent/received — differs from the envelope's own `ts` whenever the pager was offline and queued the entry. |

  Example (JSON, signed, ~170 bytes; ~88 bytes as signed CBOR):
  ```json
  {"v":1,"id":"s_1a2b3c4d","ts":1757700000,"kind":"sms_log","peer":"+12065550100","dir":"out","st":"sent","body":"On my way","sms_ts":1757700000,"n":12,"sig":"…"}
  ```
- **Not a thread entry, not routed to anyone.** The relay stores it under
  `devices/{deviceId}/smsLog/{logId}` (`logId` = this envelope's own `id`) and nothing else — no
  `messages/{id}` row, no delivery/backend fan-out, no push notification. It is read back only
  through `GET /api/devices/{id}/sms-log` (owner or admin), never through a Firestore listener.
- **Offline durability.** If the pager is offline when an SMS is sent or received, the audit entry
  is queued in NVS (at least 16 entries) and published once the session is back; **sent/received
  first, logged second** — the whole point of this path is that it works without the relay, so a
  slow or failed audit publish must never block or roll back the SMS itself. If the queue fills, the
  oldest entry is dropped and the drop is counted in `/status`'s `sms_lost` (§5.1) rather than
  silently lost with no trace at all.
- **Retention.** `smsLog` entries are swept by the retention job (`relay/app/jobs.py`).
- **Compatibility.** A device that predates §3.6 sends no `sms_log` and applies no
  `cfg.sms`, and is unaffected — every field here is on a kind (`sms_log`) and a sub-map (`cfg.sms`)
  such a device never emits or parses.

### 3.7 Book pull

*(the book is every user the owner may message plus the owner's groups, which outgrows both the
legacy 640-byte envelope and `c[]`'s 10 entries; `/down` keeps only a version nudge and the book itself
moves to an authenticated HTTPS fetch. `docs/CHAT_UI_DESIGN.md`.)*

**Capability gate.** A device that implements this section sends `bpull: 1` in every online
`/status` (§5.1). The relay sends the nudge below only to a device whose last online `/status`
carried `bpull: 1` **and** whose `authMode` is `hmac`; every other device keeps receiving the full
§3.2 `kind:"book"` envelope, unchanged (`c[]` ≤ 10). *(firmware that predates this
section parses a `book` without `c` as an empty book, writes it to NVS and acks it, so an ungated
nudge would wipe its address book and nothing would ever repair it.)*

**The nudge (`/down`, relay → device).** A `kind:"book"` down message with `bv` (key 14) and `url`
(key 57), and **no** `d`, `c`, `p` or `more`:

```
{"v":1,"id":"m_…","ts":…,"kind":"book","bv":7,"url":"https://relay.example/api/device/book","ack":null,"n":…,"sig":"…"}
```

- `bv` is `devices/{d}.bookVersion` when the nudge was built. `url` is the absolute fetch
  endpoint, `https://host[:port]/path`, ≤ 200 bytes, no query; the device MUST NOT fetch a book
  from any URL but the one in the newest verified nudge.
- A `book` carrying neither `c` nor `p` is a nudge; a `book` carrying `c` is §3.2's full book, which
  a pull-capable device still applies if one arrives.
- Newest only, as §3.2: a new nudge supersedes the pending one, and §5.3 re-publishes the newest
  unacked nudge on an online edge. Signed like every `/down` (§14.5).

**Device rule.**
1. Nudge `bv` ≤ the stored book's `bv` → ack `shown` at once, no fetch.
2. Nudge `bv` > stored → fetch (below). Ack the nudge's `id` `shown` only after a response whose
   `bv` ≥ the nudge's `bv` has been verified and written to NVS. On any failure do not ack; the
   nudge stays pending and returns on the next online edge or re-nudge (§5.3).
3. A nudge is decided by rules 1–2 every time it arrives. The device MUST NOT short-circuit it
   through §4.1 rule 7's dedup ring *(a dedup hit re-acks, and re-acking a nudge whose fetch
   failed would tell the relay a book landed that never did)*.
4. One fetch in flight. A nudge that arrives during a fetch is remembered by its `id` and `bv`
   and re-evaluated by rules 1–2 when the fetch ends.
5. The applied `bv` is reported in `/status` exactly as before (§5.1).

**The fetch.** `GET <url>?bv=<nudge bv>` over TLS, HTTP/1.1, authenticated per §14.7. A `200`
carries `Content-Type: application/cbor` and `Cache-Control: no-store` *(the response varies by
request header, and a shared cache in front of the relay would otherwise serve one device's book
to another)*. The body is one CBOR map with integer keys (§10), signed per §14.7:

```
{v:1, ts, kind:"book", bv, d?, c:[…], more?, num?, n, sig}
```

- `bv` is `bookVersion` when the response was built; it may be higher than the requested `bv`
  (a later bump), which the device applies normally.
- `d` and `c[]` are §3.2's, with `c[]` capped at **32** instead of 10 and ordered: the entry
  whose alias equals `d` first, then `t:"grp"` entries, then the rest, each by display name
  (case-insensitive), ties by alias. `more: true` means the relay truncated `c[]` at 32. *(32 is
  the device's stored capacity and keeps the worst case near 2.8 kB, inside the device's 4096-byte
  HTTP body buffer, so an oversized book arrives truncated rather than failing on every retry.)*
- `num` (key 81) is the owner's bridge SMS number (`users.smsNumber`, E.164), omitted when the owner
  has none. The device stores it for display on its Device screen and clears its copy when a book
  arrives without it; a `num` of 17 bytes or more is ignored. The relay bumps `bookVersion` whenever
  the number is set, changed or cleared.
- `n` echoes the request's `X-N`. There is no `id` and no `ack`: the response is not a down
  message and is never acked itself; the nudge is.
- CBOR only; the endpoint offers no JSON form. A body over 4096 bytes is refused by the device.

**Relay-side triggers (not visible on the wire, recorded so the two ends agree on when a nudge
comes).** `bookVersion` is bumped and a nudge (or, per the gate, a full book) is published on every
change that alters the device's book: contact approval/rejection, group create/join/leave, an
allow-list change to the owner's outgoing edges, device creation or a `defaultToUid` change, and a
`displayName` change of anyone the book lists. The same applies to a change to the owner's
nickname for a listed entry, a member joining or leaving the owner's family, and a `disabled` or
`policy` change of a family member. *(the book lists the whole family and per-owner nicknames,
`docs/ADDRESS_BOOK_DESIGN.md`.)* An online `/status` from a device whose
`bookVersion` is still 0 bumps it to 1 and publishes (§5.3).

**Periodic check.** The §5.4(d) heartbeat carries `bv`, so a device that missed a nudge is
re-nudged within an hour; there is no periodic fetch. *(an hourly signed GET would cost ~2.4
mAh/day to learn what the heartbeat already reports.)*

*(`p[]` is retired: no `p` on the nudge or on the fetch (§3.2). A full book always carries `c` (possibly `[]`), so the nudge test above is unchanged.)*

### 3.8 `kind:"grp_req"` (device → relay)

> **Not implemented.** No firmware sends this kind, and the relay has no handler for it; a relay drops it as an unknown `kind` (§3.4). The text below is the intended contract.

*(Group creation from the device; `docs/CHAT_UI_DESIGN.md`;
members are limited to people the owner may already message.)*

```
{"v":1,"id":"u_…","ts":…,"kind":"grp_req","name":"Cousins","m":["mom","carol"],"ack":null,"n":…,"sig":"…"}
```

- `name` (key 15): the group's display name, same bounds as `contact_req`'s: 1–16 code points,
  ≤ 48 UTF-8 bytes, no control characters. `m` (key 56): 1–8 distinct aliases, alias regex (§3.1),
  never the owner's own. No `from`, `to` or `body`. Signed, `n` from the `/up` counter, QoS 1.
- **Device (UI rule, not re-checked by the relay):** every alias in `m` is an entry of the current
  book with `t` of `web` or `chat`.

**Relay.**
1. Verify and window-check as any `/up` (§14.4). Unregistered or revoked device → drop, log.
2. **Dedup and rate limit, one transaction:** create `grpReqs/{deviceId}_{id}` if absent. If it
   exists, the earlier outcome stands: a `done` or `rejected` record is a no-op; a `pending` one
   resumes at step 5. If this is the device's second non-duplicate `grp_req` within 60 s, record
   `rejected: rate` and stop. Every well-formed, non-duplicate request consumes the slot.
3. **Resolve, all or nothing:** the creator is the device's owner. Each alias in `m` MUST name a
   user (not a group, not the owner) to whom the owner has an allow edge with `message: true` — the
   book's own definition (§3.2). One failure rejects the whole request; no partial
   group is created.
4. **Alias:** generated from `name` by the one function the admin create route also uses when it
   is given no alias: lowercase; each run of characters outside `[a-z0-9]` becomes `-`; strip
   leading and trailing `-`; cut to 12 characters; empty → `grp`. Take the first of `<slug>`,
   `<slug>-2` … `<slug>-9` that is free and not reserved; else `g-` + 8 random lowercase hex.
5. **Create:** conversation with members = owner + resolved users, `createdBy` = owner, `convKey`
   derived from `(deviceId, id)` so a resumed request cannot create a second group; add every
   missing allow edge, both directions, between every pair of members, exactly as the admin route
   does; bump `bookVersion` and publish a nudge (or full book, per §3.7's gate) to every device of
   every member; mark the record `done`.
6. **No reply on the wire.** Success is the group appearing in the next book. Failure (rate,
   unresolved or not-allowed alias, alias exhaustion) is logged relay-side only and the device
   shows nothing new. *(No failure message on the wire yet;
   a later revision may add a `system` down message like §4.2 case 3; `docs/CHAT_UI_DESIGN.md` §6.)*

A relay that predates this section drops `grp_req` as an unknown `kind` (§3.4); nothing is stored.

---

## 4. Ack state machine (down messages)

**The relay is authoritative.** The device is a reporter of events; it never holds the canonical
state. States are **monotonic** — a message never moves backwards.

```
  relay stores broker accepts device /up ack device /up ack
 (HTTP POST) ------------> queued --------------> sent --------------> shown -------------> read
  (PUBACK, or 2xx
  from the publish
  API — §2)
  | |
  | 24 h, no ack | 24 h, no ack
  +----------------------+--------> expired (terminal, relay-only)
```

| State | Owner | Entered when | Notes |
|---|---|---|---|
| `queued` | relay | message committed to the relay's store by the send API | Also the state of a message whose publish attempt failed (broker down). |
| `sent` | relay | broker returns **PUBACK** for the QoS 1 `/down` publish — equivalently, the broker's REST publish API accepts the QoS 1 publish with a 2xx | Means *the broker accepted it*, **not** that the device received it. The UI must not say "delivered" here. *(the two are the same fact carried over different transports (§2), so the state machine, its rules and its timings are untouched.)* |
| `shown` | relay, on device report | device publishes `{"id":…,"ack":"shown"}` on `/up` | Device publishes this **after the e-paper refresh completes** (BUSY deasserted), never before. **Exception:** if the device is locked, `shown` is **not** published for a message that arrived while locked; the message stays `sent` and is re-published on an online edge (§5.3). |
| `read` | relay, on device report | device publishes `{"id":…,"ack":"read"}` on `/up` | Triggered by a short press of button IO8 while the message is on screen. |
| `expired` | relay | still `queued` or `sent` 24 h after creation | *(a pickup pager delivering "be at the gym at 3:15" two days late is worse than not delivering it. A terminal, relay-only state; the device never sees or acks it.)* |

### 4.1 Rules

1. **Idempotent.** A repeated ack for a state already reached is a no-op (log at debug). QoS 1 makes
  duplicates normal, not exceptional.
2. **Out of order.** A `read` arriving without a prior `shown` promotes the message to `read` and
  back-fills `shown_ts = read_ts`. `shown` arriving after `read` is ignored.
3. **Unknown id.** An ack for an id the relay has never stored is logged and dropped. It MUST NOT
  create a row (that would let a compromised device inject thread entries).
4. **Wrong device.** An ack arriving on `pager/A/up` for a message addressed to device `B` is
  dropped and logged as a security event.
5. **No timeout state change.** Between `sent` and `shown` there is no automatic transition other
  than the 24 h `expired` sweep; the UI derives "not yet delivered" from `sent` + age.
6. **Device-side ack durability.** An ack that could not be published (no session, PUBACK missing)
  is kept in an RTC-memory pending list (§9) and retried on the next wake, up to **3 attempts**,
  then dropped. Re-publish on device `online` (§5.3) covers the dropped case.
7. **Device-side dedup.** The device keeps the last **16** received message ids in RTC memory,
  stored as a 32-bit digest per id rather than the literal string (§9.3). A
  duplicate delivery is **re-acked** (relay is idempotent) but MUST NOT re-render, re-alert or
  re-enter active mode. *(prevents a QoS 1 redelivery storm after a reconnect
  from costing a full active-mode window per duplicate, which is the single most expensive
  failure mode in the power budget: ~2–3 mAh per spurious 10-minute window, estimate.)*

### 4.2 Up messages (student replies)

**Up messages have no relay-side lifecycle beyond storage, and the relay sends no ack back to the
device** *(an ack-of-reply would cost one extra down message plus one extra
radio wake per reply for information the device already has from its own PUBACK; the parent page is
the endpoint that matters)*, **with one exception (`docs/BRIDGE_RECEIPT_DESIGN.md`):
an outbox-backed delivery (`sms`, `bridge` and `fed` backends: a bridge phone or a peer relay acks it later) gets one
`kind:"rcpt"` receipt (§3.2) when it leaves `queued`**, because there the device does *not* already
know the outcome. Pager, webapp and Google Chat webhook deliveries are immediate and keep the no-ack rule. A receipt for a reply the device still shows as pending (its PUBACK not yet seen) counts as the broker's confirmation too: the device releases the reply as a PUBACK would, then applies the receipt, so a later PUBACK or the 30 s timeout for that message changes nothing (the relay can fail a bridged page inline inside the same `/up` request).

Device-side only, in RTC memory: a **2-entry** queue holding the reply body at full fidelity
(§9.3, §9.4). A reply is never truncated to fit; the composer refuses input past 1024 UTF-8 bytes
instead, with the toast "message full"
and a `n/1024` counter from 900 bytes. A reply to a peer on the pager's **direct-SMS** list keeps
the single-part SMS limit (160 GSM-7 / 70 UCS-2 characters, §3.6) and its "message too long for SMS"
refusal: that path talks to the modem in text mode, which has no concatenation.

```
compose --> pending --(modem OK)--> awaiting --(broker PUBACK, rc 0)--> done (entry freed)
  |                                     |
  |                                     +--(rc != 0, session dropped, or 30 s of silence)--> one failed attempt
  +--(3 failed attempts, or >2 h old)--> failed (UI shows "not sent", entry freed)
```

*(A reply is marked sent only on the broker's PUBACK. The modem's `OK` to `AT+SQNSMQTTPUBLISH`, which only means the
modem accepted the message; the broker's PUBACK follows as the `+SQNSMQTTONPUBLISH:0,<mid>,<rc>` URC. The device reads the
`<mid>` from the `+SQNSMQTTPUBLISH: <mid>` line, keeps the reply (RTC slot and `msgq` body) until the URC with that mid and rc 0
arrives, and counts rc != 0, a dropped session or 30 s without the URC as one failed attempt of the 3 / 2 h rule. A
reset forgets the "awaiting" state, so the reply is published again under the same `id`, which the relay dedups. Acks are
unchanged: they are freed on the modem's `OK`.)*

Relay-side an up message is simply inserted with `direction='up'` and served to the reading UI. An
up message whose `id` already exists is a duplicate and is dropped (QoS 1 redelivery); the dedup
check on that `id` MUST be part of the same transaction that stores the message, or a QoS 1
redelivery that races the original posts the thread entry twice.

**Routing an up message's `to` (the allow-list is a server-side rule, so the device
is never trusted to know who it may talk to).**

1. `to` absent → the relay routes to the device's configured default recipient, or, if it has
  none, to every user the device's owner is allowed to message. This is what a device that never
  sets `to` gets, so such a device works with no change.
2. `to` present and naming a recipient this device's owner is allowed to message → routed there.
3. `to` present but naming an unknown alias, or one the allow-list does not permit → the relay
  **drops the message**, logs it as a **security event** (same class as §4.1 rule 4's wrong-device
  ack), and sends exactly one `system` down message whose body is `unknown recipient` so the
  device's user gets feedback instead of silence. The dropped message is not stored and is never
  delivered to anybody, and the reply is rate-limited to one per offending up message — it is a
  reply, never an alert loop.

The allow-list decision is made by the relay **and** re-stated in the data store's own access
rules; neither alone is the enforcement point. Case 3's `system` reply is the single exception to
§3.4's "never auto-reply on MQTT". *(Also §3.2's `contact_req` rejection replies, same shape, one per offending `id`.)* *(A DM to an external whose sender has no SMS number (`users.smsNumber`) gets `sms not set up; ask your admin`.)* *(A `to` naming a bridged Google Chat contact or group whose bridge phone is not paired gets `bridge not set up; ask your admin`, the same shape.)*

*(When `to` names an entry added under §3.2 and the policy refuses it, the
body names the entry instead: `<n>: needs a parent's OK; resend once approved` when the owner's
own approval would let it through (a parent is alerted, one open alert per owner and entry),
`<n>: not approved` when a parent declined within 24 h, else `<n>: not allowed`.
The message is still dropped, never held; `<n>` is the entry's book name.)* *(the device already
lists the entry, so naming it leaks nothing, and the user needs to know to resend.)*

---

## 5. Status / LWT contract

Topic `pager/{device_id}/status`, **QoS 1, retained = true**, both for device publishes and for the
broker-generated LWT.

### 5.1 Online payload (117 bytes for this example)

```json
{"v":1,"state":"online","mode":"sleep","batt_mv":3280,"rssi":-95,"session":"s_3ab91c02","ts":1757700000,"fw":"0.1.0"}
```

| Field | Type | Required | Range | Meaning |
|---|---|---|---|---|
| `v` | int | no (default 1) | `1` | Schema version |
| `state` | string | **yes** | `online` \| `offline` | See §5.2 for the precise meaning |
| `mode` | string | yes when `online` | `sleep` \| `active` | Device mode (firmware/README.md) |
| `batt_mv` | int | no | 0…10000 | Raw `AT+SQNVMON` modem-rail millivolts, unclamped (~5200 on USB); omitted until the modem has a reading this boot (no placeholder). *(raw mV, not percent; LiPo discharge curve is relatively steep so any percent mapping belongs in the UI where it can be changed without a firmware flash.)* |
| `temp_dc` | int | no | −400…1250 | Modem temperature in tenths of a degree Celsius (235 = 23.5 °C). CBOR key 71. Omitted when unknown. |
| `rssi` | int | yes when `online` | −140…0 | RSSI in dBm (published at every `/status` for field debugging and status bar rendering). |
| `session` | string | **yes** | `^s_[0-9a-f]{8}$` | Cold-boot session id (§1). Lets the relay tell a reboot from a deep-sleep cycle. |
| `ts` | int | yes when `online` | epoch s, or 0 | Same rule as §3.5 |
| `fw` | string | no | ≤16 chars | Firmware version |
| `bv` | int | no | 0…2³²-1 | Book version (`DEVICE_PLAN.md` §4.3). Reported so the relay can detect a factory reset or a lost book message and re-publish. |
| `loc_period_s` | int | no | 0…86400 | The periodic `/loc` interval **the device has chosen** (§13); `0` = periodic location off. *(location tracking, §13.3 item 9: for a device sending `why`-tagged reports it is the **maximum gap** between unsolicited `/loc` while its session is usable, 3600 when tracking is on; reports may come sooner.)* |
| `loc_min_s` | int | no | 0…86400 | The device's own minimum gap between on-demand fixes (§13.3); default 120. Firmware with the growing backoff of §13.3 reports **600**: the floor it keeps since its last attempt even after a backoff reset. |
| `tls` | string | no | `unpinned` \| `pinned` \| `broken` \| `proxy` | CA trust state: `unpinned` (no CA in the identity, validation off, by choice, not a fault), `pinned` (CA set, last connect validated), `broken` (CA set, last validated connect failed, running with validation off as a reachability fallback — §13.3's "pages still arrive" rule applies here too). Absent means firmware older than v0.2. `proxy` *(Soracom bearer, `docs/SORACOM_DESIGN.md` §3.4: the pager holds no TLS session on the Beam bearer, so no CA state applies.)*: the session is plain MQTT to Soracom Beam, which terminates TLS to the broker on the pager's behalf (§6.1); `ca_fp` is absent and the device refuses `cfg.ca`. A relay that predates `proxy` must be deployed first (§0). |
| `ca_fp` | string | no | 16 lowercase hex chars | First 16 hex characters of the SHA-256 of the pinned CA PEM (the same digest carried in the bootstrap bundle's `ca_sha`/a `cfg.ca.sha` push, `V02_DESIGN.md` §4.4). Absent when `tls` is `unpinned` or absent. |
| `loc_backoff_s` | int | no | 0…86400 | *(§13.3)* Seconds until the device's own growing location-attempt backoff next allows a fresh fix attempt; `0` = an attempt is allowed now. See §13.3's amendment for how this relates to `loc_min_s`. |
| `sms_lost` | int | no | ≥ 0 | *(§3.6 — device-direct SMS)* Count of `sms_log` audit entries dropped from the device's NVS queue for lack of space; normally 0. |
| `link` | int | no | ≥ 0 | *(§9.5 — MQTT session liveness)* Counter incremented on every MQTT session restart within the current boot (starts at 1 per boot); `session` alone cannot tell a silent modem-initiated resume from an unbroken session. Absent means firmware older than §9. The relay treats a changed `link` exactly like a changed `session` for §5.3's online-edge re-publish. |
| `xport` | string | no | — | *(retired: LTE-M is the only transport, so there is nothing to report.)* Formerly `lte` \| `wifi`, the transport carrying the session. Older firmware may still send it; a relay ignores it (§3.1). The name and CBOR key 52 are not reused. |
| `rst` | int | no | 0…255 | *(crash diagnostics)* ESP-IDF `esp_reset_reason_t` of the device's last reset: `1` poweron, `2` ext, `3` sw, `4` panic, `5` int_wdt, `6` task_wdt, `7` wdt, `8` deepsleep, `9` brownout. Absent means firmware that predates this field. **Display and diagnosis only.** |
| `stage` | int | no | 0…255 | *(crash diagnostics)* Index into the firmware's main-loop stage table, naming where execution was when this status was sent (or, after a crash, roughly where it last got to): `0` "?", `1` boot, `2` network init, `3` loop top, `4` entering light sleep, `5` just woke from light sleep, `6` input/ui, `7` render, `8` mqtt status/retry, `9` message pump, `10` modem health check, `11` location, `12` sms, `13` ca trust, `14` saving state, `15` deliberate restart. An index outside this table (future firmware) is logged as the raw int. Absent means firmware that predates this field. **Display and diagnosis only.** |
| `bpull` | int | no | `1` | *(§3.7: the gate that keeps a book nudge away from firmware that would read it as an empty book.)* Present with value `1` when the firmware fetches its book over HTTPS; absent means it takes the full `/down` `book`. The relay stores it and sends nudges only while the last online `/status` carried it. |
| `abn` | int | no | 0…65535 | *(crash diagnostics)* Count of abnormal resets (i.e. `rst` not `poweron`/`deepsleep`) since power-on. Absent means firmware that predates this field. **Display and diagnosis only.** |
| `stallcmd` | string | no | ≤24 chars | *(crash diagnostics)* The AT command name the previous boot's main-loop stage was blocked on for >= 5s when it last sampled, if that boot ended in an abnormal reset (`rst` above) — e.g. a task-watchdog reset caused by a wedged modem command. Absent when there is no such breadcrumb (no stall recorded, or the previous boot's reset was not abnormal). Absent means firmware that predates this field. **Display and diagnosis only.** |
| `loc_move_s` | int | no | 0…86400 | *(location tracking, §13.3 item 9 — `docs/LOCATION_TRACKING_DESIGN.md` §2.2)* The interval between scheduled GNSS attempts while the device believes it is moving; `0` = no scheduled GNSS (cell reports only). Absent means firmware without scheduled GNSS. **Display and diagnosis only.** |
| `img` | string | no | 16 lowercase hex chars | *(OTA, `docs/OTA_DESIGN.md` §5: the relay picks a delta by it.)* The first 16 hex characters of the running image id (§3.2 `cfg.ota`). The relay sends a delta whose `base` starts with it and treats `img` equal to a job's target as that job done. Absent means firmware without OTA. |
| `ota` | int | no | `1` | *(OTA: the gate that keeps `cfg.ota` away from firmware or a bootloader that cannot roll back, like `bpull`.)* Present with value `1` when the firmware supports `cfg.ota` and its rollback bootloader has been confirmed. The relay refuses an OTA job while the last online `/status` lacks it. |
| `ota_t` | string | no | 16 lowercase hex chars | *(OTA)* Short id of the stored job's target image; present only while the device holds a job. **Display only.** |
| `ota_st` | string | no | `wait` \| `dl` \| `ready` \| `inst` \| `ok` \| `fail` \| `rb` | *(OTA)* Job state: waiting for a download window, downloading, verified and waiting to install, installing, done, failed (see `ota_err`), rolled back. Present with `ota_t`. The relay ends its job record on `ok`, `fail` or `rb` for that target; otherwise **display only.** |
| `ota_pct` | int | no | 0…100 | *(OTA)* Download progress. **Display only.** |
| `ota_err` | string | no | 1–8 lowercase letters | *(OTA)* Why the job failed or was rejected: `base`, `hash`, `osha`, `http`, `budget`, `flash`, `nobl`, `pv`, `size`, `expired`; font jobs add `nopart`, `fmt`, `run`; after a server move, `caps` (the image lacks the `mv` capability, §3.2 `cfg.ota`). A relay accepts any code in the range, since the list can grow. **Display only.** |
| `ast` | int | no | 0, 1 or 2 | *(font OTA, `docs/ASSETS_OTA_DESIGN.md` §3.)* 0 = firmware with font OTA but no `assets_ota` partition, 1 = factory fonts active, 2 = `assets_ota` active. CBOR key 72. Absent means firmware without font OTA. The relay offers a font update only for 1 or 2. |
| `ast_id` | string | no | 16 lowercase hex chars | *(font OTA)* Short id of the active `assets_ota` image; present only when `ast` is 2. CBOR key 73. The relay treats it equal to a font job's target as that job done. |
| `mb` | int | no | 1…65535 | *(Long bodies, `docs/LONG_BODY_DESIGN.md`: the capability switch for the long-body features.)* The largest message body, in UTF-8 bytes, this firmware accepts on `/down` and will send on `/up`; sent as `1024` by firmware of this generation in every online `/status`. CBOR key 76 (§10). A relay stores it as `devices.status.mb`. A device that reports `mb` gets bodies up to that size, `rcpt` receipts (§3.2) and book contacts of type `fed` (`FEDERATION_DESIGN.md`); a device that does not is treated as the previous generation (bodies ≤ 160 code points / 320 bytes, failure notices as `system` rows). The relay splits a longer text into consecutive messages per recipient, never refusing it for length. An absent value means "not reported", not 0. |
| `bs` | map | no | sub-map below | *(battery stats, `docs/BATTERY_STATS_DESIGN.md`: the breadboard build has no fuel gauge, so drain is modelled from time spent in each state. The carrier board's gauge is read for the battery level, not for this window.)* The battery-stats window, in every online `/status` once the window holds ≥ 1 s. CBOR only (§3.3). **Display and modelling only.** |
| `gnss` | int | no | `0` \| `1` | *(GNSS disable, `docs/GNSS_DISABLE_DESIGN.md`: shows whether a `cfg.loc` push took effect.)* `1` when the device may power its GNSS receiver, `0` when `cfg.loc` (§3.2) has disabled it. Present in every `/status` from firmware that supports `cfg.loc`; absent means firmware that predates the field, which the relay treats as unknown. **Display only.** |
| `car` | string | no | ≤24 printable ASCII chars | *(Soracom bearer, `docs/SORACOM_DESIGN.md` §3.4: shows which carrier preset, and so which bearer, the device chose from its SIM.)* Label of the carrier preset in force, e.g. `Soracom`, `US Mobile Dark Star`; absent when no preset is in force (carrier default or typed custom APN) and in firmware that predates the field. A relay drops a malformed value alone, treating it as absent. **Display only.** |
| `mvc` | int | no | `1` | *(Server move, `docs/MOVE_DESIGN.md`: the gate that keeps `cfg.mv` away from firmware that cannot move, like `ota`.)* Present with value `1` in every online `/status` when the firmware signs its envelopes, its running image is confirmed and a rollback bootloader is confirmed (so it cannot roll back to an image that predates moves). Only firmware that can run a move sends it *(a pager built without the move trials refuses every order, so it must not invite one)*. CBOR key 77. The relay sends an order only while the last online `/status` carried it. |
| `brc` | int | no | `1` | *(Bearer change, §3.2 `cfg.br`.)* Present with value `1` in every online `/status` of firmware that moves from Beam over the direct bearer and understands `cfg.br`. CBOR key 79. The relay sends `cfg.br` only while the last online `/status` carried it, and expects a Beam pager without it to move by the Beam group switch. |
| `cmdc` | uint | no | 1…2³²−1, bitmask | *(Commands, §3.2 `kind:"cmd"`: the per-command gate, one bit each so a later command needs no new key.)* Bit 0 = `cmd.ring`, set only on a board that has the piezo; other bits are reserved and a relay ignores bits it does not know. Present, nonzero, in every online `/status` of firmware that signs its envelopes and supports at least one command, and only while the device's network clock is known (§3.5) *(a device without a clock drops every command as stale, so it must not invite one)*. CBOR key 83, **CBOR only** (§3.3). A relay stores it as `devices.status.cmdc` and sends a command only while the last online `/status` carried its bit; absent means none. |
| `br` | map | no | `{id, st[, rsn]}` | *(Bearer change.)* Present while the device holds a `cfg.br` request (the last settled one is kept). CBOR key 80, **CBOR only** like `mv`. Sub-keys (§10): `id` (tstr), `st` (`try`, `ok`, `fail`, `na`), `rsn` (tstr ≤ 8 bytes, with `fail`: `conn`, `auth`, `proof`). A relay drops a malformed `br` alone. |
| `mv` | map | no | sub-map below | *(Server move: the device's move state, so both servers can show it.)* Present while the device holds a move record (the last finished one is kept). CBOR key 78. **CBOR only** (§3.3): a device that encodes `/status` as JSON MUST omit it. A relay drops a malformed `mv` alone, treating it as absent. A `/status` carrying `mv{st:"try"}` on the target's broker is what the target answers with the proof (§3.2 `cfg.mv`); one carrying `mv{st:"ok"}` there also tells the target the device has committed (the proof's ack may have been lost). |

*(`loc_period_s`, `loc_min_s`, `tls`, `ca_fp`, `loc_backoff_s`, `sms_lost`, `rst`, `stage`,
`abn`, `stallcmd` and `loc_move_s` — eleven fields — are **display and diagnosis only**; the relay stores the reported
values and never writes them back. The device owns its location duty cycle because the cost being
traded is GNSS power on its battery (§12 item 8), which the server cannot see. Making these
server-settable would need a `/cfg` topic, which §11 still only reserves. `link` is the one
exception: the relay does not merely display it, it compares it against the stored value to decide
whether to re-publish unacked `/down` messages, exactly as it already does for `session` — §5.3.)*
*(`gnss` is the one server-set location control, because it is an on/off
hardware-fitness switch for a damaged or unwanted antenna rather than duty-cycle tuning.)* It is
carried by `kind:"cfg"` (`cfg.loc`, §3.2) like every other device setting, so the `/cfg` topic
remark above applies to the location tuning fields only. `gnss` is in addition to the eleven fields
above and is likewise **display only** in `/status`: it reports the state the device applied.
They are optional, so
a `/status` without them remains valid, and a relay MUST treat their absence as "unknown", not as `0`.
**Compatibility (§0):** every field in this table added since the first release is optional. An *older* relay MUST NOT reject a `/status` merely because it carries a field the relay predates (§3.1's "unknown fields MUST be ignored" already covers this). The relay's acceptance of a field MUST be deployed before any firmware that sends it.

A malformed field must cost only itself. A relay drops a
malformed OTA field (`img` … `ota_err`) or a malformed `bs` alone, treating it as absent, and never
the whole `/status`. OTA firmware sets `fw` to `esp_app_get_description()->version`, cut to 16
characters. A boot `/status` carrying the job's target as `img` means the job is `ok`.

**`bs` sub-map** (key 68, keys in §10; JSON uses the same names; all uint ≤ 2³²−1). Every key is
required except `mvn`; the arrays carry at least the listed entries, and extra entries are
ignored. *(the device counts time per state over one window and the relay sums windows, so a
re-sent window must be recognisable and a reset must not lose one, `docs/BATTERY_STATS_DESIGN.md`.)*

| Name | Meaning |
|---|---|
| `sq` | Window number: +1 per committed window, kept across software, panic and watchdog resets, 0 after a power-on. A `/status` whose publish failed is followed by a larger window with the **same** `sq`, which replaces the first (the relay keys a sample by `session` and `sq`). |
| `dt` | Wall seconds the window covers. |
| `sl` | ESP32 light-sleep seconds. |
| `aw` | `[timer, attn, hot, ui, modem, fetch]`: ESP32-awake seconds by cause, in rising priority order; each loop iteration is charged to its highest cause. `dt ≈ sl + Σaw` (±1 s). |
| `ns` | Light-sleep entries. |
| `x1` | ext1 (accelerometer) wakes. |
| `rl` | 3V3 peripheral rail-on seconds (display and CardKB). |
| `rf` | `[full, partial, upgraded]` display refreshes. |
| `mvn` | Lowest valid battery reading in the window, mV, 2000…5000; omitted if there was none (airplane). Taken only from readings that already happen. |
| `cn` | MQTT session (re)connects, i.e. TLS handshakes. |
| `md` | `[off, search, gnss]`: modem-state seconds over the whole window, sleep included; registered idle is `dt − off − search − gnss`. |
| `re` | Radio events: successful publishes, liveness SUBSCRIBEs and inbound MQTT messages (each costs an RRC tail). |
| `sa` | Optional (absent on older firmware). Shakes accepted in the window (uint). |
| `sr` | Optional. Shake candidates rejected in the window (uint). |
| `sp` | Optional. Whole seconds awake because a shake was pending with no hot window open (uint); a sub-measure of the `aw` `hot` bucket, so the mAh model must not add it again. |
| `soc` | Optional. Fuel-gauge state of charge when the status was built, in 1/256 % (uint). Present only on a board with a gauge. Successive values with `chg` 0 give the measured drain of a window. |
| `cr` | Optional. Fuel-gauge charge rate when the status was built, thousandths of %/h (int, negative = discharging). Present with `soc`. |
| `chg` | Optional. Charger state when the status was built: 0 battery, 1 charging, 2 charged (uint). Present with `soc`. |
| `pg` | Optional. Liveness pings sent in the window (uint). |
| `rs` | Optional. Silent MQTT session resumes in the window (uint). |

**`mv` sub-map** (key 78, keys in §10; JSON names the same, though `mv` is never sent in JSON):

| Key | Name | Type | Meaning |
|---|---|---|---|
| 0 | `id` | tstr | The move id the record is about (§1). |
| 1 | `st` | tstr | `pend` (order stored, waiting for a trial), `try` (on the target's broker, waiting for the proof), `ok` (committed), `fail` (trials used up; the device keeps retrying daily and from its Device screen), `cxl` (cancelled). |
| 2 | `rsn` | tstr, ≤ 8 bytes | With `fail`, or with `pend` after a failed trial: `ca` (CA fetch or hash), `tls` (handshake or validation), `auth` (login refused), `conn` (no SUBACK in time, DNS, closed port), `proof` (session up, no proof), `budget` (last scheduled trial used), `nvs`, `rej` (order refused: not signing, image pending verify, bad host), `down` (trust downgrade refused), `busy` (internal). A relay accepts any value in the range. |
| 3 | `at` | uint, 0…255 | Trials started for this id, saturating. |

### 5.2 LWT payload (48 bytes)

Registered in CONNECT, so it cannot contain live data:

```json
{"v":1,"state":"offline","session":"s_3ab91c02"}
```

**`state` means "the MQTT session is alive", not "the ESP32 is awake."** In sleep mode the modem
keeps the TLS+MQTT session up on eDRX while the ESP32 is in deep sleep; that device is `online` with
`mode:"sleep"`. This distinction is load-bearing for the UI copy — do not render `online` as
"awake".

### 5.3 Relay behaviour on status

- On a retained `offline` or an LWT `offline`: mark the device offline; the parent UI shows
  "last seen <time>". No message state changes (§4.1 rule 5).
- On an `online` whose `session` **differs from the last seen `session`**, whose `link` differs
  from the last seen `link` (§9.5 — both values present and unequal; a `link` that is absent
  either now or previously never counts as a change, so older firmware and a device's first
  `link`-carrying `/status` are unaffected), or on any
  offline→online edge: **re-publish unacked messages and the newest `book` and `cfg`**. Broker QoS 1
  covers the common case; this covers session loss.
  - Order: oldest first.
  - Selection: state in (`queued`, `sent`), age < 24 h; plus the newest unsent `book` (§3.2) and
    the newest unsent `cfg` (§3.2), one each, which have their own status tracking. Older
    `book`/`cfg` messages already have a newer one and are never re-sent.
  - Cap: **at most 10 messages per online edge** *(matches the device's 10-entry thread ring for
    unacked down messages; `book` and `cfg` are not counted against this cap since they are not
    thread entries)*.
  - Re-publish reuses the **same `id`** so device dedup (§4.1 rule 7) suppresses double-rendering
    and deferred acks.
  - **Selection excludes `kind:"loc_req"` (a location request that missed its window is worthless,
    and re-asking is one API call for the requester).** A `loc_req` that is still `sent` when the
    device comes back simply expires per §3.2. *(A `kind:"cmd"` is excluded the same way and for
    the same reason, §3.2.)*
  - *(same rule, new trigger.)* The edge is detected from the `/status` message however it reaches
    the relay: today that is the broker's `/status` push (§2), not a subscriber callback. Selection,
    order, cap and the re-used `id` are unchanged.
- *(§3.7: the pull model's only recovery path for a lost nudge, and the only way a new
  device gets its first book.)* On every online `/status`: if `bookVersion` is 0, bump it to 1 in a
  transaction that writes only while it is still 0, and publish. Else if the reported `bv` is
  lower than `bookVersion`, re-publish the pending nudge when its `bv` equals `bookVersion` (same
  `id`), otherwise build and publish a new one. Runs after the online-edge re-publish above, as
  the full-book re-push does.
- The relay MUST NOT publish anything to `/down` on a timer for liveness. There is no application
  ping. Liveness is the device's: MQTT keepalive plus its host re-SUBSCRIBE (§6.2).

### 5.4 Device publish cadence

Status is published: (a) immediately after MQTT connect, (b) on every mode change, (c) when
`batt_mv` has moved more than 50 mV since the last publish, and (d) as a heartbeat, at most
**once per 900 s**. A heartbeat is an uplink, so it stands in for the liveness ping (§6.2) due at that
time; the 900 s period gives the battery statistics (`bs`) four windows an hour.

*(OTA, `docs/OTA_DESIGN.md` §5: progress is reported in `/status`, not in acks.)* (e) While an OTA
job runs, also when its download starts, at 50 %, and at `ready`, `fail` and `rb`: four extra
publishes, about 1 KB per OTA.

*(the heartbeat period is 2× the MQTT keepalive interval (§6). Marginal cost
≈ 0.33 kB of data and ≈ 0 extra radio sessions. An independent hourly status timer would add ~24
radio wakes/day ≈ 2.4 mAh/day (estimate) — a meaningful tax for nothing. There is no keepalive wake to piggyback on (§6.2), so the heartbeat rides an ordinary 5 s poll wake; the only cost is the one radio session the publish itself needs. Implementation is a counter in RTC memory, not a timer: publish when
`now - last_status_epoch >= 3600`.)*

Status is **never** published on a plain paging wake or on receipt of a down message.

---

## 6. Session, keepalive and eDRX

### 6.1 Session

| Parameter | Value | Rationale |
|---|---|---|
| MQTT version | **3.1.1** | The library exposes no version, no `sessionExpiry`, and no MQTT 5 property API anywhere. `mqttConnect()` emits `AT+SQNSMQTTCONNECT=0,<host>,<port>,<keepAlive>` (`src/proto/WalterMQTT.cpp:83-95`). 3.1.1 it is. |
| Clean session | **false** — **NOT SETTABLE from the library** | Required in spirit by the "one persistent session" constraint: with `cleanSession=false` and a stable client id the broker queues QoS 1 `/down` while the TCP link is briefly down. **Finding:** neither `mqttConfig()` nor `mqttConnect()` exposes a clean-session flag, so the value is whatever the Sequans MQTT client defaults to. Not verified, and load-bearing for §4.1 rule 6 and §5.3. Weak evidence against us: `mqttConnect()` *deliberately clears the entire local subscription table* before connecting (`src/proto/WalterMQTT.cpp:87-89`), and the vendor's own `examples/mqtts` re-subscribes from inside the CONNECTED event handler — which is what a library assuming a **clean** session on every connect would look like. Experiment: connect, reset the ESP32 only, and have the relay publish while the device is down — if the queued message arrives on reconnect, the session is persistent. ~20 min on hardware. |
| LWT | **NOT SETTABLE from the library** | `mqttConfig()` emits `AT+SQNSMQTTCFG=0,"<clientId>"[,"<user>","<pass>"][,<tlsProfileId>]` and stops there (`src/proto/WalterMQTT.cpp:53-75`) — no will topic, message, QoS or retain argument, and grepping the whole of `src/` for `will`/`lastwill` returns nothing. §5.2's LWT contract therefore has no implementation path through the typed API. Fallback: `WalterModem::sendCmd()` (public) can queue a raw `AT+SQNSMQTTCFG=...` carrying the will parameters *before* `mqttConnect()`. Not verified against the Sequans AT manual. If that fails, the relay must fall back to inferring offline from keepalive expiry and §5.2's LWT becomes advisory. Tracked in §12. |
| TLS (production) | TLS 1.2; server certificate validated **only if the bootstrap bundle carried a CA** (`DEVICE_PLAN.md` §3.3, default: none, validation off); username/password per device; profile 2. **The profile MUST name certificate slot 12 even with validation off** — with no slot named the modem's MQTT engine silently sends plaintext MQTT to the TLS port (verified on hardware, `DEVICE_PLAN.md` §3.3). | Provisioning is the vendor's `examples/mqtts` flow: `tlsWriteCredential(false, 12, ca_pem)` → `tlsConfigProfile(2, WALTER_MODEM_TLS_VALIDATION_CA, WALTER_MODEM_TLS_VERSION_12, 12)` → `mqttConfig(client_id, user, pass, 2)`. Both functions are public (`src/WalterModem.h:4147` and `:4404`). **Slot discipline: certificate slots 0–10 and private-key index 1 are reserved for Sequans/BlueCherry — use ≥ 11, and TLS profile ≥ 2 (profile 1 is BlueCherry's).** |
| TLS (bootstrap) | no server-cert validation; profile 2 (the library caps profile ids at 0–2, and bootstrap and production never share a power cycle) | For the one-time setup fetch (§3.2): `tlsConfigProfile(2, WALTER_MODEM_TLS_VALIDATION_NONE, WALTER_MODEM_TLS_VERSION_12, 12)`. **Verified on hardware:** the slot argument is required — `no_cert` makes the MQTT engine send plaintext (see the production row). The bundle is authenticated and encrypted under a token-derived key, so server authentication on this hop adds only DoS resistance. |
| Bearer (Soracom Beam) | On a SIM whose carrier preset names the Beam bearer (`docs/SORACOM_DESIGN.md` §3.1, §3.3): **plain MQTT** from the modem to `beam.soracom.io:1883`, TLS profile **0** (`mqttConfig(dev_id, dev_id, mqtt_pw, 0)`, no `tlsConfigProfile`, no CA slot); client id, username and password unchanged and passed through to the broker (Beam `useClientCredentials`); Beam opens MQTTS to EMQX. Keepalive **1200 s** (the Soracom preset, §6.2), Beam's ceiling of 0 or 5…1200 s; the 840 s host liveness re-SUBSCRIBE (§6.2) crosses both legs and stays inside Beam's 1.5 × keepalive = 1800 s idle cut. Not yet tested through Beam at 1200 / 840 s. The bootstrap `boot-<bid>` session (§3.2) also goes through Beam (plain MQTT, keepalive 60); the setup code's `host:port` and the identity's stored `host`/`port` are **not used** on this bearer (Beam's group destination decides the broker) and are kept for a later direct bearer. `cfg.ca` is refused and `/status.tls` is `proxy` (§5.1). A server move (§3.2 `cfg.mv`) leaves this bearer: the pager dials the order's `host`:`port` itself with TLS and stays on the direct bearer after the commit, until the target tells it to try Beam again (§3.2 `cfg.br`). *(Beam chooses the broker, not the pager, so a pager cannot follow an order through it.)* | *(Soracom bearer: moves TLS off the pager; the topics, QoS, retain flags, envelope and HMAC are unchanged, so the relay cannot tell a Beam session from a direct one.)* *(Keepalive 1200 / re-SUBSCRIBE 840 s because Soracom holds an idle flow ≥1200 s; fewer radio wakes.)* Beam's address is in carrier-grade NAT space, so the firmware selects this bearer only when the SIM's preset names it, never on another operator's network. Hop pager → Beam is plaintext inside Soracom's network; envelope authenticity still rests on §14's HMAC. |
| Reconnect policy | **Only** on detected session loss. Never on a timer. Backoff 5 s, 15 s, 60 s, 300 s, then 300 s steady. | Each reconnect costs a full TLS handshake ≈ 5 kB (§7) — reconnects are the largest single term in the data budget. |

*(scoping note, no behaviour change.)* Every row above describes the **device's**
session. The relay keeps no MQTT session of its own (§2), so its former persistent
session, its `relay-1` client id and its reconnect behaviour are not part of this contract; the
broker-generated LWT of §5.2 still matters, because it is the broker, not the relay, that produces
it. The broker must therefore still support an LWT and QoS 1 in both directions (§12 item 2).

### 6.2 Keepalive

| Parameter | Value |
|---|---|
| MQTT keepalive | **Per carrier preset, fixed per session at connect** (`carrier.h` `mqtt_keepalive_s`), passed as the third argument of `mqttConnect(host, port, keepAlive)`: **1200 s** on Soracom (Beam and direct); **480 s** on US Mobile Dark Star, Automatic, Carrier default and any custom or unknown APN. Bootstrap stays 60 s. The modem does send PINGREQ at this interval when nothing else went up (measured, below), but the host ping normally pre-empts it; its main effect is the broker's "this client is dead" deadline at 1.5 × keepalive = 30 min (Soracom) or 12 min (others). |
| Host-driven liveness ping | **Required, after `mqtt_ping_s` of uplink silence: 270 s on Soracom, 240 s on every other preset**: a raw `AT+SQNSMQTTSUBSCRIBE` to `pager/{id}/down`, issued from the 5 s wake-and-drain cycle (§8). The SUBACK proves the round trip and re-arms the subscription after a silent modem resume; a missing SUBACK is the only way a flow the carrier killed silently is detected. Specified in `V02_DESIGN.md` §9; ~10 mAh/day on Soracom, ~36 mAh/day on AT&T (estimate). |
| ESP32 RTC-timer wake for the ping | **None** — it rides the existing 5 s wake (§8), so it adds no wake source. The library exposes no `mqttPing()`, and there is no ping in the Sequans MQTT AT command set at all. |
| Server Keep Alive override | If the broker documents a lower cap, the **smaller** value wins. Note `WALTER_MODEM_MQTT_MIN_PREF_KEEP_ALIVE` (`src/WalterModem.h:236`, value 20) is still declared but referenced nowhere in v1.5.0, so the library imposes no floor of its own. EMQX granted 480 s and mosquitto took 60–1200 s as sent; whether Beam or EMQX clamps 1200 s is not verified. |

*(per-carrier timing: AT&T kills idle flows between 240 and 360 s and Soracom keeps them ≥1200 s, so one value cannot serve both.)*

**Measured: the modem does send PINGREQ at the keepalive; the
carrier kills idle flows.** Probe firmware on a bench pager (modem `UE8.2.1.0`, eDRX 0010/0001,
ESP32 light sleep, idle after SUBSCRIBE) against mosquitto behind a TLS terminator, with a capture:

| Carrier | Keepalive | Result |
|---|---|---|
| AT&T (US Mobile Dark Star) | 60, 240 s | PINGREQ every keepalive, answered |
| AT&T | 360 s (twice), 480 s | no PINGREQ reached the broker; broker drop at 1.5 × keepalive. The capture shows the flow already dead: close_notify retransmitted, no ACK, no RST. Idle cut between 240 and 360 s |
| Soracom direct (`soracom.io`) | 360, 600, 900, 1200, 1800 s | PINGREQ on the same connection at keepalive, PINGRESP ACKed. Idle survival ≥1800 s |

An earlier run with no PINGREQ (`keepalive=480` on AT&T, EMQX `recv_pkt` stuck at 1) was real, but the cause was AT&T's network dropping the
idle flow before the ping: no RST reaches the modem and it raises no URC, so it never notices the
flow is dead. The 10–13 min deaths seen in that run at `keepalive=1800` are the same cut. Still true: after the modem resumes a session by itself it emits `+SQNSMQTTONCONNECT` with no
`+SQNSMQTTONDISCONNECT` first, and the host **must** re-subscribe or receive nothing.

Hence the host-driven ping stays the single liveness mechanism even though the modem pings: only a
host-level round trip (SUBSCRIBE → SUBACK) detects a dead flow, and it also repairs a silent resume.
Each re-SUBSCRIBE resets the modem's keepalive timer, so the modem's own PINGREQ fires only after a
missed host ping. Per-carrier values: the ping sits under the carrier's idle cut, and
2 × ping < 1.5 × keepalive so one missed ping is survivable (Soracom 2 × 270 < 1800; others
2 × 240 < 720). Soracom Beam drops a session idle for 306..350 s (measured 2026-12-19,
`MODEM_KEEPALIVE_EVAL.md`), so one missed ping there costs the session; 270 s keeps the 20 s wake
grid under that cut. A custom or unknown
APN gets the AT&T pair, the smallest cut measured. `V02_DESIGN.md` §9 is the specification. It also
supersedes §7.3's "48 keepalives 48 × 0.07 kB" line (now ≤360 × ~0.17 kB ≈ 61 kB/day on AT&T,
~320 × ~0.17 kB ≈ 54 kB/day on Soracom) and §8.4's 0.75 mA keepalive row.

Energy arithmetic, unchanged in form: an uplink packet needs an RRC connection, roughly 3 s at
~120 mA ≈ 0.1 mAh (estimate, the weakest number in the chain — measure it). Worst case, no other
uplink: Soracom 86400/270 = 320 pings/day ≈ 32 mAh/day; AT&T
86400/240 = 360 pings/day ≈ 36 mAh/day. Both values are per-preset constants in `carrier.c`.

Not verified: the per-ping energy, Soracom idle survival beyond 1800 s, the new
values through Beam, and behaviour on other carriers such as T-Mobile (Google Fi).


### 6.3 eDRX (sleep mode)

| Parameter | Value | Note |
|---|---|---|
| eDRX cycle | **20.48 s** (fixed) | 3GPP WB-S1 eDRX value nibble `"0010"`. The library's `configEDRX(mode, req_edrx_val, req_ptw)` takes `const char *` and splices both verbatim into `AT+SQNEDRX=<mode>,<actType>,"<req_edrx_val>","<req_ptw>"` (`src/WalterModem.cpp:4757-4774`). They are **raw 4-bit binary nibble strings**, not seconds. Firmware passes the literals `"0010"` / `"0001"`. |
| PTW (Paging Time Window) | **2.56 s** *(with a 1.28 s idle DRX this gives 2 paging occasions per cycle, i.e. one retry, at ~0.2 mA average; PTW 5.12 s would give 4 occasions and roughly double the paging energy for a redundancy we do not need)* | WB-S1 PTW nibble `0001` |
| PSM | **disabled** *(PSM suspends paging entirely, which breaks the ≤30 s sleep-mode delivery target. Revisit only if a scheduled/mailbox mode is added (§11).)* | Firmware calls `configPSM(WALTER_MODEM_PSM_DISABLE)` explicitly rather than relying on a default. Two traps if PSM is ever enabled, both still present in v1.5.0: `configPSM()` takes `const char *` for T3412/T3324 but the helpers `durationToTAU()` / `durationToActiveTime()` return a `uint8_t` (`src/WalterModem.h:5681,5699`), so the caller must format the byte as an 8-character binary string itself; and `_convertDuration()` (`src/WalterModem.cpp:4796`) writes `final_base * multiplier` — the *index* into the base-time table — into `actual_duration_seconds` instead of `base_times[final_base] * multiplier`, so the reported actual duration is wrong. Neither affects this project while PSM stays off. |
| Carrier acceptance | The network may grant different eDRX/PTW values than requested. Firmware MUST log the **granted** values and use them for its latency math. | Not verified per SIM or carrier. **v1.5.0 provides an API for it** — no log-scraping needed. Register `setNetworkEventHandler()` (`src/WalterModem.h:5924`); on `WALTER_MODEM_NETWORK_EVENT_EDRX_RECEIVED` (`:1348`) the handler receives `WMNetworkEventData.edrx { actType, requestedEdrx[16], nwProvidedEdrx[16], pagingTimeWindow[16] }` (`:2388-2405`), parsed by the library at `src/WalterModem.cpp:1914-1930`. **`nwProvidedEdrx` is the granted value and is the one §6.5's latency math must use.** The same handler's `cereg` branch also carries granted PSM values (`activeTime`, `periodicTau`, `hasPsmInfo`), which is how firmware confirms PSM really is off. Use `configEDRX(WALTER_MODEM_EDRX_ENABLE_WITH_RESULT, …)` (mode `2`) so the modem emits them. |

### 6.4 How these interact with "one persistent session"

The MQTT session lives **inside the modem** and survives ESP32 deep sleep. Therefore:

1. ESP32 deep sleep MUST NOT power-cycle or reset the modem. Any power-gating of the modem
  would destroy the session and force a ~5 kB TLS handshake on every wake — that alone would be
  ~150 kB/day at 30 wakes/day and would dominate everything else in §7.
2. eDRX is what makes an 8–20-minute keepalive (§6.2) compatible with 30-second delivery: the network pages
  the modem within one eDRX cycle (≤20.48 s), independent of the keepalive timer.
3. The ESP32 does **not** wake for the keepalive (§6.2). The only periodic ESP32 wake in sleep mode
  is the **5 s wake-and-drain cycle** of §8 — which exists because the library's incoming-message
  state does not survive an ESP32 restart, not because the session needs servicing.

### 6.5 Latency budget check

The ESP32 is woken by its own poll timer, not by the modem (§8).

| Term | Sleep mode (target ~30 s) | Active mode (target < 5 s) |
|---|---|---|
| network → modem: paging + RRC setup | ≤ 20.48 s (eDRX cycle) + 1–2 s, but the modem does this **while the ESP32 sleeps**, so only the eDRX term is serial: **≤ 20.48 s** | C-DRX, already RRC-connected: **≤ 0.5 s** |
| modem → ESP32: URC held off by RTS until the next wake | **≤ T = 5.0 s** | **≤ T = 2.0 s** |
| light-sleep wake + URC flush + event dispatch (~30 ms, §8.0) + `mqttReceive()` round trip | **0.3 s** | 0.3 s |
| JSON parse + partial e-paper refresh | 0.5–1.5 s | 0.5–1.5 s |
| **worst case** | **20.48 + 5.0 + 0.3 + 1.5 = 27.3 s — fits 30 s with 2.7 s margin** | **0.5 + 2.0 + 0.3 + 1.5 = 4.3 s — fits 5 s with 0.7 s margin** |

Both margins are thin, and both are sensitive to the wake interval `T`, which §8.2 chose for
energy reasons. Two things break this budget, and firmware MUST log enough to detect either:

1. A granted eDRX cycle larger than the requested 20.48 s (§6.3). At the next standard value,
  40.96 s, the sleep-mode worst case becomes 47.8 s and **the 30 s target is unreachable** at any
  wake interval. The response is to lower `T` only if the overshoot is small; otherwise the target
  itself has to move. v1.5.0 hands the granted value to `setNetworkEventHandler()` directly
  (§6.3), so this is a one-line assertion at attach, not a log-scraping exercise.
2. An e-paper refresh slower than 1.5 s. The partial-refresh time must be measured on hardware
  (`firmware/README.md`) and reported back here if it exceeds 1.5 s; at `T` = 5 s there is
  only 2.7 s of slack to spend. `ui.c` uses a
  custom in-tree SSD1680 driver (`ui.c`) doing a mode-2 differential partial refresh, budgeted at
  0.3-0.8 s; the `shown` ack is published only after BUSY deasserts (§4), so this term is serial
  with the latency above and must be measured on hardware.

---

## 7. Data budget

### 7.1 Per-frame overhead assumptions

- MQTT PUBLISH QoS 1 = 2 B fixed header + 2 B topic length + topic + 2 B packet id + payload.
- MQTT PUBACK = 4 B. PINGREQ/PINGRESP = 2 B each.
- TLS 1.2 AES-128-GCM record = **+29 B** (5 header + 8 explicit nonce + 16 tag). TLS 1.3 would be
  +22 B; using the worse number.
- IPv4 + TCP headers = **+40 B** per segment. Bare TCP ACKs counted at 40 B where not piggybacked.

### 7.2 Per-exchange totals

Per-exchange sizes are based on CBOR-signed payloads (§3, item 0–8), which are smaller than
unsigned JSON but carry authentication. Sizes include MQTT frame overhead (§7.1). Figures below the
line are rounded for the month-total calculation in §7.3.

| Exchange | CBOR signed | + TLS | Total | Notes |
|---|---|---|---|---|
| `/down` msg PUBLISH (75 B CBOR, topic 19) + device PUBACK + broker TCP ack | 100 + 4 | +29 | **161 B ≈ 0.16 kB** | Down message delivered (`sent`) |
| `/up` ack PUBLISH (44 B CBOR, topic 17) + PUBACK + TCP ack | 70 + 4 | +29 | **135 B ≈ 0.14 kB** | One ack (`shown` or `read`) |
| **Down msg fully acked** (down + shown + read) | | | **432 B ≈ 0.43 kB** | vs. 0.82 kB unsigned JSON |
| `/up` reply PUBLISH (55 B CBOR) + PUBACK + TCP ack | 80 | +29 | **137 B ≈ 0.14 kB** | Reply sent, vs. 0.29 kB unsigned JSON |
| `/status` PUBLISH (78 B CBOR, topic 21) + PUBACK + TCP ack | 104 | +29 | **161 B ≈ 0.16 kB** | vs. 0.33 kB unsigned JSON |
| `/loc` periodic PUBLISH, QoS 0 (105 B CBOR, topic 18) + TCP ack | 130 | +29 | **187 B ≈ 0.19 kB** | vs. 0.29 kB unsigned JSON |
| `/loc` answering `loc_req`, QoS 1 (105 B CBOR) + PUBACK + TCP ack | 130 + 4 | +29 | **191 B ≈ 0.19 kB** | vs. 0.37 kB unsigned JSON |
| One location request served (`/down` `loc_req` 78 B + device ack + QoS 1 `/loc` answer) | | | **330 B ≈ 0.33 kB** | vs. 0.65 kB unsigned JSON |
| keepalive PINGREQ + PINGRESP (+ TCP ack) | 4 | +29 | **71 B ≈ 0.07 kB** | Modem-side only (§6.2) |
| **TLS reconnect** (TCP + full TLS 1.2 handshake + MQTT CONNECT/CONNACK/SUBSCRIBE/SUBACK) | | | **≈ 5 kB (estimate)** | Session lost, needs re-auth and re-subscribe |

### 7.3 Monthly projection

Signed CBOR payloads (§7.2) are ≈ 45–50% smaller than unsigned JSON, so the daily budget falls
despite adding authentication. Data costs nothing on the battery budget (§8), only on the SIM.

Nominal school day: 20 down messages, 5 student replies, 4 reconnects, and a periodic fix
every 15 min plus 2 on-demand location requests.

```
20 down msgs fully acked 20 x 0.43 kB = 8.6 kB
 5 replies 5 x 0.14 kB = 0.7 kB
360 host pings 360 x 0.17 kB = 61.2 kB (§6.2: SUBSCRIBE + SUBACK with TLS and IP framing; AT&T 240 s worst case, Soracom 840 s ~103 x 0.17 = 17.5 kB)
34 status publishes 34 x 0.16 kB = 5.4 kB (24 heartbeat + ~10 event-driven)
 4 reconnects 4 x 5.00 kB = 20.0 kB
  ---------
  95.9 kB/day -> 2.9 MB / 30 days (signed CBOR)
96 periodic /loc @15 min 96 x 0.19 kB = 18.2 kB
 2 location requests 2 x 0.33 kB = 0.7 kB
  ---------
  57.0 kB/day -> 1.71 MB / 30 days
```

Pessimistic day: 100 down messages, 20 replies, 24 reconnects (bad coverage), and a periodic
fix every 5 min plus 10 on-demand requests.

```
100 x 0.43 + 20 x 0.14 + 48 x 0.07 + 60 x 0.16 + 24 x 5.00
= 43.0 + 2.8 + 3.4 + 9.6 + 120.0 = 178.8 kB/day -> 5.36 MB / 30 days (signed CBOR)
+ 288 x 0.19 + 10 x 0.33 = 54.7 + 3.3 = 236.8 kB/day -> 7.10 MB / 30 days
```

**Verdict.** The 100 MB/month cap allows 3413 kB/day, i.e. ~59× the nominal profile signed. Signed
CBOR payload encoding adds authentication for ≈0.5 % of the nominal budget and ≈3 % of the
pessimistic budget — negligible against the data cap and the project's stricter "< 10 MB" bar.
Both profiles stay well under 10 MB/month: nominal 1.71 MB, pessimistic 7.10 MB. The 5-minute periodic-fix interval raises the pessimistic profile, but the margin to the 10 MB bar is ≈3 MB. The interval stays device-chosen (§5.1, §13.3).

**The dominant term is reconnects, not messages** — 20 of 38 kB nominal, 120 of 179 kB pessimistic.
This is the quantitative reason for "never reconnect on a timer". **Checked whether `walter-modem`
exposes TLS session resumption: it does not.** There is no session-ticket or session-id parameter
in v1.5.0's public TLS API, so a reconnect is a full ~5 kB handshake every time. This does not
threaten the data constraint but it is the dominant energy cost.

*(On the Soracom bearer, the handshake leaves the pager, so the model's dominant term shrinks.)*
On the Beam bearer (§6.1) a reconnect is a plain MQTT connect and no record carries §7.1's +29 B
TLS framing; §7.2's "TLS reconnect" row and the +TLS column do not apply to the radio leg. The
revised totals and costs are in `docs/SORACOM_EVAL.md` (summary table and "Why the data drops");
they are estimates until §7.4's measurement is repeated on a Soracom SIM.

**SMS budget: device-direct SMS is in scope (see §3.6).** The pager's own modem may send
and receive SMS directly, to a **parent-managed allow-list of phone numbers**, as a delivery path
that does not depend on the relay at all. Every real SMS the modem sends or receives against this
SIM's 100-message/month allowance is one message off that budget — a school day with a handful of
direct texts to a parent's own phone is nowhere near it, but this line exists precisely so nobody
has to guess: **every SMS sent or received by the modem MUST also produce one signed `sms_log`
audit envelope** (§3.6), non-negotiable, so the relay has a complete record of what left/reached
the SIM even though it never carried the message itself. Not verified whether the production SIM
carries SMS at all. If it does not, the feature fails safe (every send attempt logs `st:"failed"`, §3.6) rather than silently
pretending to work.

### 7.4 Measurement — validating the model

§7.3 is a theoretical count of JSON bytes plus assumed TLS/TCP framing overhead. There is one
real measurement to sanity-check it. **This does not replace §7.3** — it validates the
application-layer MQTT byte counts that §7.3's per-exchange table (§7.2) is built from; it does not,
and cannot, measure the TLS or LTE-M cellular framing §7.3 assumes for the real device↔broker link,
because there is no TLS and no cellular hop in this setup.

**What was measured.** `relay/docker-compose.yml`'s real `eclipse-mosquitto` broker and the real
relay container (no fake transport, no unit-test mocks), with one simulated device
(`paho-mqtt`, matching `tools/pager_client.py`'s device side) connected over plain TCP on the Docker
bridge network. Traffic sent, matching the "measurable, non-modem" slice of §7.3's nominal profile
over a fixed synthetic load: **20 down messages, each fully acked `shown` then `read`, plus 5
student replies** (the modem-side keepalives are not reproducible here — there is no modem, and the
relay's own keepalive is a plain 60 s service keepalive per `RELAY_KEEPALIVE_S`
(`relay/app/mqtt_transport.py`), not the device's per-carrier 480 / 1200 s figure (§6.2) — so keepalive/status traffic is
excluded from this measurement, not estimated).

**How.** `docker stats --no-stream --format '{{.NetIO}}' relay-broker-1` before and after the run,
taken once the device's CONNECT/SUBSCRIBE/initial-status handshake had settled (2 s idle), so the
delta is steady-state per-message traffic, not connection setup. The broker container serves no
HTTP, so 100% of its NetIO is MQTT protocol bytes — this sidesteps having to separate the relay's
HTTP (parent API) traffic from its MQTT traffic, at the cost of the measurement covering **both**
hops through the broker (relay↔broker *and* broker↔device), not the single relay↔broker hop §7.2's
table models. A from-scratch theoretical figure was computed in parallel, using §7.1's exact stated
rules (MQTT PUBLISH/PUBACK sizes, +40 B TCP/IP per segment, no TLS) applied to the *actual* payload
bytes sent in the run, so the comparison uses real payload sizes, not a fixed example string.

**Results** (20 down messages fully acked + 5 replies; bodies ~50–100 bytes, longer than §7.2's
example on purpose, to make sure the comparison isn't an artifact of one convenient string length):

| Quantity | Value |
|---|---|
| Theoretical, MQTT bytes only, both hops, no TLS | 14,420 B |
| Theoretical, MQTT + 40 B/segment TCP/IP, both hops, no TLS | 24,820 B |
| **Measured, `docker stats` NetIO delta on the broker container** | **42,870 B** |
| measured ÷ theoretical (MQTT+TCP/IP, both hops) | **1.73×** |

Re-expressed as a single hop (measured ÷ 2, since the two hops carry near-identical payloads —
this is the number comparable to §7.2's per-exchange table, which models one hop):

| Quantity (single hop, no TLS unless noted) | Value |
|---|---|
| Computed, down message fully acked (down + `shown` + `read`), this run's payload sizes | 688 B |
| §7.2's worked example, same exchange, **with TLS**, a shorter example body | 818 B |
| Computed, student reply, this run's payload sizes | 248 B |
| §7.2's worked example, same exchange, **with TLS** | 289 B |
| Theoretical single-hop total for the whole 20+5 run (§7.2's 3-frame-per-exchange method, no TLS) | 15,010 B |
| Measured-implied single-hop total for the whole run (measured ÷ 2) | 21,435 B |
| ratio (measured-implied ÷ theoretical, single hop) | 1.43× |

**Assessment: consistent, not an exact match, and the gap is explained.** The measured bytes are
higher than the theoretical estimate by 1.4–1.7× depending on how the two hops are split, in the
direction expected, for reasons the theoretical model explicitly doesn't try to capture:

1. **Ethernet framing.** `docker stats` counts bytes at the container's virtual NIC, which includes
  the 14 B Ethernet header (+ often an FCS) per frame that §7.1's "+40 B IPv4+TCP" figure doesn't
  include (that number is IP+TCP headers only, per §7.1's own text). Over ~260 frames in the both-hop
  run, that alone is on the order of 3–4 kB.
2. **TCP ACKs are not perfectly piggybacked.** §7.1 already flags this ("bare TCP ACKs counted at
  40 B where not piggybacked") but the theoretical count only adds one bare ACK per exchange; real
  TCP on a lightly-loaded loopback/bridge link sends more standalone ACKs than that model assumes.
3. **Docker's bridge/NAT path adds its own small overhead** (veth pair + bridge + userland-proxy or
  iptables DNAT for the published port) that has no equivalent in either §7.1's model or a real
  cellular link, and is specific to this local measurement setup, not the production topology.
4. **Missing TLS pushes the other way, and is a separate comparison from point (1)–(3) above.**
  A real device↔broker hop adds TLS record overhead (§7.1: +29 B/record) that this plaintext
  measurement has none of. This is visible if the *computed* (not measured) no-TLS single-hop
  figure for a fully-acked down message in this run (688 B, using this run's longer body) is set
  next to §7.2's TLS-inclusive computed figure for its own, shorter example body (818 B): the two
  are close despite one including TLS and the other not, because a longer body and no TLS roughly
  cancel out here. That is a coincidence of this run's message lengths, not evidence that TLS is
  cheap — the actual measured-vs-theoretical gap (point 1–3, 1.4–1.7×) is entirely independent of
  TLS, since neither side of that comparison includes it.
5. **This measurement cannot validate the TLS or cellular assumptions at all**, by construction —
  there is no TLS handshake, no TLS record framing, and no LTE-M/RRC layer in a
  docker-bridge-to-container TCP connection. §7.3's dominant term, the ~5 kB reconnect estimate
  (built on a full TLS 1.2 handshake), and the +29 B/record TLS overhead applied throughout §7.2,
  remain not verified by this measurement and stay in the `(estimate)` category per §12
  until measured against the real broker over real TLS, ideally from real hardware or
  at least a real `tlsClient`-terminated connection.

**Verdict.** The measurement confirms §7.1/§7.2's core claim — MQTT PUBLISH/PUBACK sizes computed
from JSON payload lengths plus fixed per-field overhead are the right order of magnitude and the
right formula — to within the 1.4–1.7× gap explained above, all of which is either (a) real overhead
the theoretical model intentionally simplified away (Ethernet framing, imperfect ACK piggybacking)
or (b) an artifact of the local Docker bridge that has no cellular equivalent. Since §7.3's monthly
projections (1.69 kB/day nominal, 236 kB/day pessimistic) sit at roughly 3% and 7% of the 100 MB
cap respectively (§7.3's own "~59×" headroom claim), even a 1.7× correction to the message-only
terms — the reconnect term dominates the pessimistic case and this measurement says nothing new
about it — leaves both profiles comfortably under the cap and under the project's stricter 10 MB
bar. **No change to §7.3's verdict is warranted by this measurement**; it is recorded here as
supporting evidence, not a revision.

---

## 8. ESP32 wake sources

Written against `dptechnics/walter-modem` v1.5.0 (read at
`firmware/components/dptechnics__walter-modem/`). The obvious design — have the modem wake
the ESP32 from deep sleep on an incoming MQTT message — is **not supported by the library**, and
working around that is the single largest constraint on this project's power story. RTC memory
contents are defined in §9.

### 8.0 The library constraint that forces the design

Three facts, each checked in the **v1.5.0** source, not assumed:

1. **Incoming messages are announced only by a live URC, and the announcement carries data you
  cannot reconstruct.** The modem emits `+SQNSMQTTONMESSAGE:0,"<topic>",<len>,<qos>,<mid>`; the
  library parses it (`src/WalterModem.cpp:3408-3466`) and pushes a `WalterModemEvent` onto a
  FreeRTOS queue carrying `{topic, msg_length, qos, mid}`. The application handler then calls
  `mqttReceive(topic, mid, buf, len)` to fetch the payload — this is the vendor's own pattern in
  `examples/mqtts/main/mqtts.cpp:383-390`.
2. **None of that state is in RTC memory.** `_sleepPrepare()` (`src/WalterModem.cpp:4068-4095`)
  copies PDP contexts, the CoAP context set, the MQTT **topic/subscription** list, sockets and
  BlueCherry state into RTC — and nothing else. The event queue is an ordinary FreeRTOS queue in
  regular RAM. v1.5.0 removed the old `_mqttRings[]` array entirely, so there is not even a
  buffer left to inspect.
3. **There is no way to ask the modem what it is holding.** `AT+SQNSMQTTRCVMESSAGE` needs the
  `mid` that only the lost URC carried. The one no-`mid` form of the command is the QoS **0** path,
  and it is what the deprecated `mqttDidRing()` hardcodes — `mqttDidRing()` is now nothing but
  `mqttReceive(topic, 0, …)` plus a deprecation warning (`src/proto/WalterMQTT.cpp:174-182`), so it
  is the wrong call for our QoS 1 `/down` topic. **Firmware MUST NOT use `mqttDidRing()`.**

Consequence: **a `/down`
message that arrives while the ESP32 is in deep sleep is announced into a powered-down UART and is
then unreachable through the public API.** Deep sleep does not merely fail to wake us — it loses the
message, and it loses the `mid` needed to ever ask for it again.

The corollary that shapes the loop: **there is nothing to poll.** A "poll cycle" calling
`mqttDidRing()` is both deprecated on v1.5.0 and wrong for QoS 1. The correct shape is a
**wake-and-drain cycle** — the ESP32 wakes, the modem flushes the URC it was
holding while RTS was deasserted, the library's RX task parses it, the event task dispatches it, the
handler calls `mqttReceive()`. The ESP32 issues no speculative AT traffic at all. The energy model in
§8.2 is unaffected: what matters is the length of the awake window and how often it happens, not what
the ESP32 does inside it.

Two v1.5.0 features the design relies on:

- **A real event system, dispatched from a dedicated task.** `setMQTTEventHandler()`
  (`src/WalterModem.h:6011`) delivers `WALTER_MODEM_MQTT_EVENT_MESSAGE` / `_CONNECTED` /
  `_DISCONNECTED` / `_SUBSCRIBED` / `_PUBLISHED` / `_MEMORY_FULL` (`:1368-1375`) from
  `_eventProcessingTask` (`src/WalterModem.cpp:1595-1626`), **not** from the RX ISR/task. Calling
  modem APIs from the handler is supported and is what the vendor example does. Note the task
  polls its queue on a 10 ms tick and adds a further 10 ms settle delay before dispatch, so budget
  **≥200 ms of awake time** for reliable delivery of held events to surface; see §8.2.
- **`+SQNSMQTTMEMORYFULL` → `WALTER_MODEM_MQTT_EVENT_MEMORY_FULL`** (`src/WalterModem.cpp:3398-3405`)
  tells us the modem's own message buffer overflowed. That is the direct signal that the
  wake-and-drain cycle is falling behind, and firmware should count it (§8.4).

### 8.1 Wake source table

| # | Wake source | Mechanism | Trigger | Mode | Verified? | RTC state that must survive |
|---|---|---|---|---|---|---|
| 1 | **Wake-and-drain timer** (primary) | `esp_sleep_enable_timer_wakeup(T)` + `esp_light_sleep_start()`, `T` = 5 s sleep / 2 s active | Wake, reassert RTS, let the modem flush the URC it held, let the library's RX and event tasks dispatch it to the MQTT handler, which calls `mqttReceive(topic, mid, …)`. **No polling call is made** (§8.0). | both | Mechanism yes; the RTS hold-off behaviour is **not verified** (§8.3) | Light sleep retains RAM, so *nothing* has to survive — this is the point |
| 2 | Button IO8 | `esp_sleep_enable_ext1_wakeup(...)`, active high to 3V, RTC GPIO | Short press = mark read / open composer; long press = send reply | both | Yes — IO8 is an RTC GPIO | `mode`, `active_until`, msg ring, `pending_acks` (deep-sleep path only) |
| 3 | RTC timer — keepalive | — | **Not needed.** The MQTT client is in the modem and the library exposes no ping API; PINGREQ is the modem's job (§6.2). The status heartbeat rides an ordinary poll wake using a counter in RTC memory. | — | n/a | `status_pub_count` |
| 4 | RTC timer — active-mode exit | `esp_timer` while awake, not a sleep wake | 10 min with no button/keyboard activity → sleep mode | active | Yes | `mode`, `active_until` |
| 4b | MQTT event (no sleep involved) | `setMQTTEventHandler()` → `_eventProcessingTask` | `_MESSAGE` short-circuits the wake-and-drain latency while the ESP32 happens to be awake; `_DISCONNECTED` drives recovery; `_MEMORY_FULL` flags a missed drain | both | Yes — v1.5.0 API | none (handler runs while awake) |
| 5 | Modem URC / RI line into deep sleep | `ext1` on the modem RX line | **Not supported by the library's public API; not pursued.** See §8.3 for why, and for the one variant that could still work if someone wants the battery back. | — | n/a | — |
| 6 | LIS3DH INT1 (IO6) | `ext1` | Motion wake | — | **Out of scope.** Reserved only. | — |
| 7 | CardKB | — | **Cannot wake the ESP32.** No interrupt line to an RTC GPIO; polled at 100 ms only while the composer is open. A reply always starts with a button press. | active | Yes (by construction) | — |

**No GPIO reassignment is needed for the modem UART.** The
modem UART is board-fixed inside the component — RX 14, TX 48, RTS 21, CTS 47, RESET 45
(`src/WalterModem.cpp:82,87,92,97,102`, Kconfig-overridable but correct for Walter as shipped). None of those
collide with `firmware/main/pins.h` (1, 2, 8, 9, 10, 11, 12, 15, 16, 17, 18), and `begin()` takes
only a `uart_port_t`. No pin needs to be added to `pins.h` and **no GPIO reassignment is requested**.
For the record, GPIO14 and GPIO21 are both RTC-capable on the ESP32-S3 (RTC GPIOs are 0–21), so no
bodge wire is needed either — the blocker is the library API, not the board.

### 8.2 Why light sleep, and why `T` = 5 s — the arithmetic

(Terminology: `T` is the **wake-and-drain interval**, not a polling interval — see §8.0. The energy
model is indifferent to that distinction; the latency model in §6.5 is not.)

Vendor figures, from the `WalterModem::sleep()` doc comment (`src/WalterModem.h:4269-4271`) — these
are **vendor-documented board-level numbers, not this document's estimates**: light sleep **1 mA**,
deep sleep **9.5 µA**. Assumption attached to both: they describe the board with the modem also
asleep. Our modem stays attached in eDRX, so the modem paging term is added on top of both and
cancels out of the comparison below.

Per-wake energy, ESP32 side, at an assumed **40 mA** active draw (ESP32-S3, radio off):

| | awake time per cycle | why |
|---|---|---|
| Light-sleep cycle | **200 ms** (measured) | CPU resumes in place. The modem holds `+SQNSMQTTONMESSAGE` URCs while RTS is deasserted; the ESP32 must stay awake long enough for the library's event task (10 ms tick, 10 ms settle) and the URC dispatch to complete (§8.0). Field measurement: 50 ms is too short — pages sent during a sleep window vanished entirely; 150 ms worked (pages delivered 35 s and 136 s after sending); the firmware uses 200 ms. Cost: 200 ms per 5 s wake is **4% awake**, against the ~1% the design assumed. |
| Deep-sleep cycle | **600 ms** (estimate) | Deep sleep restarts program execution. Bootloader + `app_main` ≈ 300 ms, then `WalterModem::begin()` must re-open the UART, spawn its tasks, run `_sleepWakeup()` — which itself issues a `checkComm()` (`src/WalterModem.cpp:4097-4100`) — and then `configCMEErrorReports()` + `configCEREGReports()`, i.e. at least three AT round trips (`src/WalterModem.cpp:4258-4276`). |

ESP32-side average current as a function of the poll interval `T`:

```
I_light(T) = 1.0 + 40 x (0.200 / T) = 1.0 + 8.0 / T mA
I_deep(T) = 0.0095 + 40 x (0.600 / T) = 0.0095 + 24 / T mA

crossover: 1.0 + 8/T = 0.0095 + 24/T -> 0.99 = 16/T -> T = 16.2 s
```

**Deep sleep only wins above a 16-second wake interval.** §6.5 caps the interval at
30 − 20.48 − 0.3 − 1.5 = **7.7 s**. The two requirements do not overlap, so light sleep wins, and it
is not close:

| `T` | `I_light` | `I_deep` | sleep-mode worst-case latency |
|---|---|---|---|
| 2 s | 5.00 mA | 12.0 mA | 24.3 s |
| **5 s** | **2.60 mA** | **4.81 mA** | **27.3 s** |
| 7 s | 2.14 mA | 3.44 mA | 29.3 s |
| 16.2 s | 1.49 mA | 1.49 mA | 38.5 s — **misses the 30 s target** |

`T` = **5 s** is the choice. With the measured 200 ms window the light-sleep term is 2.60 mA, where
the original 50 ms estimate gave 1.40 mA: the wake window is the largest single term in §8.4.
Moving to 7 s would save 0.46 mA (about 11 mAh/day) but leaves only 0.7 s of margin on the 30 s
target. Shrinking the window is the better lever, and it has not been bisected below 150 ms. `PAGER_WAKE_INTERVAL_SLEEP_MS` / `PAGER_WAKE_INTERVAL_ACTIVE_MS` are
compile-time constants so this can be retuned against a current trace without touching logic.

### 8.3 Deep sleep: why it is not used, and the one way back

Two variants could make deep sleep safe, and both are blocked on something not yet verified:

- **(a) Hold RTS deasserted across deep sleep.** RTS is GPIO21, an RTC GPIO, so `rtc_gpio_hold_en()`
  plus `gpio_deep_sleep_hold_en()` can pin it high while the ESP32 is down. If the Sequans honours
  CTS and queues its URCs instead of dropping them, the URC is delivered intact after
  `WalterModem::begin()` releases the hold — which is exactly the trick the library already performs
  for light sleep (`src/WalterModem.cpp:4413-4450`). This fixes *correctness*, but it does not fix
  *energy*: the 600 ms re-init per cycle still applies, so the table above still says deep sleep
  loses at `T` ≤ 7.7 s. **Not worth pursuing at this project's latency target.**
- **(b) `ext1` wake on the modem RX line (GPIO14) + forced redelivery.** Wake on the URC's start
  bit, accept that the URC bytes are lost, then `mqttDisconnect()` + `mqttConnect()` so the broker
  redelivers the unacked QoS 1 message while the ESP32 is awake. Energy would be excellent —
  9.5 µA floor plus roughly 0.107 mAh per message (600 ms boot at 40 mA, plus ~3 s of RRC at
  ~120 mA for the handshake), so about **12–19 mAh/day** against the 38–50 mAh/day of §8.4, a 2.5–4×
  win. Data cost is ~5 kB per message (§7.2), ~100 kB/day at 20 messages — irrelevant against the
  3413 kB/day the SIM allows. **But it is entirely dependent on `cleanSession=false`, which the
  library cannot set (§6.1).** If the Sequans defaults to a clean session there is no redelivery and
  the message is simply lost. Do not implement (b) until the §6.1 clean-session experiment has
  passed. It is the highest-value follow-up in this document.

Note that (a) and (b) are mutually exclusive: holding RTS high stops the modem transmitting, so the
RX line never toggles and the `ext1` wake never fires.

The firmware implements neither. It implements the light-sleep wake-and-drain cycle, which is
correct by construction and needs no GPIO change and no unverified modem behaviour.

**This section is the record of that degradation, rather than a silent one.** It is real — roughly
a 2× cut in idle battery life against what a modem-wake design would have given — and its cause is
a library limitation, not a hardware one.

### 8.4 Sleep-mode current estimate

Vendor-documented where marked; everything else remains `(estimate)` pending a current trace on
real hardware (`firmware/README.md`).

| Term | Value | Assumption |
|---|---|---|
| ESP32-S3 light sleep, board level | **1.00 mA** *(vendor)* | `WalterModem::sleep()` doc comment; RAM retained, UART domain powered |
| Wake-and-drain overhead, `T` = 5 s | 1.60 mA (estimate) | 200 ms awake at an assumed 40 mA every 5 s (§8.2); the 200 ms is measured, the current is not |
| Modem eDRX paging | 0.2–0.5 mA (estimate) | 2 paging occasions per 20.48 s cycle, ~50 ms each at ~50 mA RX, plus warm-up |
| Modem idle floor | 0.01–0.05 mA (estimate) | Sequans GM02SP deep-sleep-between-paging |
| Host liveness ping, amortised | ~1.5 mA AT&T, ~0.43 mA Soracom (estimate; the total below was computed at 1.2 mA) | 360 or ~103 pings/day × ~0.1 mAh (§6.2); the ESP32 re-subscribes after 240 s (840 s on Soracom) of uplink silence from a wake it takes anyway, because only a host round trip detects a flow the carrier killed silently |
| Display (gated off via the eInk Friend's ENA, IO12) | ~0 mA | e-paper VCC gated between refreshes |
| **Sleep-mode total** | **≈ 4.0–4.5 mA → 95–107 mAh/day** | On a ~2500 mAh LiPo cell: **~23–26 days idle** |

> **Why this is worse than it looks on paper.** A design built on an ESP32 deep-sleep floor of
> 0.01–0.10 mA would give 0.6–1.2 mA → 15–29 mAh/day → ~50–100 days. That floor is only reachable
> with a modem-driven deep-sleep wake, which §8.0 shows the library cannot provide, so the honest
> number is roughly **2× worse**. §8.3 (b) is the path back to something near it.

Active mode, 10-minute window: the ESP32 light-sleeps at `T` = 2 s between drains rather than
spinning, so its contribution is `I_light(2)` ≈ **2.0 mA**, not the ~35 mA of a busy-wait. The modem
holding RRC/C-DRX dominates at an estimated 5–15 mA, giving **7–17 mA → 1.2–2.8 mAh per window**.
Six windows/day ≈ **7–17 mAh/day**, so active mode adds roughly 20–40 % on top of sleep mode rather
than the 100–200 % a busy-waiting design would add. Carve-out: while the reply composer is open the
CardKB needs 100 ms polling, so the device stays fully awake for that window — budget for it here.

Firmware MUST count `WALTER_MODEM_MQTT_EVENT_MEMORY_FULL` events and publish the counter in the
`/status` heartbeat if it is ever non-zero: it is the only direct evidence that the wake-and-drain
cycle is losing messages, and it is cheap.

Worth measuring on hardware: whether idle-mode eDRX at 5.12 s meets the <5 s active-mode target. If
it does, it is likely several× cheaper than holding RRC. That is a measurement to take, **not** a
change to the mode architecture.

## 9. Storage contract: RTC memory vs. ordinary RAM

Putting the whole message store in RTC memory does not fit: the vendor library already takes 7003
of the 8192 bytes (§9.1). The store is therefore **split**. RTC memory holds only what must survive
a reset to keep §4's delivery guarantees honest; the bodies and the thread history live in ordinary
static RAM, which the light-sleep cycle (§8) retains.

### 9.1 The measured budget

ESP32-S3 RTC slow memory is **8192 B** (`rtc_slow_seg`, `0x50000000`, length `0x2000`). All figures
below are read from `firmware/build/school_pager.map` after a clean
`idf.py set-target esp32s3 && idf.py build` on `espressif/idf:release-v5.2`:

| Consumer | Bytes | Map symbol |
|---|---|---|
| `walter-modem` v1.5.0 (`_pdpCtxSetRTC`, `_mqttTopicSetRTC`, `_socketCtxSetRTC`, `_coapCtxSetRTC`, `blueCherryRTC`) | **7003** | `.rtc.data.0-.4` under `WalterModem.cpp.obj` (`0xc80 + 0x910 + 0x3c0 + 0x208 + 0x3`) |
| IDF/linker remainder | 5 | `_rtc_slow_length` (`0x1f58`) minus `.rtc.data` (`0x1f54`) |
| **Available to the pager** | **1184** | `0x2000 - 0x1f58 + sizeof(g_rtc)` |

Reclaiming the library's 7003 B is not an option: `CONFIG_WALTER_MODEM_ENABLE_SOCKETS`/`_HTTP`/
`_COAP`/`_BLUECHERRY` each **fail to build the vendor library itself** (unguarded references in
`WalterBlueCherry.cpp` and `_dispatchEvent()`), and this project never patches a managed
component. See `sdkconfig.defaults` for the full finding.

### 9.2 The split, and the rule that decides it

> **Rule.** A datum lives in RTC memory if losing it to a reset would make the relay's view of
> delivery *wrong* — i.e. the relay believes a message was delivered or a reply was sent when the
> student will never see it / never sent it. Everything else lives in RAM or NVS.

Under that rule three things are RTC-resident: the **dedup digest ring** (§4.1 rule 7 — without it a
post-reset redelivery storm costs a full active-mode window per duplicate), the **pending ack queue**
(§4.1 rule 6), and the **pending reply metadata** (§4.2 — id, state, attempts only; bodies are in
NVS). One more is RTC-resident by judgement rather than by rule: the **newest unread down message
metadata**, because §5.3 only re-publishes messages in state `queued`/`sent` — a message already
acked `shown` but not yet `read` is unrecoverable from the relay, so losing it means the student
never sees "pickup at 3:15" and nobody finds out. (The message bodies themselves are stored in NVS
`msgq` namespace and survive both reset and cold boot.)

**Reply and unread bodies survive resets.** Device-typed replies and the newest unread message
are stored in NVS namespace `msgq` with full fidelity (up to 1024 UTF-8 bytes), so an unsent reply
outlives a battery pull and truncation is never silent. (RTC still holds the per-reply metadata:
id, state, attempts.)

### 9.3 RTC-resident layout (`pager_rtc_t`, owned by `modes.c`)

| Field | Bytes | Purpose |
|---|---|---|
| `magic` + `crc32` | 8 | Validity check. On mismatch, treat as cold boot: regenerate `session_id`, clear everything. **Bump the layout digit in `magic` whenever this table changes** — a stale-but-CRC-valid struct read across an incompatible change decodes as garbage. |
| `boot_count` | 4 | Diagnostics; distinguishes cold boot from reset recovery |
| `session_id[12]` | 12 | §1; regenerated **only** on cold boot |
| `mode`, `active_until_epoch` | 16 | Mode state machine |
| `status_pub_count`, `last_status_epoch` | 16 | §5.4 heartbeat cadence |
| `mqtt_memfull_count`, `oversize_drop_count`, `modem_resets`, `last_modem_reset_us`, `attach_fail_cycles`, `wake_cycle_count` | 32 | §8.4, §3.4 counters |
| `msg.seen_ids[16]` (`uint32_t`) + `seen_head` | 68 | Dedup ring (§4.1 rule 7) — **a 32-bit digest of the id, not the id string.** Message ids carry 32 bits of entropy by construction (§1), so the digest is the id's own randomness; 16 entries collide with probability ≈3×10⁻⁸, and the only consequence of a collision is one suppressed render. Costs 68 B where the literal strings cost 276 B. `id_hash == 0` means "empty slot"; a real digest of 0 is stored as 1. |
| `msg.pending_acks[8]` (`id[17]`, `state`, `attempts`) | 152 | Ack retry queue (§4.1 rule 6). Ids are stored in full — the ack has to put the real id on the wire. |
| `msg.pending_up[2]` (`created_epoch`, `id[17]`, `id_len`, `to[17]`, `to_len`, `attempts`, `in_use`) | 80 | Unsent student replies (§4.2) — metadata only; bodies are in NVS `msgq` (§9.2) |
| `msg.unread[1]` (`ts`, `id[17]`, `from[17]`, `to[17]`, `flags`, `in_use`) | 60 | Newest down message acked `shown` but not yet `read` (§9.2) — metadata only; body in NVS |
| `msg.dedup_hits`, `msg.malformed_drops`, `msg.reply_failed` | 12 | Diagnostics for the `/status` heartbeat |
| `auth.up_lo` | 4 | Low 20 bits of `/up` counter (`n`), per-device replay window (§2.5) |
| `auth.down_n` | 4 | Highest accepted `n` for `/down` messages (§2.5) |
| `auth.down_bits` | 4 | 64-bit bitmap of recent `/down` counter values for the replay window (§2.5) |
| `ui_state` | 4 | UI flags and settings (e.g., last screen) |
| `lock` (`locked`, padding) | 8 | Device lock state (`DEVICE_PLAN.md` §5.8); `locked` flag, padding. A wrong passcode clears the entry; no attempt counter or backoff deadline is persisted. |
| `ring` (`id[17]`, `ts`, `silenced`, padding) | 24 | Last applied `cmd.ring` order (§3.2): re-acks a redelivered order without restarting the tune. *(the dedup ring keeps only digests and only thread entries, and the re-ack needs the real id.)* |
| **Total** | **≈ 476 of 1184** | ~708 B headroom |

`modes.c` remains the sole owner of the struct, its single `magic`/`crc32` pair and `rtc_save()`
(§11's "one transition funnel" discipline applies to RTC writes too). `msg.c` receives a typed
pointer to the nested `msg` sub-struct and calls back into `modes.c` to re-CRC. `modes_boot()` MUST
log `sizeof(pager_rtc_t)` at boot and MUST `_Static_assert(sizeof(pager_rtc_t) <= 1184)`.

### 9.4 Reply and unread bodies are full fidelity

§3.1 caps a body at **1024 UTF-8 bytes**.

**Reply bodies (§4.2; `DEVICE_PLAN.md` §5.6).** A composed reply can be up to 1024 UTF-8 bytes of arbitrary Unicode.
Instead of storing bodies in RTC (which has no headroom), replies are stored in NVS namespace `msgq`
with full fidelity. The composer MUST **refuse input past 1024 UTF-8 bytes** rather than truncate; a
truncated reply would be a silent correctness failure. The NVS write happens on submit; the entry is
erased once the reply is confirmed sent (the broker's PUBACK, §4.2).

**Unread down messages.** The newest unread down message is stored in NVS `msgq` in full (up to 1024
bytes). In normal operation the UI renders from the RAM copy; on reset, the device restores from NVS
with full fidelity, never truncated. (Older unread messages beyond the newest are lost to RAM; §9.6
says so explicitly.)

**`msgq` budget.** `msgq` can hold up to three bodies of 1024 bytes (two pending
replies and the newest unread), about 100 NVS entries, in the 24 kB main `nvs` partition. The sizing is not yet measured: the `nvsstats` console command prints `nvs_get_stats()` for the
`nvs` and `msghist` partitions. If `nvs` has fewer than **300 free entries** with a reply pending and
an unread page stored, the `msgq` bodies move into the `msghist` partition instead.

### 9.5 RAM and NVS store

**RAM-resident, ordinary `.bss`:**

| Field | Bytes | Purpose |
|---|---|---|
| `s_thread[32]` — `msg_t` header only: `ts`, `id[17]`, `from[17]`, `to[17]`, `sndr[17]`, `body_slot`, `body_len`, `dir`, `ack_state`, `flags`, `in_use`, `hist_seq` | ≈ 3.1 kB | Thread history, both directions. **32 entries** for richer history display; §5.3's 10-per-online-edge re-publish cap is about message *state*, not ring depth. *(The header does not carry the text.)* |
| Body pool: `32 × 1025` bytes, `heap_caps_calloc` once in `msg_init()` | 32 800 B **in PSRAM** | The text of the 32 thread entries, one slot per entry (`msg_t.body_slot`), read with `msg_body_copy()` under the lock. Without PSRAM: **4 internal slots**; the older rows show "(text not kept)". Never allocated after init. |
| Static scratch: `s_ingest_body[1025]` (modem event task), `s_tx_body[1025]` + `s_tx_buf[1280]` (main task), `s_body_scratch[1025]` (chat screen), record scratch `s_hist_rec[1140]` | ≈ 5.5 kB internal | Replace stack copies on the 8 KB modem event task and the UI task. `scr_chat.c` and `scr_home.c` keep headers only and fetch one body at a time. |
| `s_composer[1025]` + cursor/length/to | 1032 | In-progress reply text, UTF-8 with IME (§5.2, §9.4); `to` field to track recipient |
| `ui.c` frame buffers: new plane + shadow (old) plane, 16 B/row × 296 rows each | 9472 | SSD1680 differential partial refresh needs both planes |

Release build (`idf.py size`), with the receipt and PUBACK code included: static internal RAM (`.data` + `.bss`) is 269 859 B, against 295 931 B before the change (**−26.1 kB**; 76.0 kB free, from 49.9 kB), with 32.8 kB of PSRAM taken for the pool. The per-screen `msg_t` copies on the UI task's stack (≈ 12 kB in `scr_chat.c`) are gone too. RAM is not the scarce resource.

**NVS-resident, namespace `msgq` (survives reset and cold boot):**

| Field | Bytes | Purpose |
|---|---|---|
| Reply body (each entry) | ≤ 1024 + metadata | Unsent reply body, stored on submit, erased once confirmed sent (§9.4, §4.2) |
| Unread message body | ≤ 1024 + metadata | Newest unread down message, full fidelity (§9.4) |
| `msghist` partition record (separate 1 MiB NVS partition, §9.6) | ≤ 1140 | One per thread entry; length is a `u16` (`MSGHIST_REC_MAX` is 1140) |

### 9.6 What survives what

| Event | RTC struct | NVS (`msgq`, `book`, `lock`, `ident`) | `.bss` (thread, composer, frame buffers) | Modem TLS+MQTT session |
|---|---|---|---|---|
| Light-sleep wake (every 2 s / 5 s — everyday case, §8) | survives | survives | **survives** | survives |
| `esp_restart()`, watchdog reset, panic/crash | survives | **survives** | **lost** | survives (modem never power-gated, §6.4) |
| Brownout, EN reset, battery removal, first power-on | **lost** (CRC fails → cold boot) | **survives** | lost | lost |

Concretely, after a **crash or watchdog reset**: pending acks and pending replies are retried
normally, dedup still suppresses redeliveries, and the newest unread message is re-rendered from its NVS copy (§9.4). The thread is restored from the `msghist` partition (§9.5) for every record that passes its version and CRC check. If no record is restored, the thread starts empty and `msg.c` arms a history-lost flag; `ui.c` MUST then show an explicit "earlier messages lost (restart)" line. *Not implemented:* no screen reads the flag yet, so the line is not shown.

After a **cold boot** the RTC struct is invalid, so `session_id` is regenerated, which §5.3 turns
into a session change at the relay and therefore a re-publish of everything still `queued`/`sent`.
Dedup is empty at that point, so those messages render normally. Cold boot is the *better*-recovered
case of the two.

> **Not implemented: relay-side change.** Widening
> §5.3's re-publish selection from `state in (queued, sent)` to
> `state in (queued, sent, shown) AND age < 2 h` on a **session change only** would let the relay
> recover *all* unread messages after a cold boot, not just the ones that never reached `shown`, and
> would make `msg.unread[]` redundant rather than merely shallow. It costs nothing in the common
> case (dedup suppresses re-render when RTC survived; a session change only happens on cold boot).
> It changes relay code and §5.3's contract, so it is not implemented; see §12 item 7.

### 9.7 Standing rules

- Firmware MUST NOT assume the modem's MQTT session state is mirrored in RTC memory. On every wake
  it re-reads the modem's actual connection state and drains the URC the modem was holding (§8.0).
- **Do not shrink `seen_ids`** below 16 entries — see the duplicate-storm cost in §4.1 rule 7.
- Keeping this layout in RTC rather than moving all of it to RAM still buys the two things §8.3(b)
  needs: if the clean-session experiment (§12 item 4) passes and deep sleep returns, the durability
  half of the store already has the right shape and the change is a sleep-call swap, not a data-model
  rewrite.
---

## 10. CBOR keymap (normative)

Devices emit CBOR (§3) with this integer keymap. The relay accepts both JSON (text keys) and CBOR
(integer keys) on every inbound topic and answers in the encoding of its last `/status`.

**Envelope keys** (message, ack, location, /status, bootstrap):

| Key | Name | Type | Where |
|---|---|---|---|
| 0 | `v` | int | all envelopes (default 1) |
| 1 | `id` | tstr | all envelopes |
| 2 | `ts` | int | all envelopes (0 if no network time) |
| 3 | `from` | tstr | `/down` msg, ack, location answer |
| 4 | `body` | tstr | `/down` msg, `/up` msg, bootstrap ok (if present) |
| 5 | `ack` | tstr | all envelopes (`shown`, `read`, or `null`) |
| 6 | `kind` | tstr | `/down` (msg/loc_req/book/cfg/rcpt/cmd), `/up` (msg/contact_req), bootstrap ok; `/up` `grp_req`, and the §3.7 fetch response |
| 7 | `to` | tstr | `/up` content messages |
| 8 | `loc` | map | `/loc` envelope (§13.2) |
| 9 | `req` | tstr | `/loc` envelope (§13.2) |
| 10 | `cached` | bool | `/loc` envelope (§13.2) |
| 11 | `err` | tstr | `/loc` envelope when `loc` is null |
| 12 | `n` | uint | signed envelopes (replay counter) |
| 13 | `sig` | bstr(8) | signed envelopes (HMAC tag); **MUST be last** |
| 14 | `bv` | int | `/status` and `/down` `book` (including the nudge), §3.7 fetch response |
| 15 | `name` | tstr | `/up` `contact_req`, `/down` `book` contacts; `/up` `grp_req` (group name, §3.8) — same key, same bounds |
| 16 | `ph` | tstr | `/up` `contact_req` |
| 17 | `d` | tstr | `/down` `book` (default recipient) |
| 18 | `c` | array | `/down` `book` (contacts) |
| 19 | `p` | array | `/down` `book` (pending requests) |
| 20 | `more` | bool | `/down` `book` (reserved for chunking); §3.7 fetch response, `true` when `c[]` was truncated at 32 |
| 21 | `state` | tstr | `/status` (online/offline) |
| 22 | `mode` | tstr | `/status` (sleep/active) |
| 23 | `batt_mv` | int | `/status` (raw modem-rail millivolts, optional) |
| 24 | `rssi` | int | `/status` (signal strength in dBm) |
| 25 | `session` | tstr | `/status` (session id) |
| 26 | `fw` | tstr | `/status` (firmware version) |
| 27 | `loc_period_s` | int | `/status` (periodic location interval) |
| 28 | `loc_min_s` | int | `/status` (on-demand location rate limit) |
| 29 | `ok` | int | bootstrap `/up` |
| 30 | `pw` | tstr | bootstrap bundle (MQTT password) |
| 31 | `k` | bstr(32) | bootstrap bundle (device HMAC key) |
| 32 | `host` | tstr | bootstrap bundle (broker hostname) |
| 33 | `port` | int | bootstrap bundle (broker port) |
| 34 | `ca` | tstr | bootstrap bundle (CA PEM) — **legacy.** A relay MUST still decode this key if it appears (an old retained bundle, or a bundle from before a device's firmware/relay pair upgraded), but a current relay MUST NOT emit it: `ca_url`+`ca_sha` (40/41 below) replace it (`V02_DESIGN.md` §4.4). |
| 35 | `flags` | int | bootstrap bundle (device flags) |
| 36 | `label` | tstr | bootstrap bundle (device label) |
| 37 | `apn` | tstr | bootstrap bundle (carrier APN, optional) |
| 38 | `cfg` | map | `/down` `cfg` (device settings) |
| 39 | `tls` | tstr | `/status` (CA trust state — §5.1) |
| 40 | `ca_url` | tstr | bootstrap bundle (CA pointer URL — `V02_DESIGN.md` §4.4) |
| 41 | `ca_sha` | bstr(32) | bootstrap bundle (CA pointer SHA-256 — `V02_DESIGN.md` §4.4) |
| 42 | `ca_fp` | tstr(16) | `/status` (CA fingerprint — §5.1) |
| 43 | `loc_backoff_s` | int | `/status` (location backoff — §5.1, §13.3) |
| 44 | `peer` | tstr | `/up` `sms_log` (§3.6 — the other party's E.164 phone number) |
| 45 | `dir` | tstr | `/up` `sms_log` (§3.6 — `out`/`in`) |
| 46 | `st` | tstr | `/up` `sms_log` (§3.6 — `sent`/`failed`/`recv`/`blocked`); `/down` `rcpt` (§3.2 — `sent`/`failed`) |
| 47 | `sms_ts` | int | `/up` `sms_log` (§3.6 — when the SMS itself was sent/received) |
| 48 | `sms_lost` | int | `/status` (§3.6 — device SMS audit-drop counter) |
| 49 | `cell` | map | `/loc` envelope, optional (§13.2 — cell-tower location fallback) |
| 50 | `link` | int | `/status` (§9.5 — MQTT-session generation within a boot, optional) |
| 51 | `sndr` | tstr | `/down` `msg` in a group conversation (§3.1 — the author's alias when `from` names the group) |
| 52 | — | — | **retired**, do not reuse — was `/status` `xport` (`lte`/`wifi`), §5.1 |
| 53 | `rst` | uint, 0…255 | `/status` (crash diagnostics, §5.1 — `esp_reset_reason_t`, optional) |
| 54 | `stage` | uint, 0…255 | `/status` (crash diagnostics, §5.1 — main-loop stage index, optional) |
| 55 | `abn` | uint, 0…65535 | `/status` (crash diagnostics, §5.1 — abnormal-reset count since power-on, optional) |
| 56 | `m` | array of tstr, 1…8 | `/up` `grp_req` (§3.8 — requested member aliases) |
| 57 | `url` | tstr, ≤200 B | `/down` `book` nudge (§3.7 — the fetch endpoint) |
| 58 | `bpull` | uint, `1` | `/status` (§3.7/§5.1 — book-pull capability, optional) |
| 59 | `stallcmd` | tstr, ≤24 B | `/status` (crash diagnostics, §5.1 — previous boot's stalled-command breadcrumb, optional) |
| 60 | `why` | tstr, ≤5 B | `/loc` (location tracking, §13.2 — why an unsolicited report was sent, optional) |
| 61 | `loc_move_s` | uint, 0…86400 | `/status` (location tracking, §5.1 — GNSS-while-moving interval, optional) |
| 62 | `img` | tstr(16) | `/status` (OTA, §5.1 — running image id, short form, optional) |
| 63 | `ota` | uint, `1` | `/status` (OTA, §5.1 — `cfg.ota` capability gate, optional) |
| 64 | `ota_t` | tstr(16) | `/status` (OTA, §5.1 — job target image id, short form, optional) |
| 65 | `ota_st` | tstr | `/status` (OTA, §5.1 — job state, optional) |
| 66 | `ota_pct` | uint, 0…100 | `/status` (OTA, §5.1 — download progress, optional) |
| 67 | `ota_err` | tstr, ≤8 B | `/status` (OTA, §5.1 — failure or rejection code, optional) |
| 68 | `bs` | map | `/status` (battery stats, `docs/BATTERY_STATS_DESIGN.md`; optional, CBOR only, §3.3) |
| 69 | `gnss` | uint 0/1 | `/status` (GNSS disable, §5.1 — `cfg.loc` effective state, optional; `docs/GNSS_DISABLE_DESIGN.md`) |
| 70 | `car` | tstr, ≤24 B | `/status` (Soracom bearer, §5.1 — carrier preset label, optional, display only; `docs/SORACOM_DESIGN.md` §3.4) |
| 71 | `temp_dc` | int | `/status` (modem temperature, tenths of °C, −400…1250, optional) |
| 72 | `ast` | uint 0–2 | `/status` (font OTA, §5.1 — 0 no `assets_ota` row, 1 factory, 2 `assets_ota` active, optional) |
| 73 | `ast_id` | tstr, 16 hex | `/status` (font OTA, §5.1 — active `assets_ota` id, only when `ast`=2, optional) |
| 74 | `ref` | tstr, ≤16 B | `/down` `rcpt` (§3.2 — the `/up` wire id a delivery receipt is about) |
| 75 | `rsn` | tstr, ≤16 B | `/down` `rcpt` (§3.2 — why a delivery failed, only with `st:"failed"`) |
| 76 | `mb` | uint, 1…65535 | `/status` (long bodies, §5.1 — max body bytes; firmware of this generation sends `1024`; also the capability gate for `rcpt` and book type `fed`) |
| 77 | `mvc` | uint, `1` | `/status` (server move, §5.1 — `cfg.mv` capability gate, optional) |
| 78 | `mv` | map | `/status` (server move, §5.1 — the device's move record; optional, CBOR only, §3.3) |
| 79 | `brc` | uint, `1` | `/status` (bearer change, §5.1 — `cfg.br` capability gate, optional) |
| 80 | `br` | map | `/status` (bearer change, §5.1 — the device's `cfg.br` request; optional, CBOR only) |
| 81 | `num` | tstr, E.164 | §3.7 fetch response, and the full `/down` `book` when it fits (§3.7 — the owner's bridge SMS number, optional; display only) |
| 82 | `cmd` | map | `/down` `cmd` (§3.2 — the one-shot command, one member) |
| 83 | `cmdc` | uint, bitmask | `/status` (§5.1 — command capability bits, bit 0 `ring`; optional, CBOR only) |

*(`rst`, `stage` and `abn` take keys 53–55 because key 52 was already `xport` when they were added; key 52 is never reused.)*

**Sub-map keys:**

`loc` object (inside `/loc` envelope): `lat=0, lon=1, acc=2, fix_ts=3, src=4`.

`cell` object (inside `/loc` envelope, key 49 above, §13.2 — cell-tower location fallback):
`mcc=0` (tstr, 3 digits), `mnc=1` (tstr, 2 or 3 digits), `tac=2` (uint, 0…65535), `ci=3` (uint,
0…268435455), `rsrp=4` (int, dBm, optional). Unknown sub-keys are ignored, per §3.1's usual
forward-compatibility rule.

`c[]` contact object (inside `/down` `book`): `a=0` (alias), `n=1` (name), `t=2` (type web/sms/chat/grp/fed).
*(the §3.7 fetch response uses the same `c[]` sub-map, so the device keeps one
book parser.)*

`p[]` pending request object (inside `/down` `book`): `n=0` (name), `s=1` (status pend/no).

`cfg` object (inside `/down` `cfg`, key 38 above): `lock=0` (map, existing — see below), `ca=1`
(map, `V02_DESIGN.md` §4.4: `{url=0 tstr, sha=1 bstr(32)}`; `sha` absent on an un-pin push, `url=""`),
`sms=2` (array, §3.6: the device's whole SMS contact allow-list, `[{n=0 tstr, p=1 tstr}, …]`),
key `3` **retired**, do not reuse — was `wifi`, the Wi-Fi enable flag and credentials.

`lock` map (inside `/down` `cfg.lock`): `clear=0` (bool), `auto=1` (int minutes).

`ota=4` (map inside `/down` `cfg`, `docs/OTA_DESIGN.md` §5, §3.2): `img=0` (bstr(32)), `isz=1`
(uint), `url=2` (tstr, `https://`), `osz=3` (uint), `osha=4` (bstr(32)), `fmt=5` (uint, `0` full,
`1` delta), `base=6` (bstr(32), delta only), `psz=7` (uint, delta only), `cancel=8` (bool; a map
with `cancel` needs no other key), `fv=9` (uint 1…255, required in `cfg.ast`, ignored in `cfg.ota`). Unknown sub-keys are ignored. *(listed apart from the `cfg`
line above so that line's existing allocation reads unchanged.)*

`ast=6` (map inside `/down` `cfg`, `docs/ASSETS_OTA_DESIGN.md` §3): the same sub-keys as `ota=4`
including `fv=9`; `base`/`psz` are never sent.

`loc=5` (map inside `/down` `cfg`, `docs/GNSS_DISABLE_DESIGN.md`, §3.2): `gnss=0` (bool; absent
means no change). Unknown sub-keys are ignored. *(Listed apart, like `ota=4`; this is `cfg`'s own namespace, distinct from key 8 `loc` in
the `/loc` envelope.)*

`mv=7` (map inside `/down` `cfg`, `docs/MOVE_DESIGN.md` §12.1, §3.2): `id=0` (tstr), `host=1` (tstr,
1–127 B), `port=2` (uint), `ca=3` (map, the `ca` sub-map below: `{url=0, sha=1}`), `cancel=4` (bool),
`ok=5` (uint). Shapes: order `{0,1,2[,3]}`, cancel `{0,4}`, proof `{0,5}`; any other combination is
malformed. *(Listed apart, like `ota=4`.)*

`br=8` (map inside `/down` `cfg`, §3.2): `id=0` (tstr), `b=1` (tstr, `beam`), `ok=2` (bool). Shapes:
try `{0,1}`, proof `{0,2}`; any other combination is malformed. *(Listed apart, like `ota=4`.)*

`cmd` object (inside `/down` `cmd`, key 82 above, §3.2): `ring=0` (map). Unknown members are
ignored. *(its own namespace, distinct from `cfg`'s, so command keys start at 0.)*

`ring` map (inside `/down` `cmd.ring`): `s=0` (uint, 0…120; `0` stops). Unknown sub-keys are
ignored.

`br` map (inside `/status`, key 80 above, §5.1): `id=0` (tstr), `st=1` (tstr), `rsn=2` (tstr, ≤ 8 B).
Unknown sub-keys are ignored.

`mv` map (inside `/status`, key 78 above, §5.1): `id=0` (tstr), `st=1` (tstr), `rsn=2` (tstr, ≤ 8 B),
`at=3` (uint). Unknown sub-keys are ignored.

`bs` map (inside `/status`, key 68 above, §5.1): `sq=0, dt=1, sl=2, aw=3` (array of 6 uint)`,
ns=4, x1=5, rl=6, rf=7` (array of 3 uint)`, mvn=8, cn=9, md=10` (array of 3 uint)`, re=11`, `sa=12`, `sr=13`, `sp=14` (uint each, optional shake counters). Unknown
sub-keys are ignored.

`ca` map (inside `/down` `cfg.ca`, `V02_DESIGN.md` §4.4): `url=0` (tstr; `""` means un-pin), `sha=1`
(bstr(32), the CA PEM's SHA-256 — same digest as the bootstrap bundle's `ca_sha`; absent when
`url` is `""`).

`cfg.sms[]` item (§3.6): `n=0` (tstr, contact display name, ≤16 code points and ≤24 UTF-8
bytes — tighter than `book`/`contact_req`'s 48-byte name cap; see §3.6 for why), `p=1` (tstr,
E.164 phone number). Note this is its own small namespace, distinct from `c[]`'s `{a, n, t}` above,
even though both happen to use `n` for a display name.

**JSON note (§3, §14.3):** the CBOR sub-map keys above are integers; in JSON the same *names* are
used (`{"lock":{...}}`, `{"ca":{"url":...,"sha":...}}`), and, exactly like `sig`, a `bstr`-typed
field (`ca_sha`/`cfg.ca.sha`) is base64url text without padding in JSON, raw bytes in CBOR.
*(OTA: hex is what the relay emits and what every other image id in the system uses.)* The one
exception is `cfg.ota`'s `img`, `osha` and `base`: 64 lowercase hex characters in JSON, bstr(32)
in CBOR.

---

## 11. Future extension points (do not design now)

These are reservations only. Code MUST NOT implement, subscribe to, or emit any of them.

**Topic namespace**
| Reserved topic | Intended use | Notes |
|---|---|---|
| `pager/{id}/loc` | GNSS fixes, device → relay | **Spent — now a live topic, specified in §13.** |
| `pager/{id}/cfg` | relay → device config | **Remain reserved but unused.** Device settings arrive as `/down` `cfg` kind messages (§3.2) on the normal `/down` topic. A dedicated `/cfg` topic would require a second subscription and re-publish messages 4–24 times per day for data that changes a few times per month (§5.3 rationale; `DEVICE_PLAN.md` §4.3). |
| `pager/{id}/evt` | geofence enter/exit, motion, low-battery alerts | Separate from `/up` so the parent thread stays human messages only |

**Schema slots** — reserved field names, not to be reused for anything else:
`loc` (lat/lon/acc) — **spent, see §13**; `book` — **spent as a `/down` kind (§3.2)**;
along with `kind`, `to`, `req`, `cached`, `err`, `loc_period_s`, `loc_min_s`, `bv`, `n`, `sig`,
which are defined fields and not reservations — `prio` (priority / alert level), `exp` (message
TTL, would supersede §4's fixed 24 h `expired` sweep), `sched` (mode schedule id).

**Enum headroom** — `from` already allows `system`, which is where geofence and low-battery
notifications will render in the thread without a schema change; the rest of `from` is
an alias (§3.1), which is an enum removal rather than an addition, but `system` is preserved
verbatim precisely so this reservation still holds. `kind` is likewise a string enum with exactly
two defined values, so `/evt`-style kinds can be added to `/down` later under §3.4's
unknown-`kind`-is-dropped rule. `mode` is a string, not a boolean,
specifically so `school` / `travel` / `night` can be added later; every consumer MUST treat an
unknown `mode` value as `sleep` for display purposes rather than erroring.

**Mode state machine stub** — there are exactly two modes and three transitions: boot
→ sleep; sleep → active on incoming message or button; active → sleep after 10 min idle. Later
schedule- or geofence-driven switching enters at the same `set_mode()` edge, driven by `/cfg` and
`/evt`, so `modes.c` MUST funnel every transition through one function with a reason code rather
than setting the mode variable in-line. That is the only structural requirement today's code owes
the future.

---

## 12. Open questions

1. **Closed: modem wake line GPIO.** No decision needed.
  The question was whether the modem's ring-indicator / UART RX line is routed to an RTC-capable
  GPIO, and whether enabling deep-sleep wake needs a bodge wire. It does not: the modem UART is
  board-fixed inside the component at RX 14 / TX 48 / RTS 21 / CTS 47 / RESET 45
  (`src/WalterModem.cpp:82,87,92,97,102`), GPIO14 and GPIO21 are both RTC-capable on the ESP32-S3,
  and nothing collides with `pins.h`. **No GPIO change is requested and none is needed.**
  What replaced it is a library question, settled by the experiment in item 4 below. See §8.0: the library discards
  incoming-message state across an ESP32 restart, so deep sleep loses messages regardless of how we
  wake. The documented consequence is §8.4's estimate: **≈4.0–4.5 mA / 95–107 mAh/day, several
  times worse than the 0.6–1.2 mA a modem-wake design would give**, i.e. ~14–16 days of idle life
  instead of ~50–100.

2. **`NEEDS HUMAN DECISION` — broker free-tier limits.** This contract needs,
  per device: QoS 1 both directions, a retained `/status`, an LWT, `cleanSession=false` with a
  persistent session that outlives a coverage gap, and the §6.2 keepalive (480 s, 1200 s on Soracom). If the chosen free tier
  caps session expiry below a useful window, caps keepalive below those values, or limits
  credentials/connections such that a second device needs a paid plan, that is a paid-service
  decision. There is a wrinkle: two of those five properties (LWT, clean session) may be
  unreachable from the device side regardless of what the broker allows — see item 3.

3. **`NEEDS HUMAN DECISION` — LWT and clean session are not settable from `walter-modem` v1.5.0.**
  §5.2's LWT contract and §6.1's `cleanSession=false` both assumed an API the library does not
  expose (`mqttConfig()` stops after the TLS profile id; `mqttConnect()` has no session flag; a grep
  of `src/` for `will`/`lastwill`/`clean_session` returns nothing). The options, cheapest first:
  **(a)** send a raw `AT+SQNSMQTTCFG` with the will parameters via the public `sendCmd()` before
  connecting — free if the Sequans AT manual supports it, needs the manual to confirm;
  **(b)** upgrade the component if a future release exposes them; **(c)** drop the LWT and have the
  relay infer offline from keepalive expiry, which costs up to 720 s (1.5 × the 480 s keepalive), or 1800 s on Soracom (1.5 × 1200 s), of staleness in the parent UI;
  **(d)** patch the managed component, which this project's dependency rule argues against.
  Someone should pick between (a)-(c). Default if nobody picks: (a) attempted, (c) as the
  fallback, and §5.2 is then advisory rather than binding.

4. **Not a decision, but the highest-value experiment in this document.** Settle whether the modem's
  MQTT session is persistent across an ESP32 restart (§6.1 clean session). If it is, §8.3 (b)
  becomes implementable and idle battery life goes from ~14–16 days back to roughly 80–120 days.
  ~20 minutes on hardware. Nobody should redesign anything for it until it has been run.

5. **Device provisioning is owned by `DEVICE_PLAN.md` §3 (phase 0/1/2b/3).** One-time setup
  over the SIM using a typed code and a token-encrypted bootstrap bundle (§3.2 of this plan). The
  device-side mechanism is `tlsWriteCredential()` into modem NVRAM certificate slot ≥ 11; device
  identity, MQTT password, and HMAC key are written to NVS namespace `ident` once per setup; the
  relay stores the per-device HMAC key in server-only `deviceSecrets` collection. Flash encryption
  is **deliberately off** (no NVS encryption; revoke + new setup code is the threat response for a
  stolen device).

6. **Battery voltage: no dedicated sense pin; the modem's `AT+SQNVMON` reading is used.**
  §5.1's `/status` schema requires `batt_mv`, and `firmware/README.md`'s hardware table does not
  list an ADC-capable GPIO wired to the battery for that purpose — option (a), a dedicated sense pin
  + resistor divider, would need a GPIO change and a human decision, and is **not** pursued.

  Instead: `walter-modem` v1.5.0 exposes `configVoltageMonitor()` / `getVoltage()`, mapping to the
  Sequans-specific `AT+SQNVMON` command, which reports the GM02SP modem's own supply-rail voltage
  in **millivolts** (bench reading on USB: `+SQNVMON: 1,30,30,5203`; the threshold argument is
  in tenths of a volt, but the reading is not — the Sequans and Walter docs wrongly say tenths for both). Whether that rail tracks the *battery* rather than a fixed regulated rail was
  checked against Walter's public hardware schematics
  (`https://github.com/QuickSpot/walter-hardware`), not just guessed:
  - the GM02SP's power pins sit on a net explicitly named `VBAT`, distinct from Walter's own
  `+3V3`/`+1V8` regulated rails, and that net is not sourced anywhere inside Walter's onboard
  Power Management block (which only produces `+3V3`/`+1V8`);
  - Walter's onboard regulator (`TPS6208833`) is a **buck-boost**, which only makes sense if `VIN`
  is expected to sometimes sit *below* 3.3V — i.e. a single LiPo cell directly, not
  only a fixed 5V USB input;
  - DPTechnics' own official reference battery design in the same repo (`walter-feels`) wires its
  battery charger IC's `VBAT` output — the real, live cell voltage — **directly into Walter's
  `VIN` pin**, with no additional regulation in between.

  Taken together this is strong (not certain — Walter's own internal PCB routing from `VIN` to the
  GM02SP's `VBAT` pins is not published, only inferred by elimination) evidence that `getVoltage()`
  tracks real battery voltage on a battery-powered Walter build, not a fixed 3.3V rail. `net.cpp`
  now calls it and reports the result as `batt_mv` (raw and unclamped, no 2000–5000 range or placeholder; omitted when there is no reading yet; the modem temperature rides alongside as `temp_dc`); §12's unverified-assumptions table below
  carries the one open item this rests on. **Not verified, cheap to confirm**: on first hardware
  bring-up, compare `getVoltage()`'s reported value against a multimeter reading of the actual
  battery — 5 minutes, no code change either way.

7. **`NEEDS HUMAN DECISION` — should the relay re-publish `shown`-but-unread messages on a session
  change?** See §9.6's note. Today a down message that reached `shown` and then died in a
  crash is unrecoverable: §5.3 only re-publishes `queued`/`sent`, and the device only keeps the
  **newest** unread message in RTC memory (`msg.unread[1]`, 208 B — a second slot does not fit in
  the 1184 B §9.1 measures). Widening §5.3's selection to
  `state in (queued, sent, shown) AND age < 2 h`, **on a session change only**, closes the gap for
  free: dedup suppresses re-render whenever RTC survived, and a session change only happens on a
  cold boot, when dedup is empty anyway. It is a relay change plus a §5.3 edit, and it has not been
  made. If nobody picks this up, the documented behaviour stands: **a
  crash can lose all but the most recent unread message.**

8. **Not verified, and it must be measured before the first periodic interval is chosen — GNSS
  power (§13 deliberately leaves the interval to the device, so this measurement is
  the thing that actually sets it).** §13 gives the device a periodic fix and an on-demand fix, and
  §7.3 shows the *data* cost is small (0.29 kB per fix). **The real cost is energy, and it is not
  estimated anywhere in this document.** A cold GNSS fix on the GM02SP can run for tens of seconds
  at tens of mA; at §8.4's sleep-mode budget of 95–107 mAh/day, even one 30 s fix at 30 mA is
  0.25 mAh, so a 15-minute interval would be ≈ 24 mAh/day — **roughly a 25 % increase in idle
  drain, taking ~14–16 days of idle life to ~11–13**. That arithmetic uses two made-up numbers and
  is offered only to show the term is not negligible. **Nobody should pick `loc_period_s` until
  fix time and fix current have been measured on hardware** (assisted vs cold, indoors vs
  outdoors, and how much of it warm-start assistance data removes); the interval should then be
  derived from that measurement and the battery budget, not assumed. Cheapest experiment: the same
  current trace §8.4 already needs, with a GNSS fix triggered inside the window; record fix time,
  mean current and the resulting mAh per fix in `firmware/README.md` and bring the number back
  here. This is **why** the interval is device-side and not a server setting (§5.1): the server
  cannot see the cost it would be spending.

9. **Group chat is specified: `sndr` in §3.1/§3.3/§10. One rule this
  document owes it:** a group's alias and a user's alias live in **one flat namespace**, because
  `to` and `from` cannot say which kind of thing an alias names. The relay MUST allocate a group
  alias in the same uniqueness store as a user alias (`aliases/{alias}`), MUST NOT issue a user
  alias that collides with a group's, and MUST keep `system` reserved against both (§3.1). A `to`
  naming a group the sender is not a member of takes §4.2's unknown-recipient drop path, exactly as
  a `to` naming an unknown user does. *(the namespace claim is the only part of group chat the
  device can observe beyond `sndr`, and without it a device's reply could silently address a
  different conversation than the one it is reading; the rest lives in
  `docs/GROUP_CHAT_DESIGN.md`.)*

> **Component version matters.** An earlier reading of the TLS provisioning path called `tlsWriteCredential()` private; that was against walter-modem v1.2.0. In v1.5.0 it is public (`src/WalterModem.h:4147`) and the vendor's `examples/mqtts` uses it. Pin the component version in the firmware's `idf_component.yml` and re-read the source after any upgrade.

### Unverified assumptions tracked in this document

| § | Assumption | Status | Cheapest experiment |
|---|---|---|---|
| 6.1 | `walter-modem` MQTT is 3.1.1, not 5 | **Yes**: 3.1.1; no version/property API exists | — |
| 6.1 | `walter-modem` exposes TLS session resumption | **No.** Costs the ~40 % saving on the pessimistic data budget (§7.3) | — |
| 6.1 | A CA can be provisioned from application code | **Yes**, `tlsWriteCredential()` is public in v1.5.0; cert slot ≥ 11, TLS profile ≥ 2 | — |
| 6.1 | The modem's MQTT session is `cleanSession=false` | **Not verified; load-bearing.** Not settable, so it is whatever the Sequans defaults to — and `mqttConnect()` clearing the subscription table hints at "clean" | §12 item 4, ~20 min on hardware |
| 6.1 | An LWT can be registered | **Not verified**; no typed API | Raw `AT+SQNSMQTTCFG` with will parameters via `sendCmd()`; check the Sequans AT manual first, 30 min, no hardware |
| 6.2 | Modem issues PINGREQ autonomously | **Yes, measured**: at the keepalive (60–1200 s seen); the ESP32 keepalive wake stays deleted | — |
| 6.2 | The per-carrier keepalive (480 / 1200 s) is not silently clamped by modem or broker | **Partly**: EMQX granted 480 s; mosquitto took 60–1200 s as sent. Not verified for 1200 s through Beam to EMQX | Read the granted value from EMQX's connection view on a Soracom pager |
| 6.2 | Carrier NAT tolerates the idle TCP flow | **AT&T: no beyond 240 s** (survives 240, silently dead by 360; the 10–13 min deaths were this cut). **Soracom direct: ≥1800 s**. Beam and T-Mobile not tested | Probe at the keepalive in question against the capture broker |
| 3.2 | The modem can drop one MQTT session and open another to a different host with a different login and TLS profile within one power cycle (`cfg.mv` trial) | **Not verified**; `docs/MOVE_FIRMWARE_DESIGN.md` keeps a trial-by-restart fallback | Bench spike S1 in that document |
| 6.1 | Beam passes the upstream broker's CONNACK refusal through to the pager, and keeps (rather than cuts) its upstream session when a SIM changes group | **Not verified**; the move's login alternation assumes a refusal is visible and that a group switch is seen at the pager's next reconnect | Refuse a login on the target broker through Beam; move a connected SIM between groups and watch both brokers |
| 6.1 | The modem completes TLS 1.2 with nginx `stream` and an RSA-2048 certificate from a private CA (a home target's 8883) | **Not verified** on a modem; only `tools/pager_client.py` | One connect from a pager to a home stack |
| 6.3 | eDRX API takes seconds vs. the raw 3GPP nibble | **Yes**: raw 4-bit binary nibble strings, spliced verbatim into `AT+SQNEDRX` | — |
| 6.3 | The granted eDRX/PTW values are readable | **Yes**, `setNetworkEventHandler()` → `WALTER_MODEM_NETWORK_EVENT_EDRX_RECEIVED` → `data.edrx.nwProvidedEdrx` | — |
| 6.3 | Carrier grants the requested 20.48 s / 2.56 s | Not verified; §6.5 breaks if it grants 40.96 s | Assert on `nwProvidedEdrx` at attach — free, first bring-up |
| 8 | Modem URC can wake the ESP32 from deep sleep with the message still retrievable | **No**, not via the public API. §8.0. This is the correction that drives §8.4 | — |
| 8.3 | Sequans queues URCs rather than dropping them when CTS is deasserted | **Not verified; the whole sleep design rests on it** | Awake ESP32, drive RTS high manually, send a message, wait 30 s, drop RTS, see whether the URC arrives |
| 8.4 | All current figures except the two vendor ones | Not verified | Current-trace measurement; record in `firmware/README.md` |
| 6.5 | SSD1680 partial refresh completes in <1.5 s at room temperature | **Not verified** — §6.5 breaks if it does not; only 2.7 s of slack at `T`=5 s | Toggle a GPIO around `ui_refresh()`, scope the pulse width; also log `esp_timer` deltas around the BUSY wait |
| 9.4 | The M5Stack CardKB emits one ASCII byte per keypress (no multi-byte sequences) | **Not verified; load-bearing for §9.4** — if it can emit >0x7F, a 160-byte RTC reply slot is no longer 160 characters | Poll 0x5F over I2C, dump every non-zero byte for a full pass over the keyboard incl. Fn/sym combos; 15 min on hardware |
| 8.4 | ESP32 draws ~40 mA awake for 200 ms per wake-and-drain cycle | The 200 ms is measured as sufficient (50 ms loses pages, 150 ms works); the current is not verified, and the overhead term (1.60 mA of 4.0–4.5 mA) rests on it | Toggle a GPIO around the awake window and read the duty cycle on a scope; a current trace gives both numbers at once |
| 12.6 | `getVoltage()`/`AT+SQNVMON` reports real battery voltage, not a fixed regulated rail | **Not verified; cheap to confirm** — inferred from Walter's public schematics (§12 item 6), not from Walter's own unpublished internal routing | Compare `getVoltage()`'s reported `batt_mv` against a multimeter reading of the actual battery on first hardware bring-up; 5 min, no code change either way |
| 13 | Energy per GNSS fix (time-to-fix and mean current) — **no figure exists**, and §13's periodic interval cannot be chosen without one | **Not verified (§12 item 8); load-bearing for the battery budget** | Trigger a fix inside §8.4's current trace; log time-to-fix cold and warm, mean current, mAh per fix |
| 13 | `walter-modem` v1.5.0 exposes a usable GNSS fix API with a bounded timeout and assistance data | **Not verified**; assumed by §13, not yet read against the component source | Grep `src/` for the GNSS/GPS API and read it, as was done for MQTT; 30 min, no hardware |

---

## 13. Location

Spends the `pager/{id}/loc` topic and the `loc` schema slot that §11 reserved.
Everything in this section is additive: a device that never publishes `/loc` and never parses
`kind` (§3.2) is still conformant, it simply has no location feature.

*(location is a separate topic rather than a field on `/up`, because a fix is not a
thread entry: it has a different lifetime, a different QoS, a different retention class and a
different read permission from a human message, and folding it into `/up` would put all four of
those decisions inside one parser.)*

### 13.1 Topic

`pager/{device_id}/loc`, **device → relay**, retained **false**.
QoS **1** when `req` is non-null, QoS **0** otherwise (§2's table carries the reason).
Broker ACL: the device credential may **publish** this topic and nothing more; it MUST NOT be
subscribable by the device. The relay receives it the same way it receives `/up` and `/status` —
a broker rule forwards it to the relay's authenticated HTTPS endpoint (§2).

### 13.2 Payload

```json
{"v":1,"id":"l_3c9a11f0","ts":1757700000,"loc":{"lat":37.774929,"lon":-122.419416,"acc":14,"fix_ts":1757699991,"src":"gnss"},"req":"m_7f3a2b10","cached":false}
```

| Field | Type | Required | Meaning |
|---|---|---|---|
| `v` | int | no (default `1`) | Schema version, as §3.1 |
| `id` | string | **yes** | `l_` + 8 hex per §1's id rules; the dedup key for this envelope |
| `ts` | int | **yes** | When the envelope was published; §3.5's clock rule applies |
| `loc` | object \| null | **yes** | `null` **only** when `err` is set and no fix was obtainable |
| `loc.lat`, `loc.lon` | number, 6 decimal places | **yes** | WGS-84 degrees. 6 dp ≈ 0.11 m, far below any achievable accuracy, and it bounds the field length |
| `loc.acc` | int, metres | no | Horizontal accuracy estimate. Absent = unknown, **not** zero |
| `loc.fix_ts` | int, epoch s | **yes** | When the fix was *taken*. Differs from `ts` whenever `cached` is true; this is the field a UI ages, not `ts` |
| `loc.src` | `gnss` \| `cell` | no (default `gnss`) | How the position was obtained |
| `req` | string \| null | **yes** | The `id` of the `loc_req` (§3.2) this answers; `null` = an unsolicited periodic fix |
| `cached` | bool | no (default `false`) | True when the device's rate limit (§13.3) answered from the last fix instead of powering GNSS |
| `err` | `no_fix` \| `disabled` | only when `loc` is `null` | `no_fix` = the fix attempt timed out; `disabled` = location is off on the device (`loc_period_s` 0 and the user has disabled on-demand fixes). *(`no_fix` means "this envelope carries no GNSS position" for any cause — timeout, refusal, low confidence, no attempt made; with `req:null` and `cell` it is a cell-only report. No new value, so relays that predate it still accept it.)* |
| `cell` | object, optional | no | The device's serving cell (§13.2's own sub-table below). Absent = today's behaviour exactly. |
| `why` | `still` \| `cell` \| `move` \| `gnss` \| `stop`, optional | no | *(location tracking, §13.3 item 9)* Why an unsolicited (`req:null`) `/loc` was sent: `still` = hourly report while stationary, `cell` = new serving cell, `move` = refresh while moving, `gnss` = result of a scheduled GNSS attempt, `stop` = motion ended. Absent on answers to a `loc_req` and from older firmware. Display and storage only; an unknown value is stored as absent, never a reason to drop the envelope. *(carried per report rather than in `/status` so the mode costs no extra publish.)* |

**`cell` (cell-tower location fallback).** GNSS and LTE cannot run at once on this modem, and a
school pager is indoors most of the day, so a GNSS attempt usually ends in `no_fix`. The pager
always knows its serving cell; it cannot turn that into coordinates, but the relay can (a
pluggable third-party lookup, `relay/app/cellgeo.py`). The device sends `cell` whenever it answers
without a GNSS fix (`loc:null, err:"no_fix", cell:{...}`); it MAY also send it alongside a real
GNSS fix, in which case the GNSS fix wins and the cell is only recorded (on
`devices/{d}.status.lastCell`, for diagnosis). **`loc.src:"cell"` fixes are produced by the relay,
never by the pager** — the pager's own `loc.src` is always `gnss` or absent; a `cell` sub-map on
the wire is raw cell identity, not a position.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `cell.mcc` | string, 3 digits | **yes** | Mobile Country Code. A string (not an int) so a leading zero survives. |
| `cell.mnc` | string, 2 or 3 digits | **yes** | Mobile Network Code. Same leading-zero reason as `mcc`. |
| `cell.tac` | uint, 0…65535 | **yes** | Tracking Area Code. |
| `cell.ci` | uint, 0…268435455 (2²⁸-1) | **yes** | E-UTRAN Cell Identity (28 bits). |
| `cell.rsrp` | int, dBm, -156…-30 | no | Reference Signal Received Power, if known. |

A malformed `cell` (an out-of-range value, a missing required sub-field, a non-object) is treated
as **absent**, not as a reason to drop the whole `/loc` envelope — the pager's actual fix/no_fix
answer is still good and must still be processed. Unknown `cell` sub-keys are ignored, per §3.1's
usual forward-compatibility rule. Relay-side: a resolved cell position is stored exactly like a
fix (`src:"cell"`, the provider's own accuracy radius, `fixTs` = the envelope's `ts` or the relay's
receive time if `ts` is 0) and fulfils the `loc_req` it answers, same as a real fix would; an
unresolved cell behaves exactly like a plain `no_fix` answer, except the raw cell identity and
timestamp are still recorded on `devices/{d}.status.lastCell` so the web app can show "last known
cell" even with no position. See `docs/SERVER_PLAN.md` §5.6/§3 for the relay-side cache and data
model, and `relay/app/cellgeo.py` for the pluggable provider (`google` / `opencellid` /
`none` — the default, which makes no third-party call at all).

The example is ~160 bytes; the worst case is ≤ ~200 bytes without `cell`, and ≤ ~260 bytes with a
maximal `cell` sub-map (≤ ~270 with `why`; a signed CBOR cell-only report measures 85 B) — §3.3's envelope limit applies unchanged and is nowhere near binding
either way. A `/loc` payload that violates any rule above is malformed
and is handled per §3.4 — logged and dropped, never crashing the ingest path.

Relay-side: dedup on `id` exactly as §4.2 dedups an up message, in the same transaction that
stores the fix. A periodic fix is **not** a thread entry; it updates the device's last-known
position. A fix answering a `req` additionally resolves that request (§13.4).

### 13.3 Device-side rate limit — **normative**

*(written normatively here, not left to the implementation, so that firmware, the
Python test client and the relay's mirrored limit agree on one set of numbers. A limit that the
device and the server disagree about is a limit that produces phantom `expired` requests.)*

1. A `loc_req` arriving **less than `loc_min_s`** (default **120 s**) after the last fix *attempt*
  is answered **immediately** from the last fix, with `cached:true`, **without powering GNSS**.
  The window runs from the last *attempt*, not the last success, so a device in a basement cannot
  be made to retry continuously by a user pressing a button. **Growing backoff alternative (`V02_DESIGN.md`
  §5):** a device may replace this fixed `loc_min_s` window with a **growing backoff** instead —
  5 minutes after the first failed attempt, doubling on every further failure, capped at 12 hours,
  and reset to zero by a successful fix. This is *stricter* than the fixed `loc_min_s` window (it
  only ever waits as long or longer), so it remains conformant with the rule above; a device
  choosing it reports the seconds until its next allowed attempt in `/status`'s `loc_backoff_s`
  (§5.1) so the relay and web app do not show a phantom "expired" while the device is deliberately
  quiet. `loc_min_s` keeps its old meaning (the floor a fixed-window device enforces, or the
  backoff-scheme device's minimum step) either way.
2. Otherwise the device attempts a fix, **bounded by 60 s**, and then answers: the fix if it got
  one, otherwise `loc:null, err:"no_fix"`. The device always answers a `loc_req` it accepted;
  silence is reserved for firmware that does not implement `kind` at all (§3.2).
3. **At most one fix attempt is in flight.** A second `loc_req` arriving during an attempt does not
  start another one; it is answered by the same result, as a separate `/loc` publish with its own
  `req`.
4. `loc_min_s` and the periodic interval `loc_period_s` are reported in `/status` (§5.1) for
  display. They are the **device's** choices — see §12 item 8 for why. `loc_backoff_s` (§5.1) is reported the same way, for a device using item 1's growing-backoff amendment.

**The relay mirrors this limit; it does not merely trust it.**

5. At most **one in-flight `loc_req` per device**. A second requester inside the window **attaches
  to the existing request** rather than creating another: both requesters are answered by the one
  `/loc` that comes back. This is a transaction on a single per-device record, not a query, so two
  simultaneous requests cannot both win.
6. A request arriving **within 60 s of a fulfilled one** is answered from the stored fix with
  `cached:true`, without any wire traffic to the device at all.
7. Consequently one `/down` `loc_req` is published per device per 60 s at most, however many
  people ask. A location request is a privileged, rate-limited operation on someone else's
  battery: **who may make one is a server-side allow-list decision** — the same mechanism §4.2
  applies to messages, carrying a separate "may locate" right — enforced in the relay *and* in the
  store's own access rules, and never on the device. The device answers whatever it is asked;
  it is not the gate. *(A device's owner may always locate and read their own device, no "may locate" right needed; admins get no bypass. Server-side only, nothing on the wire changes.)*
8. `cell` rides on the same rate-limited answer — it costs the pager nothing extra to attach (the
  serving cell is already known from the modem's registration state, no separate radio activity),
  so it does not get its own rate limit or its own `loc_req`/`/locate` path; it is only ever a
  sub-field of an ordinary `/loc` answer (§13.2).
9. *(location tracking — `docs/LOCATION_TRACKING_DESIGN.md`)* A device MAY publish
  unsolicited `/loc` (`req:null`, QoS 0, `why` set) at most once per 120 s whatever its `why`; a
  report that falls due sooner waits for the 120 s mark. While its session is usable and tracking
  is on it SHOULD publish one at least every `loc_period_s`. QoS 0 reports are not retried, so the
  relay MUST NOT infer anything (offline, stale, lost) from a missing one. A scheduled GNSS attempt
  obeys items 1–3 like a requested one: it counts as an attempt for the backoff, and a `loc_req`
  arriving during it shares its result (answered on QoS 1 with its own `req`; the unsolicited
  `why:"gnss"` report is sent only when no request shared it). An assistance refresh before an
  attempt counts inside item 2's 60 s. The relay's item 6 never answers from an unsolicited
  `src:"cell"` fix (`req:null`): such a request goes to the device, which may still use GNSS.
  *(unsolicited reports are the device's choice, like `loc_period_s`; the 120 s floor bounds relay
  writes and provider lookups, and excluding cell reports from item 6 keeps a coarse hourly point
  from suppressing the GNSS attempt a person asked for.)*

### 13.4 Request lifecycle

`queued → sent → fulfilled | expired`, defined in §3.2 and repeated here for the whole picture:

| State | Entered when |
|---|---|
| `queued` | the relay stored the `loc_req` |
| `sent` | the broker accepted the QoS 1 `/down` publish (§4's `sent`, same meaning) |
| `fulfilled` | a `/loc` arrived whose `req` equals this request's `id` |
| `expired` | 15 minutes after creation with no matching `/loc` — **derived at read time**, like §4's `expired`; no timer, and nothing depends on a process being alive to run one |

A `loc_req` is never re-published on an online edge (§5.3), and it is never `shown`/`read`-acked
(§3.2), so `fulfilled` and `expired` are the only terminal states. Delivery state remains
monotonic: `fulfilled` and `expired` are terminal and a late `/loc` for an already-`expired`
request is logged and dropped, exactly as §4.1 rule 1 drops a redundant ack.

### 13.5 What the device may publish unsolicited

A periodic fix (`req:null`) is published every `loc_period_s` when that value is non-zero, at
QoS 0, and is the device's decision alone. §7.3 budgets it and flags the interval below which a
bad-coverage day breaks the project's 10 MB bar. `loc_period_s` = 0 disables periodic location
entirely and is a valid, fully conformant configuration; on-demand `loc_req` still works.

A device that tags its reports with `why` (§13.2) follows
§13.3 item 9 instead of a fixed period: `loc_period_s` is the maximum gap between reports while
connected, reports are mostly cell-only (`loc:null, err:"no_fix", cell`) and GNSS runs only while
moving, every `loc_move_s`. The relay stores a resolved cell report as a `src:"cell"` fix with
`reqId:null`. *(cell reports ride existing uplinks for ≈0.02 mAh each, where a periodic GNSS fix
indoors would cost 10× that and usually fail — `docs/LOCATION_TRACKING_DESIGN.md` §6.)*

---

## 14. Device authentication

Every `/up`, `/status`, and `/loc` from a device configured with `authMode: "hmac"` MUST carry `n`
(replay counter) and `sig` (HMAC-SHA256 tag, truncated to 64 bits). The relay verifies the
signature and the replay window before parsing and storing the message.

### 14.1 Key material

- **`K_dev`:** 32 random bytes, generated by the relay when the device is created (phase 2b) and
  returned exactly once to the device in the encrypted provisioning bundle (§3.2). Stored server-side
  in the server-only Firestore collection `deviceSecrets/{deviceId}`, never in `devices/{d}` which
  the owner's browser can read.
- **One key per device, used in both directions.** The topic is part of the MAC input (§14.3), which
  separates directions and topics; no derived per-direction keys are needed.
- **MQTT password is separate.** Rotating one does not require rotating the other. Each secret is
  provisioned via the same one-time setup code but is managed independently at the broker and relay.
- **Rotation is a new setup code** (§3.5 of `DEVICE_PLAN.md`): the person types it on the device
  and the bootstrap fetch replaces the key. Silent over-the-air key rotation is not implemented.
- **A server move derives a new key and broker password** (§14.8) *(the new server's login must be
  created without the password ever crossing the wire, and the store keeps only its hash)*. The
  device switches to them only when the move commits; nothing secret is transported.

### 14.2 Per-device, per-direction counter (`n`)

`n = (epoch << 20) | lo`. **`epoch` is 32 bits (`V02_DESIGN.md` §3), `lo` is 20 bits, so `n` is a 52-bit unsigned integer** (exact in JSON and in a Firestore int64;
§3.1's range is `0…2⁵³-1`, one bit of headroom above the tightest packing). It is strictly
increasing per publisher and is verified with a sliding window to absorb the jump when the epoch
increments. CBOR encodes `n` at minimal length, so nothing on the wire grows until the epoch passes
4095 — the same point at which the old 12-bit epoch would have wrapped and died. *(Why: TLS covers
only pager↔broker, and only when the server is authenticated, which `V02_DESIGN.md` §4 makes optional with a
deliberate fallback to no validation on a trust break — so TLS cannot be the sole replay defence;
the counter is what stops a third-party broker, or an on-path attacker during that fallback,
replaying an old signed `/down`. A 12-bit epoch would be exhausted after 4096 cold boots, a realistic lifetime for a device with a flaky battery; a 32-bit epoch is effectively unbounded.)*

**Device side, `/up`, `/status`, `/loc`:**
- `lo` (low 20 bits) lives in RTC memory (§9.3 `auth.up_lo`) and increments per publish (free).
- `epoch` (32 bits) lives in NVS and increments only on cold boot or when `lo`
  wraps. `n` itself is `uint64_t` end to end on the up path (signing, CBOR writer); only the NVS
  `epoch` field and the wire encoding are width-dependent. 20 bits of `lo` = 1 M envelopes per epoch.
  The relay's window (below) absorbs the jump at each cold boot regardless of epoch width.
- **Migration:** a device upgrading from the 12-bit epoch reads its old NVS value once (a
  distinct, narrower key), then keeps the epoch going forward in a new, wider key — the two never
  share storage, so a half-migrated value can never be misread as either width.

**Device side, `/down`:**
- Device maintains `down_n` (highest accepted `n`) and a 64-bit bitmap of the 64 values below it in
  RTC (§9.3). This path may stay `uint32_t` internally (the relay's own `downN` counts by one from
  zero and has no epoch/lo split to begin with — see below), but MUST *parse* a `uint64_t` `n`
  without rejecting it, since the relay signs with the same widened field. A `/down` failing
  signature or window verification is treated as malformed (§3.4): count the error, log it, do
  **not** render, **do not ack**. The relay then sees the message stay `sent`.

**Relay side, per device (in `deviceSecrets/{d}`):**
- `upN` (highest accepted `n` for device-originated messages), `upBits` (64-bit bitmap of values
  below it). Both are plain integers with no epoch/lo split of their own — the split is a
  device-side NVS/RTC storage detail (how a device budgets its own limited non-volatile bits), not
  a wire or server-side concept; the relay only ever compares whole `n` values. Firestore stores
  `upN` as an int64, which holds every value up to `2⁵³-1` exactly, same as JSON.
- Accept an inbound `n` if `n > upN` (shift the window) or `upN − 64 < n ≤ upN` and its bit is clear;
  otherwise drop as a replay and log a security event. This arithmetic does not depend on the width of `n`: a larger `n` changes only which absolute values appear, never the comparison.
- The update is part of the same Firestore transaction that deduplicates by message `id`, so this adds
  no round trip.
- `downN` (§14.5, the relay's own per-device `/down` counter) is unaffected by any of the above: it
  counts by one from zero and is nowhere near either bound in practice, so it stays a plain
  incrementing integer with no epoch/lo split — the wide form is for the *device's* counter, which has to survive thousands of cold boots, not the relay's.

**Across a server move** (§3.2 `cfg.mv`, §14.8) *(the two servers never exchange counters, so
the rules must hold with no coordination)*:
- **Up:** the device keeps one up counter for both keys; it only ever rises, across trials, reverts
  and reboots (the epoch lives in NVS, not in the identity). The target may start its window for
  `k'` anywhere at or below the source's value at the export; the first envelope it sees is a
  forward jump. An envelope signed under `k` never verifies under `k'`, so nothing recorded on the
  source can be replayed to the target.
- **Down:** each key has its own window on the device. The source keeps signing under `k`,
  continuing its own `downN`. The target signs only under `k'`, starting at any `downN` ≥ 1: the
  device resets its down window to 0 when it switches to `k'` for a trial, and restores the `k`
  window if it reverts.

**Not implemented:** a signed resync handshake for the case where a device's NVS (and therefore its
whole identity, not just this counter) is lost outright — with a 32-bit epoch this is needed only if NVS itself is gone, at which point re-provisioning is required anyway (`DEVICE_PLAN.md`
§2.5).

### 14.3 Signature (`sig`)

**What is signed:** `HMAC-SHA256(K_dev, topic ‖ 0x00 ‖ P)[0:8]`, where `topic` is the full MQTT
topic string and `P` is defined below:

- **CBOR:** Publisher encodes the map with a header that includes the `sig` pair, writes every other
  pair, computes the tag over `topic ‖ 0x00 ‖ P` where `P` is everything written so far, then
  appends `sig` (key 13, byte string). No re-encoding, no canonical form: `sig` must be the last pair.
- **JSON:** Publisher serializes without `sig` (that is `P`, ending in `}`), MACs it, then emits
  `P[0:-1]` + `,"sig":"` + base64url(tag) + `"}`; `sig` is the only field with an ordering rule.

**Verification:** Malformed if missing `sig` or if the signature does not verify. Verifiers require
the payload to end with the expected tag bytes (CBOR: `0x0D 0x48` + 8 bytes; JSON: trailing tag in
the `sig` field) and MUST verify in constant time. Parsing happens **only after** verification
succeeds (§3.4).

**Size:** CBOR envelope with `n` and `sig` is ~15 bytes larger than unsigned; signed CBOR is ≈25%
smaller than unsigned JSON for the same message (§7.2).

### 14.4 Server-side verification

Order of operations (in `relay/app/ingest.py`):

1. Size check: ≤ 1280 bytes (§3.3) — drop unparsed if not.
2. Look up `deviceSecrets` by device id from the topic (cache in-process). Record the result keyed by
   device id (changes only on key rotation).
3. If the device's `authMode` is `"hmac"`, extract and verify `sig` in constant time (§14.3).
   Failed signature → **count as `sigFailures`, log security event with topic and first 64 bytes,
   treat as malformed (do not render, do not store), still return 2xx to broker.**
4. Parse the message (now that it is verified).
5. Check `n` in the sliding window (§14.2). Out-of-window → same as signature failure: count,
   log, drop, return 2xx.
6. Proceed with existing handling (dedup by `id`, route, store, etc.).

**Server-side per-device state:**

```
deviceSecrets/{deviceId}
{
  hmacKey,                    // 32 bytes, base64 in JSON
  mqttPasswordHash,           // from §6.1; also server-only
  upN,                        // highest accepted n for /up, /status, /loc
  upBits,                     // 64-bit sliding window bitmap
  downN,                      // last n issued for /down (incremented per publish)
  sigFailures,                // counter; reset on key rotation
  authMode,                   // "hmac" or unset (v1 device, unsigned)
  createdAt, rotatedAt,       // timestamps
  ...
}
```

**Alert on repeated signature failures:** More than 20 failures in 10 minutes on one device sets
a flag in `devices/{d}.status.authAlarm` for the admin UI.

### 14.5 Signing `/down` (relay-originated)

Every `/down` message published by the relay (via the broker's REST API) includes `n` (an
incrementing counter per device) and `sig` (computed as §14.3). The counter increment happens in
the same transaction that wrote `deviceSecrets.downN`, so it is atomic and never repeats.
`downN` is not reset on key rotation; it continues from where it left off, so the window can still
detect a replayed message from before the rotation.

Every `/down` kind (msg, book, cfg, loc_req) is signed if the device is `hmac`-authenticated. *(A
`cmd` is sent only to an `hmac` device, so it is always signed, §3.2.)* A v1
device configured without signatures sees an unsigned `/down`; one provisioned with `authMode:
"hmac"` sees all `/down` signed. The device's provisioning bundle (§3.2) sets the `req_sig` flag.

### 14.6 Unsigned LWT exception

The broker-generated LWT `{"v":1,"state":"offline",…}` cannot carry a signature. The relay accepts
an unsigned `/status` **only** when it is exactly `state:"offline"` with no live fields (no `mode`,
`batt_mv`, `rssi`, `session`, etc.). The worst a forger can do with it is mark a device offline in
the parent UI until the next signed `online` message arrives — accepted as tolerable.

### 14.7 Authenticating an HTTPS request (book pull, §3.7)

*(the fetch reuses `K_dev` and the `/up` counter, so no new key material, provisioning step or
server-side secret exists for it.)*

**Request.**

```
GET /api/device/book?bv=7 HTTP/1.1
Host: relay.example
X-Device-Id: pgr-0001
X-N: 123456789
X-Sig: <11 base64url characters, no padding>
Connection: close
```

- `X-N` is the next value of the device's single `/up`/`/status`/`/loc` counter (§14.2), drawn
  immediately before dialling, decimal, no leading zeros. Drawing it spends it: no envelope ever
  carries the same value.
- `X-Sig` = base64url(`HMAC-SHA256(K_dev, "GET /api/device/book" ‖ 0x00 ‖ M)[0:8]`) with
  `M` = ASCII `<device_id>|<n>|<bv>`, `n` and `bv` exactly as sent in `X-N` and the query. The
  first operand stands where §14.3 puts the topic *(no MQTT topic contains a space, so a request
  tag can never verify as an envelope tag or the reverse)*.

**Relay, in order.**
1. A missing or ill-formed header, or `bv` not a decimal in 0…2³²-1 → `400`.
2. `devices/{X-Device-Id}` missing or revoked, or `authMode` ≠ `hmac` → `404`.
3. Tag verified in constant time; failure → `401`, counted in `sigFailures` and the §14.4 alarm
   window exactly like a bad envelope signature.
4. One Firestore transaction on `deviceSecrets/{d}`: require `n > upN`, then set `upN = n` and
   shift `upBits` exactly as §14.2's `n > upN` branch; otherwise `409`, nothing written. *(strictly
   greater rather than the 64-wide window: the device draws `n` just before it dials, so a genuine
   request is always the newest value, and the window exists only for the broker's reordering of
   MQTT pushes.)* **This consumes the counter for `/up` too:** an envelope drawn earlier but
   ingested later is still accepted through §14.2's window; nothing else changes.
5. `200` with §3.7's body. A store failure after step 4 → `503`; that `n` is spent.

**Response signature.** The body is a CBOR map whose last pair is `sig` (key 13), signed by
§14.3's CBOR rule with the string `/api/device/book` in place of the topic, and whose `n` equals the
request's `X-N`. The device verifies the tag and the `n` echo **before** parsing and applies nothing
on failure. *(the fetch runs on the modem's validation-off TLS profile, `firmware/main/cafetch.c`,
so this MAC, not the transport, is what stops an on-path party substituting a book or replaying an
old one; the book's names are not kept confidential from an active on-path party, the same
accepted gap as the validation-off fallback in `V02_DESIGN.md` §4.2.)*

**Device on failure.** `409` → retry once, immediately, with a fresh `n`. `400`/`401`/`404` → log
and count, no retry until the next nudge. `5xx`, a timeout, an oversize body or a verification
failure → no ack; retry on the next nudge or online edge, at most once per 60 s. A device makes at
most **3** failed attempts on one nudge on its own (the first plus two retries, ≥60 s apart; the
`409` immediate retry is not counted), then waits for the next nudge, online edge or heartbeat
re-nudge (§3.7). *(an outage otherwise costs a TLS attempt a minute.)*

### 14.8 Server move: derived key and broker password

*(a pager moves to another server with no setup code typed, so its new credentials are derived from
what both ends already share and never cross the wire; `docs/MOVE_DESIGN.md` §6.)* For the move id
of an order (§1, §3.2 `cfg.mv`), with `k` the device's current 32-byte key, `move_id` the id's ASCII
bytes and `dev_id` the device id's ASCII bytes:

```
k'  = HKDF-SHA256(ikm = k, salt = move_id, info = "kp-move-key|" + dev_id, L = 32)
pw' = base64url_nopad(HKDF-SHA256(ikm = k, salt = move_id, info = "kp-move-pw|" + dev_id, L = 32))[:43]
```

- `k'` replaces `K_dev` (§14.1) for every envelope and the §14.7 request once the move commits;
  `pw'` is the MQTT password on the target's broker. Client id and username stay `device_id`.
- Each broker accepts exactly one login for the device: the source `pw`, the target `pw'`.
- A later move, moving back included, is a new move id and derives from the key in use then
  (`k'' = HKDF(k', id2, …)`).
- Test vector (shared by the relay and the firmware in `tools/move_vectors.json`):

```
k       = 000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f
move_id = "mv_0123456789ab"     dev_id = "pgr-3fa9c01e"
k'      = c1c9df9c17e6e2307e97fd99747e0f3e61d98f5448995b1465b5443c94b3d44b
pw'     = 24asWQY9sAuF2T3kIJ2dIyLAETt3IZhwQ2Xd4rHc72Y
```
