# Notification Service — AGENTS.md

> Scope: `libs/naas-abi-core/naas_abi_core/services/notification/`. Canonical reference for agents.

## Purpose

Keeps notifications for each user (an in-app inbox), sends web push to the
user's browsers at once, and an email when an item is still unread after a
delay. Producers (core services, modules) send notifications and close waits;
users read their own inbox. The feature is off until the platform offers it:
then `notify` keeps nothing and sends nothing, and does not raise.

## Files

```
notification/
├── NotificationPorts.py       # domain objects, categories, INotificationDomain, secondary ports
├── NotificationService.py     # the owner: notify, close, the inbox, the jobs' work
├── NotificationJobs.py        # notification_email (each minute), notification_cleanup (daily)
├── webpush.py                 # RFC 8291 (aes128gcm) encryption, RFC 8292 VAPID, HttpxPushSender
├── iam_catalog.py             # the notification:* actions
├── ontologies/modules/NotificationEventOntology.{ttl,py}   # audit events
├── adapters/notification_nats_contract.py   # subjects, error codes, protobuf conversions
├── adapters/primary/notification__primary_adapter__NATS.py
├── adapters/secondary/
│   ├── NotificationDocumentStore.py   # default: the engine's Document Service
│   ├── NotificationMemoryStore.py     # tests, one process
│   ├── NotificationEngineAdapters.py  # bus publisher, email sender, VAPID key store
│   └── NotificationSecondaryAdapterNATSClient.py
└── tests/                     # domain contract, store contract, IAM (in process and over NATS)
```

Wire contract: `libs/naas-abi-proto/naas_abi_proto/notification/v1/notification.proto`.
SDK facade for modules: `libs/naas-abi-sdk/naas_abi_sdk/services/notification.py`.

## The producer contract

This is what `agent_session`, `work`, coordinators and modules use.
`agent_session` sends each open permission request or question of a session
to its owner's "Needs you" (`services/agent_session/AGENTS.md`, "Waits").

### Categories

The service owns four fixed categories. Each notification is in one of them.

| Category id | Label | Wait | Email default | Push default |
|---|---|---|---|---|
| `needs_you` | Needs you | yes | on | on |
| `agent_finished` | Agent finished | no | off | on |
| `mentions` | Mentions | no | on | on |
| `security` | Security alerts | no | on | on |

In-app is always on. Each user can turn Email and Push off per category
(`get_preferences`, `set_preferences`); a missing preferences document means
the defaults above.

### A wait

A wait is a notification of category `needs_you`. It stays open in the
recipient's "Needs you" list until its producer closes it by its key. A
producer can mark a wait `closable_by_recipient=True`: then the recipient can
close it too (`close_wait`). Other categories are plain notifications: read or
unread, in "Recent". `closable_by_recipient` is ignored for them.

### `notify`

```python
notify(recipients, category, key, title, body, link,
       container=None, closable_by_recipient=False) -> list[str]   # ids kept
```

- `recipients`: the ids of users (at most 500). One item per recipient,
  producer and key. A recipient id is the id that `call_subject()` gives for
  that user's own calls: the IAM principal id (`usr_…`) of a linked user, or
  the Nexus user id of a user of the old Nexus login who is not linked yet.
  Get it from `call_subject()` in the user's call, or from
  `IAMService.user_name(record)`. A raw `usr_…` id for a user who is not
  linked puts the item in an inbox that nobody reads.
