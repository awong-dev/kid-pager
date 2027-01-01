# bridge-android — the bridge phone app

Design: `docs/BRIDGE_PHONE_DESIGN.md`. A sideloaded Android app that turns a headless phone into
a relay for Google Chat, Google Voice, WhatsApp and SIM SMS: it reads the three chat apps'
`MessagingStyle` notifications, is the default SMS app, replies through the notification
`RemoteInput` (tier 1) or, failing that, by typing into the app with an accessibility service
(tier 2), and talks to the relay over `/bridge/pair`, `/bridge/events`, `/bridge/outbox`,
`/bridge/outbox/{id}/ack`, `/bridge/heartbeat`.

## Build

```sh
cd bridge-android
export JAVA_HOME=/opt/homebrew/opt/openjdk@17      # AGP 8.7 needs JDK 17
./gradlew assembleDebug testDebugUnitTest
# -> app/build/outputs/apk/debug/app-debug.apk
```

`-PRELAY_URL=https://...` (or `RELAY_URL=` in `gradle.properties`) sets `BuildConfig.DEFAULT_RELAY_URL`,
the setup screen's default *Relay URL*; unset it is the placeholder `https://relay.example.com`.

`local.properties` (`sdk.dir=$HOME/Library/Android/sdk`) is git-ignored and must exist. The
wrapper pins Gradle 8.10.2; versions are in `gradle/libs.versions.toml` (AGP 8.7.3, Kotlin
2.0.21, KSP, Room 2.6.1, WorkManager 2.10, security-crypto, OkHttp 4.12, kotlinx-serialization
1.7.3, Firebase BOM 33.7). No Compose; plain Views with ViewBinding. No analytics, no SDKs
beyond AndroidX, OkHttp and (push build only) Firebase Messaging.

### Poll-only vs push build

`app/build.gradle.kts` applies `com.google.gms.google-services` and adds Firebase Messaging
**only if `app/google-services.json` exists**; `BuildConfig.FCM` follows. Without the file the
app polls `GET /bridge/outbox` every 60 s (30–300 s on the setup screen) and the outbound
latency is at most the poll period. To get the push build:

1. Firebase console → your project → Add app → Android, package `app.kidpager.bridge`
   (or `firebase apps:create android app.kidpager.bridge --project <project>` then
   `firebase apps:sdkconfig android <appId>`).
2. Save the file as `bridge-android/app/google-services.json` (git-ignored) and rebuild;
   `BuildConfig.FCM` becomes `true`, `src/fcm/java/FcmService.kt` (the real
   `FirebaseMessagingService`) replaces the `src/nofcm` placeholder, and the relay's
   `{kind: "outbox"}` data push wakes the outbox worker at once. The FCM token travels in the
   heartbeat body (`fcmToken`).

## Home server: CA and long-poll hint

The app's network security config trusts system CAs **and user-installed CAs** (cleartext stays
off). Against a home server on `TLS_MODE=selfsigned`, install the server's CA on the phone first:
Settings -> Security -> Install a certificate -> CA certificate, pick the CA `.pem`, then use the
`https://` home URL on the setup screen. Let's Encrypt needs none of this.

The relay's pair and heartbeat responses may carry an integer `outboxWaitS` (home server only;
the cloud relay never sends it). When it is above 0 the phone polls `GET /bridge/outbox?wait=<n>`
(relay caps at 25 s) and loops at once instead of sleeping the poll interval; 0 or absent keeps
the 60 s `wait=0` poll.

## Sideload and set up the phone

```sh
adb install -r app/build/outputs/apk/debug/app-debug.apk
adb shell am start -n app.kidpager.bridge/.SetupActivity
```

On the phone, in this order (the setup screen has a button or status row for each):

1. Sign the phone into the bridge member's own Google account; install Google Chat and Google
   Voice, sign both in, notifications **on** for both. **Keep this account's contacts list
   empty** so Voice shows the peer's number, not a name (the sender number is read from the
   notification; a name-only sender is reported with `sender.name` and the relay drops it).
