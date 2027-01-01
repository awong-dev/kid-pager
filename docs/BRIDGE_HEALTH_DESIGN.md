# System notices, bridge health, SMS balance and top-ups

The relay pushes system notices (for example "Bridge is down" or "Bridge connectivity restored") to the
web and to the pagers. It checks that each subscribed link is still reachable and that the bridge's SMS
line has texts left. Top-ups are offered when the family's policy allows them. The policy is set by a
family admin: off, or a limit of one to ten per month, or unlimited. Carrier checks differ per carrier.
US Mobile is the first carrier. The design leaves room for other carrier-specific checks.

## What exists
The phone heartbeats every 5 min (`lastSeenAt`, battery, listener, SMS role, accessibility). The
only use of it is a web chip that goes stale after 15 min. A dead bridge is otherwise noticed 24 h
later when its outbox rows fail `bridge_offline`. A SIM line can run out of texts while sends still
ack `sent`, so the relay cannot see the shortfall from the acks. The phone forwards every inbound SMS,
including carrier service texts, as an ordinary message. `kind:"inspect"` outbox items already open a
stored link and report the title and people without sending anything.

## 1. System notices
1. **One function.** `app/notices.py` `notify(family_id, code, text, *, key, resolves=None,
   pager=True, device_ids=None)`:
   - web: an alert of kind `system` (`families/{fid}/alerts/sys_<code>_<key>`, upserted, pushed to
     admins like every alert). `resolves="<code>"` marks the matching open alert handled, so
     "restored" closes "down" on the Alerts page.
   - pagers: a `system` down text (`from:"system"`, the PROTOCOL §4.2 case-3 mechanism: not
     stored, QoS 1, any firmware) to `device_ids`, default every non-revoked pager of the family
     whose book has at least one `sms`, `chat` or `fed` contact. Id `m_` +
     sha256(`notice:{deviceId}:{code}:{key}:{epoch}`)[:8]; `epoch` is the state's `since`, so a
     retried tick re-sends the same id and the dedup ring drops it.
   - Text ≤ 90 bytes, plain, starts with the subject: `Bridge phone offline since 5:21p. SMS and
     chat pages will wait.` / `Bridge phone is back.` Times are in the family zone via the relay's
     clock formatter (BRIDGE_RECEIPT_DESIGN.md, `app/clockfmt.py`).
2. **Edges only, with hold-off.** Callers keep a small state doc field `health{state, since,
   notifiedAt}` and call `notify` only on a change. A "down" is not announced again within
   60 min of the last one for the same key; a "restored" is sent only if its "down" was.
3. **Family switch.** `families/{fid}.settings.notices.pager` (default true) turns the pager copy
   off; the web alert always happens. A family admin edits it in Family settings.
4. **Codes in v1.** `bridge_offline`/`bridge_online`, `bridge_degraded` (SMS role, listener or
   accessibility lost; the text names the capability), `bridge_battery` (≤ 15 % and not charging),
   `sms_low`, `sms_out`, `sms_topped_up`, `peer_down`/`peer_up` (FEDERATION_DESIGN.md §9),
   `link_unreachable` (web only), `family_frozen` (web only).

## 2. Bridge liveness and capability
5. **Seen = any authenticated request.** `require_bridge` touches `lastSeenAt` (at most one write
   per minute per bridge), not only the heartbeat.
6. **Evaluation in `tick()`** (`app/bridge_health.py` `evaluate(bridge)`), per paired bridge:
   offline when `now - lastSeenAt > 15 min` (three missed heartbeats); degraded per capability
   the bridge is configured for (`caps`) when the matching status flag is false in the last
   heartbeat. Results go to `bridges/{id}.health {state: ok|offline|degraded, since, flags[],
   notifiedAt}`; edges go to `notify`. Heartbeat handling also evaluates, so "restored" is
   immediate.
7. **Phone reports more.** Heartbeat `status` carries `charging: bool`, `batteryExempt: bool`,
   `carrier {simOperator: "<mccmnc>", simName, netName}` (TelephonyManager, no new permission).
   Outbox acks for `sms` carry `parts: int`. All are optional on the relay.