- `key`: the producer's stable key for this notification, at most 200
  characters, one line. Use one key per wait (for example
  `agent_session/<session>/<request>`). A new wait uses a new key.
  **Never use a key again**: the retention job removes a closed wait 90 days
  after its last change, and after that a `notify` with the same key makes a
  new open wait.
  **Keys are each producer's own**: the producer is the calling principal
  (the service account's name, `engine` for core services), and it is part of
  the item id. Another producer's `approval:42` is another item, which this
  producer can neither change nor close. Core services all call as `engine`:
  start each key with the service's name.
- `title` (required, at most 200, one line: a line break becomes a space, as
  it is the email subject) and `body` (at most 1000, line breaks kept): short
  text with no secret. The push shows the first 120 and 240 characters on the
  lock screen.
- `link`: a path in the web app (`/workspace/...`), never a full URL or another
  site. Email adds the web app's base URL.
- `container`: the container the notification comes from (a workspace path),
  or none.

**Safe to do again.** When the item with that key is open, `notify` updates
its text and sends nothing again (no push, no new email). When it is closed,
`notify` changes nothing (until retention removes the closed item, see
`key`). When the feature is off, `notify` returns `[]`.

### `close`

```python
close(key) -> int   # how many items closed
```

Closes the open items with that key **of the calling producer** for all
recipients: one admin approves, and the wait goes from the inbox of each
admin. It clears their pending email. Closing again does nothing. Call it
when the wait gets its answer, as the same principal that notified.

### Who may notify

| Caller | `Notify`, `Close` |
|---|---|
| The engine (core services in the same process) | yes |
| A module's service account | only with `notification:Notify` / `notification:Close` in its approved manifest (`default_manifest` asks for these two only) |
| Nexus (`api`) as itself | yes (`api` holds `notification:*` as for every kernel service) |
| A user, or `api` for a user | no: a user cannot notify another user, and sends a test only to themselves (`send_test`) |

A core service serving a user's request runs in that user's call context: it
calls `notify` and `close` as the engine, inside
`as_service_account("engine")`, else the user's rights apply and the call is
refused. A module calls the SDK facade (`services.notification.notify(...)`,
dependency `"notification"`), as itself.

### Push text and links

Push text is short and has no secret: the lock screen shows it. Each push has
the title, the body, the link, the item id and a tag. The tag is the item id,
not the key: keys are unique per producer only, and a notification on the
device replaces the one with the same tag. A push is at most 3993 bytes of
JSON: a longer one drops its body, then drops its link (the page opens the inbox); if it is still too
long, no push goes. A message that cannot be encrypted is a failure and never
removes a device; only invalid subscription keys, a 404 or a 410 do. There is no
silent push (iOS needs a visible notification for each push): a wait closed
later stays on the phone until the user opens it, and its link shows the
current state.

## The inbox (the caller's own)

```python
list_needs_you(limit=50, cursor=None) -> InboxPage   # open waits, oldest first
list_recent(limit=50, cursor=None) -> InboxPage      # every other item, newest first
get(id) -> Notification
counts() -> Counts            # open waits; unread items that are not closed
mark_read(ids=None, all=False) -> int
close_wait(id) -> Notification
get_preferences() / set_preferences(preferences) -> Preferences
list_devices() / add_device(endpoint, p256dh, auth, label="") / remove_device(id)
vapid_public_key() -> str     # the applicationServerKey for PushManager.subscribe
send_test() -> Notification   # a closable needs_you wait, link /account/notifications
```

The inbox is always the caller's (`call_subject()`): never a request field.
Another user's item answers `NotificationNotFound`. Cursors are opaque.
`list_devices` and `add_device` never return the browser's keys.

A device endpoint must be `https` on a known push service (`push_hosts`:
FCM, Mozilla, Apple, Windows by default), so a user cannot make the server
send requests to another host. At most 20 devices per user.

## Delivery

- **Gate.** When the platform stops offering the feature, nothing goes: a
  push scheduled before is dropped, and the email job sends nothing. The job
  keeps `email_due_at` as it is: if the platform offers the feature again, an
  item still unread (and open, for a wait) gets its email at the next run.
- **Push** goes outside the producer's call (a small thread pool in the owner
  process): a slow push service never slows `notify`. A pending push is lost
  if the process stops; the email is the fallback. Each push is encrypted
  (RFC 8291, `aes128gcm`) and signed with VAPID (RFC 8292), with a TTL (24 h
  by default) and urgency `high` for `needs_you`, `normal` for the others. A
  404 or 410 removes the device. A 429 or 5xx is tried again up to 3 times
  (Retry-After, else 1 s then 2 s). Other failures count on the device
  (`failures`); a success sets `last_success_at`. The outcome is written with
  a compare-and-set on the device as it is stored then, so a device the user
  removed during a slow push stays removed. `shutdown()` stops the pool
  (pushes waiting are dropped) and closes the HTTP client.