2. Open Pager Bridge → *Grant runtime permissions* (SMS, phone, accounts, notifications).
3. *Open notification access settings* → enable Pager Bridge (tier 1 and inbound Chat/Voice).
4. *Make default SMS app* (only if the phone has a SIM you want to text through).
5. *Exempt from battery optimisation* (keeps the foreground service alive and lets the boot
   receiver / WorkManager restart it).
6. *Open accessibility settings* → enable Pager Bridge (tier 2 and `inspect`). Without it
   outbox items that need tier 2 ack `failed no_accessibility`.
7. Fill *Relay URL* (for example `https://relay.example.com`), check the auto-filled *SIM number*
   (blank = no SIM), enter the *Google Voice number* if the account has one (a Voice-only bridge
   is fine), optionally the account emails if the device does not expose them, then *Save fields*.
8. Paste the 8-digit code from Family → Devices → Add bridge phone and tap *Pair*. The token is
   stored in `EncryptedSharedPreferences` and the service starts; the Devices row shows
   `lastSeenAt` after the first heartbeat (5 min in-service timer, 15-min WorkManager backstop).
9. Phone hygiene: screen lock **None**, Do Not Disturb off, never leave Chat open on a thread,
   charge limiter / smart-plug duty cycle, `adb tcpip 5555` for maintenance.

### WhatsApp

No number field: the relay never needs the WhatsApp account's number. The setup screen's
*WhatsApp* row shows installed yes/no and whether it is bridged (installed **and** notification
access on); that same bool goes out as `caps.whatsapp` at pairing and `status.whatsapp` on every
heartbeat, so installing WhatsApp after pairing is picked up on the next heartbeat.

1. Install WhatsApp (`com.whatsapp`; WhatsApp Business `com.whatsapp.w4b` is read the same way)
   and register it with the **SIM number** of this phone.
2. WhatsApp notifications **on**, with message **previews on** (Settings → Notifications; also the
   Android channel must show content on the shade — the listener reads the `MessagingStyle` lines,
   not the ticker). "High priority notifications" on is fine.
3. **No contacts** on the phone: an unsaved DM sender shows as the number, and the DM JID
   (`<digits>@s.whatsapp.net`) carries the number anyway. Group members without a contact show as
   `~ Name` (the tilde is stripped).
4. **Archive or mute nothing** you want bridged: muted and archived chats post no notifications,
   so they never reach the relay.
5. Do not open WhatsApp on the phone while a reply is in flight (tier 2 types into whatever chat
   is on screen).

Tier 2 notes:
- **Screen.** Every tier-2 action (send or `inspect`, any app) first turns the display on with a
  wake lock, since no app window is active while it sleeps. Acks `screen_off` (the display stayed
  dark: check Settings → Apps → Special app access → Turn screen on), `locked` (a keyguard is up
  that tier 2 could not dismiss: a swipe lock is dismissed through `UnlockActivity`, a PIN,
  pattern, password or locked SIM is not, so screen lock must be **None** or Swipe), `no_window` (the app never came to the front) and `timeout` are
  about the phone, not the conversation; `ui_changed` means the app was in front and a
  selector missed. The screen wake and the swipe-lock dismissal are not yet verified on a phone. The heartbeat
  carries `locked` and `lockSecure`; the relay marks the bridge degraded while `lockSecure` is true.
- **Ban risk.** Tier 2 drives the WhatsApp UI with the accessibility service. WhatsApp's terms
  forbid automation and its anti-abuse systems have banned accounts for far less; keep this
  account disposable (a second SIM, not the family's main number). Tier 1 (the notification
  reply action) is ordinary and is what runs almost every time.
- **DM tier 2** opens `to.link` (`https://wa.me/<digits>`, which the listener sets on every DM
  whose JID is a phone number) in WhatsApp, which lands in the chat composer, then the usual
  composer/Send/verify steps. A `@lid` DM has no link, so it falls to the title search below.
- **Group tier 2 is best-effort.** There is no deep link to a WhatsApp group
  (`chat.whatsapp.com/...` is a *join* link), so the service launches WhatsApp, taps the chat-list
  search, types the group title and clicks the first row whose name equals it. Two groups with the
  same title, a renamed group, or a title WhatsApp elides will fail with `no_match`/`ui_changed`;
  the relay keeps the item for a retry once a fresh notification restores the tier-1 action.