## 3. Subscribed link checks
8. **Passive first.** Every inbound event and every `sent` ack for a subscribed conversation sets
   `bridgeConversations.health {state: "ok", okAt}`. A `failed` ack with `no_link`, `no_match`,
   `ui_changed` or `app_missing` sets `state: "failing", reason, failAt`. `screen_off`, `locked`,
   `no_window` and `timeout` mean the phone could not show the app, and are not strikes.
   `locked` and `screen_off` instead set `bridges/{id}.screenBlocked` (`bridge_health.on_ack`),
   which adds the `screen` flag to the bridge's degraded track and sends `bridge_degraded`; the
   next tier-2 ack with any other outcome clears it. Probes keep running while `screen` is the
   only flag, so an unlocked phone is noticed by the next probe. The phone's heartbeat carries
   `locked` (a lock screen is up) and `lockSecure` (it needs a PIN, pattern or password):
   `lockSecure` raises `screen` at once, and `locked: false` clears `screenBlocked`. The app
   dismisses a swipe lock itself, so `locked: true` alone is not a fault.
9. **Active probe, sparingly.** For a subscribed Google Chat or Google Voice conversation with a
   stored link and no `okAt` in the last 7 days, the tick enqueues one `inspect` item
   (`ob_hc_<ref>_<yyyymmdd>`), at most one per bridge per hour, only while the bridge is `ok`
   with accessibility on and nothing else is pending. Result: if it opens and the title matches the
   stored title (case-insensitive, either contains the other), the state is `ok`; another title is
   `failing`. No title read (`probe_unread`) gives no verdict, and so does a failed probe ack other
   than `no_link`: an older app acks `ui_changed` for a dark screen. WhatsApp is passive only (no group links, and automation there risks the account).
   Probing can be turned off per family (`settings.linkChecks`, default true) because it lights
   up the phone screen for a few seconds.
10. **Two strikes.** `failing` twice in a row at least an hour apart becomes `unreachable`: the
    web shows a red chip on the conversation and `notify(link_unreachable, pager=False)` says
    "Chat '<title>' can't be opened on the bridge phone. Re-add it by link." The contact stays in
    the book; sends keep trying.

## 4. SMS balance, per carrier
11. **Carrier modules.** `relay/app/carriers/`: `base.py` defines
    ```python
    class Carrier(Protocol):
        id: str; name: str
        service_numbers: frozenset[str]            # normalized senders that are the carrier itself
        def matches(self, sim: SimInfo) -> bool    # mccmnc / SIM name
        def balance_command(self) -> Command | None        # Command(method="sms"|"ussd", to, text)
        def topup_packs(self) -> list[Pack]                # Pack(id, label, texts, command)
        def parse(self, sender: str, text: str) -> Event   # Balance | TopupOk | TopupFailed | LowWarning | Unknown
    ```
    `registry.py` lists them; `usmobile.py` is the first; `generic.py` (no commands, estimate
    only) is the fallback. A bridge's carrier is `bridges/{id}.carrier.id`: auto-matched from the
    heartbeat, and overridable in the web UI (an MVNO SIM often reports its host network). Only
    `method: "sms"` is built. `"ussd"` is reserved in the types and in the outbox contract
    (`kind:"ussd"`, needs CALL_PHONE on the phone) and is rejected today. Carriers are Python rather
    than a data file because reply parsing and plan quirks are code-shaped. Adding a carrier is one
    file and one registry line.
12. **Commands are ordinary SMS; replies are intercepted.** A balance check or top-up is an
    outbox `send` to the carrier's number (no app change). In `routers/bridge.py`, an inbound
    `sms` event whose sender is in the bridge carrier's `service_numbers` goes to
    `carriers.handle_inbound` instead of `inbound_text`: it is parsed, applied, and appended to
    `bridges/{id}/carrierLog` (last 50 kept, retention class `content`). It is never held or shown as
    a conversation.