- **VAPID key.** Made at the first start (`configure`), or at the first need,
  and kept in the secret service as `notification/VAPID_PRIVATE_KEY`; the
  public key is derived from it. The value is never logged. The secret
  service has no create-only write: two engines at the same first start can
  each write a key, and the one written last stays. Each engine reads the key
  again after 5 minutes, so both then use the stored one. A device added with
  another key (`application_server_key`) gets no push: the user turns push on
  again.
- **Email.** `notify` sets `email_due_at` (now plus the delay, 15 minutes by
  default) only when the recipient's Email switch is on for the category.
  `mark_read` and `close` clear it. The job `notification_email` runs each
  minute: it claims each due item with a compare-and-set write of
  `emailed_at` (so a second run sends nothing), and mails it from the default
  sender (`from_email=""`) when it is still unread, still open for a wait,
  and the switch is still on. The address is the user's email in IAM. The
  email has the title, the body, the link (base URL plus path) and the line
  "Change this in Account › Notifications". A failed send is tried again 5
  minutes later, 3 times at most; if the item changed meanwhile (new text),
  it is read again, and it is due again while it is unread and open.
- **Retention.** The job `notification_cleanup` runs each day: it removes
  items read or closed whose last change (`updated_at`: read, closed, new
  text) is more than 90 days old. A wait open for months stays in "Recent"
  for 90 days after it closes. Open waits and unread items stay.