A 401 from the relay clears the token and posts a persistent "needs re-pairing" notification;
pair again with a new code (Devices → New code). The exception is a phone that followed a
server move: for 7 days a 401 first tries the other URL.

## Following a server move

A `/bridge/...` answer from a frozen relay carries `moved: {url, id}` (200 on heartbeat and outbox;
503 `{"detail":"moved","moved":{...}}` on events and acks, which keeps them queued and costs no
attempt). The phone calls `GET {url}/bridge/hello?bridge=<id>&nonce=<hex>` with no token and checks
the HMAC-signed answer (key = hex SHA-256 of the token) for its own bridge id and the move id; only
then does it switch, retrying every 5 minutes otherwise. The new URL is home; the old one is kept
7 days. After 3 consecutive failures of home the phone alternates with the other URL (back-off 1, 2,
5, 15, 30, 60 min): `hello`, then an authenticated heartbeat, and it settles there only on a 2xx
without `moved`; it keeps probing home and returns when home answers. A 401 within the window tries
the other URL and keeps the token unless that answers 401 too. Neither URL is dropped before the
window ends. The target must be https with a CA the phone trusts. Pure rules: `Mover.kt`
(`MoverTest`); persistence and calls: `Moves.kt`; hooks: `RelayClient.exec`.

## What each permission is for

| permission | used by |
|---|---|
| `BIND_NOTIFICATION_LISTENER_SERVICE` (user-granted) | `ChatNotificationListener`: inbound Chat/Voice/WhatsApp text, reply-action cache |
| `BIND_ACCESSIBILITY_SERVICE` (user-granted) | `BridgeAccessibilityService`: tier-2 send, `inspect` |
| `RECEIVE_SMS`, `RECEIVE_MMS`, `RECEIVE_WAP_PUSH`, `READ_SMS`, `SEND_SMS` + the SMS role | `SmsReceiver`, `MmsReceiver`, `SmsSender`; the role is what makes `SMS_DELIVER` fire |
| `READ_PHONE_STATE`, `READ_PHONE_NUMBERS` | `Status.simNumber` (auto-fill; editable) and the SMS subscription id |
| `GET_ACCOUNTS` | `Status.accounts` (Google account emails for the pair request; can be typed instead) |
| `FOREGROUND_SERVICE`, `FOREGROUND_SERVICE_REMOTE_MESSAGING` | `BridgeService` (type `remoteMessaging`, no 6-hour cap on Android 15) |
| `RECEIVE_BOOT_COMPLETED` | `BootReceiver` restarts the service |
| `REQUEST_IGNORE_BATTERY_OPTIMIZATIONS` | setup button |
| `POST_NOTIFICATIONS` | the service notification and the re-pair alert |
| `WAKE_LOCK` | `BridgeService` holds a partial wake lock while it runs, so the outbox poll, heartbeat and event upload keep time when the phone is off its charger; tier 2 takes a screen wake lock per action |
| `TURN_SCREEN_ON` | tier 2 lights the display before it opens a chat app |
| `INTERNET` | `RelayClient` |
| `<queries>` for the Chat, Voice and WhatsApp packages | `Status.whatsappPackage` and `getLaunchIntentForPackage` (package visibility, API 30+) |

## Code map

- `Targets.kt` — package names, deep-link patterns, Voice thread URL template, WhatsApp link /
  JID helpers and media-placeholder table, accessibility selectors. **UI churn in
  Chat/Voice/WhatsApp is fixed here only.**
- `Log.kt` — the one log wrapper (logcat + 500-line ring buffer → `LogActivity`); numbers redacted.
- `Mover.kt` / `Moves.kt` — server-move state machine and its persistence.
- `RelayClient.kt` — the five `/bridge` calls; bearer token; backoff on 5xx/IO; 401 handling.
- `Events.kt` — `BridgeEvent` wire model and its field limits (`Bounds`).
- `NotificationMapper.kt` (pure) + `ChatNotificationListener.kt` — snapshot → events; sender
  number resolution; WhatsApp JID phone, `~ ` stripping, "You" skip, media placeholders →
  `attachments`; dedup keys; group-summary notifications skipped. `Db.kt` — Room (`seen`, 7-day
  TTL; `pending_events` spool).