13. **Balance model.** `bridges/{id}.carrier {id, manual: bool, balance {texts, at, source:
    "carrier"|"manual"|"estimate"}, sentSince, lastCheckAt, unknownReplies}`. Every `sent` SMS
    ack adds `parts` (or the relay's own GSM-7/UCS-2 segment count when absent) to `sentSince`.
    The displayed and evaluated value is `balance.texts - sentSince`. A parsed `Balance` resets it; a
    `TopupOk` adds to it; a family admin can type the number in the web UI (`manual`). Unlimited
    plans are `texts: null` and never warn.
14. **When to ask the carrier.** Once a day at a random waking-hours time (decision 22), after
    every 25 parts sent, when the estimate first reaches `low` or `out`, after a top-up, and after
    any `sms_<code>` failure; never more than once an hour. If the carrier has no balance
    command, or three checks in a row get no parsable reply, the bridge runs on the estimate and
    the web says so, with the raw replies shown.
15. **Thresholds.** `low`: ≤ 20 texts left; `out`: ≤ 0, or the carrier says so. Edges raise
    `sms_low` / `sms_out` notices (pager text: `Bridge phone has 12 texts left.` / `Bridge
    phone is out of texts. SMS pages will not arrive.`). Sends are not blocked on an estimate.
16. **US Mobile (first carrier).** The service number is set in `relay/app/carriers/usmobile.py`. Balance:
    `BALANCE`. Top-up: `TOPUP`, a conversation, not a one-line command (pack `text100`, 100 texts).
    `TOPUP TEXT 100` was tried and rejected. A bare `TOPUP` answers with a menu (`Which one would you
    like to Top Up? 1) DATA 2) TALK 3) TEXT`); the relay answers `3`. Then a size menu with prices
    (`5) 100 Texts - $2.0` among six rows), answered `5`; then `100 Texts will be added. Reply "Y" to
    confirm…`, answered `Y`; then `Successfully purchased.` (recorded 2026-12-23, 22 s end to end).
    Each answer is a `TopupPrompt` with a `step` (`kind`, `size`, `confirm`), sent only while a row is
    `requested`, once each and in order (outbox ids `ob_cr_ts_<topup>_<step>`). Options are chosen
    by label, not position. The conversation stops, failing the row before the confirming reply,
    unless exactly one row offers 100 texts at a shown price of at most $2.50 and the confirm prompt
    names 100 texts. A question the relay does not recognize gets no answer. The 15 minutes of
    decision 18 cover the whole conversation. Recorded on a counted plan: `BALANCE`
    answers in seconds, even at or below 0 texts, with `You have -4 TEXTS, 0 MINUTES and 100MB
    DATA` (negative when overdrawn; negative is `out`). An unrecognized command gets `Sorry, we
    didn't quite get that. Reply "BALANCE" … or "TOPUP" to add Data, Talk & Text.`, which is a
    `TopupFailed` while a top-up awaits its reply (decision 26) and `Unknown` otherwise. All are
    fixtures in `relay/tests/test_carriers_usmobile.py`. The parser also accepts `<n> texts …
    remaining|left` shapes; anything else is `Unknown` and kept raw. No success reply has been
    recorded yet, so its wording is a provisional fixture.
    `matches`: SIM name contains "US Mobile" (the host-network
    mccmnc is not distinctive); otherwise the carrier is chosen in the UI.

## 5. Top-ups
17. **Policy.** `families/{fid}.settings.topup {mode: "off"|"limited"|"unlimited", perMonth:
    1..10}` (default `off`). A family admin (or super) edits it. Top-ups are counted per bridge per
    calendar month in the family zone from `bridges/{id}/topups`.
18. **A person presses the button.** The `sms_low` / `sms_out` alert and the bridge card show
    "Top up 100 texts" when the policy allows and the month's count is under the limit. This is shown
    to family admins and to the bridge's owner. Otherwise the card says why not ("top-ups are off",
    "3 of 3 used this month"). `POST /api/family/bridges/{id}/topup {pack}` re-checks the policy
    in a transaction, writes `topups/{id} {pack, by, at, state: "requested"}` and enqueues the
    carrier command. `TopupOk` → `confirmed` + `sms_topped_up` notice; `TopupFailed` → `failed`
    (does not count); no reply in 15 min → `unconfirmed` (counts: money may have been spent).
    A top-up charges the account's card, so the only automatic purchase is the opt-in of section 6.