- **Live.** After each change the service publishes on the bus (pub/sub,
  topic `notification`, routing key the recipient's principal id) a small
  JSON message: `{"recipient", "change", "id", "counts": {"open_waits",
  "unread"}}`, `change` one of `created`, `updated`, `read`, `closed`. No
  text. Each Nexus API process relays it to the Socket.IO room
  `user:<principal id>`.

The jobs are kernel jobs (`NOTIFICATION_JOBS_OWNER`, `naas_abi_core.notification`),
hosted by the serving engine in NATS mode only.

## The gate and the engine

The gate (`INotificationGate.enabled()`) says whether the platform offers the
feature (Nexus's feature key `notifications`). It is closed when nothing wires
it, and a gate that raises is closed. Nexus calls, at start:

```python
engine.configure_notifications(gate=..., base_url=settings.frontend_url)
```

(`Engine.configure_notifications`, also on the unlocked `EngineProxy`). It
configures the engine's own service (the owner), makes the VAPID key if
needed, and returns False on a client engine, which has none.

Only a Nexus that runs on the engine that owns the service sets the gate and
the base URL. On another topology (Nexus on a client engine, or no Nexus) the
gate of the owner stays closed: `notify` keeps nothing, and no push or email
goes.

`services.notification` is loaded on demand: always in NATS mode, else when a
module declares `NotificationService`. It pulls in the document, email, bus and
secret services. `IEngine.Services.notification` is the owner on the serving
engine and a NATS facade in modules' dependencies and on a client engine
(`notification_owner()` returns the owner or None).

Configuration (every field has a default, so none is needed):

```yaml
services:
  notification:
    store: document          # or memory
    email_delay_minutes: 15
    retention_days: 90
    push_ttl_seconds: 86400
    push_hosts: [fcm.googleapis.com, android.googleapis.com,
                 updates.push.services.mozilla.com, "*.push.services.mozilla.com",
                 "*.push.apple.com", "*.notify.windows.com"]
    vapid_subject: null      # default: the base URL (https), else mailto:no-reply@localhost
```

## Storage

The document service only, namespace `naas_abi_core.services.notification`
(core namespaces are sealed to the engine, so no module reads them), used as
the engine (`own_storage`): callers are authorized on the notification
catalog, not on its storage.

- `items`: one document per (recipient, producer, key), id
  `item_id(recipient, source, key)` (a hash), so a create is create-only and
  concurrent `notify` calls make one item. Indexed: `recipient`, `bucket`
  (`needs_you` for open waits, else `recent`), `key`, `source`, `unread`,
  `closed`, `created_at`, `updated_at`, `email_due_at`.
- `preferences`: one document per user. Missing: the defaults.
- `devices`: one document per subscription, indexed by `recipient`.

No Nexus SQL migration and no direct PostgreSQL.

## Authorization

The catalog is `iam_catalog.py`. Resource types: `inbox/<principal id>`
(opaque, personal, platform) and `service/-` (singleton).

| Operation | Action (level) | Resource | Self row |
|---|---|---|---|
| `list_needs_you`, `list_recent`, `counts` | `List` (list) | `inbox/<caller>` | yes |
| `get` | `Get` (read) | `inbox/<caller>` | yes |
| `mark_read` | `MarkRead` (write) | `inbox/<caller>` | yes |
| `close_wait` | `CloseWait` (write) | `inbox/<caller>` | yes |
| `get_preferences`, `vapid_public_key` | `GetPreferences` (read) | `inbox/<caller>` | yes |
| `set_preferences` | `SetPreferences` (write) | `inbox/<caller>` | yes |
| `list_devices` | `ListDevices` (list) | `inbox/<caller>` | yes |
| `add_device` | `AddDevice` (write) | `inbox/<caller>` | yes |
| `remove_device` | `RemoveDevice` (write) | `inbox/<caller>` | yes |
| `send_test` | `SendTest` (write) | `inbox/<caller>` | yes |
| `notify` | `Notify` (write) | `inbox/<recipient>`, each | no |
| `close` | `Close` (write) | `service/-` | no |

Every user holds the self rows on their own inbox through `builtin.self`.
`NotificationService` checks every operation when it is wired with IAM (the
owner); the NATS facade checks nothing, and the owner checks as the request's
verified caller. Errors over NATS: `PERMISSION_DENIED`, `NOT_FOUND`,
`INVALID_ARGUMENT`, `NOTIFICATION_NOT_FOUND`, `NOT_CLOSABLE`,
`DEVICE_NOT_FOUND`, `PUSH_NOT_CONFIGURED`, `NOTIFICATIONS_DISABLED`,
`CONFLICT` (retryable).

## Audit events

Each write action names its event in `ActionSpec.events` (catalog version 2),
and each event type names its action back (`abi:realizesAction`). The events
go through `EventService.emit` (never raised; none when no event service is
wired):

| Operation | Event | Fields |
|---|---|---|
| `notify` (each item made or changed) | `NotificationSent` | recipient, id, category, key, producer, container |
| `close` (one or more closed) | `NotificationsClosed` | key, producer, count |
| `mark_read` (one or more read) | `NotificationsRead` | count |
| `close_wait` | `NotificationWaitClosed` | id, category, key, producer |
| `set_preferences` | `NotificationPreferencesSet` | the categories it names |
| `add_device`, `remove_device` | `PushDeviceAdded`, `PushDeviceRemoved` | the device id |
| `send_test` | `NotificationTestSent` | id |

No event holds a title, a body, a link, a push endpoint (a capability URL),
a push key or a device label. A notify of the same item with the same text,
or a refused call, records nothing.

## Tests

```bash
uv run pytest libs/naas-abi-core/naas_abi_core/services/notification/NotificationService_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/notification/webpush_test.py
# Memory and SQLite documents; PostgreSQL documents with DOCUMENT_TEST_POSTGRES_DSN set:
uv run pytest libs/naas-abi-core/naas_abi_core/services/notification/tests/notification_store__generic_test.py
# In process and over NATS (needs nats-server on PATH): the contract of the domain, then who may do what:
uv run pytest libs/naas-abi-core/naas_abi_core/services/notification/tests/notification__domain__generic_test.py --import-mode=importlib
uv run pytest libs/naas-abi-core/naas_abi_core/services/notification/tests/notification_authorization_test.py --import-mode=importlib
uv run pytest libs/naas-abi-core/naas_abi_core/services/notification/tests/notification_events_test.py
uv run pytest libs/naas-abi-sdk/tests/test_notification.py
```

## Adding a store

1. Implement `INotificationStore` in `adapters/secondary/`.
2. Writes with a version are compare-and-set; version 0 is create-only; a lost
   write raises `StoreConflict`. `update_device` never writes a device that
   was removed.
3. Add it to the `store` fixture of `tests/notification_store__generic_test.py`.