- `EventQueue.kt` — 500 ms debounce, batches ≤ 50, retry with backoff until 2xx.
- `ReplyCache.kt` — conversation → reply action (+ phone → conversation for Voice); tier 1.
- `SmsReceiver.kt`, `MmsReceiver.kt` (+ `MmsFileProvider`), `MmsPdu.kt` (pure parser),
  `SmsSender.kt` (+ `SmsResultReceiver`), `HeadlessSmsSendService.kt`, `ComposeActivity.kt`.
- `BridgeAccessibilityService.kt` — tier 2 `sendViaUi` (link), `sendViaSearch` (WhatsApp group
  by title, 30-s cap), `inspect`, 20-s cap, always HOME.
- `OutboxWorker.kt` + `AckTracker.kt` (pure) + `Dispatcher.kt` — outbox polling, tier dispatch, acks.
- `BridgeService.kt`, `BootReceiver.kt`, `HeartbeatWorker.kt`, `Notifications.kt`, `Status.kt`,
  `Prefs.kt`, `SetupActivity.kt`, `LogActivity.kt`, `FcmTokens.kt`, `src/{fcm,nofcm}/.../FcmService.kt`.

Unit tests (`app/src/test`, JUnit 4): mapper (conversation-id rule, self-filter, dedup,
recent-message window, Voice numbers, WhatsApp DM/LID/group/media mapping, bounds), phone
normalisation, JID and link helpers (`TargetsTest`), `AckTracker` state machine (bounded ack
retries, 404-forget, re-issue after purge), MMS PDU parsing, the MMS and SMS pure event steps,
SMS event shape and JSON.

## What the apps emit, and what the app assumes

- **Conversation id.** The rule is `NotificationMapper.conversationKey`: `FLAG_GROUP_SUMMARY` →
  skip (logged at DEBUG `skip group summary`); `shortcutId` present → that id; otherwise `pkg|id`
  **only for Voice** (`Targets.PKG_ID_FALLBACK_PACKAGES`), and **drop** for Chat and WhatsApp
  (WARN `no conversation id, dropping (pkg=…, id=…, messages=N)`). A Chat conversation posts with
  `shortcutId` = the conversation id. Chat *also* posts a non-summary MessagingStyle roll-up of
  the recent messages with **no** `shortcutId` and id 0; spooling it under `pkg|id` would create
  a second conversation on the relay with the same messages, hence the drop.
- **Chat deep links.** A Chat notification's `shortcutId` is the id in the Chat deep link
  (`https://chat.google.com/dm/<id>` opens that DM in the Chat app; `mail.google.com/chat/…` has
  no handler in the Chat app). `Targets.conversationIdFromLink` returns the bare `<id>` for `dm/`,
  `room/` and `space/` links (Voice uses `itemId`), one id namespace with the notifications, and
  the listener synthesizes `conversation.link` for every Chat conversation (`Targets.chatLink`:
  `dm/` for a DM, `room/` for a group), so a Chat send works without a cached reply action. Not
  verified: the `room/` form, beyond resolving to the same deep-link activity.
- **Chat tier-2 selectors (Android 11).** Send button is an `ImageButton` id
  `post_message_button`, content-desc "Post message" (`Targets.SEND_DESCRIPTION` and
  `SEND_ID_HINTS`); composer `EditText` id `compose_rich_edit_text`; title `TextView` id
  `action_bar_title`; sender names `TextView` id `user_name`. `inspect()` waits 3 s after the
  window opens because the message stream is still empty at 1.5 s.
- **Recent-message dedup.** Besides the Room table (keyed by conversation id, 7 days), the
  listener keeps a process-wide `RecentMessages` window of `(pkg, sender, text, ts)` tuples for
  5 minutes (256 entries) and skips a line already spooled under *any* key (DEBUG
  `dup message skipped`), so an updated/edited notification or a roll-up that carried an id
  cannot double-send. A message with no timestamp (`ts` = now) that repeats the same sender and
  text within the window is dropped as well.