19. **Out of scope.** Top-up from the pager, a low-water auto threshold, plan-cycle limits,
    minutes and data pools, USSD, and delivery reports.

## 6. Automatic top-up (opt-in)
20. **Switch and gate.** `settings.topup.auto` (default false) is effective only when `mode` is
    not `off` and the bridge's carrier has `auto_topup_ok = True`. A carrier sets that only once
    a complete top-up conversation is a fixture in its tests: every prompt, a final success reply that
    parses `TopupOk`, and a following `BALANCE` that shows what was added. US Mobile is `True`:
    its conversation is recorded through the success reply (decision 16), and the owner turned it
    on 2026-12-23 before a post-purchase `BALANCE` was recorded. The automatic path needs no
    knowledge of the steps: it requests a row and the same conversation runs.
21. **Trigger: the carrier says out.** A purchase needs evidence: a carrier-sourced balance
    (`balance.source == "carrier"`, `texts ≤ 0`, `at` within 2 h) newer than every counted top-up and
    every automatic attempt. A `BALANCE` reply is the expected source; an unprompted out text also
    counts, but none has been seen. The estimate never buys; it only
    makes a check due. `app/auto_topup.py` `consider()` runs after every carrier balance and on
    every tick. It goes through `topups.request` with `by: "auto"` and id
    `t_auto_<evidence at>`, so one piece of evidence buys at most once, however often it is seen.
    The transaction re-checks the rules of decision 23 on the rows it reads.
22. **Jittered daily check.** `carrier.nextCheckAt` is drawn uniformly in the next day's
    09:00–20:00 family-zone window, to the second, every time a check is queued. It is acted on by the
    first tick at or after it (5-minute granularity, `*/5` scheduler or `TICK_INTERVAL_S`). The
    event-driven reasons of decision 14 are unchanged.
23. **Rails.** No purchase while one is `requested`, or while the bridge is offline or frozen.
    The month's limit is shared with presses. In `unlimited` mode, at most 3 counted automatic top-ups
    a month (`AUTO_MAX_PER_MONTH`). At most 4 automatic attempts a month, failures included. At least
    6 h between automatic purchases. `failed` backs off 6 h, then 24 h, then pauses. `unconfirmed`
    pauses at once. A pause holds until an admin presses Resume or a carrier balance above 0 arrives
    that is newer than the paused row. Limits stay on the calendar month: the cycle is inferred and may be
    unknown, and a money cap must not depend on a guess. Purchases are not held back for an expected
    renewal: while the line is out, SMS pages are lost silently.
24. **Renewal.** A carrier balance whose texts rise by ≥ 50, or whose data rises by ≥ 50 MB
    (`balance.dataMb`; a plan may renew data but no texts), with no top-up row since the previous
    value, is a renewal. It is recorded as `carrier.renewal {day, at}` when the
    bracket between the two balances is ≤ 3 days. The next expected renewal day gets a check
    drawn in its 10:00–20:00 window. `nextCheckAt` is the earlier of that and decision 22.
25. **Notices.** A confirmed automatic top-up is `sms_topped_up` worded `Bridge phone texts
    topped up automatically. 112 left.`. A failure, a pause and a skip at the limit raise one
    web-only code, `topup_auto_held` (key: bridge id). It is upserted when the reason changes and
    closed by the next confirmed top-up or a carrier balance above 0.
26. **Context-aware replies.** `parse(..., expecting_topup=)`: a text mentioning a top-up is
    read as `TopupOk`/`TopupFailed` only while a row is `requested`, or `unconfirmed` for under 24 h.
    Otherwise it goes through the balance, out and low rules, so the carrier's "out of texts, text
    TOPUP" message is out evidence, not a failed top-up. No automatic `BALANCE` is queued while a row
    is `requested`: it would interleave with the carrier's top-up conversation. The check after a
    settled top-up is unchanged.

