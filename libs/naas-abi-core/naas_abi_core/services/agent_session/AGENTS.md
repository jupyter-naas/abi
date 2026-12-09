# Agent Session Service — AGENTS.md

> Scope: `libs/naas-abi-core/naas_abi_core/services/agent_session/`. Canonical reference for agents.

## Purpose

ABI's one agent system. Every agent speaks the
[Agent Client Protocol](https://agentclientprotocol.com) (ACP), protocol
version 1, through the Python library `agent-client-protocol` 1.1.0 (pinned).
A **session** is one ACP session of one agent profile, owned by one person. A
**turn** is one prompt and the agent's work until its stop reason. An **event**
is one stored item of a session, with a sequence number `seq`.

- A turn has **no time limit** and no "no event" limit: it can last hours, and
  a wait for an answer can last days.
- The service, not the browser, holds the stream to the agent: a closed
  browser does not stop a turn. A client reads the events again from a `seq`.
- Events are **typed** (below) and stored in the Document Service, one
  document each, numbered 1..n with no gap.
- The service is **off unless configured** (`services.agent_session`).
- An **enrolled machine** is one of a person's computers that runs `abi-node`:
  it has its own service account and key, and its node answers the engine on
  its own NATS subtree ("Machines" below). A session runs on ABI (hosted) or,
  when its start names one (`machine_id`), on one of its owner's enrolled
  machines: jailed in the node's sandbox, or directly as the owner when
  everyone allows it ("Sessions on a machine" below).
- A **profile** picks a **program** of the engine configuration (Claude Code,
  OpenCode, ...), a model, tools, a prompt, a mode and where it runs. Built-in
  profiles come from the engine configuration; a workspace's admins make its
  own. A session starts only with a model its workspace offers ("Programs and
  profiles" below).
- The owner can **take over** a session: the agent's own TUI runs on a PTY in
  the same sandbox and on the same ACP session, the owner works in it from
  browser tabs, then gives it back ("Terminal takeover" below).

## Files

```
agent_session/
├── AgentSessionPorts.py        # domain: Session, states, events, errors, ports (no adapter import)
├── AgentSessionService.py      # the operations, IAM checks, EventStream
├── AgentSessionRunner.py       # the ACP runner: its own asyncio loop thread
├── MachinePorts.py             # machines: Machine, codes, errors, the Machines/MachineStore/MachineAccounts ports
├── MachineService.py           # codes, enrolment, list, get, remove, heartbeats
├── ProfilePorts.py             # programs, profiles, their checks; ProfileStore, OfferCheck, CredentialDelivery
├── ProfileService.py           # ProfileCatalog (the resolver) and the profile operations, with IAM
├── McpKeyPorts.py              # the session key of ABI's MCP tools: its resource, its scope, the McpSessionKey port
├── acp_transport.py            # ACP's Transport seam over the port's byte stream (NDJSON)
├── terminal.py                 # terminal takeover: one PTY's hub, its tabs, the ring buffer
├── iam_catalog.py              # the agent_session:* actions
├── ontologies/modules/AgentSessionEventOntology.{ttl,py}   # audit events
├── adapters/agent_session_nats_contract.py  # subjects, auth header, error codes (both NATS sides)
├── adapters/agent_session_codec.py         # sessions, events, prompts, answers <-> agent_session.v1
├── adapters/primary/
│   └── agent_session__primary_adapter__NATS.py  # the serving engine's service over NATS, and follow
├── adapters/secondary/
│   ├── AgentSessionSecondaryAdapterNATSClient.py  # AgentSessions over NATS (a client engine)
│   ├── terminal_nats_stream.py             # a terminal tab of a remote engine (app.v1 frames)
│   ├── SessionStoreDocumentAdapter.py      # default store: the Document Service
│   ├── SessionStoreInMemoryAdapter.py
│   ├── MachineStoreDocumentAdapter.py      # machines and enrol codes in the Document Service
│   ├── MachineStoreInMemoryAdapter.py
│   ├── machine_codec.py                    # machines and codes <-> documents, with _schema
│   ├── MachineAccountsIAMAdapter.py        # the machine's service account and key, as the engine
│   ├── session_codec.py                    # documents <-> domain, with _schema
│   ├── ProfileStoreDocumentAdapter.py      # workspace profiles in the Document Service
│   ├── ProfileStoreInMemoryAdapter.py
│   ├── profile_codec.py                    # profiles, and a session's profile copy <-> documents
│   ├── CredentialDeliveryAdapters.py       # in memory (tests), local (single-user development)
│   ├── McpSessionKeyAdapters.py            # session keys: the engine's IAM (default), in memory (tests)
│   ├── OpenShellSandboxAdapters.py         # one OpenShell sandbox per session: transport, sandboxes, credentials
│   ├── AgentTransportLocalProcessAdapter.py  # development only
│   ├── AgentTransportInMemoryAdapter.py      # tests: agents as coroutines
│   ├── AgentTransportMachineAdapter.py       # agents on enrolled machines (node/v1), and the routing
│   ├── LivePublisherAdapters.py            # bus (default) and in memory
│   ├── StaticAdapters.py                   # no-op waits, a static offer, fake clock and ids
│   └── WaitNotifierNotificationAdapter.py  # waits in the owner's "Needs you" inbox
├── testing/fake_acp_agent.py   # a fake ACP agent (python -m ...)
└── tests/
    ├── agent_session__session_store__generic_test.py   # SessionStore contract
    ├── agent_session__profile_store__generic_test.py   # ProfileStore contract
    ├── agent_session_profiles_test.py        # the offer check, the profile copy, prompts, credentials, CRUD
    ├── agent_session_mcp_keys_test.py        # session keys: mint, revoke, renew, the route's check, ask
    ├── agent_session_transport__generic_test.py        # AgentTransport contract (PTY cases too)
    ├── agent_session_takeover_test.py        # terminal takeover in process
    ├── agent_session_takeover_nats_test.py   # terminal takeover over NATS
    ├── AgentSessionService_test.py
    ├── agent_session_restart_test.py
    ├── agent_session_authorization_test.py   # in process and over NATS
    ├── agent_session_sdk_test.py             # a module through the SDK, over NATS
    ├── agent_session__machine_store__generic_test.py   # MachineStore contract
    ├── agent_session_machines_test.py        # codes, enrolment, visibility, removal, heartbeats
    ├── agent_session_machines_nats_test.py   # the same over NATS, and the authorization contract
    ├── agent_session_on_machines_test.py     # sessions on a machine: the real node and the fake agent
    ├── abi_node.py                           # the real abi-node server and the fake gateway, in the test
    ├── machine_support.py                    # a real IAM, two people and a platform admin
    ├── nats_support.py                       # the service on a local nats-server
    └── support.py
```

## Session

Document `sessions/<session id>` (`_schema` 1), written with `if_version`:
id, owner (principal id), workspace id, container (the IAM container of the
start call), profile id, title, state, ACP session id, agent info (name,
version, protocol version, `loadSession`), mode, current turn id, open
requests (id and kind), `last_seq`, runner (the engine instance id that runs
its agent, or none), created, updated and last-activity times, and the
machine it runs on (`machine_id`, none on ABI) with its mode (`direct`, the
mode it got, not the one asked), its sandbox (`environment_id`, an
environment of `coding_environment`, set at its first start and kept as a
record after the sandbox goes), and the `repository` and `branch` cloned into
that sandbox. It also keeps a **copy of its resolved
profile** (`profile`: the program's command, environment, model, prompt and
the names of its secrets, never a value): a change or a delete of the profile
does not change a session that runs, and a resume starts the same agent.
While it is taken over it has a `lease` (the holder, since when, the writer
tab, the last time a tab came or left); an `import_mark` (the count of the
ACP history at the takeover and the digest of its last update) waits for the
import of the TUI's turns. Neither holds a terminal byte.

| State | Meaning |
|---|---|
| `starting` | the agent process starts (`session/new`), or loads the session again (`session/load`) |
| `idle` | agent live, no turn |
| `running` | a turn runs |
| `waiting` | a turn waits for a permission or a question |
| `taken_over` | the owner works in the agent's own TUI ("Terminal takeover"); prompts are refused (`TAKEN_OVER`) |
| `stopped` | no live agent (idle stop, engine restart, agent exit); a prompt or a resume starts it again. `get` reads `starting` from the resume or prompt on, in the engine that brings the agent up: the store says `stopped` until the agent comes up, and the session has not ended. Only `get` does it: `list`, `list_all` (whose `state` filter is the stored state) and the events give the stored `stopped` |
| `closed` | read only |
| `failed` | the first start failed; read only, with an `error` event |

## Operations (`AgentSessionService`)

| Operation | What it does |
|---|---|
| `start(workspace_id, profile_id, title?, prompt?, machine_id?, direct?, repository?, branch?)` | Checks `StartSession`, the machine ("Sessions on a machine"), the `repository` and `branch` names ([Sandboxes](#sandboxes); `INVALID_REQUEST`), `UseProfile` on the profile, the profile itself and the workspace's offer (the feature and the profile's model: a refusal is a 403 at once, no session, no agent), and the live-agent limit; writes the session (`starting`) with its profile copy and returns at once. In the background: open the transport, `initialize`, `session/new`, `session/set_mode` if the profile names a mode, then the first prompt if given. |
| `prompt(session, content)` | Returns the turn id at once; the turn runs in the background. On `stopped`, it resumes first. A turn running: `TURN_RUNNING`. |
| `answer(session, request_id, Answer)` | A permission takes an offered `option_id`; a question takes `action` (`accept` with `content`, `decline`, `cancel`). Not open: `REQUEST_NOT_OPEN`; an option not offered: `INVALID_ANSWER`. |
| `cancel(session)` | Sends `session/cancel` and answers each open request with `cancelled`, as ACP requires. The turn ends with the agent's `cancelled`. A turn not sent to the agent yet ends at once with `cancelled`. No turn: nothing (returns False, no audit event). A process that does not run the runner: `UNAVAILABLE`. |
| `resume(session)` | On `stopped`: open the transport, `initialize`, `session/load`. The updates that `session/load` sends again are dropped (they are stored). No `loadSession`: `RESUME_UNSUPPORTED`, the session stays `stopped` and readable. A live agent: nothing. |
| `close(session)` | Ends a running turn (`cancelled`), closes the waits, stops the agent, state `closed`. Can be done again. |
| `list(workspace_id?, state?, cursor, limit)`, `list_all(...)`, `get(session)` | The caller's own sessions, newest first; `list_all` is every user's (admin). |
| `events(session, after_seq, limit)` | A page of stored events, in `seq` order. |
| `stream(session, after_seq)` | An `EventStream`: stored events after `after_seq`, then live ones, with no gap and no duplicate. |
| `list_profiles(workspace_id)`, `get_profile(id, workspace_id)` | The built-in and workspace profiles the caller may list (`ProfileView`: the profile, `usable`, `model_offered`). |
| `create_profile(id, spec, workspace_id)`, `update_profile(id, spec, workspace_id, version?)`, `delete_profile(id, workspace_id, version?)` | A workspace's own profiles (a workspace admin), with compare-and-set on `version`. A built-in profile is read-only. |
| `mcp_session(resource)` | For ABI's MCP route, in process: the live session a session key is bound to (the `resource` of the verified key or token). It must be the session's **current** key; else `MCP_KEY_REFUSED` (401). See [ABI's tools](#abis-tools-mcp-and-the-session-key). |
| `take_over(session, cancel_turn?)` | The owner runs the agent's own TUI on a PTY, in the same sandbox and on the same ACP session; returns the session `taken_over`. A running turn refuses (`TURN_RUNNING`) unless `cancel_turn`. Not done in 90 s: `TERMINAL_TIMEOUT` (it goes on). See [Terminal takeover](#terminal-takeover). |
| `give_back(session)` | Stops the TUI, starts the agent again with `session/load`, and imports the TUI's turns as events (`source: terminal`). Returns the session once the agent is up, or `starting` when it is not up 90 s after the call (the events follow). Not taken over: `NOT_TAKEN_OVER`. |
| `attach_terminal(session, cols, rows)` | One browser tab on the TUI (`TerminalStream`): the output, the status, input from the writer only. Checks the caller's use of the feature, as a prompt does. Not taken over: `NOT_TAKEN_OVER`. |
| `ask(session, message, choices?)` | The MCP tool `ask`: checks `AskUser` (the owner only), writes a `question` event and opens its wait, as `elicitation/create` does; returns the request id at once. Only during a turn (`NO_TURN`). The owner answers with `answer`. |

Errors (`AgentSessionPorts.py`) carry a wire `code` and an HTTP `status`:
`TURN_RUNNING` 409, `REQUEST_NOT_OPEN` 409, `RESUME_UNSUPPORTED` 409,
`SESSION_CLOSED` 409, `INVALID_ANSWER` 422, `INVALID_REQUEST` 422 (a prompt
that is not text blocks), `CAPACITY` 503, `PROFILE_NOT_FOUND` 404,
`INVALID_PROFILE` 422, `PROFILE_EXISTS` 409, `PROFILE_READ_ONLY` 409 (a
built-in profile), `PROFILE_CONFLICT` 409 (a stale `version`),
`MODEL_NOT_OFFERED` 403 (its message names the model), `FEATURE_NOT_OFFERED`
403,
`UNAVAILABLE` 503 (this engine does not run the runner), `NO_TURN` 409 (`ask`
with no turn), `MCP_KEY_REFUSED` 401 (a session key that is not the session's
current one), `TAKEN_OVER` 409 (a prompt, a resume or a second takeover of a
taken-over session), `TAKEOVER_UNSUPPORTED` 409 (no TUI in the profile's
program, an agent that cannot load its session, a session on a machine),
`NOT_TAKEN_OVER` 409, `TERMINAL_TIMEOUT` 504 (a takeover or a give-back that
the engine did not end in `TERMINAL_ENGINE_SECONDS`, 90: it goes on, read the
session), and
`SessionNotFoundError` (a `ResourceNotFoundError`, 404). A caller who sees a
session but cannot act on it gets `PermissionDeniedError` (403). On a
machine: `MachineNotFoundError` (404), `MACHINE_REMOVED` 409,
`MACHINE_OFFLINE` 409 and `DIRECT_MODE_OFF` 409 (`MachinePorts.py`).

**The stream.** `EventStream` subscribes first, reads the store from
`after_seq`, then takes live events in `seq` order and drops a `seq` it sent.
A live event past the next `seq` (a lost message) makes it read the store
again, and so does `stream_poll_seconds` (15) with no live event: a lost last
message is late, never lost. It ends right after the `status` event of `closed` or
`failed`. When the store has nothing more and the session is closed or
failed, it reads the store once more (the last events are stored before the
state moves), sends them, and ends. `read(timeout)` returns None on a timeout
(for keep-alives). Short timeouts cost no store read: the store is read again
once `stream_poll_seconds` pass with no store read and no live event, however
the reads are timed (a quiet time longer than that, then live events, still
gives them). The quiet time counts from the end of the last store read, and
the caller's deadline is checked first: a store read slower than
`stream_poll_seconds` never keeps `read(timeout)` past its deadline.

## Events

Collection `events`, id `<session id>#<seq, 20 digits>`, create-only. Each
event: session id, `seq`, `at` (UTC), turn id (or none), kind, data,
`_schema`. The runner writes the event first, then moves the session's
`last_seq` to it by compare-and-set, then publishes it live. Live is best
effort; the store is the truth.

| Kind | Data | From ACP |
|---|---|---|
| `status` | `state`, `detail` | the service |
| `user_message` | `content` blocks (text) | the prompt |
| `text` | `role` (`agent`, `thought`), `text` | `agent_message_chunk`, `agent_thought_chunk`, merged for up to `text_merge_ms` (250) or `text_merge_bytes` (4096) |
| `tool_call` | `tool_call_id`, `title`, `kind`, `status`, `input`, `output`, `content` (text, terminal, diff paths), `locations`; `update: true` with the changed fields only | `tool_call`, `tool_call_update` |
| `diff` | `tool_call_id`, `path`, `old_text` (none for a new file), `new_text` | tool call content of type `diff` |
| `plan` | `entries` (`content`, `priority`, `status`), the whole plan each time | `plan` |
| `permission` / `permission_answer` | `request_id`, `tool_call_id`, `title`, `options` (`id`, `name`, `kind`) / `outcome` (`selected` with `option_id`, or `cancelled`), `by` | `session/request_permission` |
| `question` / `question_answer` | `request_id`, `message`, `schema` (form) or `url`, `tool_call_id` / `action` (`accept`, `decline`, `cancel`), `content`, `by` | `elicitation/create` |
| `usage` | `context` (`used`, `size`) and `cost` (`amount`, `currency`), or `tokens` (`input`, `output`, `total`, `thought`, `cache_read`, `cache_write`) | `usage_update`, or the prompt answer's `usage` |
| `mode` | `mode` | `current_mode_update` |
| `turn_start` / `turn_end` | `turn_id` / `turn_id`, `stop_reason`: ACP's `end_turn`, `max_tokens`, `max_turn_requests`, `refusal`, `cancelled`, or the service's `interrupted`, `error` | `session/prompt` and its answer |
| `takeover` | `by`, `turn_cancelled` | the service |
| `give_back` | `reason` (`button`, `tui_exit`, `no_browser`, `engine_stop`, `close`, `error`), `by`, `import` (`done`, `skipped`, `none`), `count` (the events imported) | the service |
| `error` | `code` (`start_failed`, `resume_failed`, `agent_exit`, `acp_error`, `internal_error`, `offer_refused`), `message`, `stderr` (a short tail); for `offer_refused`, `reason` (`MODEL_NOT_OFFERED`, `FEATURE_NOT_OFFERED`) and the `turn_id` refused | the service |

- `by` is the principal that answered, or `service` for what the service
  closed itself (a turn's end, a restart).
- The TUI's turns, imported at the give-back, are `user_message`, `text`,
  `tool_call`, `diff`, `plan`, `usage` and `mode` events with `source:
  "terminal"` in their data and no turn id.
- Other ACP updates (`available_commands_update`, ...) are not stored.
- An event is at most `max_event_bytes` (256 KiB) of JSON: the longest strings
  are cut, and the data gets `truncated: true`. Values are made portable for
  the document store (no NUL, integers within 64 bits).

## Runner (`AgentSessionRunner.py`)

- Its own asyncio loop thread, in **one process** only. In NATS mode, the
  engine that holds the lease starts it (`start_runner(instance_id)`, at load
  or after a handover) and stops it (`stop_runner()`) in `Engine.shutdown`
  **before** the lease release. **Without NATS**, `Engine.load` starts no
  runner: the API process asks for it (`Engine.serve_agent_sessions()`, in
  `apps/api/api.py`). A CLI command or a script that loads the engine with the
  same configuration has no runner (its calls give `UNAVAILABLE`): a second
  runner would take the first one's sessions for a crash's leftovers.
- **ACP methods.** To the agent, stable methods only: `initialize`,
  `session/new`, `session/load`, `session/set_mode`, `session/prompt`,
  `session/cancel`. From the agent: `session/update`,
  `session/request_permission`, and `elicitation/create` (unstable in schema
  v1.35.0) when the agent sends it. The client declares no `fs` and no
  `terminal` capability (agents use their own tools in their sandbox), and
  declares **form elicitation**. The library answers an incoming unstable
  method with "method not found" unless `use_unstable_protocol` is on, so the
  client connection turns it on; the client still sends only stable methods.
  `usage_update` is used when the agent sends it; the service works without it.
- **One writer.** While a session names this runner, only it writes the
  session's events. When an event's `seq` is taken, the runner reads the
  stored session: if it still names this runner (an append of its own was
  stored, but its reply was lost), the runner skips the write when the stored
  event is this very one, else writes it after the newest stored event. If
  the session names another runner, or none, the live session is **fenced**:
  the agent stops and nothing more is written. A session write is fenced the
  same way. A failed session write keeps its change in memory, so the next
  event follows the one stored. Each new live session starts from the stored
  session at its newest stored event.
- **A turn ends once.** The turn is done as soon as its `turn_end` is stored,
  before the session write; a start of the agent, or an adoption, that finds
  an open turn whose end is stored only clears it.
- **Nothing after a final status.** Once a session's `closed` or `failed`
  status is written, every later write for it is refused: an idle stop, a
  recovery or an agent exit that ends after a close writes nothing.
- **Turns wait for the agent.** A prompt reserves its turn at once
  (`TURN_RUNNING` from then), and the turn starts only when the agent is up.
  If the start (or the `session/load`) fails, or a cancel comes first, the
  turn is written whole (`turn_start`, `user_message`, `turn_end` with `error`
  or `cancelled`) and never reaches the agent; a cancel then leaves the agent
  to come up. The replayed updates of `session/load` are dropped until the
  load ends, not later.
- **A live session that stops is never reused.** An idle stop, an agent exit,
  a failed start or an error marks it as stopping before it awaits anything; a
  prompt or a resume then starts a new agent, which waits until the old one
  has written its last event.
- **Unexpected errors** (a store error, a bug) in a turn, a callback of the
  agent or the text merge never leave a session `running`: the runner stops
  the session's tasks and agent, writes `error` (`internal_error`) and the
  turn's end, and sets `stopped`. One recovery per live session, as a task of
  it (a close or an interruption cancels it). When the store cannot take
  those writes either, the stored session keeps its turn open; the next
  start of its agent ends that turn (`interrupted`) and closes its requests
  first.
- **No turn deadline.** **Idle stop:** an agent with no turn and no open
  request for `idle_stop_seconds` (1800) stops; the session becomes `stopped`
  (checked each `idle_check_seconds`, 30).
- **Limit:** `max_live_agents` (8) live agents per engine. Over it, `start`,
  `prompt` on `stopped` and `resume` give `CAPACITY`.
- **Engine shutdown:** each running turn ends with `interrupted`, open requests
  are answered `cancelled`, waits close, agents stop, `runner` is cleared; a
  session becomes `stopped` (or `failed` if it never had an ACP session).
- **A new runner** treats each session in a live state that it does not hold
  as a crash leftover. It first claims it (`runner` = its own id, with
  `if_version`), so a runner of the old engine that still runs is fenced at
  its next write; then it reads past `last_seq` by key, ends the turn with
  `interrupted`, closes the requests and the waits, and sets `stopped`.
  `stop()` also stops an agent that is still opening. The next prompt (or a
  resume) starts the agent again with `session/load`.
- **Agent exit.** During a turn: `error` (`agent_exit`, exit status, stderr
  tail), `turn_end` with `error`, state `stopped`. While idle: `error`, then
  `stopped`.
- Background work runs with the caller's `CallContext` (the owner's); the
  store and the bus are the service's own storage (`own_storage`).

## Ports

| Port | Adapters |
|---|---|
| `SessionStore` | `SessionStoreDocumentAdapter` (namespace `naas_abi_core.services.agent_session`, collections `sessions` and `events`; indexes `owner`, `workspace_id`, `state`, `created_at` and `session_id`, `seq`), `SessionStoreInMemoryAdapter` |
| `AgentTransport` | `AgentTransportLocalProcessAdapter` (development), `AgentTransportInMemoryAdapter` (tests), `AgentTransportMachineAdapter` (enrolled machines, over `node/v1`), `AgentTransportRoutingAdapter` (a launch spec with a `machine_id` to the machine adapter, else the default), `AgentTransportOpenShellAdapter` (the session's OpenShell sandbox, see [Sandboxes](#sandboxes)). |
| `LivePublisher` | `LivePublisherBusAdapter` (topic `agent_session`, routing key = session id; one bus subscription per process, to `#`, fanned out locally), `LivePublisherInMemoryAdapter`. The topic carries every user's sessions, and the bus checks no subscriber: it is a **reserved topic root** (`iam/broker.py` `RESERVED_TOPIC_ROOTS`), so no module manifest can be granted it, even approved. Clients read events through `events`/`stream` (`ReadEvents`). |
| `WaitNotifier` | `WaitNotifierNotificationAdapter` (default: the engine's notification service, see [Waits](#waits)); `WaitNotifierNoopAdapter`; `WaitNotifierRecordingAdapter` for tests |
| `ProfileResolver` | `ProfileCatalog` (`ProfileService.py`): the engine configuration's programs and built-in profiles, and the workspace profiles of a `ProfileStore` |
| `ProfileStore` | `ProfileStoreDocumentAdapter` (the same namespace, collection `profiles`, id `<workspace id>:<profile id>`, index `workspace_id`; compare-and-set on `version`), `ProfileStoreInMemoryAdapter`. Contract: `tests/agent_session__profile_store__generic_test.py` |
| `OfferCheck` | Registered by the host that knows the workspaces' offers (Nexus, at its start: `register_offer_check`); `OfferCheckStaticAdapter` for tests. No adapter: every check refuses |
| `CredentialDelivery` | How an agent gets its profile's secrets and its session key (`mcp_headers`, `rotate`; `rotates_live` says whether it can change the key under a live agent): `CredentialDeliveryInMemoryAdapter` (tests), `CredentialDeliveryLocalAdapter` (`single_user_development` only: the secret service's values, by name, into the local agent's environment; the real key in the header; no rotation), `CredentialDeliveryOpenShellAdapter` (credentials of the session's sandbox: placeholders only, the key rotates under the live agent; see [Sandboxes](#sandboxes)) |
| `McpSessionKey` | `McpSessionKeyIAMAdapter` (default: personal keys of the session's owner, made and revoked by the engine's IAM as `engine`), `McpSessionKeyInMemoryAdapter` (tests) |
| `SessionSandboxes` | `SessionSandboxesOpenShellAdapter`: one sandbox for each session, through `coding_environment` ([Sandboxes](#sandboxes)). None: no sandbox |
| `Clock`, `Ids` | `SystemClock`, `RandomIds`; `FakeClock`, `SequentialIds` |
| `MachineStore` | `MachineStoreDocumentAdapter` (the same namespace, collections `machines` (indexes `owner`, `state`, `created_at`, `subject_token`) and `machine_codes` (index `owner`)), `MachineStoreInMemoryAdapter`. Contract: `tests/agent_session__machine_store__generic_test.py` |
| `MachineAccounts` | `MachineAccountsIAMAdapter`: the engine's IAM, as `engine` |
| `DirectModeSwitch` | `DirectModeSwitchStaticAdapter` (default: off). Whether the organisation allows direct mode on enrolled machines |
| `MachineNetworkPolicy` | `MachineNetworkPolicyStaticAdapter` (default: empty, no egress). The network policy of a jailed session's sandbox |

`SessionStore` contract: `create_session` is create-only; `put_session` is a
compare-and-set on `session.version`; `append_event` is create-only and its
`seq` must follow the newest stored event (1 first), else `StoreConflict`;
lists are newest first by `created_at`, paged by an opaque cursor;
`sessions_in_states`; `newest_seq` reads past a lagging `last_seq` by key.

### The `AgentTransport` contract

A sandbox adapter builds to this, and runs
`tests/agent_session_transport__generic_test.py` with the fake agent.

- `open(LaunchSpec)` starts **one** agent process and returns an
  `AgentConnection`: a duplex byte stream to its stdin (`write`) and stdout
  (`read`, `b""` at the end), ACP frames being newline-delimited JSON; a short
  tail of stderr (`stderr_tail`, for errors); the exit status (`exit_status`,
  `wait`); and `cwd`, the working folder as the agent sees it. The service
  wraps the stream in the ACP library's `Transport` seam (`acp_transport.py`).
- `LaunchSpec`: command, arguments, non-secret environment values, working
  folder (relative), an opaque `placement` for the adapter (for example a
  sandbox id), the owner and the session id, the workspace and container of
  the session, and the machine and mode (`machine_id`, `direct`). **Secrets are never in a launch
  spec**: an adapter that needs one gets it its own way (a credential granted
  to the sandbox).
- The same owner and session id open the same working folder each time, so
  `session/load` finds what the agent stored.
- `close()` stops the agent process **and every process it started**: a tool
  child can outlive its agent when the stream drops. It can be called again.
- `write` after the agent stopped raises `ConnectionError`.
- **A terminal.** `open(spec, terminal=TerminalSize(cols, rows))` starts the
  process on a PTY of that size: one byte stream both ways (stdout and
  stderr together), `stderr_tail` empty. `resize(cols, rows)` changes the
  PTY's size, and the process gets `SIGWINCH` (the PTY is its controlling
  terminal). A process opened with no terminal raises `NotImplementedError`
  on `resize`. `close` stops the TUI and every process it started, as for
  an agent. The contract test has these cases for the local-process, the
  in-memory and the OpenShell adapters (`ExecSandboxInteractive` with
  `tty`); the machine adapter refuses a terminal before anything goes to the
  node.

**Local process** (`local_process`): refuses to start without
`single_user_development: true` (the constructor and the engine configuration),
as the `local_directory` coding environment does. It runs the agent as the
engine's OS user, with no sandbox, in `<root>/<owner>/<session>` with its own
home `<root>/<owner>/<session>/.home` and `TMPDIR`, with the allow-listed
environment (`utils/process_environment.py`) plus the launch spec's values:
never the engine's own environment or provider keys. Each agent has its own
process group; `close` stops the group and every descendant (read from
`/proc`), first with SIGTERM, then SIGKILL.

## Sandboxes

With `transport.adapter: openshell` and `credentials: openshell`, each
session that runs on ABI (not on a machine) has **one OpenShell sandbox** of
its own. Three adapters of `adapters/secondary/OpenShellSandboxAdapters.py`
share it, over the engine's `coding_environment` (its OpenShell adapter).
**Each call acts for the session's owner**: the `engine` service account on
behalf of the owner, in the container of the session's start. A call fails
when the owner lost the right (no sandbox, a `start_failed` error).

**Its life.**

- At each start of the agent (the first start, a resume, a prompt on
  `stopped`), the runner calls `SessionSandboxes.ensure` **before the
  credentials**: it finds or makes the sandbox `<name_prefix><session id>`
  from the configured template (`coding_environment.provision`, which adopts
  the owner's sandbox of that name in that workspace), waits until it is
  ready, and records its `environment_id` on the session. The sandbox is
  **marked** `agent-session` (`provision(purpose=)`, in process only: no NATS
  call sets it). An environment of that name without the mark is never
  adopted: the start fails.
- `ensure` runs on threads of the runner's own (as many as
  `max_live_agents`): its ready wait (up to `ready_timeout_seconds`) never
  holds the loop's default pool.
- The sandbox **stays while the session is `stopped`** (idle stop, agent
  exit, engine restart): a resume finds its files and the agent's own session
  store.
- **A close deletes it**, and so does a **failed first start** (the session
  is `failed`). A failed resume leaves the session `stopped` and keeps it. A
  delete that fails is a warning, never a failed close.
- **A start that ends inside `ensure`** (a close during the provision or the
  ready wait, a ready wait that times out) has no `environment_id` yet: the
  delete finds the owner's marked sandbox of the session's name. A sandbox
  that `ensure` makes after a close is deleted once it is made, when the
  session is final by then.
- **The engine that takes the lease sweeps** (`_adopt_leftovers`, then
  `SessionSandboxes.sweep`): it lists every sandbox as `engine`
  (`ListAllEnvironments`), and deletes, for its owner, each **marked**
  sandbox of this prefix whose session is `closed`, `failed` or not in the
  store. A person's own environment whose name has the prefix has no mark:
  it stays. The template is not checked: a sandbox made before a change of
  it goes too. A session that cannot be read keeps its sandbox. A refused
  list is a warning: the next lease tries again.

**The agent process** (`AgentTransportOpenShellAdapter`):
`coding_environment.open_process` with argv `[command, *args]`, the launch
spec's own environment written in full (the sandbox's defaults go under it,
its credential placeholders over it; nothing of the engine's environment),
and the working folder `/sandbox/<repository name>` (or `/sandbox`), plus the
profile's `cwd`: relative, with no `..` segment (an absolute `cwd` is
refused, `..cache` is a name). `close` kills the process; the sandbox's wrapper
stops every process that it left (F6). A launch spec that holds a secret
value is refused. It passes the transport contract with the fake gateway.

**The secrets** (`CredentialDeliveryOpenShellAdapter.launch`): each filled
slot's secret goes to this one sandbox with `coding_environment.grant_secret`
(`GrantSecret` on the environment, `secret:Use` on the key, for the owner),
as the **provider type that the program's slot names** (`abi-claude-code`,
`abi-opencode-anthropic`), never a type of a request or of a workspace profile.
Each of these has one credential, the slot's variable, and one vendor's host:
the key reaches no other vendor. The
agent's environment holds a placeholder (`openshell:resolve:env:...`); the
sandbox's proxy puts the value in place at the provider's endpoints only, for
its binaries only. `launch` returns no value.

**The MCP key** (`mcp_headers`, `rotate`, `revoke`): the runner mints the
session key (`McpSessionKey`, see [ABI's tools](#abis-tools-mcp-and-the-session-key))
before the launch, for a profile with tools, and gives it to the adapter in
process. The key goes in **its own provider**
(profile `abi-mcp`, variable `ABI_MCP_KEY`, a bearer credential with a
stable placeholder), attached to this sandbox only
(`coding_environment.grant_credential`). The header of `session/new` and
`session/load` (server `abi`, `mcp_url`) carries the **placeholder**, read
from the sandbox (`credential_placeholder`): the agent never holds the key.
`rotate` gives a new value under the same placeholder
(`coding_environment.rotate_credential`: OpenShell's `UpdateProvider`, not
`RotateProviderCredential`, which starts a refresh that the gateway owns and
takes no value); a process that runs sends the new value at its next request
(about 8 s in a live check), well in the 60 s grace of the old key.
`rotates_live` is true; `rotate` returns false when the sandbox holds no MCP
grant (the agent stopped), and the runner backs off.
At the end of the agent (idle stop, close, failure, engine shutdown) `revoke`
detaches and deletes the MCP provider and the secrets' grants.

**The grants are read from the sandbox** (`coding_environment.credential_grants`:
its providers of kind `grant`), never kept in memory: `rotate` finds the MCP
provider there, and `revoke` takes each grant there. A grant whose revoke
fails stays in the sandbox and is tried again at the next `revoke`. The
engine that takes the lease after a crash revokes the grants of each session
that it moves to `stopped` (no agent runs there now). A revoke that fails at
a stop is a warning; the next start of the agent replaces each grant (one
for each variable), and the close deletes the sandbox with its providers.

**Egress.** `use_mcp_endpoint(mcp_url)`: the service sets it at
`set_services`. The host of `mcp_url` goes on the allow-list of new sandboxes
for the agent binaries (`/usr/local/bin/claude`, `codex`, `opencode`), with
the `abi-mcp` profile's endpoint. Set `mcp_url` to the route as a sandbox
reaches it.

**A repository and a branch** (`start(..., repository, branch)`, the NATS
contract, the SDK client, the Nexus route): `repository` is `<owner>/<name>`
of the platform's forge and goes to `provision`, which clones it with a git
token minted for the owner (`source_control`; the owner's forge user must
exist). `branch` is checked out, or made from the default branch when the
repository has none of that name. Both names are checked
(`repository_ok`, `branch_name_ok`) and given after `--` in the clone script.
A start refuses them (`INVALID_REQUEST`) where no sandbox runs, with a
`machine_id`, or a branch with no repository. An existing sandbox keeps its
clone.

**Launch settings** (the example programs, the env written out): Claude
Code: mode `default` (its adapter starts in `auto`), `ANTHROPIC_MODEL`,
`CLAUDE_CODE_EXECUTABLE=/usr/local/bin/claude` (the proxy checks the binary's
path), `MCP_TOOL_TIMEOUT`. OpenCode: `OPENCODE_CONFIG_CONTENT` with its model
and `experimental.mcp_timeout`.

## Terminal takeover

The owner takes the agent over in the agent's own TUI, then gives it back.
The TUI runs on a PTY **in the same sandbox and on the same ACP session**:
it opens the agent's own session store, so what the owner does there is in
the agent's history, and the agent goes on from it after the give-back.

**The program.** A program sets `terminal` (the TUI's command and arguments,
with `{session_id}` once: the ACP session id) and `terminal_env` (first-run
settings, so that the TUI asks no first-run question; no secret). The TUI
runs with the program's environment plus `terminal_env`, and the session's
credentials as the agent gets them. A program without `terminal` cannot be
taken over (`TAKEOVER_UNSUPPORTED`); `ProfileView.terminal` says whether a
profile's program has one. Check the flags live for each CLI version.

The example programs (`EngineConfiguration_AgentSessionService.py`) have
their TUI, checked live on OpenShell:

- **Claude Code**: `/bin/sh -c 'node -e "$CLAUDE_TUI_SEED" && exec
  /usr/local/bin/claude --resume "$1" --permission-mode default' claude-tui
  {session_id}`. Its first run asks questions that only `~/.claude.json`
  answers, so the seed (`CLAUDE_TUI_SEED` in `terminal_env`, no secret)
  merges them in first: onboarding done, a theme, the session folder
  trusted, and the API key approved (its last 20 characters: in a sandbox,
  the placeholder's). The session id goes to the shell as `$1`, never into
  the script. Without `--permission-mode default` the TUI starts in `auto`.
- **OpenCode**: `/usr/local/bin/opencode --session {session_id}`, with the
  program's configuration (`OPENCODE_CONFIG_CONTENT`); no first-run
  question.

Each transport gives a TUI `TERM=xterm-256color` unless the program sets
one.

**Take over** (`take_over(session, cancel_turn)`, IAM `TakeOver`):

1. From `idle`, `stopped` or `waiting`, or `running` with `cancel_turn`
   (else `TURN_RUNNING`). A session whose agent starts refuses
   (`TURN_RUNNING`, or `TAKEOVER_UNSUPPORTED` before it has an ACP session);
   one taken over already refuses (`TAKEN_OVER`). The agent must declare
   `loadSession` and have an ACP session id.
2. A running turn is cancelled (`session/cancel`, open requests answered
   `cancelled`); after `takeover_cancel_seconds` (10) the agent stops. The
   turn ends `cancelled`.
3. The agent process stops. A short `session/load` (no MCP server) counts
   the history (`import_mark`: the count and the sha256 of the canonical
   JSON of the last update), written with `if_version`. History updates
   only: user and agent messages, thoughts, tool calls and plans. The state
   that an adapter adds to a replay (its commands, the session's title and
   usage, the mode) is not history, and it changes between two loads.
4. The TUI starts on a PTY (80×24 until a tab sets its size). The live-agent
   limit counts it.
5. Status `taken_over` (detail `taken over by <principal>`), the `lease`,
   then the `takeover` event and the audit event.

**How long.** Steps 2 to 4 stop an agent and start two processes in its
sandbox; a give-back stops the TUI and starts the agent. The engine works on
a `take_over` or a `give_back` call for at most `TERMINAL_ENGINE_SECONDS`
(90), then answers `TERMINAL_TIMEOUT` while the work goes on: read the
session, or follow its events. The clients (the core NATS client, the SDK)
wait `TERMINAL_CALL_SECONDS` (120) for these two calls, more than their
default deadline, so that the engine's answer comes first. A `give_back`
returns once the agent is up, or the session `starting` at the end of the 90
s.

**The lease ends** with a **give-back** (`button`), the **TUI's exit**
(`tui_exit`), **no browser tab** for `no_browser_seconds` (600; counted from
the last time a tab came or left, checked with the idle check), an **engine
stop** or a **crash** of the engine (`engine_stop`), a **close** (`close`),
or a TUI that cannot go on (`error`). At each end the TUI stops (and every
process it started). A give-back (or the TUI's exit, or no browser) writes
the end of the lease and status `starting` (detail `give back`) in one
write; the session is taken over only while it has a lease. A close, or an
engine stop, that comes while the TUI exits by itself wins: no new agent
starts after it.

**The import.** After a give-back (or the TUI's exit, or no browser), the
agent starts again with `session/load`. The runner keeps the replayed
history updates; when history update N0 (the mark's count) has the mark's
digest, the history updates after it are the TUI's turns: they become events with `source:
"terminal"` (`done`). Else nothing is imported (`skipped`, logged): the
history changed in a way the mark does not know, or the mark's write was
lost. Then the `give_back` event (`reason`, `by`, `import`, `count`: the
events written), and the mark goes. Text chunks merge as a turn's do; a user
message ends where another starts (a new ACP `messageId`, or, with no ids, a
second text block: a TUI prompt is one); empty blocks are dropped. After an
engine stop or a crash, the mark stays with its reason, and the next start of
the agent (a resume, a prompt, a takeover) imports first. A close with a
pending mark (an engine stop's, or a give-back's whose agent is not up yet)
writes `give_back` with the mark's reason and `by`, and `import: none`; the
lease's end was audited already.

**The terminal stream** (`TerminalHub`, `terminal.py`). One PTY, many tabs:

- The output goes to every tab. Input comes from **the writer** only: the
  first tab, or a tab that takes the keyboard (`take_keyboard`); another
  tab's input is dropped (`send` returns False). Each tab gets a status at
  the attach and when the writer moves (`TerminalStatus`: state, `writer`,
  holder), and last one `TerminalEnded` (the reason, or `detached`, `slow`).
- A tab that attaches gets the last output (a ring buffer of
  `terminal_buffer_bytes`, 256 KiB, in memory only), then the TUI draws
  again: a resize to one row less, then to the size. The writer's size is
  the PTY's size.
- Limits: 1 MiB of queued input (more is dropped), 1 MiB a message both ways
  (more is `INVALID_REQUEST`), `max_terminal_streams` tabs (64) on an engine
  (`CAPACITY`). A tab that holds 4 MiB of unread output is detached
  (`slow`): it attaches again and gets the current screen.
- In process, `attach_terminal` returns the tab (`TerminalStream`); its
  methods are safe from any thread. Its `give_back` is the caller's
  `give_back`, checked again.

**The bytes rule.** No terminal byte goes to a document, an object, an
event, an audit record, a log line, an error text or a trace span. Terminal
bytes are in memory only (the ring buffer, the queues) while the TUI runs.
The tests send a marker both ways and find it nowhere.

**Over NATS** (`take_over`, `give_back`, `attach_terminal`): a tab's frames
are app.v1 `WebSocketFrame` held by each side on a stream inbox of its own
and pulled by the other (the SDK's `app_frames`, as app sockets use them).
The caller holds the tab's input at `AttachTerminalRequest.frames_inbox`
(checked with `is_stream_inbox`: no other subject is pulled); the engine
holds the TUI's output at `AttachTerminalResponse.frames_inbox`. A binary
frame is terminal bytes; a text frame is one JSON control message
(`resize`, `take_keyboard`, `give_back` to the engine; `status`, `ended` to
the tab: `agent_session.proto`). The core client returns a
`NatsTerminalStream`; the SDK's `attach_terminal` a `TerminalTab`.

**Audit** (metadata only): `AgentSessionTakenOver` (`turn_cancelled`),
`AgentSessionGivenBack` (`reason`, `by`), `AgentSessionTerminalWriterChanged`
(`writer`, `previous_writer`: tab ids).

## Programs and profiles

A **program** (`ProfilePorts.Program`, engine configuration `programs`) is
what runs: its command and arguments, its sandbox image (pinned by digest),
its non-secret environment, how it gets its model (`model_env`, or a key of
its JSON configuration in `config_env`), how it gets a prompt
(`prompt_method`), its first mode and the modes a profile may pick, the MCP
timeout, the **models it runs** (canonical name -> its own id), its **secret
slots** (a name, the environment variable, a provider) and the non-secret
environment keys a profile may set (`allowed_env`), and the node
credentials its agent gets on an enrolled machine (`machine_credentials`).
Only the engine configuration sets a program.

A **profile** (`ProfileSpec`) picks a program, a model of that program, tools
(`list_agents`, `ask_agent`, `ask`), a prompt, a mode, where it runs
(`sandbox` or `local`), the **names** of the secrets for the program's slots,
and the environment keys the program allows. It never sets a command, an
image, an endpoint, a provider or the program's own model id: a request that
names one is `INVALID_PROFILE` with the field's name. A profile holds no
secret value:

- a slot takes a key of the secret service (`[A-Za-z0-9_./:-]`, so
  `module/KEY` too), and never one that looks like a value (a known key form,
  or a run of 32 letters and digits with no separator); an `env` value that
  looks like a secret is refused too;
- a refusal never repeats the value, nor a slot or `env` name that is not a
  valid name.

**Tools.** An agent whose profile has `tools` gets ABI's MCP server and a
session key (see [ABI's tools](#abis-tools-mcp-and-the-session-key)); the
server gives that agent only those tools. `runs: local`
(the agent as a process on the engine host) is refused unless
`single_user_development: true` (`INVALID_PROFILE`, and a built-in profile at
load); `sandbox` is the only other value.

- **Built-in profiles** come from the engine configuration (`profiles`): the
  same in every workspace, read-only (`PROFILE_READ_ONLY`).
- **Workspace profiles** are made by the workspace's admins (`ProfileStore`,
  at most 200 a workspace). A workspace profile id is never a built-in id.
  When the configuration adds a built-in with the id of a stored profile, the
  lists and starts show the built-in only; `update` and `delete` still reach
  the stored copy, so its admins can remove it.
- `ProfileCatalog.resolve` gives the runner's `Profile`: the program's
  environment, then the profile's, then the model's variable, then the
  program's configuration JSON, then the MCP timeout. A workspace profile
  that the configuration no longer allows (a program or a model removed) is
  `INVALID_PROFILE` at its next start.
- **Every profile is named in the container of the call**:
  `<container>/agent_session:profile/<id>`, built-in or not, so a workspace's
  roles reach its profiles. The workspace whose profiles a call reads is the
  workspace of the call's container (its deepest `nexus:workspace` step),
  never a request field: a `workspace_id` that names another one is
  `INVALID_REQUEST`.

**The prompt methods.** How the profile's prompt reaches the agent:

| Method | What the runner does | Programs |
|---|---|---|
| `acp_meta` | `_meta.systemPrompt = {"append": <prompt>}` in `session/new` and `session/load`: added to the agent's own system prompt | Claude Code: `claude-agent-acp` reads it (seen in the adapter's source at 0.113.0) |
| `config` | the program's configuration key `config_prompt_key` in `config_env` | a program whose configuration key adds to its base prompt |
| `first_prompt` | the prompt is the first text block of the first prompt of each start of the agent; it stays pending until a prompt with it returns (a failed or cancelled first prompt gives it to the next one) | OpenCode: its configuration's prompt key replaces its base prompt, and that key changed between versions; its `instructions` key takes files or paths only, not text (checked live). So the example program uses `first_prompt`. Check it on the version in the image |

**The offer check.** A session runs only where its workspace offers the
feature `agent_session` and the profile's model (`OfferCheck`, asked with the
session's container, never a request field):

- at a **start**: a refusal is a 403 at once (`MODEL_NOT_OFFERED` with the
  model's name, or `FEATURE_NOT_OFFERED`); no session is made and the
  transport is not called;
- at a **resume**, at a **prompt on a `stopped` session** (before the agent
  starts again), and at **each prompt**: an `error` event with code
  `offer_refused`, and no turn (`turn_start` is not written; the reserved
  turn is cleared).
- **It fails closed.** No adapter registered, or an offer that cannot be
  read: refused. Only `offer_check: false`, which needs
  `single_user_development: true`, turns it off.
- **The caller's own use of the feature** (`OfferCheck.caller_may_use`, in
  the caller's call): a level or a Deny can keep a person from the feature
  that the workspace offers. A start, a resume, a prompt, an answer, a
  takeover and a terminal tab (each line in the TUI is a model turn) ask it;
  a give-back does not (it gives the agent back). It is asked whoever calls the service (a route, a work run, a call over NATS), with the
  session's container; a refusal is a `PermissionDeniedError` ("You may not
  use agent sessions in this workspace"), and nothing is done. A check that
  cannot be made refuses. The runner's own checks (at a resume and at each
  prompt) read the offer only: they run for no caller. Without IAM, or with
  `offer_check: false`, nothing is checked; the base class allows everyone (a
  host with no grants of features). Nexus checks `nexus:UseFeature` on the
  workspace's `nexus:feature/agent_session`.
- **Its host registers it** (`register_offer_check`) on the in-process
  service. Nexus does it at its start, and only Nexus can read the offers. In
  NATS mode the **Nexus API must be the serving engine** (role `serve`), or
  the standby of its rollout: a standby holds the owner's service from its
  load, so the check is there when it takes the lease. A Nexus API that is a
  NATS client of another engine refuses to start while `offer_check` is on.
  Another serving engine (a CLI with role `auto` when no engine serves)
  refuses every start, prompt and resume (`NO_OFFER_CHECK`): there is no
  serving-engine adapter yet.
- A prompt that comes while a resume reads the offer gets that resume's
  refusal: the reserved turn is read again after the check.
- Each refusal is audited (`AgentSessionOfferRefused`: the user, the
  workspace, the profile, the model, the reason, and where: `start`,
  `prompt`, `resume`).

**Credentials.** A profile's secret slots, and the session key of ABI's
tools, reach the agent through `CredentialDelivery`: `launch(session,
profile)` gives the environment values for the slots (`LaunchSpec.secret_env`,
never in a `repr`, never written), `mcp_headers(session, key)` the headers of
ABI's MCP server, `rotate(session, key)` a renewed key, `revoke(session)` when
the agent stops.
The local adapter reads the secret service by name, for single-user
development only. **A shared deployment's adapter resolves each secret name
in the session's workspace, for the session's owner**: a workspace admin
names a secret in a profile, so a name must never reach a secret of another
workspace or of the platform. A profile with secrets and no
`CredentialDelivery` fails its start (`start_failed`). In a sandbox, each
secret is granted as the provider type of the program's slot
([Sandboxes](#sandboxes)).

**On an enrolled machine** nothing is delivered (no `launch`, no
`secret_env`; the machine adapter refuses a launch spec with one): the node
gives its own credentials (`abi-node credential add NAME`). `resolve` names
them in `placement["credentials"]`: the program's `machine_credentials`, then
the variable of each filled slot (`ANTHROPIC_API_KEY`, never the secret's
name in the workspace). A node without one refuses the open
(`CREDENTIAL_MISSING`, with the variable's name). `mcp_url`: ABI's MCP
route as an agent sees it (configured; the MCP server of `session/new` for a
profile with tools, see [ABI's tools](#abis-tools-mcp-and-the-session-key),
and the sandboxes' egress). An agent on an enrolled machine gets no ABI tools
yet.

A profile can set a first mode with `mode` (`session/set_mode` after
`session/new`): Claude Code's adapter starts in mode `auto`, which runs shell
commands with no permission request; its example program sets `default`.

## ABI's tools (MCP) and the session key

An agent whose profile has `tools` (`list_agents`, `ask_agent`, `ask`) calls
them on ABI's MCP route (`mcp_url`, Nexus's `/api/agent-sessions/mcp`). The
runner gives the route in `session/new` and `session/load` as one HTTP MCP
server named `abi`, with the headers of `CredentialDelivery.mcp_headers`,
only when the agent declares `agentCapabilities.mcpCapabilities.http` in its
`initialize` answer. An agent that does not gets no server (`mcp_servers`
empty) and no key: the runner revokes the key it minted before the launch
(reason `no HTTP MCP`) and logs a warning.

**The session key** (`McpKeyPorts.py`, port `McpSessionKey`) is a personal key
of the session's owner, audience `abi:delegated:agent-session`:

- **Bound to the session.** Its `resource` is `agent_session/<session
  id>/<reference>`, with a new reference at each mint. The session records
  the key's id, its reference and its expiry (`Session.mcp_key`), never its
  value. The MCP route takes only the session's **current** key
  (`mcp_session`): a live session, a runner, the same reference, not expired,
  the same owner, and `GetSession`. A key that is revoked or replaced fails
  there at once, also while a token it bought is still valid. One exception:
  for a short grace after a rotation (`RunnerSettings.mcp_key_grace_seconds`,
  60 s), the record keeps the old key as `previous` and the route takes it
  too, so that a call in flight ends. The idle check after the grace clears
  `previous` and revokes the old key (reason `renewed`); a stop revokes both.
- **Narrowed.** Its `abi_scope`: the session itself (`GetSession`,
  `ReadEvents`, `AskUser`); with `list_agents` or `ask_agent`, also the
  session's workspace (its container and below it) and the platform's models
  and discovery. A scope only narrows: the owner's own rights still decide.
- **Its life.** Minted at each start of the agent (`session/new`, and
  `session/load` at a resume), for `mcp_key_seconds` (8 h; IAM allows one
  day at most). The idle check renews a key past half its life: a delivery
  that rotates (`rotates_live`) gets the new key under the live agent, and
  the old key is revoked after the grace. A failed rotation keeps the old
  key, revokes the new one (reason `rotation failed`) and tries again after
  a backoff: 60 s, doubled at each failure, 30 min at most. When the
  rotations keep failing and less than a quarter of the key's life is left,
  the runner uses the restart below. A delivery that does not rotate (the
  local one) gets a new agent: between turns only (no turn, no open
  request), the runner stops the agent and starts it again with
  `session/load` (status detail `key renewal`). It restarts only an agent
  that declares `loadSession` and has an ACP session id: else it logs a
  warning once and the agent keeps its key until it expires (its tools then
  get 401 until the next start of the agent).
- **No key without a session that names it.** The mint is shielded from a
  cancel: a key minted when its caller was cancelled is revoked. A key minted
  when the agent stops or the engine is fenced is revoked (reason `agent
  stopped`), not saved. The runner uses a key only after the session record
  that names it is saved; a failed save restores the record, revokes the key
  (reason `not recorded`) and counts as a failed renewal.
- **Revoked** when the agent stops: idle stop, close, failure, agent exit,
  engine shutdown, and the cleanup of a crashed engine's session at an
  adoption. IAM's `revoke_tokens` of the user ends these keys too: the
  sessions do not know it, so a live agent's tools get 401 until its next
  renewal or start of the agent mints a new key. IAM caps the active keys of
  this kind at 50 a user.
- **Audit:** `AgentSessionMcpKeyMinted` (key id, expiry) and
  `AgentSessionMcpKeyRevoked` (key id, reason): never the value. A failed
  revocation is logged by error type only.
- **None** for a profile without tools, a session on an enrolled machine, or
  an engine with no `mcp_url`, no key adapter or no `CredentialDelivery` (a
  warning: the agent starts without the server).

**The tools** (Nexus's MCP route, in process: see
`libs/naas-abi/naas_abi/apps/nexus/AGENTS.md`):

| Tool | What it does |
|---|---|
| `list_agents` | The ABI agents the owner may use in the session's workspace |
| `ask_agent(agent, message, conversation?)` | A turn of an ABI agent as the owner, in the session's workspace, through the OpenAI gateway's in-process path (the workspace's model offer applies); `conversation` continues an earlier one |
| `ask(question, choices?)` | `AgentSessionService.ask`: a `question` event (form schema with one field, `answer`; `choices` makes it an enum) and its wait; the route follows the session's events until its `question_answer`, with MCP progress notifications as a keepalive. A cancel, the turn's end or a stop of the session ends the call (`action: cancel`) |

## Agents and their permissions

- **Claude Code** (`@agentclientprotocol/claude-agent-acp`, read at 0.113.0):
  sends `session/request_permission` in mode `default`, not in `auto`.
  **AskUserQuestion** reaches the client **only as a form
  `elicitation/create`**, never as a permission request, and only when the
  client declares `elicitation.form` in `initialize`; otherwise the adapter
  disables the tool (`disallowedTools: ["AskUserQuestion"]`). The form has a
  field `question_<n>` per question (a string with `oneOf` labels, or an array
  for a multi-select) and an optional free-text `question_<n>_custom`
  ("Other"); `message` is the question when there is one. The answer goes back
  as `accept` with those fields; `decline` skips; `cancel` aborts the tool. So
  these questions are `question` events, and the client declares form
  elicitation.
- **Codex in a sandbox** sends no permission request (its own sandbox cannot
  run there, so it runs in full-access mode): the service works with an agent
  that never asks, and the sandbox policy is its guard.
- `session/load` and `session/resume` both work with Claude Code, Codex and
  OpenCode. The runner uses `session/load` (stable); `session/resume` replaces
  it in ACP v2, behind the same runner code.

## Authorization

Every operation is checked inside `AgentSessionService` (`iam_catalog.py`,
registered at boot with the kernel catalogs) once the service is wired with
IAM; the guard is described in [`services/iam/AGENTS.md`](../iam/AGENTS.md).

| Level | Action: resource (subject under `abi.svc.agent_session.v1.`) |
|---|---|
| list | `ListSessions`: each of the caller's sessions (`list`) |
| read | `GetSession` (`get`), `ReadEvents` (`events`, `stream`): `session` |
| write | `StartSession`: `session/<the call's principal>/-` (creates, `start`); `Prompt`, `Answer`, `Cancel`, `Resume`, `CloseSession`: `session`; `AskUser` (`ask`, in process only): `session`; `TakeOver` (`take_over`, `give_back`, `attach_terminal`): `session` |
| admin | `ListAllSessions`: each session (`list_all`), read only |
| list | `ListMachines`: each of the caller's machines (`list_machines`) |
| read | `GetMachine` (`get_machine`): `machine` |
| write | `EnrolMachine`: `machine/<the call's principal>/-` (creates; `create_enrol_code`, `enrol_machine`); `RemoveMachine` (`remove_machine`): `machine` |
| admin | `ListAllMachines`: each machine (`list_all_machines`), read only |
| list | `ListProfiles`: each profile (`list_profiles`) |
| read | `GetProfile` (`get_profile`): `profile` |
| write | `UseProfile`: `profile` (no subject: `start` checks it) |
| admin | `CreateProfile` (creates, `create_profile`), `UpdateProfile` (`update_profile`), `DeleteProfile` (`delete_profile`): `profile` |

- `session/<owner principal id>/<session id>` is **personal** and placed in
  the container of the start call; a role reaches it only through its owner.
  `service/-` is the platform singleton.
- The owner is the call's (`call_subject`), never a request field.
- **Only the owner acts.** A write by anyone else, a platform admin included,
  is `NotOwnerError` (a `PermissionDeniedError`; over NATS, a
  `PermissionDeniedError`); a platform admin lists every session and reads
  it. One exception: a `Cancel` by a built-in account of `CANCELS_FOR_OWNERS`
  (the work service's `work`), in process and for no user, needs only its IAM
  grant. In process, a built-in account's principal id is its name
  (`as_service_account`); a token carries the stored account's id, so a
  remote caller, or an account that only has the name, is not one of them. `builtin.work` gives that account `GetSession`,
  `ReadEvents` and `Cancel` on the sessions under a `work:project` (a run's
  session), so the work service stops a run and gives its events to whoever
  may read the task; it never prompts, answers, resumes or closes a session.
- A session the caller cannot see: `SessionNotFoundError` (404); one it sees
  but cannot act on: `PermissionDeniedError` (403).
- `machine/<owner principal id>/<machine id>` is **personal** too, at the
  platform (no container). `builtin.self` gives each person the four machine
  actions on their own machines; a machine of another user is
  `MachineNotFoundError` (404) for every operation. The platform admin lists
  every machine (`list_all`) and removes one; it makes a code for its own
  machine only.
- `<container>/agent_session:profile/<id>` (opaque id, placed): named in the
  container of the call, so a viewer lists and reads the workspace's
  profiles, a member uses them, an admin creates, updates and deletes them.
  A built-in profile is named the same way in each workspace.
- Audit events go through `EventService.emit`: `AgentSessionStarted`,
  `AgentSessionPrompted`, `AgentSessionAnswered`, `AgentSessionCancelled`,
  `AgentSessionClosed`, `MachineEnrolled`, `MachineRemoved`,
  `AgentSessionStartedDirectly` for each start in direct mode,
  `AgentSessionProfileCreated`, `AgentSessionProfileUpdated`,
  `AgentSessionProfileDeleted` (the program, the model and the version: no
  secret value), `AgentSessionOfferRefused`, `AgentSessionMcpKeyMinted` and
  `AgentSessionMcpKeyRevoked` (a session key's id: never its value),
  `AgentSessionTakenOver`, `AgentSessionGivenBack` and
  `AgentSessionTerminalWriterChanged` (tab ids and reasons: never a terminal
  byte). A platform admin reads a taken-over session and its lease
  (`ListAllSessions`, `GetSession`), and gets no terminal.
  `AgentSessionCancelled` is emitted only when a turn was cancelled.
- Nexus's `api` and the `engine` hold the service's actions for the users they
  act for (`roles.py`); the group `service:agent_session` shows on Access ›
  Services.

## NATS

The contract is `naas_abi_proto/agent_session/v1/agent_session.proto`. Request
and reply on `abi.svc.agent_session.v1.<operation>`: `start`, `prompt`,
`answer`, `cancel`, `resume`, `close`, `list`, `list_all`, `get`, `events`,
and for machines `create_enrol_code`, `enrol_machine`, `list_machines`,
`list_all_machines`, `get_machine`, `remove_machine`, and for profiles
`list_profiles`, `get_profile`, `create_profile`, `update_profile`,
`delete_profile`, and for a terminal takeover `take_over`, `give_back`,
`attach_terminal` (see [Terminal takeover](#terminal-takeover)). The primary also
subscribes to the nodes' heartbeats, `abi.node.*.heartbeat`.
`follow` (the `stream` operation) is a `transfer/v1` stream on
`abi.svc.agent_session.v1.transfer`. `AgentSessions` (`AgentSessionPorts.py`)
is the operations' port: the service implements it, and so does the NATS client.

- **Primary** (`AgentSessionPrimaryAdapterNATS`, a `ServicePrimary` with a
  `TransferHost`). The serving engine starts it when the service is configured
  (`EngineNATSLoader`). Each call is authenticated
  (`nats_rpc.authenticate_request`) and runs on the domain's workers as the
  verified caller, with the container of its request envelope. It never reads
  identity from a request field: the service checks IAM as for an in-process
  caller.
- **The workspace of a start.** The session is placed in the call's container,
  and the feature check and the profile offer read its `workspace_id`. So over
  NATS the container must be the workspace that `workspace_id` names
  (`abi:.../nexus:workspace/<id>`); an empty `workspace_id` is read from it.
  Anything else is `INVALID_REQUEST` (422). A remote caller makes the call in
  that container (the SDK: `call_context.inside(container)`).
- **The workspace of a profile call** is the workspace of the call's
  container as well; a `workspace_id` that names another one, or a call
  outside a workspace, is `INVALID_REQUEST`. A spec's fields are checked as a
  Nexus request's are.
- **Errors.** A refusal of the service goes as `CallError` with its `code`
  (the table in "Operations") and `status`; `CAPACITY` and `UNAVAILABLE` are
  `retryable`. A session the caller cannot see: `NOT_FOUND`; one it sees but
  cannot act on: `PERMISSION_DENIED`. The client raises the same exceptions
  (`agent_session_nats_contract.raise_for_error`); no engine to answer is
  `ServiceNotRunningError` (`UNAVAILABLE`).
- **Client** (`AgentSessionSecondaryAdapterNATSClient`, on a private
  `NatsRPCClient`). A client engine's `services.agent_session` when
  `services.agent_session` is configured (`EngineNATSDependencies.build_clients`).
  It has no runner. On the serving engine, modules get the service itself (as
  IAM). Calls are never replayed: a timeout can hide a completed operation.
  `close(session_id)` closes a session; `close_connection()` closes the
  client's NATS connection (the engine's teardown calls it). A refused call
  that names no session (a start, a list) is IAM's `ResourceNotFoundError`, as
  in process.
- **Limits of a call.** A list gives at least 1 and at most 500 sessions, a
  page at least 1 and at most 1000 events. An answer whose `content` is not
  one JSON object is `INVALID_REQUEST`.

### Follow: the choice

`follow` is a **transfer session that the serving engine owns**, as transfers
and model streams are (`engine/nats_sessions.py`), not a bus subscription of
the client:

- Its `open` goes to the engine's queue group; its reads go to the subjects of
  the engine that opened it (`nats_sessions.owned_by`). The `open` checks
  `ReadEvents` on the session (`TransferHost(checked=...)`) before anything
  is read; a refusal is the caller's at once.
- Its producer runs the service's own `stream` (`EventStream`: subscribe,
  read the store up to its newest `seq`, then live events, a gap read from the
  store) on a thread of its own, as the opener, and sends `FollowFrame`
  batches (at most 200 events or 512 KiB). The frame after the final `status`
  (`closed`, `failed`) has `end` set. A reader that leaves stops it within a
  quarter of a second.
- **Threads.** Each open follow has one thread of its own (its producer). It
  hands its frames to the NATS loop with `call_soon_threadsafe`, into an
  `asyncio.Queue` (at most 2 frames wait unread): an idle follow holds no
  worker of the loop's default pool, so open follows never delay the other
  services' `to_thread` calls. A producer also stops on a drain or a stop of
  the primary, even when the loop never closes its generator. An engine has
  at most 256 open follows
  (`FOLLOW_MAX_SESSIONS`), so at most 256 such threads, and one caller (an
  actor acting for one user) at most 32 (`FOLLOW_MAX_CALLER_SESSIONS`).
- **Why:** the bus topic `agent_session` carries every user's sessions and is
  a reserved topic root: no client may subscribe to it. The service's stream
  already gives "no gap, no duplicate" in process; the transfer carries it as
  is, with the backpressure of a pull stream (reads of half a second at most).
- **Drain.** When the engine drains (`stop_accepting`, at a handover), each
  follow ends without `end`, so the drain does not wait for it. The client
  opens it again on the next serving engine, from the last `seq` it got, and
  drops a `seq` it has: no gap and no duplicate. The core client's `stream()`
  (`FollowStream`) does it on its own thread; the SDK's `follow()` in its
  iterator.
- **Failures and outages.** Failures make an outage: an open that fails (no
  engine), a transfer that fails (it expired, the connection dropped, the
  producer failed), and a transfer that ends short (under 5 s) with no event.
  Each is followed by a backoff: 0.05 s, doubled, at most 2 s. A transfer
  that gives an event, or stays up 5 s (`HEALTHY_SECONDS`), ends the outage,
  so failures hours apart never add up. After `reconnect_seconds` (60) of one
  outage the reader gets `UNAVAILABLE` (`ServiceNotRunningError`, SDK
  `ProviderUnavailable`). A drain after an event, or after 5 s, opens the
  follow again at once.
- **Unreadable.** A refusal at the open, a frame or an event the client cannot
  read, and a gap in the `seq` are raised to the reader at once, after the
  readable events before them, and never retried (core
  `FollowUnreadableError`, SDK `FollowUnreadable`). An event kind that a
  client does not know is unreadable, and a follow opened again from the same
  `seq` meets it again. So **clients and the serving engine must use the same
  event kinds: update the clients (remote modules, client engines) first, or
  with the engine**, before an engine writes a new kind.
- **Backpressure.** The core client's `FollowStream` holds at most 1000 events
  for its reader (`FOLLOW_BUFFER`); past it, its thread stops reading frames,
  so the server's producer waits too (a transfer that is not read expires
  after 60 s, and the follow is opened again when the reader reads). Its
  `next_seq` is the seq after the last one `read` returned, never one in the
  buffer: a resume point that loses nothing. Close the stream after use (a
  context manager): it frees its server slot. `close` from another thread
  makes a blocked `read` (and a `for` loop over the stream) return. A stream
  dropped without `close` stops its thread when it is garbage collected.
- `ReadEvents` grants the follow's transfer subjects
  (`abi.svc.agent_session.v1.transfer.open`, `*.start`, `*.read`, `*.close`).
- A follow is one transfer span for as long as it lasts.
- **Shared with the work service.** The producer is `follow_frames(open_events, draining)` (the primary's module):
  the work service's `run_events` stream (a run's events, on its own transfer prefix) sends its frames with it. The
  client's `FollowStream` takes options for such a stream (`opener`, `gaps`, `final`, `gone`): the work client opens
  its own transfer, accepts a `seq` that skips (the serving engine keeps only the run's events), and raises the work
  service's errors. A session's follow keeps the defaults: no gap.

## Nexus routes

Nexus serves the operations under `/api/agent-sessions`, behind the feature
key `agent_session` (off until the platform offers it), with the events as
Server-Sent Events (`GET /api/agent-sessions/{id}/stream`: `id` = `seq`,
`event` = kind, resume from `Last-Event-ID`). The session page is
`/workspace/<workspace id>/agent-sessions/<session id>`. See the "Agent
sessions" section of `libs/naas-abi/naas_abi/apps/nexus/AGENTS.md`. The
profiles are under `/api/agent-sessions/profiles`, and ABI's MCP route is
`/api/agent-sessions/mcp` (routers mounted first, so `profiles` and `mcp` are
never read as a session id).

## Machines

An enrolled machine is a person's own computer (a laptop, a devbox) that runs
`abi-node` from `naas-abi-sdk[node]`. The engine reaches it over NATS; the
node never reaches the engine's services.

**Enrol codes** (`create_enrol_code`). A person (a service account makes no
code) asks for a code for their next machine: `XXXX-XXXX`, from
`CODE_ALPHABET` (no `0`/`O`, `1`/`I`/`L`, `2`/`Z`, `5`/`S`, `8`/`B`). Only its
SHA-256 is stored, as the document id, with its owner and expiry: single use,
10 minutes, at most 5 open for a person (`EnrolCodeLimitError`, 409). Used and
expired codes are deleted when the owner asks for the next one.

**Enrolment** (`enrol(code, name, os, arch, node_version)`). A first party
only (`api` or `engine`, `vouched_by_first_party`): Nexus's enrol route, where
the code is the credential.

1. The code is used with one compare-and-set write (`if_version`). A code that
   is wrong, used, expired or malformed gets the same `EnrolRefusedError`
   (`ENROL_REFUSED`, 400, one fixed message); a race has one winner.
2. As `engine`, the service makes the service account
   `machine/<name>-<6 characters>` with `owner_id` = the code's owner, and one
   key (`abi_sk_`, 90 days). IAM attaches `builtin.machine` to it.
3. It writes the machine (`state` `active`), deletes the code and emits
   `MachineEnrolled`. On a failure after step 2 it removes the account.

The answer (`Enrolment`) holds the key, this one time, and the machine. Nexus
adds the NATS URL (`wss://<api host>/nats`).

**The node's grant.** The broker (`iam/broker.py` `node_subjects`) gives a
`machine/` account its node's subtree, `abi.node.<subject token>.>` (the ULID
of its account id), to publish and subscribe; with the "Always" set it answers
the engine's requests on reply inboxes. `builtin.machine` allows
`iam:ListKeys`, `iam:CreateKey` and `iam:RevokeKey` on its own keys only
(rotation). It holds nothing else: no service, no bus topic, no other node's
subtree.

**The `node/v1` contract** (`naas_abi_proto/node/v1/node.proto`, subjects in
`naas_abi_proto/node/contract.py`). The engine requests on
`<prefix>.<operation>`: `ping`, `open`, `input`, `kill`, `resize`, `status`,
`close_session`. The node publishes `<prefix>.heartbeat` every 10 s
(`HEARTBEAT_SECONDS`), with its facts (OS, architecture, node version, direct
allowed, gateway ready, open sessions). A machine is **online** for 30 s
after a heartbeat (`OFFLINE_SECONDS`), on the engine that got it (in memory).
`last_seen_at` and the facts are written at most once a minute
(`LAST_SEEN_SECONDS`), or when the facts change. The node kills a process
whose output the engine does not pull for 60 s (`UNPULLED_SECONDS`). No
message carries a secret value.

**Removal** (`remove`, the owner or the platform admin). The service
suspends the account first (so it makes no new key), then revokes every
usable key; IAM's change notice makes the broker's warden cut the node's
connections in seconds. The machine stays, `state` `removed`, with
`removed_at`; it emits `MachineRemoved`. It can be done again. When the
record's write keeps losing to other writes, the account is cut off already
and the call is `MachineBusyError` (`MACHINE_BUSY`, 409): remove it again.

**Key life.** A machine makes its own keys, so IAM refuses a `machine/` key
that expires more than 90 days later (`_KeySpec.expiry`), whoever asks; with
no expiry it gets 90 days. `ci/` keys keep the 90-day default only.

Nexus serves the machines under `/api/machines` and the page Account ›
Machines (the "Machines" section of `libs/naas-abi/naas_abi/apps/nexus/AGENTS.md`).

### Sessions on a machine

Off unless the engine configuration sets `machines: true`: then the transport
is `AgentTransportRoutingAdapter(<transport>, AgentTransportMachineAdapter())`
and the serving engine's NATS primary attaches its NATS connection to the
machine adapter (`attach_nodes`). With machines off, a start that names a
machine is `INVALID_REQUEST`, and nothing else changes.

**The start** (`start(..., machine_id, direct)`, in process, over NATS and in
Nexus). The machine must be one the caller sees (`GetMachine`) **and owns**:
any other is `MachineNotFoundError` (404), the platform admin's too. It must
be `active` (`MACHINE_REMOVED`) and online (`MACHINE_OFFLINE`, 409). A prompt
or a resume of a stopped session checks the same before its agent starts
again.

**Direct mode** runs the agent as the owner, with no sandbox. A session gets
it only when the call asks for it **and** the organisation allows it
(`DirectModeSwitch`, off by default) **and** the machine's node runs with
`--allow-direct` (its heartbeat's `direct_allowed`); else it runs jailed. The
first `starting` status of a session on a machine says where it runs
(`detail`, `machine_id`, `direct`) and, for a call that asked direct mode and
did not get it, what was missing (`direct_refused`: `organisation`,
`machine`). Direct mode without a machine is `INVALID_REQUEST`.

The mode of a session never changes. Before each new agent process of a
direct session (a prompt on `stopped`, a resume), the service checks the
organisation's switch and the node's `direct_allowed` (stored from its
heartbeat) again: when one is off, the call is `DirectModeOffError`
(`DIRECT_MODE_OFF`, 409) and nothing starts, neither direct nor jailed; the
owner starts a new session. Each new direct agent process (the start, and
each restart) emits `AgentSessionStartedDirectly`: each one runs as the
user. A prompt to a live agent starts no process and emits none.

**What goes to a machine** (`node/v1` `open`): the command, arguments, the
non-secret environment values, the working folder, the owner, the session
id, the mode, the sandbox image (`placement["image"]`), the names of the
credentials it may use (`placement["credentials"]`, comma separated: names
only), and for a jailed session the network policy (`MachineNetworkPolicy`,
JSON; empty: no egress). **Never a secret, a key or a token**: the machine
adapter refuses a launch spec (`check_no_secret`) before anything goes to
the node when an environment name looks like a secret (a part such as
`API_KEY`, `TOKEN`, `SECRET`, `PASSWORD`, `PWD`, `CREDENTIAL`, with or
without an underscore before it: `PGPASSWORD`, `MYSQL_PWD`), or when a
value, the command or an argument holds one (a URL with a password, an ABI
key, and the common forms of provider keys: `sk-`, `ghp_`, `AKIA`, ...). The
rule is wide on purpose: a refused name is the safe side.

**What the node refuses** (`abi-node`, `naas_abi_sdk/node/AGENTS.md`): a
caller that is not its owner (`PERMISSION_DENIED`), direct mode without
`--allow-direct` (`DIRECT_NOT_ALLOWED`), a jailed open whose image is not
pinned by digest (`IMAGE_NOT_PINNED`), a `cwd` that is not relative or holds
`..` and a bad environment name (`INVALID_ARGUMENT`), a credential the machine
does not have (`CREDENTIAL_MISSING`). **So a program for machines must set
its `image` (`<name>@sha256:<digest>`)**: a profile whose program has none
fails every jailed start on a machine (`start_failed`).

**The stream.** The node holds the agent's stdout as app.v1 frames on its
own subject `abi.node.<token>.out.<process id>.<secret>` (`output_inbox` of
the answer to `open`); the adapter pulls them (`FrameReader`), writes stdin
with `input` (256 KiB at most each), reads the exit status with `status` at
the end of the stream, and `close()` sends `kill`. At the end of the output,
`read` waits for that `status` (5 s at most) before it gives the end: the
answer holds the stderr tail, so a start that fails (an agent that cannot
start) shows what the agent wrote in its `start_failed` event.

**The engine refuses an output subject outside the node's subtree.** The
adapter pulls the output with the serving engine's own NATS connection,
which may publish on nearly every subject. So before it pulls anything, it
checks the `output_inbox` of the node's answer with
`naas_abi_proto.node.contract.output_subject_ok`: exactly
`abi.node.<the machine's token>.out.<process id>.<secret>`, each part one
token of letters, digits, `_` or `-` (no wildcard, no `.`, no space), and the
process id is the one of the answer. Any other subject (a JetStream API
subject such as `$JS.API.STREAM.DELETE.<stream>`, a `$KV.` key, another
node's subtree, one of the node's own operations) fails the open with
`BAD_OUTPUT_SUBJECT`, and the process is killed on the node's own `kill`
subject: nothing goes on the subject the node gave. A node that answers with
another mode than the one asked fails the same way (`MODE_MISMATCH`). The
node builds its subject with `contract.output_subject`, the same rule.

**A lost node.** The adapter checks the machine's heartbeat (30 s, from the
heartbeat times in memory, `MachineService.heard_from`: no store read on the
runner's loop) and asks `status` every 10 s: no heartbeat, or a node that no
longer knows the process while its output runs (it started again), ends the
read with exit status -1 and `lost`. A node that no longer knows a process
whose output ended (`exit <n>`: after `close_session`, or 10 minutes after
the end) gives that exit status, not a lost node. Any failure of the watch
itself (a store, a stopped NATS loop) ends the process as lost too, and each
call to the engine's NATS loop has a timeout: `read`, `wait` and `close`
never wait for ever. The runner then ends a running turn with `interrupted` and the
session goes to `stopped` (`detail` `machine offline`); the session stays. A
quiet agent is not a lost node. When the node is back, a prompt or a resume
opens the same sandbox folder and the agent loads the session again
(`session/load`).

**Close.** `close` sends `close_session` to the node (the node removes the
sandbox folder). When the node is away, each heartbeat of the machine
compares its `open_sessions` with the store (at most once a minute) and
sends `close_session` again for each session that is closed, unknown or on
another machine. It does not close a session that is not final.

## Waits

A wait is an open permission request or question of a turn. Each one is an
item in the session owner's "Needs you" inbox (the notification service,
`services/notification/AGENTS.md`), until the request ends.
`WaitNotifierNotificationAdapter`:

- **Key** `agent_session/<session id>/<request id>`, category `needs_you`,
  recipient `session.owner`, container `session.container`, link
  `/workspace/<workspace id>/agent-sessions/<session id>` (ids URL-quoted).
  It calls `notify` and `close` as the engine (`as_service_account("engine")`):
  the producer is `engine`.
- **Fixed text, no text from the agent.** The agent writes a request's title
  (a command line, for example), which can hold a secret value; a push shows
  the item on a lock screen and an email sends it when it stays unread. Title:
  `<agent name> asks for permission` or `<agent name> has a question`, where
  the agent name is the profile's `name` (from the `ProfileResolver`), or
  `Your agent` when the profile cannot be found or has no name. Body:
  `Session: <session title>`, or `Open the session to answer.` when the
  session has no title. Both are cut to the service's limits. The request's
  own text stays in the session's events.
- **The owner can close the item** in the inbox (`closable_by_recipient`): a
  stale item never stays for ever. That does not answer the agent: the
  request stays open in the session, and its answer then closes nothing.
- **Each end closes it:** an answer, a cancel, the turn's end, an engine
  shutdown (before the runner lets the sessions go), the cleanup of a
  crashed runner's session, the close of the session (also of one with no
  live agent, whose requests are cleared with no answer event), and a
  bring-up or a cleanup that finds the turn's end stored already (the
  requests the session still lists are cleared with no answer event). Where a
  write clears the requests, the waits close after it, and also when its
  outcome is unknown; a write lost to another engine closes nothing. A second
  close does nothing.
- **Inline, never raises.** The runner calls the adapter on its own thread,
  so a wait opens before it closes. A failure is a warning with the session
  id and the request id, never the text, and the turn goes on.
- **Off without the service.** With no `services.notification` in the engine,
  or with the feature not offered (the gate is closed), a wait sends nothing.
  `agent_session` never makes the engine load `notification`. In NATS mode
  the adapter gets the notification facade, which calls the owner with the
  engine's token.

## Engine configuration

Off unless `services.agent_session` is set
(`engine_configuration/EngineConfiguration_AgentSessionService.py`):

```yaml
services:
  agent_session:
    store: document              # or in_memory
    live: bus                    # or in_memory
    transport:
      adapter: local_process     # or in_memory, openshell, custom
      config:
        root: storage/agent_sessions
        single_user_development: true
      # openshell: one sandbox per session, through coding_environment
      # config: {template: agents, name_prefix: agent-, ready_timeout_seconds: 300}
    programs:                    # what runs: only the configuration sets them
      - id: fake
        command: python
        args: ["-m", "naas_abi_core.services.agent_session.testing.fake_acp_agent"]
        model_env: FAKE_MODEL
        mode: default
        models: {fake-model: fake-model}
        machine_credentials: []  # on an enrolled machine: more of its node's credentials
        terminal: [python, -m, naas_abi_core.services.agent_session.testing.fake_acp_agent, --tui, "{session_id}"]
        terminal_env: {}         # the TUI's first-run settings (no secret)
    profiles:                    # built-in profiles
      - id: fake
        name: Fake
        program: fake
        model: fake-model
    offer_check: true            # false: single_user_development only
    credentials: none            # in_memory, openshell (with transport openshell), or local (single_user_development only)
    mcp_url: null                # ABI's MCP route as an agent sees it (no URL: no ABI tools)
    mcp_keys: iam                # session keys: iam, in_memory (tests) or none
    mcp_key_seconds: 28800       # a session key's life (600 to 86400), renewed at half
    single_user_development: false  # true: offer_check false, credentials local, runs local
    max_live_agents: 8
    idle_stop_seconds: 1800
    idle_check_seconds: 30
    text_merge_ms: 250
    text_merge_bytes: 4096
    max_event_bytes: 262144
    stream_poll_seconds: 15
    machines: false              # true: sessions may run on enrolled machines
    no_browser_seconds: 600      # a taken-over TUI with no browser tab is given back
    terminal_buffer_bytes: 262144  # the last TUI output kept in memory for a new tab
    max_terminal_streams: 64     # browser tabs on taken-over TUIs, per engine
```

With it, the engine loads the Document Service (store `document`), the bus
(live `bus`) and the event service, and wires them as the activity log does
(`set_services` → each adapter's `wire_services`). Waits go to the inbox when
the engine also has `services.notification` (see [Waits](#waits)); there is no
key for it. The machine store follows
`store` (document or in memory). `local_storage` reports the sessions, the
enrolled machines and the agents' folders for deploys that hand over.
`EngineConfiguration_AgentSessionService.py` holds two example programs,
`CLAUDE_CODE` (`claude-agent-acp`, `acp_meta`, mode `default`,
`DISABLE_AUTOUPDATER`, `TMPDIR`, `MCP_TOOL_TIMEOUT`, slot provider
`abi-claude-code`) and `OPENCODE` (`opencode acp`, its model and
`experimental.mcp_timeout` in `OPENCODE_CONFIG_CONTENT`, `first_prompt`, slot
provider `abi-opencode-anthropic`), and its docstring shows them in YAML.
`credentials: openshell` and `transport.adapter: openshell` go together: the
engine needs `coding_environment` on its OpenShell adapter. With them, each
program's slot names one of ABI's OpenShell provider profiles for an agent
(`abi-claude-code`, `abi-codex`, `abi-opencode-anthropic`: the SDK's
`naas_abi_sdk/openshell/profiles`, not the forge's or the MCP endpoint's)
that has **one credential, the slot's `env`**, checked at load. So a slot's
secret reaches only that profile's hosts: `abi-opencode` (OpenRouter,
Anthropic and OpenAI keys, and the three hosts) is refused for a slot. Unique ids; a profile is checked against its program at load.
A profile in the shape of earlier versions (`command`, `args`, `cwd`,
`placement` or `image` under `profiles:`) is refused with a message that
points to `programs:`: declare the program there, then set the profile's
`program` and `model`.

## The fake ACP agent

`python -m naas_abi_core.services.agent_session.testing.fake_acp_agent
[--state-dir DIR]` (default `$FAKE_ACP_STATE_DIR`, else `.fake_acp_agent`).
It keeps each session's history in `DIR`, so `session/load` works after a
restart (`loadSession: true`); a load replays it, then sends its commands
(`available_commands_update`, not history), as the real adapters do. It declares `loadSession` and HTTP MCP
servers; its environment can take them away: `FAKE_ACP_NO_LOAD=1`,
`FAKE_ACP_NO_HTTP_MCP=1` (a profile's `env`). Words in the prompt choose what it does: `text`,
`tool`, `diff`, `plan`, `permission`, `question` (only with form elicitation),
`usage`, `mode`, `wait` (until a cancel), `hold` (until a file `release` in
`DIR`), `error`, `env`, `system` (the system prompt the client gave in
`_meta.systemPrompt`), `mcp` (the MCP servers of the session's new or load:
name, URL, headers), `stderr`, `spawn` (a child `sleep 300`), `exit`
(status 3), `servers` (the MCP servers it got: names, URLs, header names),
`agents` (calls `list_agents` on the server `abi`), `ask` (calls `ask`; a
cancel of the turn stops the call). Modes: `auto` (first) and `default`. The in-memory transport runs
it as a coroutine (`serve`).

**TUI mode** (`--tui SESSION_ID`): the fake agent's own TUI on a terminal,
on the same ACP session (its history must exist). Each line is a prompt: it
goes through the agent, so the turn is in the history, and its answer is
shown. Commands: `/size` shows `rows cols`; `/term` shows `term=<TERM>` (each transport sets `xterm-256color` unless the program does); `/echo TEXT` shows the text and
records nothing; `/exit [n]` exits. A resize (`SIGWINCH`) shows
`[redraw rows cols]`. On the in-memory transport it runs in process
(`serve_tui`) and echoes its input as a terminal does.

## Decisions

- **Events in the document store, not the event service:** one gapless `seq`
  per session, no expiry, and access checked per session. The event service
  gets the audit emits only.
- **An engine restart interrupts a running turn** (`interrupted`); the session
  stays and resumes with `session/load`. A turn of hours survives a closed
  browser, not a deploy.
- **A session is personal**, as a coding environment is.
- **The engine lease is the fence**: one serving engine runs the agents;
  compare-and-set writes stop an engine that lost a session.
- Large fields are cut (`truncated: true`); a payload store can be added later
  without a change of event shape.

## Tests

```bash
uv run pytest libs/naas-abi-core/naas_abi_core/services/agent_session --import-mode=importlib
# The store contract on PostgreSQL documents too:
DOCUMENT_TEST_POSTGRES_DSN='postgresql://localhost/test' uv run pytest \
  libs/naas-abi-core/naas_abi_core/services/agent_session --import-mode=importlib
uv run pytest libs/naas-abi-core/naas_abi_core/engine/engine_configuration/EngineConfiguration_AgentSessionService_test.py --import-mode=importlib
uv run pytest libs/naas-abi-sdk/tests/test_agent_session.py
```

- `AgentSessionService_test.py`: each event kind, permission and question
  answers, cancel with an open permission (answered `cancelled`), close, a
  stream read with timeouts after a quiet time longer than
  `stream_poll_seconds`, a stream read with a timeout on a slow store,
  resume with `session/load` (no duplicate events), `RESUME_UNSUPPORTED`,
  `TURN_RUNNING`, `CAPACITY`, an agent that never asks, a turn with no event
  for more than 600 s (fake clock), the stream with lost live messages,
  truncation, waits.
- `agent_session_waits_test.py`: waits in a real notification service's
  inbox: the fixed text, one item per wait, each end closes it, the owner
  closes it in the inbox, a failing service, the feature off, the engine
  wiring with and without `notification`, the close of a session with no
  live agent, and a write whose reply is lost.
- `agent_session_profiles_test.py`: a start with a model the workspace does
  not offer is refused at once (403, no session, the transport not called),
  so is one without the feature, with no adapter, or an offer that cannot be
  read; the development setting turns the check off; an offer removed after
  the start refuses the next prompt, a resume and a prompt on a stopped
  session (`offer_refused`, no turn, no agent); `acp_meta` and
  `first_prompt`; the profile copy outlives an update and a delete; secrets
  from `CredentialDelivery` and their revoke; a workspace admin manages
  profiles, a member lists and uses them; the workspace is the container's.
- `agent_session_mcp_keys_test.py`: an agent with tools gets the server and
  a key (the agent without tools, or an engine with no route, none); the
  key's scope and resource; the key is revoked at a close, an idle stop, an
  agent exit, a failed start, an engine shutdown and a new engine's cleanup;
  renewal by rotation (both keys taken during the grace, then the old one
  revoked; a stop during the grace revokes both), a failed rotation and its
  backoff, a restart near expiry when the rotations keep failing, a restart
  between turns with no rotation, never a restart of an agent that cannot
  load; a close during the mint, a failed save during a renewal, and a
  failed write-back after a failed rotation leave no active key that no
  session names, and never revoke the agent's key; an agent without HTTP MCP gets no server and no key; the route
  takes only the current key of a live session (or the previous one in its
  grace); `ask` writes a question and its
  answer, a cancel closes it, a question out of bounds is refused; no key
  value in a stored session, an event, an audit event or a log line.
- `adapters/secondary/OpenShellSandboxAdapters_test.py` (the fake OpenShell
  gateway): the `AgentTransport` contract in a sandbox; the launch env only;
  one sandbox per session, recorded on it; the model key granted as the
  program slot's provider type and the MCP key in its own provider, the
  agent and the header with placeholders only, no value in a log or an
  event; a new key under the same placeholder; the sandbox stays while
  `stopped` and goes at the close; a failed start deletes it; a ready wait
  that times out, a close during the ready wait and a close during the
  provision delete it (by its name); an owner with no right gets none; the
  sweep of closed and gone sessions keeps a person's `agent-demo`, and a
  refused sweep; the runner rotates the session key in the sandbox (the old
  one ends after its grace), and a sandbox with no MCP grant backs off with
  no mint at each check; after a crash, the engine that takes the lease revokes the
  grants; the repository and branch checks; the `cwd` rules.
- `adapters/secondary/OpenShellSandboxAdapters_live_test.py`: the same with a
  real OpenShell gateway and agent image (skipped unless configured; see its
  docstring).
- `agent_session__profile_store__generic_test.py` and
  `adapters/secondary/ProfileStoreDocumentAdapter_test.py`: the
  `ProfileStore` contract in memory, on SQLite and on PostgreSQL documents.
- `agent_session_takeover_test.py`: a takeover from `idle`, `stopped`, a
  turn (`cancel_turn`) and a wait; a session that starts; `TAKEN_OVER`,
  `TAKEOVER_UNSUPPORTED`, `NOT_TAKEN_OVER`; each end of the lease (give
  back, the TUI's exit, no browser with a fake clock, an engine stop, a
  crash, a close, a close with a pending import); the import `done` and
  `skipped`; one writer and take the keyboard; the limits; the bytes rule.
- `agent_session_takeover_nats_test.py`: the same over a real `nats-server`:
  a tab's frames both ways, its status, the resize, one writer, the TUI's
  exit, a tab that leaves, the refusals (a caller inbox that is not a stream
  inbox), and the bytes rule with the trace spans.
- `agent_session_restart_test.py`: shutdown → `interrupted`; a new engine
  cleans a crashed runner's session; the next prompt resumes; a fenced engine
  writes nothing.
- `agent_session_races_test.py`: a prompt or a cancel during the start, the
  resume or the idle stop; errors and failed writes in background work (one
  recovery); a close during the start, an idle stop or a recovery (it stays
  closed); a turn left open by a store outage; streams of closed and failed
  sessions, and the final events written while a stream reads; a runner
  stopped with its store down, or with an agent still opening.
- `agent_session_restart_test.py` also: an engine that still runs is fenced
  by the adoption of its session.
- `agent_session_authorization_test.py`: the `AuthorizationContract` in
  process and over NATS (`TakeOver` too), ownership, placement, the admin
  view; over NATS, another user gets not found and a delegated token acts
  for its user only; only the owner takes over and holds a terminal (another
  user gets not found, a platform admin permission denied), in process and
  over NATS.
- `adapters/secondary/AgentSessionSecondaryAdapterNATSClient_test.py`: the
  tests of `AgentSessionService_test.py` again, each operation over NATS
  (`tests/nats_support.RemoteService`); a follow from a `seq` in the middle of
  a turn; a follow across an engine drain, with no gap and no duplicate; the
  workspace of a start; a follow that fails after its open (backoff, then
  give up), an unreadable frame (raised once, after the events before it), a
  slow reader (a bounded buffer, `next_seq`), a stream dropped without
  `close`, `close` from another thread, outages with a fake clock, 40 idle
  follows and the loop's pool; bad answer content and negative limits. Needs `nats-server` on `PATH`
  (no Docker).
- `agent_session_sdk_test.py`: a module starts a session through the SDK,
  prompts, answers a permission and follows the events, from a `seq` too.
- `agent_session_machines_test.py`: codes (format, limit, person only, no
  clear text stored), enrolment and its one refusal, a race for one code,
  first party only, bounded facts, visibility (another user 404), the admin's
  list, removal (keys revoked, account suspended, IAM's change notice), audit,
  heartbeats (online, the last-seen cadence), key rotation as the machine.
- `agent_session_machines_nats_test.py`: the `AuthorizationContract` for
  `GetMachine` and `RemoveMachine` in process and over NATS, and enrolment,
  refusals, another user, the admin and a heartbeat over NATS.
- `adapters/secondary/AgentTransportMachineAdapter_test.py`: the
  `AgentTransport` contract for the machine adapter, over a real
  `nats-server` with the real node in the test process
  (`naas_abi_sdk.node.server.NodeServer` with the fake OpenShell gateway:
  `tests/abi_node.py`) and the fake agent; what an `open` carries (the
  node's output subject, the image, the policy, credential names), a hostile
  node's output subject (a JetStream API subject, a KV key, another node, a
  wildcard, another process id: refused, the process killed, nothing sent
  on it) and what the node refuses (an image not pinned, a bad `cwd` or env name, a missing
  credential); the refusal of secrets; direct mode and a node that refuses
  it; offline, unknown and another owner's machine; a quiet agent, no
  heartbeat and a node that started again (lost); an ended process the node
  forgot (its exit, not lost); a watch that fails (lost); `close` on a
  stopped NATS loop; `close_session`; the routing.
- `agent_session_on_machines_test.py`, on the real node: a session on a
  machine runs a turn and a cancel; a lost node ends the turn `interrupted`
  and a resume loads the session in the same sandbox; the 8 combinations of
  direct mode; a direct session whose direct mode was turned off (the
  organisation, the node) does not start again; each new direct process is
  audited; another user and the admin get 404 in process and over NATS, and
  a workspace the caller cannot see is not a missing machine; offline and
  removed machines; machines off; close, and close when the node comes back;
  no key or secret to a node.
- These two need the `openshell` package (core's `openshell` extra) and
  skip without it: run them in the core environment,
  `uv sync --project libs/naas-abi-core --all-extras`, then
  `uv run --project libs/naas-abi-core --no-sync pytest --import-mode=importlib <file>`
  (CI: the step "Agent sessions on an enrolled machine" of
  `.github/workflows/standalone_sdk.yml`).
- `engine/nats_websocket_integration_test.py`: a machine's key on the real
  `nats-server` with the auth callout: its subtree only, answers to the
  engine's requests, its own key rotation, and removal cuts it off.
- Store and transport contracts: see "Ports".

## Adding an adapter

1. Implement the port in `adapters/secondary/<Name>Adapter.py`.
2. Subclass the generic contract test (`GenericSessionStoreTest` or
   `GenericAgentTransportTest`) next to it.
3. Add it to `EngineConfiguration_AgentSessionService.py`.