- **Voice sender number.** Tried in order: `shortcutId` / `EXTRA_SUB_TEXT`, the sender line,
  the title. Not verified: which of these Voice actually fills.
- **Own-message filter.** A `MessagingStyle` message with `person == null` or whose name equals
  `style.user.name` is treated as the bridge account's own line and skipped.
- **Heartbeat response.** Parsed as `{pending: n}`; an empty body (204) counts as 0.
- **Outbox item shape.** `OutboxItem {id, kind, source, to{phone, conversationId, link, title},
  text, link, msgId, bid, replyHint, sim}`; `inspect` reads `link` or `to.link`.
- **`ts`** is Unix epoch **seconds**, as everywhere else in the relay.
- **Dual SIM.** `sim` on the outbox item is taken as a subscription id.
- **MMS.** The M-Retrieve.conf is downloaded and parsed; no M-NotifyResp.ind / M-Acknowledge.ind
  is sent back, so a carrier may redeliver the notification a few times (dedup by event id covers
  it). Group MMS is reported with `isGroup=false` (the relay drops groups anyway).
- **SMS provider.** Inbound texts are not written to the system SMS store (headless phone).

### WhatsApp

Every WhatsApp selector lives in `Targets.kt`. Not verified on a device: everything in this list
except the `@lid` DM shape.

- **`shortcutId` is the JID.** DM `<digits>@s.whatsapp.net`, group `<id>@g.us`, privacy-mode
  `<digits>@lid`. Either DM shape is a normal conversation keyed by the JID (`sender.phone` is
  null for a `@lid` DM and the relay does not need it). A phone JID also carries
  `conversation.link = https://wa.me/<digits>` for the tier-2 send; a LID has none and its tier 2
  is the title search. If WhatsApp stops setting `shortcutId` the notification is dropped (no
  `pkg|id` fallback for WhatsApp — see "Conversation id" above); add the package to
  `Targets.PKG_ID_FALLBACK_PACKAGES` if a real per-chat notification ever arrives without one.
- **Group-summary skip.** `FLAG_GROUP_SUMMARY` ("N messages from M chats") is dropped before
  mapping; per-chat notifications are expected to be the `MessagingStyle` ones.
- **`MessagingStyle.user.name`** for WhatsApp is assumed to be "You"; the sender "You" skip
  covers the group lines either way.
- **Media placeholders** (`Targets.WA_MEDIA`): `📷 Photo`, `🎥 Video`, `🎤 Voice message`,
  `🎵 Audio`, `📄 <name>`, `📍 Location`, `👤 Contact`, `GIF`, `Sticker` — English-locale strings.
  A caption replaces the label (`📷 <caption>`). A document's file name is kept as the event text.
- **Search affordance.** Resource id contains `menuitem_search` or `search`
  (`Targets.WA_SEARCH_ID_HINTS`), or contentDescription `Search` (`WA_SEARCH_DESC`); the search
  field is then the first editable node.
- **Chat-list row name.** Resource id contains `conversations_row_contact_name` /
  `conversation_contact_name` / `contact_name` (`WA_ROW_NAME_ID_HINTS`); falls back to any
  non-editable node whose text equals the title (trim, case-insensitive). Row match waits ≤ 5 s
  (`SEARCH_TIMEOUT_MS`).
- **Composer.** Resource id contains `entry` (`WA_COMPOSER_ID_HINTS`), else any editable node
  whose text is not the title typed into search.
- **Send button.** contentDescription `Send` (shared `SEND_DESCRIPTION`).
- **Verify.** The sent text must appear in a non-editable node within 5 s; WhatsApp's bubble text
  is expected to be a plain `TextView`.
- **`wa.me` handling.** `https://wa.me/<digits>` opened with `setPackage(com.whatsapp)` is
  expected to land in the chat composer; if WhatsApp shows an interstitial ("Message +1 …?")
  the composer wait (15 s) hits `ui_changed`.
- **WhatsApp Business only.** `Status.whatsappPackage` prefers `com.whatsapp`, then
  `com.whatsapp.w4b`; `wa.me` links fall back to Business when the consumer app is absent.