## Implementation notes
Checked against `relay/app/notices.py`, `bridge_health.py`, `link_health.py`, `carriers/`, `topups.py`,
`store/bridges.py`, `store/carrier_log.py`, `store/families.py`, `routers/bridge.py`,
`routers/family_bridge_health.py` and `tests/test_carriers_usmobile.py`.

- **Health record (decision 6).** `bridges/{id}.health` has `state`, `since`, `flags`, `notifiedAt`, plus
  `expect` (capabilities seen working) and three hold-off tracks, `offline`, `degraded` and `battery`.
  Each notice code has its own track, so one code is never held off by another (`store/bridges.py`
  `BridgeHealth`).
- **`notify` (decision 1).** Takes `since` and `broker` in addition to the arguments above. The hold-off
  is 60 minutes (`notices.py` `HOLD_OFF_S`).
- **Link probe constants.** Staleness 7 days, one probe an hour, and `PROBE_WAIT_S` 2 hours for the
  probe's result. `INBOUND_REFRESH_S` is 1 hour. The two-strike rule is as specified (`link_health.py`).
- **Carrier cadence (decision 14).** A check after 25 parts (`CHECK_EVERY_PARTS`), once a day
  (`CHECK_EVERY_S`), at least an hour apart (`CHECK_MIN_GAP_S`). After three unanswered checks
  (`UNANSWERED_LIMIT`) the bridge runs on the estimate. Checks are also due after a `sms_*` failure
  (`_mark_check_due`) and after a top-up reply (`on_topup_result`), not after the request for one.
  A manual check has its own 5-minute gap (`MANUAL_CHECK_MIN_GAP_S`).
- **Low threshold (decision 15).** `LOW_AT` is 20 texts. `out` is 0 or below, or the carrier says so.
- **Top-up route.** `POST /api/family/bridges/{id}/topup` and `GET .../topups` are in
  `routers/family_bridge_health.py`.
- **Top-up states (decision 18).** `requested`, `confirmed`, `failed`, `unconfirmed`. `unconfirmed` is set
  15 minutes after the command with no reply, and counts against the month (`topups.py`
  `UNCONFIRMED_AFTER_S`). The policy defaults to `off`, and `perMonth` is 1 to 10 (`store/families.py`
  `TopupSettings`).
- **Heartbeat and acks (decision 7).** `charging`, `batteryExempt` and `carrier` are read from the
  heartbeat; `parts` from sent acks (`routers/bridge.py`).
- **Carrier log.** The newest 50 rows per bridge (`store/carrier_log.py` `KEEP`).
- **Reserved.** `ussd` is in the `Command` type and rejected (`carriers/base.py`).
- **Environment.** `BRIDGE_OFFLINE_AFTER_S` (default 900, read in `bridge_health.py`) is in
  `relay/.env.example`.
- **Web.** `web/components/BridgeTopups.tsx` (top-ups); `BridgeCarrierBlock.tsx` (carrier picker, texts
  left, check now, balance, carrier log); `BridgePhonesSection.tsx` (`HealthChip` on each bridge card);
  `FamilySettingsSection.tsx` (switches for system notices, chat link checks and the top-up policy);
  `AlertCard.tsx` (titles for the `system` alert codes); `DeliveryChips.tsx` (bridge and peer offline
  chips on a message).
- **Tests.** The docker e2e scenario `bridge_health` is in `tools/e2e_v2.py`.
- **Section 6 (relay).** `app/auto_topup.py` (`consider`, `auto_guard`, `resume`), `carriers/schedule.py`
  (decision 22), renewal detection in `carriers/service.py` `_apply_balance`, and
  `POST /api/family/bridges/{id}/topup/auto/resume`. Hold and pause state, with `retryAt`, is
  `bridges/{id}.carrier.auto`. After a failed row only a balance newer than that row can buy again, so
  the tick sets `checkDue` once the backoff is over.
