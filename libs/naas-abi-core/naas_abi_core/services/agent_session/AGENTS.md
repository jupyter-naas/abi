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
├── agent_reports.py            # what each program reports of its model and its effort (pure readers)
├── MachinePorts.py             # machines: Machine, codes, errors, the Machines/MachineStore/MachineAccounts ports
├── MachineService.py           # codes, enrolment, list, get, remove, heartbeats
├── ProfilePorts.py             # programs, profiles, their checks; ProfileStore, OfferCheck, CredentialDelivery
├── ProfileService.py           # ProfileCatalog (the resolver) and the profile operations, with IAM
├── LoginPorts.py               # own logins: Login, states, usage readings, errors, the Logins/LoginStore/LoginSealer/LoginUsageReader ports
├── LoginService.py             # add (checked, sealed), list, rename, replace, remove, order, usage; open_login
├── SessionCredentials.py       # the credential of a session: the organisation's key or its owner's login
├── McpKeyPorts.py              # the session key of ABI's MCP tools: its resource, its scope, the McpSessionKey port
├── AgentSessionJobs.py         # the sandbox policy reconcile job
├── sandbox_policy/
│   ├── SandboxPolicyPorts.py       # documents, checks, matching, the composed policy, the store and writer ports
│   ├── SandboxPolicyComposer.py    # compose(): base + allowed + grants - blocked, its hash
│   └── SandboxPolicyService.py     # the policy operations with IAM, the writes, the reconcile, the audit
├── access_requests/
│   ├── AccessRequestPorts.py       # AccessRequest, states, scopes, the store and inbox ports
│   ├── AccessRequestService.py     # a chunk to a request, the floor, answers with IAM, lists, closes, the audit
│   └── AccessRequestWatchers.py    # the serving engine's followers of the sandboxes' drafts, and the scan
├── sandbox_audit/
│   ├── OcsfRecords.py              # OpenShell's OCSF records: parse, the filter (decisions only), the attributes kept
│   ├── OtlpLogs.py                 # OTLP/HTTP logs in protobuf: the request, the answer, google.rpc.Status
│   └── SandboxAuditReceiver.py     # the receiver: token, body, dedupe, the sandbox's owner, the activity log
├── acp_transport.py            # ACP's Transport seam over the port's byte stream (NDJSON)
├── terminal.py                 # terminal takeover: one PTY's hub, its tabs, the ring buffer
├── paste_files.py              # a person's files: clean names, the paste folder, resource_link blocks
├── sandbox_files.py            # files that ABI reads from a sandbox: the path's form, SessionFile, spool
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
│   ├── LoginStoreDocumentAdapter.py        # logins and their orders in the Document Service
│   ├── LoginStoreInMemoryAdapter.py
│   ├── login_codec.py                      # logins and orders <-> documents, with _schema
│   ├── LoginSealerAdapters.py              # AES-256-GCM; its key in the secret service, or in memory
│   ├── LoginUsageReaderAdapters.py         # the vendor's usage endpoint, and a fake
│   ├── ProfileStoreDocumentAdapter.py      # workspace profiles in the Document Service
│   ├── ProfileStoreInMemoryAdapter.py
│   ├── SandboxPolicyStoreDocumentAdapter.py  # sandbox policies in the Document Service
│   ├── SandboxPolicyStoreInMemoryAdapter.py
│   ├── sandbox_policy_codec.py             # policy documents <-> documents, with _schema
│   ├── AccessRequestStoreDocumentAdapter.py  # access requests in the Document Service
│   ├── AccessRequestStoreInMemoryAdapter.py
│   ├── access_request_codec.py             # access requests <-> documents, with _schema
│   ├── AccessRequestInboxAdapters.py       # the approvers' "Needs you" items: notification, no-op, recording
│   ├── SandboxPolicyWriterCodingEnvironmentAdapter.py  # default writer: the coding environment's backend
│   ├── SandboxPolicyWriterInMemoryAdapter.py           # tests
│   ├── profile_codec.py                    # profiles, and a session's profile copy <-> documents
│   ├── CredentialDeliveryAdapters.py       # in memory (tests), local (single-user development)
│   ├── McpSessionKeyAdapters.py            # session keys: the engine's IAM (default), in memory (tests)
│   ├── OpenShellSandboxAdapters.py         # one OpenShell sandbox per session: transport, sandboxes, credentials
│   ├── AgentTransportLocalProcessAdapter.py  # development only
│   ├── local_paste_files.py                  # a session's files on this host's disk (no symlink followed)
│   ├── AgentTransportInMemoryAdapter.py      # tests: agents as coroutines
│   ├── AgentTransportMachineAdapter.py       # agents on enrolled machines (node/v1), and the routing
│   ├── MachinePolicyAdapters.py              # the organisation's switch and the composed policy, for machines
│   ├── LivePublisherAdapters.py            # bus (default) and in memory
│   ├── StaticAdapters.py                   # no-op waits, a static offer, fake clock and ids
│   └── WaitNotifierNotificationAdapter.py  # waits in the owner's "Needs you" inbox
├── testing/fake_acp_agent.py   # a fake ACP agent (python -m ...)
├── testing/ocsf_samples.py     # synthetic OCSF 1.8.0 records of OpenShell's shapes (tests)
└── tests/
    ├── agent_session__session_store__generic_test.py   # SessionStore contract
    ├── agent_session__profile_store__generic_test.py   # ProfileStore contract
    ├── agent_session_profiles_test.py        # the offer check, the profile copy, prompts, credentials, CRUD
    ├── agent_session_record_test.py          # what the session keeps of its events: usage, the last end, the task
    ├── agent_session__sandbox_policy_store__generic_test.py  # SandboxPolicyStore contract
    ├── agent_session_sandbox_policy_test.py  # the operations, IAM, the writes, the audit, the reconcile
    ├── agent_session__access_request_store__generic_test.py  # AccessRequestStore contract
    ├── agent_session_access_requests_test.py # chunks, the floor, answers, IAM, closes, the watchers, NATS
    ├── agent_session_sandbox_audit_test.py   # OpenShell's records: 401, 413, the filter, dedupe, the owner
    ├── agent_session_mcp_keys_test.py        # session keys: mint, revoke, renew, the route's check, ask
    ├── agent_session_transport__generic_test.py        # AgentTransport contract (PTY cases too)
    ├── agent_session_takeover_test.py        # terminal takeover in process
    ├── agent_session_takeover_nats_test.py   # terminal takeover over NATS
    ├── agent_session_files_test.py           # add_file, links in a prompt, close, IAM, over NATS
    ├── AgentSessionService_test.py
    ├── agent_session_restart_test.py
    ├── agent_session_authorization_test.py   # in process and over NATS
    ├── agent_session_agent_accounts_test.py  # a work agent's account, for its person
    ├── agent_session_sdk_test.py             # a module through the SDK, over NATS
    ├── agent_session__machine_store__generic_test.py   # MachineStore contract
    ├── agent_session_machines_test.py        # codes, enrolment, visibility, removal, heartbeats
    ├── agent_session_machines_nats_test.py   # the same over NATS, and the authorization contract
    ├── agent_session_on_machines_test.py     # sessions on a machine: the real node and the fake agent
    ├── abi_node.py                           # the real abi-node server and the fake gateway, in the test
    ├── machine_support.py                    # a real IAM, two people and a platform admin
    ├── agent_session__login_store__generic_test.py     # LoginStore contract
    ├── agent_session__login_sealer__generic_test.py    # LoginSealer contract
    ├── agent_session__login_usage__generic_test.py     # LoginUsageReader contract
    ├── agent_session__primary_ports__generic_test.py   # AgentSessions, TerminalStream, Machines and Logins: the service and the NATS client
    ├── agent_session__credential_delivery__generic_test.py  # CredentialDelivery contract
    ├── agent_session__sandbox_policy_writer__generic_test.py  # SandboxPolicyWriter contract
    ├── agent_session__mcp_session_key__generic_test.py # McpSessionKey contract
    ├── agent_session__live_publisher__generic_test.py  # LivePublisher contract, the bus over NATS too
    ├── agent_session__sealing_key_source__generic_test.py   # SealingKeySource contract
    ├── agent_session__inboxes__generic_test.py         # WaitNotifier and AccessRequestInbox contracts
    ├── agent_session_logins_test.py          # the token checks, the vendor's check, order, usage, open_login
    ├── agent_session_logins_authorization_test.py  # owner only, in process and over NATS
    ├── agent_session_logins_token_search_test.py   # the token in no log, event, document, entry or answer
    ├── agent_session_login_credential_test.py      # a session on its owner's login: the choice, the owner rules, the stop
    ├── agent_session_usage_limit_test.py           # out, throttle, switch, wait and continue, the 5-minute reading, never organisation
    ├── login_support.py                      # a real IAM, an activity log, a fake usage reader
    ├── nats_support.py                       # the service on a local nats-server
    └── support.py
```

## Session

Document `sessions/<session id>` (`_schema` 2), written with `if_version`:
id, owner (principal id), workspace id, container (the IAM container of the
start call), profile id, title, state, ACP session id, agent info (name,
version, protocol version, `loadSession`), mode, current turn id, open
requests (id and kind), `last_seq`, runner (the engine instance id that runs
its agent, or none), created, updated and last-activity times, and the
machine it runs on (`machine_id`, none on ABI) with its mode (`direct`, the
mode it got, not the one asked), its sandbox (`environment_id`, an
environment of `coding_environment`, set at its first start and kept as a
record after the sandbox goes) with its creation time (`sandbox_created_at`,
written each time its agent or its terminal is up, never by a start that
fails; none in a session stored before the field), and the `repository` and `branch` cloned into
that sandbox, `started_by` (the service account that started it on behalf of
its owner, by id: a work agent's account; none when its owner started it, or
a first-party service for them), and its `credential`: what its agent runs on, `organisation`
or the id of one of its owner's logins, never a value (none until its agent
first starts, and on a machine; see
[The credential of a session](#the-credential-of-a-session)). A document of
`_schema` 1 reads as 2: a session on ABI that had started ran on the
organisation's key (`organisation`), any other has none. A session that
waits for a usage limit has a `usage_wait` (the time it continues, whether
it then sends the continue prompt, and the turn whose prompt it sends again,
if any) and, in its document, `wait_until` (indexed; none when it does not
wait). On the wire only its time goes (`usage_wait_until`). It also keeps a **copy of its resolved
profile** (`profile`: the program's command, environment, model, prompt and
the names of its secrets, never a value): a change or a delete of the profile
does not change a session that runs, and a resume starts the same agent.
Its `settings` are the program, the model and the effort that its agent works
with, as its program last reported them
([What the agent works with](#what-the-agent-works-with)); a document stored
before them has none, and reads as what its profile asks for.
Three values are for a reader that does not read the events (a list). Each
one is absent in a session stored before it was recorded:

- `usage`: the context (tokens used, and how many it holds) and the cost, as
  its program last reported them (the `usage` events). An event that gives only
  one of them keeps the other. The numbers are the program's own: ABI adds
  nothing up, and a program that counts from zero again after a restart says so
  here too.
- `last_stop_reason`: how the last turn ended (`error`, `end_turn`, ...).
  After a turn that failed, the state is `idle` or `stopped`, as after one that
  worked: only this value tells them apart. It stays while the next turn runs.
  A give-back after work in the TUI clears it.
- `started_for`: the task that the caller of `start` started it for (its
  number, its stage then, and the agent of that stage, as people read them).
  The work service gives it for each agent of a task. It is a label: nobody
  checks it, it grants nothing, and the task may be in another stage since. The
  HTTP start does not take it.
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
| `start(workspace_id, profile_id, title?, prompt?, machine_id?, direct?, repository?, branch?, credential?, effort?)` | Checks `StartSession`, the machine ("Sessions on a machine"), the `repository` and `branch` names ([Sandboxes](#sandboxes); `INVALID_REQUEST`), `UseProfile` on the profile, the profile itself, a named `credential` ([The credential of a session](#the-credential-of-a-session)) and the workspace's offer (the feature and the profile's model: a refusal is a 403 at once, no session, no agent), and the live-agent limit (`CAPACITY`: no session is written); writes the session (`starting`) with its profile copy and returns at once. In the background: open the transport, `initialize`, `session/new`, `session/set_mode` if the profile names a mode, `session/set_config_option` if an effort is chosen (the start's `effort`, else the profile's), then the first prompt if given. An `effort` that is not a level's name: `INVALID_CONTENT`. |
| `prompt(session, content)` | Returns the turn id at once; the turn runs in the background. On `stopped`, it resumes first. A turn running: `TURN_RUNNING`. `content`: text blocks, and `resource_link` blocks to the session's own files ([Files](#files)); links only are a prompt too. |
| `add_file(session, name, content_type, data, size?)` | Checks `AddFile` (the owner only) and the state (not `closed` or `failed`), writes the file into the session's sandbox, outside its clone, and returns its `resource_link` block, for a next prompt. See [Files](#files). |
| `read_file(session, path, max_bytes)` | In process only. Checks `ReadFile` (the owner only), the state (not `closed` or `failed`) and the path's form, reads the regular file at `path` in the session's sandbox (under `/sandbox` or `/tmp` on OpenShell) and returns a `SessionFile` (name, size, sha256, bytes on the engine). See [Files that ABI reads](#files-that-abi-reads). |
| `answer(session, request_id, Answer)` | A permission takes an offered `option_id`; a question takes `action` (`accept` with `content`, `decline`, `cancel`). Not open: `REQUEST_NOT_OPEN`; an option not offered: `INVALID_ANSWER`. |
| `cancel(session)` | Sends `session/cancel` and answers each open request with `cancelled`, as ACP requires. The turn ends with the agent's `cancelled`. A turn not sent to the agent yet ends at once with `cancelled`. No turn: nothing (returns False, no audit event). A process that does not run the runner: `UNAVAILABLE`. |
| `stop(session)` | Stops the agent and frees its place before it returns: the turn is cancelled as `cancel` does (an agent that does not end it in `takeover_cancel_seconds` is stopped all the same: the turn ends `cancelled`), open requests close, the state is `stopped`. The sandbox and its files stay; a prompt or a resume loads the session again. Checks `Cancel`; the audit event only when a turn was cancelled. An agent that had no ACP session yet: `failed` (nothing can load it), its sandbox goes. A session that waits for a usage limit waits no more, and one that meets the limit during the stop neither waits nor moves to another login. Over NATS the client waits `TERMINAL_CALL_SECONDS`, more than the turn gets to end. An agent that its owner holds in a terminal goes on. A session `stopped`, `closed` or `failed`: nothing. A process that does not run the runner: `UNAVAILABLE`. The work service stops the agent of a run that ended with it. |
| `resume(session, credential?, effort?)` | A named `credential` is checked first, as at a start. On `stopped`: open the transport, `initialize`, `session/load`. The updates that `session/load` sends again are dropped (they are stored). No `loadSession`: `RESUME_UNSUPPORTED`, the session stays `stopped` and readable. A live agent: nothing. `effort`: the session's from now on, asked of a live agent too (empty: its profile's own, as at a start with none; none: no change). |
| `close(session)` | Ends a running turn (`cancelled`), closes the waits, stops the agent, state `closed`. Can be done again. |
| `list_live(workspace_id)` | The sessions of every person in the workspace that hold an agent now (or wait for a usage limit, and would start again by themselves), for a workspace administrator (`EndSessions`): who, which profile, the state, the number of the task (not its stage nor its agent) and the times, never a title, a content or an agent's detail (`Session.seen_by_an_administrator`). Empty for anyone else. |
| `stop_all_agents(reason?)`, `allow_agents_again(reason?)`, `agents_stop()` | The stop of all agents of the platform (a platform administrator): see [The stop of all agents](#the-stop-of-all-agents). |
| `list(workspace_id?, state?, repository?, branch?, cursor, limit)`, `list_all(...)`, `get(session)` | The caller's own sessions, newest first; `list_all` is every user's (admin). `repository` and `branch` are the ones that the start named, letter for letter. |
| `events(session, after_seq, limit)` | A page of stored events, in `seq` order. |
| `stream(session, after_seq)` | An `EventStream`: stored events after `after_seq`, then live ones, with no gap and no duplicate. |
| `list_profiles(workspace_id)`, `get_profile(id, workspace_id)` | The built-in and workspace profiles the caller may list (`ProfileView`: the profile, `usable`, `model_offered`). |
| `direct_mode(workspace_id)` | Whether the organisation of the workspace allows direct mode on enrolled machines (its sandbox policy's `direct_on_machines`): what a start form shows. The caller may use agent sessions in the workspace (`OfferCheck.caller_may_use`). A start checks it again. |
| `create_profile(id, spec, workspace_id)`, `update_profile(id, spec, workspace_id, version?)`, `delete_profile(id, workspace_id, version?)` | A workspace's own profiles (a workspace admin), with compare-and-set on `version`. A built-in profile is read-only. |
| `mcp_session(resource)` | For ABI's MCP route, in process: the live session a session key is bound to (the `resource` of the verified key or token). It must be the session's **current** key; else `MCP_KEY_REFUSED` (401). See [ABI's tools](#abis-tools-mcp-and-the-session-key). |
| `take_over(session, cancel_turn?)` | The owner runs the agent's own TUI on a PTY, in the same sandbox and on the same ACP session; returns the session `taken_over`. A running turn refuses (`TURN_RUNNING`) unless `cancel_turn`. Not done in 90 s: `TERMINAL_TIMEOUT` (it goes on). See [Terminal takeover](#terminal-takeover). |
| `give_back(session)` | Stops the TUI, starts the agent again with `session/load`, and imports the TUI's turns as events (`source: terminal`). Returns the session once the agent is up, or `starting` when it is not up 90 s after the call (the events follow). Not taken over: `NOT_TAKEN_OVER`. |
| `attach_terminal(session, cols, rows)` | One browser tab on the TUI (`TerminalStream`): the output, the status, input from the writer only. Checks the caller's use of the feature, as a prompt does. Not taken over: `NOT_TAKEN_OVER`. |
| `get_sandbox_policy`, `effective_sandbox_policy`, `update_sandbox_policy` | The sandbox policy of the call's container: see [Sandbox policy](#sandbox-policy). |
| `answer_access(session, request_id, approve, scope?)`, `list_access_requests(container?, state?, cursor, limit)` | The connections the sandboxes deny: see [Access requests](#access-requests). |
| `ask(session, message, choices?)` | The MCP tool `ask`: checks `AskUser` (the owner only), writes a `question` event and opens its wait, as `elicitation/create` does; returns the request id at once. Only during a turn (`NO_TURN`). The owner answers with `answer`. |

Errors (`AgentSessionPorts.py`) carry a wire `code` and an HTTP `status`:
`TURN_RUNNING` 409, `REQUEST_NOT_OPEN` 409, `RESUME_UNSUPPORTED` 409,
`SESSION_CLOSED` 409, `INVALID_ANSWER` 422, `INVALID_REQUEST` 422 (a prompt
block that is not text or a link to the session's own files), `FILE_TOO_BIG`
413 (a file over `max_file_bytes`), `FILE_WRITE_FAILED` 502 (the sandbox did
not take the file), `CAPACITY` 503, `PROFILE_NOT_FOUND` 404,
`INVALID_PROFILE` 422, `PROFILE_EXISTS` 409, `PROFILE_READ_ONLY` 409 (a
built-in profile), `PROFILE_CONFLICT` 409 (a stale `version`),
`MODEL_NOT_OFFERED` 403 (its message names the model), `FEATURE_NOT_OFFERED`
403,
`UNAVAILABLE` 503 (this engine does not run the runner), `AGENTS_STOPPED` 503
(all agents are stopped), `AGENTS_STOP_NOT_READ` 503 (whether they are could not
be read), `PERSON_NOT_ALLOWED` 403 (the session's person may not use it any
more), `OFFER_NOT_READ` 503
(the workspace's offer could not be read), `GIT_IDENTITY_NOT_READ` 503 and
`NO_GIT_IDENTITY` 422 (a takeover: the name for the commits), `NO_TURN` 409 (`ask`
with no turn), `MCP_KEY_REFUSED` 401 (a session key that is not the session's
current one), `TAKEN_OVER` 409 (a prompt, a resume or a second takeover of a
taken-over session), `TAKEOVER_UNSUPPORTED` 409 (no TUI in the profile's
program, an agent that cannot load its session, a session on a machine),
`NOT_TAKEN_OVER` 409, `TERMINAL_TIMEOUT` 504 (a takeover or a give-back that
the engine did not end in `TERMINAL_ENGINE_SECONDS`, 90: it goes on, read the
session), `SANDBOX_POLICY_CONFLICT` 409 (a stale `if_version`, or a
sandbox policy saved meanwhile), `ACCESS_REQUEST_NOT_OPEN` 409 (an answer to
an access request that is not pending), and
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
It asks for `ReadEvents` again each 30 s, for the caller that opened it: a
reader who lost the right gets no more events and the stream ends. A check
that gets no answer decides nothing: it is asked again at the next time.

## Events

Collection `events`, id `<session id>#<seq, 20 digits>`, create-only. Each
event: session id, `seq`, `at` (UTC), turn id (or none), kind, data,
`_schema`. The runner writes the event first, then moves the session's
`last_seq` to it by compare-and-set, then publishes it live. Live is best
effort; the store is the truth.

| Kind | Data | From ACP |
|---|---|---|
| `status` | `state`, `detail`; a move for a usage limit (detail `usage limit`) adds `credential`, `login_name` (the new login), `previous_credential` and `previous_resets_at` (when the old login has room again) | the service |
| `user_message` | `content` blocks: text, and the `resource_link` blocks as the prompt gave them; `source: service` for the service's own prompt (the continue prompt after a usage limit) | the prompt |
| `text` | `role` (`agent`, `thought`), `text` | `agent_message_chunk`, `agent_thought_chunk`, merged for up to `text_merge_ms` (250) or `text_merge_bytes` (4096) |
| `tool_call` | `tool_call_id`, `title`, `kind`, `status`, `input`, `output`, `content` (text, terminal, diff paths), `locations`; `update: true` with the changed fields only | `tool_call`, `tool_call_update` |
| `diff` | `tool_call_id`, `path`, `old_text` (none for a new file), `new_text` | tool call content of type `diff` |
| `plan` | `entries` (`content`, `priority`, `status`), the whole plan each time | `plan` |
| `permission` / `permission_answer` | `request_id`, `tool_call_id`, `title`, `options` (`id`, `name`, `kind`) / `outcome` (`selected` with `option_id`, or `cancelled`), `by` | `session/request_permission` |
| `question` / `question_answer` | `request_id`, `message`, `schema` (form) or `url`, `tool_call_id` / `action` (`accept`, `decline`, `cancel`), `content`, `by` | `elicitation/create` |
| `usage` | `context` (`used`, `size`) and `cost` (`amount`, `currency`), or `tokens` (`input`, `output`, `total`, `thought`, `cache_read`, `cache_write`) | `usage_update`, or the prompt answer's `usage` |
| `mode` | `mode` | `current_mode_update` |
| `agent_settings` | `program` (its name), `model` and `effort`, each with `asked`, `value` (the real one; null: not reported), `source` (`used`, `option`, `asked`, null) and `refused`; all of them each time ([What the agent works with](#what-the-agent-works-with)) | the options of `session/new`, `session/load`, `session/set_config_option` and `config_option_update`, and the program's own reports |
| `turn_start` / `turn_end` | `turn_id` / `turn_id`, `stop_reason`: ACP's `end_turn`, `max_tokens`, `max_turn_requests`, `refusal`, `cancelled`, or the service's `interrupted`, `error` | `session/prompt` and its answer |
| `takeover` | `by`, `turn_cancelled` | the service |
| `give_back` | `reason` (`button`, `tui_exit`, `no_browser`, `engine_stop`, `close`, `error`), `by`, `import` (`done`, `skipped`, `none`), `count` (the events imported) | the service |
| `access_request` / `access_answer` | `request_id`, `host`, `port`, `binary`, `rule` (the rule the sandbox proposed: `name`, `host`, `port`, `protocol`, `access`, `binaries`), `container`, `sandbox` / `request_id`, `outcome` (`approved`, `rejected`, `closed`), `scope` (an approval's), `by` (null for `closed`), `reason` (`closed` only) | the service: a connection the sandbox denied ([Access requests](#access-requests)) |
| `error` | `code` (`start_failed`, `resume_failed`, `conversation_lost`, `agent_exit`, `acp_error`, `internal_error`, `offer_refused`, and the credential's: `usage_limit`, `no_credential`, `login_not_usable`, `login_not_in_person`, `login_not_offered`, `login_removed`; `git_identity_not_read`: a start after a usage limit that waits again), `message`, `stderr` (a short tail); for `conversation_lost`, `sandbox` (`replaced` or `kept`, see [Sandboxes](#sandboxes)); for `offer_refused`, `reason` (`MODEL_NOT_OFFERED`, `FEATURE_NOT_OFFERED`) and the `turn_id` refused; for `usage_limit`, `resets_at` (the earliest reset, when known) and `continues_at` (the time the session continues by itself, see [The usage limit](#the-usage-limit)); for `login_removed`, `reason` (`removed`, `replaced`) | the service |

- `by` is the principal that answered, or `service` for what the service
  closed itself (a turn's end, a restart).
- The TUI's turns, imported at the give-back, are `user_message`, `text`,
  `tool_call`, `diff`, `plan`, `usage` and `mode` events with `source:
  "terminal"` in their data and no turn id.
- Other ACP updates (`available_commands_update`, ...) are not stored, nor
  any update of another ACP session id (a helper agent's).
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
  `session/new`, `session/load`, `session/list` (after a failed load only,
  see [Sandboxes](#sandboxes)), `session/set_mode`, `session/prompt`,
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
  `prompt` on `stopped` and `resume` give `CAPACITY`. A start holds its place
  (`place_for`) before it writes its session, so one that finds no place leaves
  no session. The runner never stops an agent to give its place to another one:
  a place becomes free at an idle stop, a `stop`, a `close`, an exit or a failed
  start. The work service's runs wait for one (`services/work/AGENTS.md`); any
  other caller gets the refusal.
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

## What the agent works with

The model and the effort of a session are two values, each with what was
**asked** for (the profile's; for the effort, the start's first) and what the
program **reports**. The surest report wins:

1. `used`: the program says that it works with it (the provider's answer);
2. `option`: the program's own setting says it;
3. neither: only `asked` is known. It is never given as the real value
   (`value` is null). `default` and an empty value are no report.

`Session.agent_settings` gives them; the routes give them as the event does.
`agent_settings` is written at a start of the agent, just before its `idle`
status, then each time a reader would see another value, and for the first
model `used` after a start (a reader of the events then knows that a later one
is a change, also when the option says the same all the time). Any other report
that only makes a value surer changes the session alone. A new start of the agent
(a resume, a give-back) keeps nothing of the last one: it reads again. A
stopped session keeps the values that its agent last worked with. While a
session is taken over, the person works in the TUI, which reports nothing
here: the values go back to what was asked for.

**The effort asked for** is set after `session/new` and after each
`session/load`, before any prompt, with `session/set_config_option` on the
option of the category `thought_level`. No effort chosen: no call. A program
with no such option, a level that it refuses, or no answer in
`EFFORT_SECONDS` (10) does not stop the start: the effort is `refused` and the
agent works with its own. A profile's `effort`, and a start's, is a level's
name (`[a-z][a-z0-9_-]*`, never `default`); the levels are the program's, and
some models take fewer. The session's copy of its profile keeps the chosen
effort and, apart from it, the profile's own (`own_effort`): a resume with an
empty `effort` takes the choice back and returns to that one. A resume's effort
is stored at once, so the next start sets it even if this agent ends first.

**What each program reports** (`agent_reports.py`, seen on the versions of
ABI's agent image):

| Program | Model | Effort |
|---|---|---|
| Claude Code (`claude-agent-acp` 0.113.0) | `usage_update._meta["_claude/model"]` (used), the option `model` | a hook (used), the option `effort`. Levels: `low`, `medium`, `high`, `xhigh`, `max`; a model with no effort has no option |
| Codex (`codex-acp` 2.12.1) | the option `model` | the option `reasoning_effort`. Levels: `low`, `medium`, `high`, `xhigh`, and by model `max`, `ultra` |
| OpenCode (1.19.6) | the option `model` | the option `effort`. Levels: `low`, `medium`, `high`, `xhigh`, `max`, by model |
| another ACP agent | its option of category `model` | its option of category `thought_level` |

**Claude Code's hook.** Its option does not say the real effort: it is
`default` until one is set, and a typed `/effort` does not change it. So
`_meta.claudeCode` of `session/new` and `session/load` gets a hook for
`PreToolUse` and `Stop` that writes `abi-effort=$CLAUDE_EFFORT`, and asks for
the raw messages of hooks; `_meta` that is there stays (lists are added to).
The adapter gives the hook's output back as the notification
`_claude/sdkMessage`, which is read and never written to the timeline. The
hook says nothing in a helper agent, which has an effort of its own under the
same session id. If the hook gives nothing (a new version, a hook that a
policy turns off), the session works, and the effort is the option's or not
reported; an empty `abi-effort=` clears only what an earlier hook said. The
runner sends all this only to the program that answers
`initialize` with that adapter's name.

## Ports

| Port | Adapters |
|---|---|
| `SessionStore` | `SessionStoreDocumentAdapter` (namespace `naas_abi_core.services.agent_session`, collections `sessions` and `events`; indexes `owner`, `workspace_id`, `state`, `created_at` and `session_id`, `seq`; a compound index of `owner`, `workspace_id` and `repository`, by `created_at`, for the list of one repository), `SessionStoreInMemoryAdapter` |
| `AgentTransport` | `AgentTransportLocalProcessAdapter` (development), `AgentTransportInMemoryAdapter` (tests), `AgentTransportMachineAdapter` (enrolled machines, over `node/v1`), `AgentTransportRoutingAdapter` (a launch spec with a `machine_id` to the machine adapter, else the default), `AgentTransportOpenShellAdapter` (the session's OpenShell sandbox, see [Sandboxes](#sandboxes)). |
| `LivePublisher` | `LivePublisherBusAdapter` (topic `agent_session`, routing key = session id; one bus subscription per process, to `#`, fanned out locally), `LivePublisherInMemoryAdapter`. Contract: `tests/agent_session__live_publisher__generic_test.py`. The topic carries every user's sessions, and the bus checks no subscriber: it is a **reserved topic root** (`iam/broker.py` `RESERVED_TOPIC_ROOTS`), so no module manifest can be granted it, even approved. Clients read events through `events`/`stream` (`ReadEvents`). |
| `WaitNotifier` | `WaitNotifierNotificationAdapter` (default: the engine's notification service, see [Waits](#waits)); `WaitNotifierNoopAdapter`; `WaitNotifierRecordingAdapter` for tests. Contract: `tests/agent_session__inboxes__generic_test.py` |
| `ProfileResolver` | `ProfileCatalog` (`ProfileService.py`): the engine configuration's programs and built-in profiles, and the workspace profiles of a `ProfileStore` |
| `ProfileStore` | `ProfileStoreDocumentAdapter` (the same namespace, collection `profiles`, id `<workspace id>:<profile id>`, index `workspace_id`; compare-and-set on `version`), `ProfileStoreInMemoryAdapter`. Contract: `tests/agent_session__profile_store__generic_test.py` |
| `OfferCheck` | Registered by the host that knows the workspaces' offers (Nexus, at its start: `register_offer_check`); `OfferCheckStaticAdapter` for tests. No adapter: every check refuses (`UNAVAILABLE`) |
| `CredentialDelivery` | How an agent gets its profile's secrets and its session key (`mcp_headers`, `rotate`; `rotates_live` says whether it can change the key under a live agent). Each adapter refuses `launch`, `mcp_headers` and `rotate` for a session on an enrolled machine (`refuse_on_machine`, `SecretToMachineError`) before it grants anything: `CredentialDeliveryInMemoryAdapter` (tests), `CredentialDeliveryLocalAdapter` (`single_user_development` only: the secret service's values, by name, into the local agent's environment; the real key in the header; no rotation), `CredentialDeliveryOpenShellAdapter` (credentials of the session's sandbox: placeholders only, the key rotates under the live agent; see [Sandboxes](#sandboxes)). A secret with no value, or that the session's owner may not `Use` (they may see it or not), is `SecretNotAvailableError` with the key's name, beside a login too; a refusal of the sandbox gateway keeps its own reason. Contract: `tests/agent_session__credential_delivery__generic_test.py` |
| `McpSessionKey` | `McpSessionKeyIAMAdapter` (default: personal keys of the session's owner, made and revoked by the engine's IAM as `engine`), `McpSessionKeyInMemoryAdapter` (tests). Contract: `tests/agent_session__mcp_session_key__generic_test.py` |
| `SessionSandboxes` | `SessionSandboxesOpenShellAdapter`: one sandbox for each session, through `coding_environment` ([Sandboxes](#sandboxes)). None: no sandbox |
| `Clock`, `Ids` | `SystemClock`, `RandomIds`; `FakeClock`, `SequentialIds` |
| `MachineStore` | `MachineStoreDocumentAdapter` (the same namespace, collections `machines` (indexes `owner`, `state`, `created_at`, `subject_token`) and `machine_codes` (index `owner`)), `MachineStoreInMemoryAdapter`. Contract: `tests/agent_session__machine_store__generic_test.py` |
| `MachineAccounts` | `MachineAccountsIAMAdapter`: the engine's IAM, as `engine` |
| `DirectModeSwitch` | `DirectModeSwitchSandboxPolicyAdapter` (default): the `direct_on_machines` field of the session's organisation's sandbox policy (off with no document, no organisation, or a store that cannot be read). `DirectModeSwitchStaticAdapter` (tests). Whether the organisation allows direct mode on enrolled machines |
| `AccessRequestStore` | `AccessRequestStoreDocumentAdapter` (the same namespace, collection `access_requests`), `AccessRequestStoreInMemoryAdapter`. Contract: `tests/agent_session__access_request_store__generic_test.py`. See [Access requests](#access-requests) |
| `AccessRequestInbox` | `AccessRequestInboxNotificationAdapter` (the engine's configuration: the approvers' "Needs you" items), `AccessRequestInboxNoopAdapter` (the service's default), `AccessRequestInboxRecordingAdapter` (tests). Contract: `tests/agent_session__inboxes__generic_test.py` |
| `MachineNetworkPolicy` | `MachineNetworkPolicySandboxPolicyAdapter` (the service binds it to the machine transport: `bind_network_policy`): the composed sandbox policy of the session's organisation, workspace and project, as the node's JSON (see [Sessions on a machine](#sessions-on-a-machine)). `MachineNetworkPolicyStaticAdapter` (tests). An unbound transport sends empty bytes (no egress). The network policy of a jailed session's sandbox |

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
- **Files** ([Files](#files)). `paste_folder(FileTarget)` is the absolute
  path, as the agent sees it, of the session's paste folder (no I/O; None: the
  transport takes no file). `put_file(FileTarget, name, chunks)` writes the
  async `chunks` to `<paste folder>/<new file id>/<name>` and returns that
  path. It needs no live agent. A stream that stops leaves nothing: the file
  is written under another name first, then renamed (or, on OpenShell, its
  size checked by a second command). `remove_files(FileTarget)` removes the
  paste folder; it can be called again. `FileTarget`: the owner, the session
  id, the session's placement (its sandbox), its container and its machine.
  `get_file(FileTarget, path, max_bytes=)` opens, for the time of an
  `async with`, the regular file at `path` (absolute, as the agent sees it):
  a `SandboxFile` with its name, its size and async `chunks` that give
  exactly that many bytes. It refuses (`INVALID_REQUEST`, no path in the
  text) a path that is not absolute or has `..`, one outside the folders it
  reads (also once its symlinks are resolved), a folder and a missing file;
  over `max_bytes`, `FILE_TOO_BIG`; a read that fails is `FILE_READ_FAILED`.
  See [Files that ABI reads](#files-that-abi-reads).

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
- **A lost conversation is named.** When the sandbox is up and the agent
  answers `session/load` with "resource not found" (JSON-RPC -32002, Claude
  Code), it no longer has the conversation, and no later resume can bring it
  back: the `error` event has the code `conversation_lost`. Codex and OpenCode
  answer with an internal error (-32603). Codex's details say it ("no rollout
  found for thread id"). OpenCode's say only that its session store failed, so
  the runner asks its `session/list`: a whole list without the session is a
  loss, a list that fails or has more pages is not (`_conversation_gone`).
  Checked with the agents of the agent-sandbox image. Every other failure of a
  resume (the gateway down, a sandbox not ready, a credential refused) keeps
  its own code, and a later resume can work. The event says what the service
  knows of the `sandbox`: `replaced` only when the creation time recorded at
  the last start that worked and the one of now are both known and differ (the
  sandbox was lost, and `ensure` made another one), `kept` in all other cases.
  The session stays `stopped` and its sandbox stays: the service deletes
  nothing by itself, since a kept sandbox can hold files that were not pushed.
  Who drives the session decides. `kept` is no proof that the files are there:
  a gateway can make a sandbox's container again, empty, with the old creation
  time.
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
  list is a warning. A list, a delete or a revoke that failed is tried again
  at the next checks of the runner, with no wait for a new lease.
- **A sandbox whose owner left still goes** (`_delete_ended`): the close and
  the sweep delete a session's sandbox for its owner first. One its owner may
  no longer delete (a person with no role left: their sandbox is not found to
  them) goes as the engine's own, as the service made it for a session that
  has ended. Its grants go with it. Without this, a person who left would
  keep a running sandbox.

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
its binaries only. `launch` returns no value. Before it grants anything,
`launch` (and `launch_login`) removes **every** grant that the sandbox still
holds, also when the profile has no secret and no login: a secret that left the
profile, an older login or an older MCP key never stays for the new agent. When
a grant cannot be read or removed, the start fails (`start_failed` or
`resume_failed`): no agent runs with an old credential.

**The MCP key** (`mcp_headers`, `rotate`, `revoke`): the runner mints the
session key (`McpSessionKey`, see [ABI's tools](#abis-tools-mcp-and-the-session-key))
before the launch, for a profile with tools, and gives it to the adapter in
process. The key goes in **its own provider**
(profile `abi-mcp`, variable `ABI_MCP_KEY`, a bearer credential with a
stable placeholder), attached to this sandbox only
(`coding_environment.grant_credential`). `mcp_headers` always makes a **new
grant**, never a new value in an old one: the grant waits until the sandbox has
applied it, so the agent's first MCP call has the current key. The header of
`session/new` and `session/load` (server `abi`, `mcp_url`) carries the **placeholder**, read
from the sandbox (`credential_placeholder`): the agent never holds the key.
`rotate`, only for an agent that runs, gives a new value under the same
placeholder (`coding_environment.rotate_credential`: OpenShell's `UpdateProvider`, not
`RotateProviderCredential`, which starts a refresh that the gateway owns and
takes no value). It does not wait: the sandbox applies the value some seconds
later (about 8 s in a live check), well in the 60 s grace of the old key.
`rotates_live` is true; `rotate` returns false when the sandbox holds no MCP
grant (the agent stopped), and the runner backs off.
At the end of the agent (idle stop, close, failure, engine shutdown) `revoke`
detaches and deletes the MCP provider and the secrets' grants.

**The grants are read from the sandbox** (`coding_environment.credential_grants`:
its providers of kind `grant`), never kept in memory: `rotate` finds the MCP
provider there, and `revoke` takes each grant there: for the session's owner,
or, when the owner lost the right (denied, a sandbox that they do not see any
more, or a person for whom IAM gives no key: suspended or deleted), as the
engine alone, as for the delete of a sandbox. Whether the owner may is asked
first (`coding_environment.may`), never tried: the action log has no refusal of
a person who did nothing. A sandbox that is gone holds nothing: that is no
failed revocation, and a provider that it left at the gateway goes too. So an
idle stop leaves no key and no login in the sandbox of a person who lost the
right, and they have ABI's tools again at their first answer with the right
back. The engine that takes the lease after a crash revokes the grants of each
session that it moves to `stopped` (no agent runs there now). When the gateway
or IAM does not answer, `revoke` tries each grant, the stop goes on, and a
warning names the session and the type of the error. The runner tries that
revoke again at each check (`_revoke_again`, under the sandbox's lock, never for
an agent that runs again). The next start removes what is left before it gives
new grants, and the close deletes the sandbox with its providers.

**Egress.** `use_mcp_endpoint(mcp_url)`: the service sets it at
`set_services`. The host of `mcp_url` goes on the allow-list of new sandboxes
for the agent binaries (`/usr/local/bin/claude`, `codex`, `opencode`), with
the `abi-mcp` profile's endpoint. Set `mcp_url` to the route as a sandbox
reaches it.

**A repository and a branch** (`start(..., repository, branch, cut_from)`,
the NATS contract (`StartRequest.cut_from`, field 11), the SDK client, the
Nexus route): `repository` is a `source_control` id (`<owner>/<name>` on the
default forge, `<forge>:<owner>/<name>` on a named forge) and goes to
`provision`, which clones it with the git credential of its forge, for the
owner (`coding_environment`'s `AGENTS.md`, "Git on each forge": a token of
the owner's forge user, a token for the one repository, or the forge's bot
token by a secret grant). `branch` is checked out, or made from the first
branch of `cut_from` that the remote has (none of them: the agent's start
fails; empty: the default branch). The names are checked (`repository_ok`,
`branch_name_ok`, at most 4 in `cut_from`) and given after `--` in the clone
script. A start refuses them (`INVALID_REQUEST`) where no sandbox runs, with a
`machine_id`, a branch with no repository, or `cut_from` with no branch. The
session keeps the three (`Session.repository`, `branch`, `cut_from`). An
existing sandbox keeps its clone. The working folder is `/sandbox/<name>`, the
last segment of the id.

**Git credentials that end.** A repository token of a named forge ends (a
GitHub App's after one hour): the runner calls
`SessionSandboxes.renew_credentials` at each check (`idle_check_seconds`;
`AgentSessionRunner.renew_git_credentials` runs it now), which calls
`coding_environment.renew_git_credentials`: each token that ends soon is
renewed as the owner who minted it, under the same placeholder, so the
running agent's next push uses it. The token is revoked when the sandbox is
deleted (the session's close, or the sweep).

**The commits name the person** (`git_identity.py`). At each start of the
agent (a start, a resume, a restart, a takeover's replay and its TUI) the
runner reads the name and the email of the session's owner from IAM, as
`engine`, and gives them in the launch's environment, last:
`GIT_AUTHOR_NAME`, `GIT_AUTHOR_EMAIL`, `GIT_COMMITTER_NAME`,
`GIT_COMMITTER_EMAIL`. git takes them before any configuration file, so an
agent that changes `user.name` changes nothing. The owner is always a person,
for a coordinator and a Master too. `SessionSandboxes.set_git_identity` writes
`user.name` and `user.email` in the sandbox's global git configuration as
well, with or without a clone, also in a sandbox that was there already: for a
process that does not get the launch's environment (git that refuses to write
its file is a warning).

- **The person's email is public to whoever reads the commits**: on a public
  repository, to everyone. It is the email of their account.
- An email in the display name is not part of the name: `Alice
  (alice@example.com)` is `Alice` (`iam/person_name.py`, the one version for
  every service that shows a name to others).
- No name in IAM (or one git cannot use): the part of the email before the
  `@`. Line breaks, control characters, `<` and `>` are taken out.
- No email in IAM, or no such person any more: the start fails and says so
  (`NO_GIT_IDENTITY`), before a credential or a sandbox.
- **A read that fails decides nothing.** An agent never runs with no name, or
  with another person's, because of a read, and an agent that runs is never
  stopped by one:
  - a start or a resume tries again after 0.5, 1, 2, 4, 8 and 15 s
    (`RunnerSettings.git_identity_waits`), then fails (`start_failed`, or
    `resume_failed` and the session stays `stopped`), with no new sandbox;
  - a takeover reads the name before it stops anything (three more tries):
    refused (`GIT_IDENTITY_NOT_READ` 503, `NO_GIT_IDENTITY` 422), the agent and
    its turn go on;
  - the start after a usage limit waits again, with the same prompt
    (`git_identity_not_read`, "Wait" below);
  - where the service itself stopped the agent to start it again (a move to
    another login, a key renewal, a give-back), the new one keeps the name of the
    old one, which is the same person's.
- **Direct mode on an enrolled machine** keeps the person's own git settings:
  nothing is read or given. Jailed on a machine, the agent gets the
  environment (the machine's sandbox has no git configuration of theirs).
- Without IAM (single-user development), and for a session that a service
  account owns, there is nobody to name: nothing is given.
- A Master's `master_git` write runs outside its agent's process: `work`'s
  `host/master_sandboxes.py` gives it the same four variables.

**No co-author line.** Claude Code adds a `Co-Authored-By` line to a commit and
a "Generated with" line to a pull request unless its setting `attribution` has
two empty texts. The built-in `CLAUDE_CODE` program gives it to every session
in `session_meta` (`options.settings`, above the settings files that the agent
can write) and to the TUI (`--settings`). An engine configuration that writes
its own `programs` sets both. The other programs of the image: OpenCode
(1.19.6) adds a line only in `opencode github run`, which ABI does not use.
Codex (0.172.0) asks its model for one when the person's ChatGPT workspace has
commit attribution on, and has no setting of its own for it; ABI has no
built-in Codex program. The briefs of `work` ask every agent for no such line.
`tests/agent_session_git_identity_live_test.py` (`AGENT_GIT_IDENTITY_LIVE_TEST=1`)
checks the commits of the real agent: after a start, after a resume, and a
Master's.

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
  /usr/local/bin/claude --resume "$1" --permission-mode default --settings
  <the attribution setting>' claude-tui {session_id}`. Its first run asks questions that only `~/.claude.json`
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
5. The `agent_settings` go back to what was asked for. Status `taken_over`
   (detail `taken over by <principal>`), the `lease`, then the `takeover`
   event and the audit event.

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

## Sandbox policy

The hosts that the agents' sandboxes may reach, set by people for an
organisation, a workspace and a project (`sandbox_policy/`, the domain, with
no adapter import). Each of these containers holds at most one
`SandboxPolicyDocument`:

- **The organisation's is the floor**: `blocked` hosts, `may_allow` (the
  boundary: when it is not empty, each host allowed below the organisation
  must be inside it; empty means no boundary), `allowed` hosts and
  `access_requests` (whether a sandbox may ask for more; on by default) and
  `direct_on_machines` (whether an agent may run directly as its user, with
  no sandbox, on the user's own enrolled machine; **off by default**; see
  [Sessions on a machine](#sessions-on-a-machine)).
- **A workspace's and a project's** hold `allowed` and `blocked` hosts only.
  `may_allow`, `access_requests: false` or `direct_on_machines: true` there
  is `INVALID_REQUEST`.

**Entries.** An `allowed` entry: `host`, `port` (443), `binaries` (absolute
paths, a glob such as `/usr/bin/*` too, no `.` or `..` segment; none: any
binary, `/**`), `protocol` (`rest` or `tcp`), `access` (`read-only`,
`read-write`, `full`; `tcp` is always `full`: it is not inspected) and a
`note`. A `blocked` or `may_allow` entry: `host` and an optional `port` (none:
every port). A host is an exact lowercase name or `*.` and a domain of two
labels at least (`*.com` is refused, as the sandbox refuses it); an address
is not a host name. In an `allowed` entry `*.example.com` lets through one
label under the domain, as the sandbox matches it; in a `blocked` or a
`may_allow` entry it names every host under the domain, at any depth.

**The host that the sandbox runs on.** No `allowed` entry, grant or access
request names it (`HOST_NAMES`, `host_refusal`): `host.openshell.internal`,
`host.docker.internal`, `host.containers.internal` and
`gateway.docker.internal` (OpenShell's drivers map them to the host: with the
supervisor on the host's network, that is the host's own 127.0.0.1, with its
databases and APIs), `localhost`, `localhost.localdomain`, `ip6-localhost`,
`ip6-loopback` and every name under `localhost` (loopbacks), and
`metadata.google.internal` (a cloud host's metadata server). A `*.` entry that
lets one of them through counts too (`*.openshell.internal`). A `blocked` or a
`may_allow` entry may name them. ABI's own rules (`abi_git`, `abi_mcp`) are not
entries, and the configured `egress` list is the operator's: neither is
checked.

**Public addresses only.** Any name can resolve to a private address (a
DNS record that a person controls, such as `10-0-0-1.nip.io`), and OpenShell
0.1.10 lets a name through to a private address when its rule names no
addresses: no name list closes that. So each rule of an `allowed` entry or a
grant is `public_only`: the OpenShell adapter writes it with `allowed_ips` =
`PUBLIC_ADDRESSES` (IPv4 and IPv6 global unicast, without the private,
shared, loopback, link-local, documentation, benchmarking, multicast, 6to4
and reserved ranges of `NOT_PUBLIC`). The sandbox then connects only when the
name resolves to a public address. An approval limits the chunk's own rule
the same way before it approves it (see "Access requests"). The platform's
rules (the configured `egress`) and ABI's own are the operator's: not
limited.

**The platform's blocks.** `PolicyBase.blocked`: the `blocked` patterns of
the coding environment's configuration (the OpenShell adapter's `blocked`).
Below every level: they remove the platform's rules and every level's
entries and grants (never ABI's own), no level allows a host they block, and
an access request for one is refused at once (`Blocked by the platform
(...)`).

**Checks at a save** (`check_document`, `InvalidContentError`, 422): the
fields above, 200 entries a list at most, and for a workspace's or a
project's document, each **new or changed** `allowed` entry against the
floor. An entry that the organisation blocks is refused; an entry outside a
non-empty boundary is refused, and the message names the boundary (`... is
outside the organization's boundary (may_allow: *.example.com)`). At every
level, the organisation's too, a new or changed entry for the host that the
sandbox runs on (`... reaches the host that the sandbox runs on (...)`), or
that the platform blocks (`... is blocked by the platform (...)`), is
refused; one stored before that check is kept, inactive. An entry
that the document stores already (the same host, port, binaries, protocol
and access) is not checked again: when the organisation blocks it later, or
puts it outside its boundary, it stays, inactive with its reason, and does
not stop a save of the other entries. The organisation's own `allowed`
entries must be inside its own boundary. The messages and reasons that a
person reads (these checks, the inactive reasons, the floor's reasons of an
access request) write "organization", as Nexus does.

**The composer** (`SandboxPolicyComposer.compose`, a pure function):

```
policy = base (the platform's rules and ABI's own)
       + allowed (organisation, workspace, project)
       + the grants of the sandbox (its access requests approved for it alone)
       - each rule that a blocked entry of any level, or of the platform, blocks
       - each allowed entry and grant outside the non-empty boundary
       - each allowed entry and grant for the host that the sandbox runs on
each rule of an allowed entry or a grant: public_only (public addresses only)
```

- **A block wins**, except over ABI's own rules (`SOURCE_ABI`): the sandbox's own
  repository for `/usr/bin/git` (`abi_git`; `coding_environment`'s `AGENTS.md`,
  "What git opens") and ABI's MCP endpoint (`abi_mcp`). The
  configured `egress` list is the platform's (`SOURCE_PLATFORM`,
  `abi_egress_<i>`): a block removes it.
- **Names.** A document's rule is `abi_org_`, `abi_ws_`, `abi_project_` or
  `abi_grant_` and 16 hex digits of what it allows: the same entry has the
  same name in each composition. The same host, port, binaries, protocol and
  access from two levels is one rule.
- **Deterministic.** The rules are sorted by name; `hash` is the sha256 of
  what the sandbox enforces (names, hosts, ports, binaries, protocols,
  access, `public_only`, git's repositories; format `abi-sandbox-policy/3`: a
  sandbox written by an earlier version gets a new hash, and the reconcile writes
  it again). The same inputs give the same rules and the same hash. Two sandboxes
  with clones of two repositories have two hashes, and the effective policy of a
  container shows git's rule with no repository.
- **Case.** A host name has no case: the composer matches each rule's host
  in lower case, so a block or a boundary also matches a configured egress
  host such as `API.Example.com`. The written rule keeps the host as
  configured.
- **Inactive entries.** `inactive` gives each rule left out, with `reason`
  `blocked` (`detail`: the level, or the platform, and the pattern),
  `outside_boundary` (`detail`: the boundary) or `host` (`detail`: the name of
  the host that it reaches; an entry or a grant stored before ABI refused
  them).
- **No document and no grant**: the base's rules, which is the policy that a
  sandbox got before sandbox policies existed.
- **Limit.** The endpoints of the providers attached to a sandbox (a model
  key, a grant, the MCP key) are added by OpenShell from the provider
  profiles, not from this policy: no `blocked` entry removes them.

**Operations** (`AgentSessionService`, in `SandboxPolicyService.py`). The
document of a call is the one of the **call's container** (an organisation,
a workspace, or a project: `abi:.../work:project/<id>`), named
`<container>/agent_session:sandbox_policy/-`. IAM checks first, on the
call's container: a caller with no right gets a permission error, whatever
it names. Then a `container` argument (or a document's `container`) that
names another one is `INVALID_REQUEST`.

| Operation | What it does |
|---|---|
| `get_sandbox_policy(container?)` | The document (`GetSandboxPolicy`); one at version 0 with the defaults when none is stored. |
| `effective_sandbox_policy(container?)` | What the container's sandboxes get before their own grants: the rules, the inactive entries with their reason, the hash (`GetSandboxPolicy`). |
| `update_sandbox_policy(document, container?, if_version?)` | Replaces the document (`UpdateSandboxPolicy`), at `if_version` (the version read; 0: none stored yet) or the current one. A stale version: `SANDBOX_POLICY_CONFLICT` (409). Then it writes the policy of each live sandbox of the container (an organisation's: of each of its workspaces) and returns the document with `sandboxes_updated`, `sandboxes_failed` and `sandboxes_pending`, after `apply_seconds` at most. The save stands when a write fails. |

**Writes to the sandboxes.** The port `SandboxPolicyWriter`
(`SandboxPolicyPorts.py`): `base()`, `live_sandboxes(container)` (None:
every sandbox), `sandbox(id)`, `write(sandbox, policy)` and
`bind_source(source)`; and a sandbox's draft policy, for the access requests:
`drafts(id)` (its pending chunks), `approve_draft(id, chunk)`,
`reject_draft(id, chunk_id, reason)` (a chunk that is not pending any more:
`DraftNotPending`) and `watch_drafts(id, after_cursor)`. Adapters: `SandboxPolicyWriterInMemoryAdapter`
(tests), `SandboxPolicyWriterCodingEnvironmentAdapter` (the default: it asks
the coding environment's backend for its writer; with no backend wired it
has no sandbox) and, in `coding_environment`, `OpenShellSandboxPolicyWriter`
(see its `AGENTS.md`).

- **Time budget.** A save writes `write_workers` (8) sandboxes at a time and
  answers after `apply_seconds` (5 s) at most, below the 10 s NATS deadline
  of the call (which also holds the store's read and write). The writes not
  done by then are `pending` in the answer: they go on after it, and the
  reconcile job repairs one that fails. So a save of an organisation with
  many live sandboxes never times out after it stored the document. Each
  write runs in a copy of the call's context.
- A sandbox whose policy hash is the composed one is not written again.
- A write that loses its compare-and-set (`PolicyWriteConflict`: another
  writer changed the sandbox) reads the sandbox again, reads the documents
  again, composes again and writes again: `max_write_attempts` (3) times at
  most. A sandbox that is gone counts as neither updated nor failed.
- One sandbox that fails never stops the others. A list of sandboxes that
  fails counts as one failure: the reconcile job writes them later.
- **A start writes the policy.** A new sandbox gets its composed policy at
  create (`SandboxPolicySource.policy_for`), and the coding environment calls
  `sandbox_started` when a sandbox starts or is taken again: a document saved
  while no writer reached it is applied then. It never raises: a failure is
  logged and recorded, the start goes on.
- **The reconcile job** (`AgentSessionJobs.py`, owner
  `naas_abi_core.agent_session`, job `sandbox_policy_reconcile`, trigger
  `Every(reconcile_seconds)`, timeout 10 minutes) first puts right what the
  backend keeps besides the policies (`SandboxPolicyWriter.refresh_backend`:
  OpenShell's provider profiles, with their present hosts; a failure is
  logged and stops no policy write). Then it checks each live sandbox
  and writes the ones whose policy hash is not the composed one (a write
  that a save missed, a sandbox that was down). Its result counts
  `checked`, `repaired` and `failed`, and in `backend_failed` the parts of the
  backend that were not put right (the workspaces that keep old profiles); the
  job's log line has them all. Then it forgets the recorded write
  failures of the sandboxes that are gone (`forget_failures`). It runs on
  the engine that owns the service, and not with `writer: none`, nor when
  the writer found no backend at the wiring. In NATS mode the job host runs
  it (`Engine.job_owners`). Without NATS there is no job host: the process
  that serves the agent sessions runs the same reconcile on a thread
  (`InProcessReconcile`), which `start_runner(..., reconcile=True)` starts
  and `stop_runner` stops (`Engine` passes `reconcile` when it has no
  NATS). A run that fails is logged; the next one tries again.
- **A writer with no backend.** `writer: coding_environment` needs the
  coding environment in the same engine, with a backend that writes
  policies (OpenShell). Without it, the wiring logs a warning once
  (`sandbox policies are stored but not enforced`), a save stores the
  document and updates no sandbox, and the engine hosts no reconcile job.
- **NATS mode.** When the engine runs the coding environment with a
  sandbox adapter (OpenShell), the NATS wiring gives `agent_session` that
  service itself, not its NATS client (`EngineNATSDependencies.build`): the
  sandboxes, the transport, the credentials and the writer reach it in
  process, the writer has its backend, and the engine hosts the reconcile
  job. Another backend (Coder, a local folder) keeps the NATS client: the
  writer then has no backend. The profile's secrets are given in process
  too (`Secret.use` on the engine's own secret service): the session's owner
  needs `secret:Use` on the key, never `secret:Get`.
  `tests/agent_session_nats_wiring_test.py` wires the engine so, starts a
  session in a sandbox with `Use` on the key, and checks that a start without
  it is refused.

**Audit** (the activity log, best effort: a failure to record never stops a
save):

- `sandbox_policy.updated`, by the person who saved (the actor is the
  call's): `container`, `level`, `version`, `previous_version`, `summary`
  (for each list, the entries added and removed; `access_requests` and
  `direct_on_machines` (`{"from": ..., "to": ...}`) when it
  changed), `sandboxes_updated`, `sandboxes_failed`, `sandboxes_pending`.
- `sandbox_policy.write_failed`, by the engine, **once for each sandbox and
  policy hash** (`SandboxPolicyStore.first_failure`): `sandbox`, `container`,
  `owner`, `policy_hash`, `error` (300 characters at most). A policy that was
  not composed has no hash (`policy_hash` is empty): its key is
  `compose:<error type>`, so a later failure of another type is recorded
  too. Each failure is logged. The marks of a sandbox that is gone are
  deleted by the reconcile run; the marks of a live sandbox stay (one for
  each policy hash that failed on it).

**Store** (`SandboxPolicyStore`, compare-and-set on `version`, 0:
create-only): `SandboxPolicyStoreDocumentAdapter` (the default: collection
`sandbox_policies`, id = the container's name, `if_version`, `_schema` 1,
`sandbox_policy_codec.py`; the failures marked once in
`sandbox_policy_failures`, deleted by `forget_failures`; the marks of
OpenShell's records in `sandbox_records`, see [OpenShell's records](#openshells-records))
and `SandboxPolicyStoreInMemoryAdapter`. Both pass
the generic contract
(`tests/agent_session__sandbox_policy_store__generic_test.py`).

## Access requests

A connection that an agent's sandbox denies becomes an **access request**
(`access_requests/`, the domain, with no adapter import). The sandbox keeps
the connection as a pending chunk of its draft policy (OpenShell's
`PolicyChunk`: the rule it proposes, the binary that tried, a review token);
ABI keeps one `AccessRequest` for each sandbox and chunk.

**The flow.**

1. **The watchers** (`AccessRequestWatchers.py`). The serving engine runs
   them, as it runs the session runner (`start_runner`, `stop_runner`), when
   a backend writes the policies. One follower thread for each live sandbox
   of a session (a live state, on ABI, with an `environment_id`) follows the
   sandbox's events (`watch_drafts`, OpenShell's `WatchSandbox` with
   `follow_events`); at each `draft_policy_update` it reads the pending
   chunks (`drafts`, `GetDraftPolicy` with `status_filter: pending`). At its
   start and after each reconnect it reads them again: a dropped watch loses
   nothing. A dropped watch reconnects after the last event it read
   (`resume_after_cursor`), with a back-off from 0.5 s to 30 s. **The poll**:
   each `access_request_poll_seconds` (5), one thread reads the pending
   chunks of each followed sandbox too. OpenShell 0.1.10's gateway sends no
   `draft_policy_update` on the stream (checked on a live gateway: its
   supervisors send their denials every 10 s, `OPENSHELL_DENIAL_FLUSH_INTERVAL_SECS`,
   and the gateway publishes no event for them), so there the poll finds each
   new chunk, 10 to 15 s after the denial. A scan, at the
   start and each `access_request_scan_seconds` (30), starts the followers of
   new live sandboxes, ends those of the sessions that are not live, and
   closes the pending requests of the sessions that ended and of the sandboxes
   that are gone. A follower whose thread ended leaves the list. If it ended
   because its sandbox went, the sandbox is remembered: a scan follows it
   again only when the backend gives it again (under the same id), so a
   sandbox that is gone gets no new watch at each scan. Everything runs as
   the `engine` account.

   **The stop** (`stop_runner`): the watchers get the stop signal
   (`signal`), the engine waits for their threads 5 s in all (`join`: also
   the followers that a scan ended), and then the runner stops (it
   interrupts the turns). So **a stop interrupts the turns up to
   `stop_seconds` (5 s) later**. The loop still runs during the wait, so a
   watcher's event write can end. A write waits `ACCESS_NOTE_SECONDS` (10 s)
   for the loop to start it (`note_event`'s `timeout`: a write that did not
   start by then never happens), and one that started gets 10 s more (20 s
   in all; then `EventWriteUnknown`). A watcher still in a write after the
   5 s wait ends it on its own: the runner's stop does not wait for it. A
   follower stops between two chunks. Every thread
   starts under the followers' lock, so a stop never meets one that is not
   started. A scan checks the signal under that lock before it starts
   followers, and again before it closes requests; each `start` has its own
   signal, so an earlier scan loop that did not end in time does not go on.
2. **A chunk** (`AccessRequestService.on_chunk`). The record is create-only,
   id `ar_` and 32 hex digits of the sandbox and chunk ids: the same chunk read
   again (a second notification, two watchers) makes no second record, no
   second event and no second item.

   **One at a time.** A read of a chunk and an answer to its request take the
   request's lock (one of 64, in the process: the watchers and the answers
   run on the serving engine) and read the record again under it. So a
   watcher never answers the chunk of an answer in progress (the agent tries
   again, the sandbox sends an update, the watcher reads the chunk): it waits
   for the answer, and the sandbox gets one answer. Under the lock: only the
   record's changes and the sandbox's answers. The session's event, the
   inbox item and the activity log come after it: they wait for the loop
   or for IAM. **One event**: under the lock, a reader marks a pending
   request `announced` before it writes the event, so a second reader of
   the same chunk (an old follower, a follower after a restart) writes
   none, and no record is written outside the lock. A write that fails
   clears the mark (under the lock) and the next read writes the event; a
   write that started and did not end in time keeps it. An item that opens
   after its request was answered is closed again. The lock is never taken on the
   runner's loop thread.
3. **The floor first.** A host that the platform, the organisation, the
   workspace or the project blocks, a host outside the organisation's
   non-empty boundary, an address (not a host name), a name of the host that
   the sandbox runs on (`host.openshell.internal`, `localhost`: see "Sandbox
   policy"), `access_requests: false` in the organisation,
   or a process that a policy cannot name (no binary and none in the
   proposed rule, which would make a rule for any process; a glob such as
   `/**` or `/usr/bin/*`, as an access request names one process; a binary
   path that is not absolute or longer than 1024 characters), or a rule
   for more than one connection (see "One connection" below): ABI rejects
   the chunk at once (`RejectDraftChunk` with the
   reason), the request is `refused` (`decided_by: engine`), the activity
   log gets `sandbox_access.refused`, and **nothing is shown**: no event, no
   item. The floor is checked each time a request that is not shown yet is
   read: a failure before the announce (the policy store did not answer)
   leaves it pending and not shown, and the next read checks the floor
   before it shows it.
4. **Else** the session gets an `access_request` event (`Runner`'s
   `note_event`: on the runner's loop thread, as every other write; a
   session that no runner holds gets it directly), and the approvers a "Needs
   you" item (`AccessRequestInbox`): one for each request, key
   `agent_session/access/<request id>`, for each user to whom IAM gives
   `ApproveAccess` on the session's container, with a fixed text (the host
   and port; never the agent's text) and a link to the workspace's sandbox
   policy page. An event not written (the runner is busy elsewhere) is
   written at the next read of the chunk.
5. **An answer** (`answer_access(session, request_id, approve, scope)`):
   - IAM: `ApproveAccess` on the sandbox policy of the session's container;
     the session's **owner rejects** with `Answer` on the session alone (an
     approval needs `ApproveAccess`, the owner's too). An approval with the
     scope `workspace` or `project` needs `UpdateSandboxPolicy` on that
     level's document too; a sandbox in no project has no `project` scope
     (`INVALID_REQUEST`).
   - **Where.** An answer made in a call whose container is an organisation,
     a workspace or a project, or a container inside one
     (`CallContext.container`), answers only a request of a sandbox in that
     organisation, workspace or project: else `AccessRequestNotFoundError`
     (404), as a request that does not exist. A call with no container, or
     with a container in none of them (the platform, a service's own),
     answers any: IAM alone decides. A container name that does not parse
     (or the unresolved one) answers none. Nexus answers in the workspace's
     container that its route names.
   - A request that is not `pending`: `ACCESS_REQUEST_NOT_OPEN` (409). Two
     answers at once: one wins (compare-and-set), the other gets 409.
   - **An approval checks the floor again** (a block saved since: 422, the
     request stays pending), and the rule of the chunk it reads again (a
     rule for more than one connection: 422, the request stays pending; see
     "One connection" below), then:
     - scope `sandbox` (the default): `ApproveDraftChunk` with the chunk's
       review token (read again: never stored), then the sandbox's composed
       policy is written with the **grant**. The composer adds the approved
       grants of a sandbox to each of its policies, so a later save keeps
       it; a block or the boundary removes it as it removes any entry.
     - scope `workspace` or `project`: the host goes in that level's
       `allowed` list (`SandboxPolicyService.allow`: the same checks and
       compare-and-set as a save, audited as `sandbox_policy.updated` with
       `access_request`), so each live sandbox of that level gets it, then
       `ApproveDraftChunk`. It is not a grant. The entry's note is for a
       person (`approval_note`: `Allowed from an access request by
       <binary> on <date>`); the request's id is in the audit record.
   - **A rejection**: `RejectDraftChunk` (`Rejected in ABI`).
   - Then an `access_answer` event, the item closes, and the activity log
     gets `sandbox_access.approved` (with `scope`) or
     `sandbox_access.rejected`, by the person.
   - A chunk that the sandbox does not hold any more: the request is
     `closed` (and its `access_answer` event, as in 6), and the answer is a
     409.
   - **A backend error before anything changed** (the drafts not read, the
     level's list not saved, the sandbox's answer failed and the chunk is
     still pending): the request is pending again, and the error goes to the
     caller.
   - **The sandbox's answer fails with no clear outcome** (a timeout, a
     dropped connection): ABI reads the pending chunks again. The chunk
     still pending: as above. Not pending (the sandbox took it), or not
     known (the read fails too): the decision stands, with its grant; the
     next read of a chunk that is still pending answers it again.
   - **Once something changed, the decision stands.** The level's list
     holds the host, but the sandbox did not take the approval: the request
     stays `approved`, and the next read of the chunk approves it
     (`ApproveDraftChunk`). The same for a `rejected` or `refused` request
     whose chunk is still pending (`RejectDraftChunk`). The sandbox took a
     `sandbox` approval but its policy was not written: the request stays
     `approved`, and the next write has the grant. The record and the
     policy never disagree.
6. **A close.** A pending request is `closed` when its session closes, and
   by the scan when its session ended or its sandbox is gone. Its item
   closes too. When the session showed it and did not end (the sandbox is
   gone, or it dropped the chunk), the session gets an `access_answer`
   event with `outcome: closed`, `by: null` and the `reason`, written with
   no lock held: its card closes. An ended session gets none: its `status`
   event closes the card.

**One connection.** `ApproveDraftChunk` adds the chunk's whole proposed
rule, and a person sees one host, one port, one binary, the protocol and the
access. So the floor refuses a chunk whose rule names more than one endpoint,
more than one port (`port` and `ports` together), more than one binary,
another binary than the one that tried (or none), addresses (`allowed_ips`,
other than the public addresses alone), or no port (0: it is never shown as
443). It also refuses **any other field that is set** on the rule, its binary
or its endpoint: the credential fields (binding, rewrite in a request body or
a websocket, signing, uninspected), TLS, the allow and deny rules, the path,
MCP, GraphQL and JSON-RPC, a REST rule that does not enforce or has no access
preset, a protocol other than REST or plain TCP, and a field that a later
gateway adds (unknown to ABI's version of its messages), on the chunk too. The list is what is
shown, not what is forbidden: `test_each_field_of_an_endpoint_is_shown_or_refused`
fails when a new version of the messages has a field that no one decided on.
`DraftChunk.too_wide` gives the reason
(`OpenShellSandboxPolicyWriter.too_wide`). Before `ApproveDraftChunk`, the
OpenShell writer limits the chunk's rule to the public addresses
(`EditDraftChunk`, `allowed_ips` = `PUBLIC_ADDRESSES`), reads its new review
token, and checks that it still asks for the same connection; a chunk whose
review token moved since the read (its proposal changed) is
`DraftNotPending`. So the rule that an approval adds is as limited as the
composed one, also at workspace or project scope, where no composed write
comes after it. The sandbox's
own chunks (one denied connection each) have one endpoint, one port and one
binary: the live check on OpenShell 0.1.10 confirms it. A rule that the
agent in the sandbox proposes through the gateway's policy advisor
(`agent_policy_proposals_enabled`, off by default) can name more: do not
turn the advisor on for a gateway that ABI manages. An approval checks the
chunk that it reads again before `ApproveDraftChunk`: such a rule is a 422,
and the request stays pending (reject it). The same when the chunk now asks
for another host, port, process, protocol or access than the stored request
(`AccessRequest.asks_for`). A chunk that is still pending after its approval
(the sandbox did not take it) is approved again only when both checks hold;
else it is rejected with a text for the sandbox ("ask again").

**States.** `pending` (shown, waiting), `approved`, `rejected`, `refused`
(the floor: never shown), `closed` (the session or the sandbox ended, or the
sandbox dropped the chunk). Only `pending` takes an answer.

**Record** (`AccessRequest`): `id`, `chunk_id`, `sandbox_id`, `session_id`,
`owner`, `container` (the session's: where `ApproveAccess` is checked),
`placement` (the sandbox's organisation, workspace and project), `host` (in
lower case), `port`, `binary` (the whole path, as a policy takes it: at
most 1024 characters; a longer one is kept to 1025, still too long, so the
floor refuses it; an event and the activity log show its first 300
characters), `protocol`, `access`, `rule` (the proposed
rule), `state`, `reason` (a refusal's or a close's, 300 characters at most),
`decided_by`, `scope`, `announced` (its event is written), `created_at`,
`updated_at`, `decided_at`. Never the review token.

**Operations.**

| Operation | What it does |
|---|---|
| `answer_access(session, request_id, approve, scope?)` | Approve (`scope`: `sandbox`, `workspace`, `project`) or reject one request of a session. The request as answered. A process that does not run the runner: `UNAVAILABLE`. |
| `list_access_requests(container?, state?, cursor, limit)` | The requests of the sandboxes of the call's container (an organisation's: of each of its workspaces; a workspace's: of its projects too), newest first, 500 at most a page (`ApproveAccess`). |

**Audit** (the activity log, best effort):

- `sandbox_access.refused`, by the engine: `request`, `session`, `sandbox`,
  `container`, `owner`, `host`, `port`, `binary`, `reason`.
- `sandbox_access.approved` (with `scope`) and `sandbox_access.rejected`, by
  the person who answered: the same attributes.
- An approval for a workspace or a project is also a
  `sandbox_policy.updated` of that level, with `access_request`.

**Store** (`AccessRequestStore`): `create` (create-only), `get`, `put`
(compare-and-set on `version`), `list(placement, state, cursor, limit)`
(newest first), `pending(session_id?)` (every pending request, or one
session's: its close reads only those), `grants(sandbox)` (approved with the scope
`sandbox`, oldest first). `AccessRequestStoreDocumentAdapter` (the default:
collection `access_requests`, id the request's, `_schema` 1,
`access_request_codec.py`; indexes `state`, `sandbox_id`, `session_id`,
`organization`, `workspace`, `project`, `created_at`) and
`AccessRequestStoreInMemoryAdapter`. Both pass the generic contract
(`tests/agent_session__access_request_store__generic_test.py`).

## Files

A person pastes, drops or picks a file in the session page. ABI writes it
into the session's sandbox, **outside the clone**, and the next prompt gives
the agent an ACP `resource_link` block with a `file://` URI. The agent reads
the file with its own tools. Nothing goes to object storage: the file is in
the sandbox only, and there is no download and no preview.

**The paste folder.** Each transport names it (`paste_folder`):

| Transport | A file |
|---|---|
| OpenShell | `/sandbox/.pastes/<session id>/<file id>/<name>` |
| Local process | `<root>/<owner>/<session>/.pastes/<file id>/<name>` |
| In memory (tests) | `<files_root>/<owner>/<session>/.pastes/<file id>/<name>` (`files_root`: a new temporary folder by default) |
| Machine | none yet: `add_file` on a session on an enrolled machine is `INVALID_REQUEST` |

The file id is 12 random hex characters: a file never takes the place of
another, and a name that is taken needs no rule.

**The name** (`paste_files.clean_name`):

- An image (`image/*`) is `pasted-<UTC time>.<ext>`, whatever its name was:
  a pasted screenshot has no name of its own. The extension comes from the
  content type (`image/png`: `png`), in lower case.
- Another file keeps its name, but each character outside
  `[A-Za-z0-9_.+@=,-]` becomes `-` (ASCII only: a letter of another script
  becomes `-` too, and so does `%`, which a `file://` URI escapes). A leading
  `.` or `-` goes: no hidden file, no name read as an option.
- The stem has at most 80 characters, the extension at most 12. An empty stem
  is `file`.

**`add_file`.** Checks, before any byte is read: `AddFile` on the session
(only its owner: another user gets not found, a platform admin permission
denied), the use of the feature, the state (every state but `closed` and
`failed`: `SESSION_CLOSED`), no machine, and a declared size within
`max_file_bytes` (25 MB; `FILE_TOO_BIG`). On `stopped` or `starting`, the
session's sandbox is made ready (`SessionSandboxes.ensure`, one at a time
with a start's), and **no agent starts**. The bytes are counted as they come:
past `max_file_bytes`, `FILE_TOO_BIG` and nothing stays. A write that fails,
a sandbox that cannot be made ready, or a file not written within 15 minutes
is `FILE_WRITE_FAILED`, with the error's type only (never a backend's text); a
process with no runner, `UNAVAILABLE`. A sandbox that a file made ready is
recorded on the session (`environment_id`), as a start records its own. A
session closed while its file went in (while its sandbox was made, or while
the bytes were written) is `SESSION_CLOSED`: the file goes, and so does a
sandbox made for it. It emits
`AgentSessionFileAdded` (the file's clean name and size, never its content)
and returns:

```json
{"type": "resource_link", "uri": "file:///sandbox/.pastes/<session>/<file id>/<name>",
 "name": "<name>", "mimeType": "application/pdf", "size": 52311}
```

**A prompt.** `prompt` takes `text` and `resource_link` blocks. A link is
kept only when its `uri` is `file://<paste folder>/<file id>/<name>` of
**this** session, its `name` is that clean name, its `size` is within
`max_file_bytes` and its `mimeType` is a `type/subtype`; it has no other key.
At most `max_prompt_files` (10) links; the same link twice goes once. Any
other block is `INVALID_REQUEST`. A prompt of text only never asks the
transport for its paste folder; a link to a session whose transport names no
folder is `INVALID_REQUEST`.
The runner sends each link as an ACP `ResourceLink`; the `user_message` event
keeps the blocks as given.

**How the agents read a link.** The Claude Code adapter gives a `file://`
link to the model as a mention (`[@name](file:///path)`) and the model reads
the path with its Read tool (an image too). Codex and OpenCode get the link
with its path in the prompt and read the file with their shell or read tools.
None of them needs the file inlined: that is why every file is a link, never
an `image` block.

**On OpenShell.** Two fixed `sh` commands, with the paths as arguments
(`"$1" "$2" "$3"`), never in the script: the first (`umask 077`, `mkdir -p
--`) writes stdin, in messages of at most 512 KiB, to a hidden `.part-` file;
the second checks its size against the bytes sent and renames it. A non-zero
exit is `FILE_WRITE_FAILED`, and the file's folder is removed. Two commands,
so a stream cut short never becomes the file.

**On this host (local process, tests).** Each folder below the session's is
opened from its parent with `O_NOFOLLOW`: a symlink that the agent planted at
`.pastes`, at a file's folder or at its name is never followed. Folders are
`0700`, files `0600`.

**Close.** `close` removes the paste folder after the agent stops (then the
sandbox goes). This is best effort: a failure, or a removal that takes more
than 10 s (`REMOVE_FILES_TIMEOUT`), is a warning (its type only), and the
close still succeeds and deletes the sandbox.

**The limit of a client.** `max_file_bytes` is the engine's. A NATS client
engine and the web page use the default (25 MB) until the engine gives its
limit to its clients: a larger `max_file_bytes` takes effect only for the
serving engine's own callers.

**Decision: in the sandbox only.** A pasted file is input for the agent, not
a document of the workspace. Keeping it only in the sandbox gives one copy,
deleted with the session, and no new storage to secure or to clean. The cost:
no download, no preview, and a file is gone when its session closes.

### Files that ABI reads

The other way: ABI reads a file **from** the session's sandbox, at a path its
agent gives, so that a tool of the agent can attach the file somewhere (Work's
`task_attach` puts it on the agent's task). `AgentSessionService.read_file(
session_id, path, max_bytes=)` is in process only: the MCP route calls it
with the session's key (no NATS operation).

**Checks.** `ReadFile` on the session (write; only its owner, as `AddFile`:
another user gets not found, a platform admin permission denied), the use of
the feature, the state (every state but `closed` and `failed`:
`SESSION_CLOSED`), no machine (`INVALID_REQUEST`: `node/v1` has no file
operation), `max_bytes` an integer of 0 or more, and the path's form
(`sandbox_files.checked_read_path`): absolute, no `..` part, no NUL, not
ending in `/`, at most 4096 bytes. On `stopped` or `starting`, the sandbox is
made ready as for `add_file`, and no agent starts.

**Where a file is read** (`get_file`), the path as given and once its
symlinks are resolved:

| Transport | Folders |
|---|---|
| OpenShell | `/sandbox` and `/tmp` of the session's sandbox |
| Local process | the session's folder `<root>/<owner>/<session>` (its working folder, `.home` and `TMPDIR`) |
| In memory (tests) | `<files_root>/<owner>/<session>` |
| Machine | none: `INVALID_REQUEST` |

A symlink to a file in those folders is read (its name is the name of the
path given); one that leads out is `INVALID_REQUEST`, as a folder, a FIFO or
a missing file is. Over `max_bytes`: `FILE_TOO_BIG`, before any byte.

**The file** (`SessionFile`): the runner reads it to its end, within 15
minutes, into a temporary file of the engine (in memory up to 1 MiB), with
its sha256: the caller reads it at its own pace (`chunks()`, `read()`) and
closes it; no sandbox process waits for it. A file that gives more or fewer
bytes than its size (it changed while it was read), a sandbox that cannot be
made ready, or a read that fails is `FILE_READ_FAILED`, with the error's type
only. It emits `AgentSessionFileRead` (the file's name and size, never its
content or its path).

**On OpenShell.** One fixed `sh` command (`FILE_READ_SCRIPT`), with the path,
`max_bytes` and the folders as arguments, run as the agent's own processes
are: it checks the path, resolves it (`realpath -e`), checks it again, checks
that it is a regular file within `max_bytes`, then writes its size on a line
and `head -c <size>` of it on stdout. Its refusals are exit codes 70 to 73.
Each next piece of output has 60 s. The command reads with the agent's own
rights in its own sandbox: the folders keep ABI to the agent's work, they
keep no secret from the agent, which can read the same files itself (a
symlink swapped between the check and the read reaches nothing more).

**On this host (local process, tests).** The path is resolved and checked to
be in the session's folder, then opened from the folder one part at a time
with `O_NOFOLLOW` (and `O_NONBLOCK`, so a FIFO is refused, not waited on): a
symlink that the agent puts in place after the check is refused. Here the
agent runs as the engine's own OS user, so the folder is the only boundary:
a file outside it (the engine's `.env`) is never read.
## OpenShell's records

OpenShell's gateway and its sandbox supervisors export their audit records
(OCSF 1.8.0) as OTLP logs. ABI receives them, keeps the **decisions**, and
records each one in the activity log for the **sandbox's owner**
(`sandbox_audit/`: `OcsfRecords.py` the filter, `OtlpLogs.py` the protobuf
codec, `SandboxAuditReceiver.py` the receiver; Nexus serves it). Off unless
`services.agent_session.ocsf_receiver` is set.

**The receiver** (`SandboxAuditReceiver.receive`), served by Nexus at
`POST <path>/v1/logs` (`agent_sessions__primary_adapter__OTLP.py`, a pure
ASGI layer outside the user API: no sign-in, no `http.request` event, no
CORS). The agent sessions' service must be in the Nexus process's engine
(with the coding environment, as the sandbox policy writer needs). That is so
in NATS mode too, when one process runs the engine and the API
(`process_mode: all`): the receiver then reads its token and writes the
activity log through that engine's own NATS services. An API apart from the
engine (`process_mode: api`) has a NATS client and no receiver, and does not
start with agent sessions and `offer_check`.
**A 404 on the path** means that no receiver is configured there: the gateway
then loses its records. ABI logs it: a warning when the service starts with
sandboxes and no `ocsf_receiver`, and one, at most each hour for each path,
when a log export comes that no receiver takes (it names the setting, or the receiver's
own path).

- OTLP/HTTP in binary protobuf only (`application/x-protobuf`;
  OpenShell 0.1.10 has no HTTP/JSON), gzip or no encoding. The answer is an
  `ExportLogsServiceResponse`; its partial success counts the log records
  refused (a body that is not an OCSF record: no JSON object, no
  `class_uid`, no `metadata.uid`). An error is a `google.rpc.Status`.
- `Authorization: Bearer <token>`, compared in constant time
  (`hmac.compare_digest`) with the value of the secret named `token_secret`,
  read from the secret service as the engine (once a minute at most). No
  secret, or another token: 401, before the body is read. The value is
  never in the configuration, a log line or an answer; a missing secret is
  logged by its name.
- A body over `max_body_bytes` (4 MiB by default; after gzip too): 413.
  Another content type or encoding: 415. Not an `ExportLogsServiceRequest`:
  400.
- 503, so the gateway sends the batch again (it retries four times): a store
  that fails while it marks a record; no activity log (nothing is marked); an
  event that the activity log did not write (`ActivityLogService.record_checked`
  False: its mark is removed, `unmark_record`). The records written already
  are not recorded twice. In Nexus, any other error of the receiver is a 503
  too, and a client that goes away before the end of its body gets no answer
  (nothing of the body is used).

**Each record.** The body of an OTLP log record is the OCSF record (JSON);
its attributes and its resource's add `ocsf.metadata.uid` and
`openshell.sandbox.id`. `classify` reads `class_uid`, `activity_id`,
`action`/`action_id`, `status_id`, `status_detail`, `state` and the actor:

| OCSF class (`class_uid`) | Condition | Event type |
|---|---|---|
| Network Activity (4001) | `action` Denied | `sandbox.network.denied` |
| Network Activity (4001) | otherwise (allowed, other) | dropped |
| HTTP Activity (4002) | `action` Denied | `sandbox.http.denied` |
| HTTP Activity (4002) | otherwise | dropped |
| Device Config State Change (5019) | `status_id` 2 (Failure) | `sandbox.config.failed` |
| Device Config State Change (5019) | `state` `loaded` with `unmapped.policy_hash` (a policy reload) | `sandbox.policy.loaded` |
| Device Config State Change (5019) | `state` `updated`, `enabled` or `disabled` with `unmapped.key` (a setting) | `sandbox.setting.changed` |
| Device Config State Change (5019) | otherwise (`detected`, Landlock, discovery) | dropped |
| Authentication (3002) | `status_id` not 2 (a logon) | dropped |
| Authentication (3002) | `status_detail` `stale_identity` of a `Sandbox` principal that went (see below), while that sandbox accounts for fewer than 64 such failures | dropped |
| Authentication (3002) | `status_detail` `stale_identity`, `auth_protocol` `sandbox_jwt`, a principal with no `uid` and no sandbox named (OpenShell 0.1.10 gives `Unknown` for a deleted sandbox's token), while a sandbox that went accounts for fewer than 64 such failures | dropped |
| Authentication (3002) | other failures | `sandbox.authentication.failed` |
| API Activity (6003), gateway | `actor.user` ABI's identity: an `Admin` (mTLS operator) whose `uid` is one of ABI's, or a `User` whose `uid` is one of ABI's `user:` identities | dropped (ABI records its own calls with the person) |
| API Activity (6003), gateway | `status_id` 2 and an authorization reason (`not_workspace_member`, `cross_sandbox`, ...) | `sandbox.gateway.denied` |
| API Activity (6003), gateway | `actor.user` a `Sandbox` principal (a supervisor's own call: its config, its status), not refused | dropped |
| API Activity (6003), gateway | `activity_id` 2 (Read) | dropped |
| API Activity (6003), gateway | `status_id` 1, not `no_op:...`; or `unknown:cancelled` (it may have applied) | `sandbox.gateway.change_outside_abi` |
| API Activity (6003), gateway | `rejected:...`, `error:...`, `no_op:...` (no change) | dropped |
| API Activity (6003), supervisor | `action` Denied | `sandbox.http.denied` |
| API Activity (6003), supervisor | otherwise | dropped |
| Other classes (0, 1007, 2004, 4007, 6002) | always (a Detection Finding comes with its denial, which is kept) | dropped |
| OpenShell's gap record (`openshell.ocsf.gap`) | records lost by the gateway | `sandbox.audit.gap` (by the engine, once for each gap) |

**The retries of a deleted sandbox.** After a delete, the sandbox's
supervisor retries with its old token for a short time (52 failures in one
test). The receiver drops these failures only when they match a sandbox that
went (`SandboxDirectory.stale_retry`). A sandbox went when ABI saw it live
(in its list of the gateway's sandboxes) at most `sandbox_cache_seconds` +
600 s ago, and the gateway has it no more (by a list at most
`sandbox_refresh_seconds` old). Each sandbox that went accounts for at most
64 failures (`STALE_RETRIES`). A failure that names a sandbox counts against
that sandbox. A failure that names no sandbox counts against the sandbox
that went first. When no sandbox that went has a count left, the failure is
kept as `sandbox.authentication.failed`. Thus a token that someone replays
after the retries, or many failures at once on a platform with many deleted
sandboxes, still show in the activity log. A sandbox that ABI never listed,
or a list that failed, accounts for no failure.

The rows are read in this order; the first that matches decides. A number
that is not an integer (`"--1"`, `"²"`) is no number: a `class_uid` that is
none refuses the record, a `port` that is none is not recorded.

Draft approval and rejection (`ApproveDraftChunk`, `RejectDraftChunk`, ...)
are gateway API calls: by ABI's identity they are dropped (ABI records the
approval with the person), by another identity they are kept as
`sandbox.gateway.change_outside_abi`, with the `operation`.

ABI's identity: the subject (CN) of the coding environment's OpenShell
client certificate (`SandboxPolicyWriter.gateway_identities`), and the
configured `abi_identities`. The gateway names an mTLS operator's calls
`Admin` (a gateway with OIDC, where ABI is an operator), and any other mTLS
client's `User` (a gateway with the Docker driver and no OIDC: checked on a
live gateway, its records name ABI `{"type": "User", "uid": "<CN>"}`). So the
writer gives `<CN>` when ABI is an operator (`GetCurrentUser`) and
`user:<CN>` when it is not; a configured identity takes the same form. An
`Admin` matches only a bare identity, and a `User` only a `user:` one: on a
gateway with OIDC (ABI an operator), a person whose subject is ABI's CN is
not ABI. The certificate's subject is kept once it is read; while it is not
(no secret service yet, a failed read), it is read again after a minute.
With none known, a warning says that ABI's own calls are recorded as changes
outside ABI.

**Dedupe.** A kept record is marked once by its `metadata.uid`
(`SandboxPolicyStore.first_record`, create-only; collection
`sandbox_records` of this namespace, id = the sha256 of the uid): a record
that comes twice, in one batch or in a retry, is recorded once. Dropped
records are not marked. The mark is written before the event; when the
activity log does not write the event, the mark is removed and the batch is
answered 503. If that removal fails too, the record is lost (a warning names
its `metadata.uid`). A gap is marked by its start and its count, or, when it
has not both, by its time and its body. Marks older than a day are deleted,
at most once an hour, after a request, in a thread of its own: the answer
does not wait (`forget_records`).

**The actor.** The sandbox is found by the gateway's sandbox id:
`device.container.uid` (supervisor records), `unmapped.sandbox_id` (gateway
records), the attribute `openshell.sandbox.id`, the `Sandbox` principal's
`uid`, or the `sandbox` resource of a gateway API record (by `uid`, or by
its name and the `workspace` resource). `SandboxDirectory` keeps the live
sandboxes of the policy writer (`live_sandboxes(None)`: labels and
annotations, `LiveSandbox.backend_id` = the gateway's id) for
`sandbox_cache_seconds` (300), and lists them again on a miss when the list
is older than `sandbox_refresh_seconds` (10). It remembers the gateway ids
it saw live for a day: a sandbox is "deleted by ABI" only when it was seen
live and is no more in the list. The event is recorded by the
engine **on behalf of the owner** (`abi.owner`), so it is in the owner's
log; with no owner found, by the engine alone. The platform admin reads both
in Platform settings › Activity.

**Attributes** (no credential, header, message, command line, URL path or
query, or setting value): `ocsf_uid`, `ocsf_class`, `ocsf_class_name`,
`ocsf_activity`, `severity`, `status_detail`, `correlation_uid`;
`organization`, `workspace`, `project`, `sandbox` (the environment id),
`sandbox_uid`, `owner_found` (or `sandbox_uid` and `sandbox_name` when no
sandbox is found); for a denial `host`, `port`, `binary`, `rule`,
`http_method`; for a configuration `state`, `policy_hash`,
`global_policy_version`, `policy_version`, `setting` (its key); for an
authentication or a gateway record `identity`, `identity_type`, and
`auth_protocol` or `operation` and `resources` (8 at most). The event's
time is the record's `time`.

**Event types** (names can change; this list is the reference):
`sandbox.network.denied`, `sandbox.http.denied`, `sandbox.policy.loaded`,
`sandbox.setting.changed`, `sandbox.config.failed`,
`sandbox.authentication.failed`, `sandbox.gateway.denied`,
`sandbox.gateway.change_outside_abi`, `sandbox.audit.gap`
(`OcsfRecords.EVENT_TYPES`). ABI's own: `sandbox_policy.updated`,
`sandbox_policy.write_failed` (see [Sandbox policy](#sandbox-policy)).

**The gateway's configuration** (`gateway.toml` of OpenShell 0.1.10; the
token only in a file, never in the configuration). The collector goes in
the OCSF table: an `endpoint` in `[openshell.gateway.otlp]` itself also turns
on trace export to it (`<endpoint>/v1/traces`, which the receiver does not
serve: a 404 and an error line in the gateway's log every few seconds).

```toml
[openshell.gateway.otlp.ocsf]
enabled      = true
endpoint     = "https://abi.example.com/otlp/openshell"  # the base: OpenShell posts to /v1/logs under it
protocol     = "http/protobuf"
headers_file = "/etc/openshell/otlp/headers"  # one line: authorization=Bearer <the token>
ca_file      = "/etc/openshell/otlp/ca.pem"   # with https:// when the network is not trusted
```

- The headers file holds the value of the secret that ABI's configuration
  names (`ocsf_receiver.token_secret`); write it from the secret store, not
  by hand into a repository. Headers travel in clear text over `http://`:
  use `https://` (and `ca_file` for a private CA) when the network between
  the gateway, the supervisors and ABI is not trusted.
- **Supervisors export to the same endpoint**, with the same headers: the
  endpoint must be reachable from the supervisors' network. With the Docker
  driver they use the host network, so a host name or address that the
  host resolves; with Kubernetes, one that the sandbox pods reach.
- A changed header file takes effect when the gateway restarts, and reaches
  a running sandbox only after that sandbox restarts.
- **Trust.** The gateway and every supervisor send the same token, and a
  record names its sandbox itself: whoever holds the token can write
  records about any sandbox. The workload of a sandbox does not get it
  (OpenShell gives it to the supervisor with its launch credentials, not
  through the sandbox's environment or files). The records are evidence of
  what OpenShell reported, not of who asked.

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
(`list_agents`, `ask_agent`, `ask`), a prompt, a mode, an `effort` (see
[What the agent works with](#what-the-agent-works-with)), where it runs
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
server gives that agent only those tools. `tools` names tools
(`list_agents`, `ask_agent`, `ask`) and **tool groups** (`coordinator`,
`master`: the work service's tools, see [Work tools](#work-tools)). A
profile with a group has neither `list_agents` nor `ask_agent`
(`INVALID_PROFILE`): its agent calls ABI's tools with no permission request,
so never another agent unasked. A program's `session_meta` goes into `_meta` of
`session/new` and `session/load` for every session of the program (Claude
Code's `attribution` setting); `tools_meta` and `task_tools_meta` are merged on
it, key by key, and follow the same rules. A program's `tools_meta` (a JSON object,
4096 bytes at most, no value that looks like a secret, and at its top level
no key of `RESERVED_META_KEYS`: the parameters of the ACP client's
`new_session` and `load_session`, such as `cwd` or `mcp_servers`, and
`systemPrompt`) goes into `_meta` of `session/new` and `session/load` for a
profile whose `tools` name a group (`Profile.meta`, merged with
`_meta.systemPrompt`): how the program allows ABI's tools without a
permission request. `runs: local`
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
- **It fails closed.** No adapter registered: refused, as `UNAVAILABLE` (503,
  `ServiceNotRunningError`), for the whole engine; Nexus registers its adapter
  some seconds after the engine starts. An offer that cannot be read: refused,
  as `OFFER_NOT_READ` (503, `OfferNotReadError`), for this workspace. Both say
  that nobody said no: the caller may try again, and no refusal is audited. A
  resume and a prompt read the offer before they are accepted, so the call
  itself gives these two; when the runner's read just after fails, the yes of
  that call counts. Only `offer_check: false`, which needs
  `single_user_development: true`, turns it off.
- **The caller's own use of the feature** (`OfferCheck.caller_may_use`, in
  the caller's call): a level or a Deny can keep a person from the feature
  that the workspace offers. A start, a resume, a prompt, an answer, a
  takeover and a terminal tab (each line in the TUI is a model turn) ask it;
  a give-back does not (it gives the agent back). It is asked whoever calls the service (a route, a work run, a call over NATS), with the
  session's container; a refusal is a `PermissionDeniedError` ("You may not
  use agent sessions in this workspace"), and nothing is done. A check that
  cannot be made refuses as `UNAVAILABLE` or `OFFER_NOT_READ`. A work agent's account, and `engine`
  when it goes on for a person (a start that waited, a landing), are checked as
  that person: neither holds the feature itself. The runner's own checks (at a resume and at each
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
  refuses every start, prompt and resume (`UNAVAILABLE`, `NO_OFFER_CHECK`): there is no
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
the agent stops. `usable(session, profile)`: the slots' keys the session's
owner may `Use` now (`Secret.usable`, no value read), as the delivery checks
it; None when the adapter cannot tell. Each launch asks it first, then records
on the session the usable keys it may give (`Session.keys_given`, added to
earlier launches', but the slot a person's login replaces), then delivers. So a
key the delivery refuses before it sends anything is never in the record, and a
restart between the record and the delivery keeps a key that may have been
sent. The work service's secret scan of the session's work reads that record.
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

An agent whose profile has `tools` (`list_agents`, `ask_agent`, `ask`), or
whose session is in a `work:project` (the Work tools, below), calls them on
ABI's MCP route (`mcp_url`, Nexus's `/api/agent-sessions/mcp`). The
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
  `ReadEvents`, `AskUser`), named in its own container; with `list_agents`
  or `ask_agent`, also the session's workspace (its container and below it)
  and the platform's models and discovery; and always `nexus:UseFeature` on
  the workspace's `agent_session` feature switch only
  (`<workspace>/nexus:feature/agent_session`), which the MCP route checks
  for each request, also for a profile with only `ask`. The session's
  workspace is the workspace that holds its container: a session that the
  work service starts in a project (`.../nexus:workspace/W/work:project/P`)
  reaches the same things as a session started in `W`. A session in no
  workspace keeps its own container and gets no feature statement. With a
  work tool group (`coordinator`, `master`), also `work:GetCoordinator` and
  `work:TalkToCoordinator` (`WORK_ACTIONS`) on the owner's own coordinators
  (`work:coordinator/<owner>/*`, anywhere), and with `master` on the owner's
  Master (`work:master/<owner>`): the work service checks them before each
  tool. With the Work tools of a session in a `work:project` (`WORK_TOOLS`),
  also the work actions of the operations on a task (`TASK_ACTIONS`:
  `work:GetTask`, `AddNote`, `UpdateTask`, `MoveTask`, `AddFile`,
  `CreateTask`) on the project and below it (`[project, below(project)]`),
  `agent_session:AddFile` and `agent_session:ReadFile` on the session itself
  (the task's files into its sandbox, a file from it), and the workspace's
  `work` feature switch (`<workspace>/nexus:feature/work`) in the feature
  statement: no other feature. A session in a workspace gets none of them.
  A scope only narrows: the owner's own rights still decide.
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
- **The tools of the key** are the session's (`session_tools(session,
  profile)`): its profile's, and for a session in a `work:project`
  (`project_of(container)`) the 13 Work tools too, also when its profile has
  none. A work agent's session (a profile with the group `coordinator` or
  `master`) has its group's tools only: it has no task of its own. The
  runner mints and rotates each key with these tools.
- **None** for a session without tools (a profile without tools, in no
  project), a session on an enrolled machine, or an engine with no
  `mcp_url`, no key adapter or no `CredentialDelivery` (a warning: the agent
  starts without the server).

**The tools** (Nexus's MCP route, in process: see
`libs/naas-abi/naas_abi/apps/nexus/AGENTS.md`):

| Tool | What it does |
|---|---|
| `list_agents` | The ABI agents the owner may use in the session's workspace |
| `ask_agent(agent, message, conversation?)` | A turn of an ABI agent as the owner, in the session's workspace, through the OpenAI gateway's in-process path (the workspace's model offer applies); `conversation` continues an earlier one |
| `ask(question, choices?)` | `AgentSessionService.ask`: a `question` event (form schema with one field, `answer`; `choices` makes it an enum) and its wait; the route follows the session's events until its `question_answer`, with MCP progress notifications as a keepalive. A cancel, the turn's end or a stop of the session ends the call (`action: cancel`) |

### The Work tools of a run's agent

Every session that the work service starts in a `work:project` gets the
Work tools (`McpKeyPorts.WORK_TOOLS`), in addition to its profile's tools:
`task_show`, `task_note`, `task_move`, `task_approve`, `task_describe`,
`task_summary`, `task_family`, `task_files`, `task_attach`, `task_new`,
`task_subtask`, `task_split`, `task_workflow` (a model API refuses a dot in a
tool's name: the operation `task.move` of the briefs is the tool `task_move`
of the server `abi`). Not `task.land` (landing is the work service's), and no
secret tool. Each one calls `WorkService.agent_task(session_id, container,
op, args)` in process, with the session's container from this service: the
work service acts on the task linked to the session only, in the session's
project, as the session's owner and narrowed by the key's scope (its
`AGENTS.md`, "The call for agents"). `task_files` puts the task's files into
the sandbox (`AddFile`) and `task_attach` reads a file from it (`ReadFile`).
The route carries them out (Nexus's `AGENTS.md`, "ABI's MCP route"). A change
is checked with the key's scope, then runs as the owner without it: the move
that starts the next column's agents needs no wider key.

### Work tools

The tool groups `coordinator` and `master` give an agent the work service's
operations of a coordinator (a thread's agent too) and of a Master, as MCP
tools (`naas_abi_core/services/work/runs/domain/agent_tools.py`: one table,
the names and texts of `runs/domain/operations.py`). A tool's name is its
operation's with `_` for `.` and `-` (`coordinator.master-ask` is
`coordinator_master_ask`): letters, digits, `_` and `-`, 64 characters at
most. Each tool has a JSON schema of its arguments, checked again by the
work service (`additionalProperties: false`).

- **The gate.** The work service gives a session a group's tools only while
  it is a live coordinator, thread or Master of the caller's (the key's
  owner: `WorkService.agent_tools`). The route lists the group's tools for
  that session only; any other session (a run's agent, an ended one, another
  person's) gets none, and a call answers that the session is not one. A
  Master never gets a coordinator's tools, nor the reverse.
- **IAM, with the caller's context.** Once the host has found the agent, the
  work service checks the caller's own right on it: `work:GetCoordinator`
  for the list, `work:TalkToCoordinator` for a call, on the coordinator (a
  thread's too, and a project's, workspace's or organisation's Master's
  coordinator) or on the person's own Master (in the organisation: its
  person needs a role there). A narrowed caller without them (a personal key,
  a module's delegation) gets no tool and each call is refused; the session
  key holds them (above). A caller whose actor is a work agent's own account
  (`coordinator/...`, `thread/...`, `master/...`) is refused: only its agent
  session's key calls the tools.
- **Who acts.** The route resolves the session from its key (the key rules
  above: the current key, a live session, its owner). The work service runs
  each call (`WorkService.agent_operation`) in its work host, as the agent's
  account on behalf of its person, as a coordinator's or Master's own
  operations do. A refusal of the work rules is a tool error with its
  reason; a write is logged (`agent_tool_called`).
- **On a client engine** the call goes over NATS (`agent_tools`,
  `agent_operation`: IAM action `TalkToCoordinator`). A Master's write waits
  for its person's answer, so `agent_operation` waits 125 s
  (`AGENT_OPERATION_SECONDS` in the SDK's `services/work.py`, for the
  engine's client and the SDK). A tool may write: the call is sent again only
  while no engine answers, never after an engine's own "unavailable".
- **Every refusal has its reason.** The route gives any work or IAM refusal
  (`WorkBusy` too) as the tool's error with its message, never as a masked
  error.
- **No permission request for ABI's tools.** In Claude Code's `default`
  mode each MCP tool call asks for permission. The built-in `CLAUDE_CODE`
  program sets `tools_meta: {"claudeCode": {"options": {"allowedTools":
  ["mcp__abi"]}}}`: `claude-agent-acp` passes it to the SDK's options, which
  allow every tool of the server `abi` and still ask for every other tool.
  Another program allows them with its own `_meta` (in `tools_meta`) or its
  configuration; the profiles of the work's agents name a program that does.
  The agent of a run is not a work agent in this sense: its profile may have
  `ask_agent`, which still asks. Its session gets the program's
  `task_tools_meta` in place of `tools_meta` (`Profile.task_meta`): the 13 Work
  tools of its own task, one by one (`mcp__abi__task_show`...), never
  `mcp__abi`. With no `task_tools_meta`, each of its Work tool calls asks the
  person. An engine configuration that writes its own `programs` sets both.
- **Which profile.** `services.work.coordinator_profile` and
  `master_profile` name the profile of every coordinator's and Master's
  session (else the agent provider's). When the engine configuration holds
  both services and names a built-in profile, that profile names the group
  `coordinator` or `master` (else the configuration is refused at load).
- `secret.*` stays outside MCP: a secret's value never reaches the agent.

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
| write | `StartSession`: `session/<the call's principal>/-` (creates, `start`); `Prompt`, `Answer` (`answer`, and `answer_access` for an owner's rejection), `Cancel` (`cancel`, `stop`), `Resume`, `CloseSession`: `session`; `AddFile` (the `add_file` upload, on `transfer.open`): `session`; `ReadFile` (`read_file`, in process only): `session`; `AskUser` (`ask`, in process only): `session`; `TakeOver` (`take_over`, `give_back`, `attach_terminal`): `session` |
| admin | `ListAllSessions`: each session (`list_all`), read only |
| admin | `EndSessions`: `<container>/agent_session:live_sessions/-` (`list_live`; and a `cancel`, `stop` or `close` of another person's session) |
| read | `GetAgentsStop`: `service/-` (`agents_stop`) |
| admin | `StopAllAgents`: `service/-` (`stop_all_agents`, `allow_agents_again`) |
| list | `ListMachines`: each of the caller's machines (`list_machines`); and `direct_mode` (whether the workspace's organisation allows direct mode; the service also asks the workspace's offer) |
| read | `GetMachine` (`get_machine`): `machine` |
| write | `EnrolMachine`: `machine/<the call's principal>/-` (creates; `create_enrol_code`, `enrol_machine`); `RemoveMachine` (`remove_machine`): `machine` |
| admin | `ListAllMachines`: each machine (`list_all_machines`), read only |
| list | `ListProfiles`: each profile (`list_profiles`) |
| read | `GetProfile` (`get_profile`): `profile` |
| write | `UseProfile`: `profile` (no subject: `start` checks it) |
| admin | `CreateProfile` (creates, `create_profile`), `UpdateProfile` (`update_profile`), `DeleteProfile` (`delete_profile`): `profile` |
| list | `ListLogins`: each of the caller's logins (`list_logins`) |
| read | `GetLogin` (`get_login`): `login` |
| write | `CreateLogin`: `login/<the call's principal>/-` (creates; in process only); `UpdateLogin` (`rename_login`, `set_login_order`, `refresh_login_usage`: it writes the reading; a token replaced in process); `DeleteLogin` (`remove_login`): `login` |
| read | `GetSandboxPolicy` (`get_sandbox_policy`, `effective_sandbox_policy`): `sandbox_policy` |
| admin | `UpdateSandboxPolicy` (`update_sandbox_policy`; an approval with the scope of a workspace or a project), `ApproveAccess` (`answer_access`, `list_access_requests`): `sandbox_policy` |

- `session/<owner principal id>/<session id>` is **personal** and placed in
  the container of the start call; a role reaches it only through its owner.
  `service/-` is the platform singleton.
- The owner is the call's (`call_subject`), never a request field.
- **A work agent's account acts for its person** (IAM's `AGENTS.md`,
  "Principals": a coordinator's, a thread's agent's or a Master's account,
  with the work service's delegation for its person). A start, a prompt, a
  resume, an answer, a cancel and a close it makes are its person's own: the
  call's user is the person, so the session's owner is the person and "only
  the owner acts" holds. IAM decides each on both sides: the account's
  managed policy (its person's sessions in its reach: its own and its
  person's run sessions there; never `ApproveAccess`) and the person's own
  rights. The service records the acting account: on the session it starts
  (`started_by`) and in every audit event of its acts (`actor`, the account's
  id; none when the person acts, or `api`/`engine` for them).
  `OfferCheck.caller_may_use` is asked for the person (the account's side is
  its policy on the session). The sandbox calls act for the owner, as for any
  session; the MCP session key stays a personal key of the owner, narrowed;
  the agent's own permission requests and questions go to the owner as for
  any session. The activity log's entries of such a call are the person's,
  with the account as `acting_account`. Such an account **never owns a
  session**: alone (no user in the call, named by its name or by its id only),
  its start and every other owning call is `PermissionDeniedError` on that
  call's action (`agent_session:StartSession`, `ListSessions`, `Prompt`...),
  and the MCP route's `McpKeyRefusedError`. Any other actor that is not first
  party and acts for a user (a module's delegation) is recorded the same way.
- **Only the owner acts.** A write by anyone else, a platform admin included,
  is `NotOwnerError` (a `PermissionDeniedError`; over NATS, a
  `PermissionDeniedError`); a platform admin lists every session and reads
  it. Two exceptions, and both only end something. **An administrator ends a
  session of another person** (`cancel`, `stop`, `close`) with `EndSessions` on
  the live sessions of the session's own container (not the call's): a
  workspace admin in their workspace, a platform admin everywhere. They get
  the session with no title and no detail, and still cannot read it, write in
  it, answer for its person or start it again. A session key, which acts for
  one session, never does. A `stop` ends a terminal that the owner holds too.
  The audit event names the `owner`. The other exception: a `Cancel` or a `CloseSession` by a built-in account of
  `CANCELS_FOR_OWNERS` (the work service's `work`), in process and for no user,
  needs only its IAM grant. In process, a built-in account's principal id is its name
  (`as_service_account`); a token carries the stored account's id, so a
  remote caller, or an account that only has the name, is not one of them. `builtin.work` gives that account `GetSession`,
  `ReadEvents`, `Cancel` and `CloseSession` on the sessions under a
  `work:project` (a run's session, a Master's), so the work service stops a run
  and gives its events to whoever may read the task, and closes the Master of a
  person who left when that Master's own account may no longer act; it never
  prompts, answers or resumes a session.
- A session the caller cannot see: `SessionNotFoundError` (404); one it sees
  but cannot act on: `PermissionDeniedError` (403).
- `machine/<owner principal id>/<machine id>` is **personal** too, at the
  platform (no container). `builtin.self` gives each person the four machine
  actions on their own machines; a machine of another user is
  `MachineNotFoundError` (404) for every operation. The platform admin lists
  every machine (`list_all`) and removes one; it makes a code for its own
  machine only.
- `login/<owner principal id>/<login id>` is **personal**, at the platform.
  `builtin.self` gives each person the five login actions on their own
  logins. **Only the owner**: the service also compares the owner with the
  call's subject, so another user, the platform admin and a service account
  granted every action get `LoginNotFoundError` (404).
- `<container>/agent_session:profile/<id>` (opaque id, placed): named in the
  container of the call, so a viewer lists and reads the workspace's
  profiles, a member uses them, an admin creates, updates and deletes them.
  A built-in profile is named the same way in each workspace.
- `<container>/agent_session:sandbox_policy/-` (placed, one for each
  container: an organisation, a workspace, a project). A role reaches it as
  it reaches its container: an organisation's admin changes the floor (and,
  with a role attached below the organisation, the workspaces' documents); a
  workspace's admin changes the workspace's and its projects' documents, not
  the floor; a viewer reads them. `ApproveAccess` on it answers the access
  requests of the sessions of that container.
- Audit events go through `EventService.emit` (each with `user`, whose act
  it is, and `actor`, the account that acted for them, when one did): `AgentSessionStarted`,
  `AgentSessionPrompted`, `AgentSessionAnswered`, `AgentSessionCancelled`,
  `AgentSessionClosed`, `AgentSessionFileAdded` and `AgentSessionFileRead`
  (the file's name and size: never its content), `MachineEnrolled`, `MachineRemoved`,
  `AgentSessionStartedDirectly` for each start in direct mode,
  `AgentSessionProfileCreated`, `AgentSessionProfileUpdated`,
  `AgentSessionProfileDeleted` (the program, the model and the version: no
  secret value), `AgentSessionOfferRefused`, `AgentSessionMcpKeyMinted` and
  `AgentSessionMcpKeyRevoked` (a session key's id: never its value),
  `AgentSessionTakenOver`, `AgentSessionGivenBack` and
  `AgentSessionTerminalWriterChanged` (tab ids and reasons: never a terminal
  byte). A platform admin reads a taken-over session and its lease
  (`ListAllSessions`, `GetSession`), and gets no terminal.
  `AgentSessionCancelled` is emitted only when a turn was cancelled, by a
  `cancel` or a `stop`.
- More audit events, one for each write and admin action (catalog version
  12): `AgentSessionResumed` (`Resume`); `AgentSessionQuestionAsked` and
  `AgentSessionQuestionWithdrawn` (`AskUser`: the request id and the number
  of choices, never the question's text); `AccessRequestAnswered`
  (`ApproveAccess`, or an owner's reject under `Answer`: the request, the
  outcome, the scope, the host and the port); `LoginCreated`, `LoginUpdated`
  (`change`: `token`, `name` or `order`) and `LoginDeleted` (the login's id
  and kind: never its token or its name); `SandboxPolicyUpdated` (the
  container, the versions and the sandbox counts); `AllSessionsListed` and
  `AllMachinesListed` (a platform admin's read of every person's sessions or
  machines: the filters and the count, only when it got one or more).
  `UseProfile` names the events of a start (`AgentSessionStarted`,
  `AgentSessionStartedDirectly`, `AgentSessionOfferRefused`). The runner's
  `AgentSessionMcpKeyMinted` realizes the actions that bring an agent up
  (`StartSession`, `Resume`, `Prompt` on a stopped session); a rotation mints
  under the same agent. `AgentSessionMcpKeyRevoked` realizes `CloseSession`;
  its other reasons (a rotation, an agent stop, an engine restart) have no
  caller. A refused call records nothing.
- Nexus's `api` and the `engine` hold the service's actions for the users they
  act for (`roles.py`); the group `service:agent_session` shows on Access ›
  Services.

## The stop of all agents

One switch for the whole platform, for an emergency (a leaked key, an agent that
does harm). `stop_all_agents` **writes the switch first** (`switches`, document
`agents_stop`, by CAS), then ends each live agent: the turns (`interrupted`), the
terminals, the starts in flight, and each wait for a usage limit that would start
a session again. It returns the switch with `ended`, how many it ended. An agent
that still started, with no agent session yet, is `failed`, and its sandbox goes:
nothing can load it again. Any other sandbox stays.

- **Nothing starts while it holds**, for anyone, a platform admin included: a
  start, a prompt and a resume are `AGENTS_STOPPED`. The runner asks again right
  before it opens an agent, and an agent that opens is a live one already, so a
  start in flight at the stop ends too.
- **A restart changes nothing**: the switch is stored. An engine that did not get
  the call (a handover) finds the switch at its next check.
- **Only a person ends it** (`allow_agents_again`). No session starts by itself
  then: its owner prompts or resumes it. The work service's queue, schedules,
  coordinators and landings go on (its `AGENTS.md`, "Asked again right before").
- **Audit**: `AllAgentsStopped` (by, reason, count) and `AllAgentsAllowedAgain`.
  An agent counts as soon as it is told to end: a wait that cannot be read, a
  count that cannot be stored or an agent that takes more than `CALL_TIMEOUT` to
  end changes nothing in the event, and the call gives no error. The next check
  ends the waits that are left.
- **Limits.** A program that an agent left in the background of its sandbox is
  not an agent: the sandbox stays. What an agent already did stays done.

## The check of the live agents

Each `standing_check_seconds` (30), so within 60 s, the runner asks for each live
agent, idle ones and terminals too, whether it may still run
(`AgentSessionService.standing`), as its person alone: all agents are not
stopped, the workspace still offers the feature and the model, the person may
still use the feature, and still holds `Prompt` on the session (a suspended
person holds nothing; a cap at `read` takes it). A no ends the agent: the turn
is `interrupted`, the session `stopped` (`failed`, and its sandbox goes, when it
had no agent session yet), and its error says why. The agents to end, end
together. The same question comes at the end of a usage limit, before the session
starts again by itself.

- **Its owner as what it is.** A session of a service account is asked for as that
  account (`iam/roles.py`, `owner_principal`).
- **The groups of a sign-in** count: a live agent has those of the call that
  started it, and a wait keeps their ids (`UsageWait.groups`, stored, never on the
  wire), since nobody is signed in when it ends. **Limit**: they are those of that
  sign-in. A person that the identity provider took out of a group later keeps
  them until this agent ends. A group that is deleted, or that lost its policy, a
  Deny, and a suspended person count at once.
- **Groups that are not known** (`UsageWait.groups` is None: a wait stored before
  they were kept). A no is final only for a person who is suspended or gone
  (`PersonNotAllowedError.barred`). For any other person the wait stays and starts
  nothing: the next check asks again, and their own prompt ends it.

**A read that failed decides nothing**: the agent goes on, it is asked again at
the next check, and a start or a resume that cannot read is `OFFER_NOT_READ` or
`AGENTS_STOP_NOT_READ` (503), never a start and never a refusal for good.

## NATS

The contract is `naas_abi_proto/agent_session/v1/agent_session.proto`. Request
and reply on `abi.svc.agent_session.v1.<operation>`: `start`, `prompt`,
`answer`, `cancel`, `resume`, `close`, `list`, `list_all`, `get`, `events`,
and for machines `create_enrol_code`, `enrol_machine`, `list_machines`,
`list_all_machines`, `get_machine`, `remove_machine`, and for profiles
`list_profiles`, `get_profile`, `create_profile`, `update_profile`,
`delete_profile`, `direct_mode` (the organisation's switch for the
workspace of the call's container), for sandbox policies `get_sandbox_policy`,
`update_sandbox_policy`, `effective_sandbox_policy` (the document of the
call's container; a `container` field that names another one is
`INVALID_REQUEST`), for access requests `answer_access`,
`list_access_requests` (message `AccessRequestRecord`), and for a terminal
takeover `take_over`, `give_back`, `attach_terminal` (see
[Terminal takeover](#terminal-takeover)), and for logins `list_logins`,
`get_login`, `rename_login`, `remove_login`, `set_login_order`,
`refresh_login_usage` (an add and a token replace are in process only: no
subject takes a token, none gives one). The primary also
subscribes to the nodes' heartbeats, `abi.node.*.heartbeat`.
`follow` (the `stream` operation) is a `transfer/v1` stream on
`abi.svc.agent_session.v1.transfer`, and so is `add_file`, an upload (metadata
`AddFile`: the session, the name, the content type, the size; one frame back:
the `ContentBlock` of the link). The open of an upload asks the service
(`authorize_add_file`) as the caller, before any byte is spooled: the session,
`AddFile`, the state and the declared size. One upload holds at most
`max_file_bytes`; more is `FILE_TOO_BIG` (`PAYLOAD_TOO_LARGE` on the wire).
`ContentBlock` carries a link's `uri`, `name`, `mime_type` and `size`.
`AgentSessions` (`AgentSessionPorts.py`)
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
  (the table in "Operations") and `status`; `CAPACITY`, `UNAVAILABLE` and
  `OFFER_NOT_READ` are `retryable`. A session the caller cannot see: `NOT_FOUND`; one it sees but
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
profiles are under `/api/agent-sessions/profiles`, the organisation's switch
for a workspace is `GET /api/agent-sessions/direct-mode?workspace_id=`, and
ABI's MCP route is `/api/agent-sessions/mcp` (routers mounted first, so
`profiles`, `direct-mode` and `mcp` are never read as a session id).
The terminal takeover has `POST .../{id}/takeover` and `POST .../{id}/give-back`,
and the terminal's WebSocket `/api/agent-sessions/{id}/terminal` (one browser
tab: the session cookie, the API's CORS origins, the caller's rights read again
every 60 s, the bytes rule). A person's own logins are under
`/api/agent-logins` (see [Logins](#logins)).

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
(`DirectModeSwitch`: the `direct_on_machines` field of the organisation's
sandbox policy, changed with `UpdateSandboxPolicy` by its admins, off by
default, each change in the activity log) **and** the machine's node runs with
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
JSON; empty: no egress). **Never a secret, a key or a token**: the runner
delivers no credential and mints no MCP key for a session on a machine, and
each `CredentialDelivery` adapter refuses one (`SecretToMachineError`: no
`grant_secret`, no `grant_credential`); the machine
adapter refuses a launch spec (`check_no_secret`) before anything goes to
the node when an environment name looks like a secret (a part such as
`API_KEY`, `TOKEN`, `SECRET`, `PASSWORD`, `PWD`, `CREDENTIAL`, with or
without an underscore before it: `PGPASSWORD`, `MYSQL_PWD`), or when a
value, the command or an argument holds one (a URL with a password, an ABI
key, and the common forms of provider keys: `sk-`, `ghp_`, `AKIA`, ...). The
rule is wide on purpose: a refused name is the safe side.

**The network policy of a jailed session** (`MachinePolicyAdapters.py`):
the composer's policy for the session's organisation, workspace and project
(from its container; `SandboxPolicyService.machine_policy`), with no grant
(access requests and live policy changes do not reach a machine: the policy
is the one of the `open`). As the node reads it (`naas_abi_sdk/node/policy.py`):
`allowed`, each composed rule but ABI's own (`SOURCE_ABI`: the MCP endpoint
and the forge, which no session on a machine uses), with its name, host
(`*.` and a domain too), port, binaries, protocol and access. It is final:
the composer applied the blocks, each on its own port (a block of a host on
:443 keeps an allowed rule of that host on :22), and the node does not filter
it again, so a machine's sandbox gets the rules that the effective policy
page shows. `blocked`, the host patterns of the platform's blocks and of
every level, with no port or port 443: only for the node's check of
machine-local credentials (it refuses one whose provider needs such a host).
`allowed_ips`, `PUBLIC_ADDRESSES`, for **every** allowed rule, the
platform's too: on a person's machine no name reaches their private
network. No rule and no block: empty bytes. Sorted keys: the same inputs
give the same bytes. A container that does not parse fails the open (no
policy is left out in silence), and so does a policy larger than a node
reads (`NODE_MAX_POLICY_BYTES`, 256 KiB, the SDK's `MAX_POLICY_BYTES`:
`NetworkPolicyTooLargeError`, whose message names the size, the limit and
what to remove; the session's `start_failed` error carries it, and nothing
goes to the node). A direct session gets no policy (no sandbox).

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
read with exit status -1 and `lost`. So does an output that the node closes
with `1001` (the node stops: `abi-node down`, a revoked key), at once. The
end of the output (`read` gives `b""`) comes only once the exit status is
known or the node is lost: a killed node's output stream breaks (about 25 s:
its pulls get no answer) before its heartbeat is stale, and the runner must
see `lost` then, not an agent exit. A node that no longer knows a process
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

## Logins

A login is one person's own credential for one agent kind. The only kind is
`claude_code_token` ("Claude subscription"): a token that the person makes
with `claude setup-token` on their own computer and pastes in Nexus (Account ›
Logins). A session that its owner starts in person may run on one
([The credential of a session](#the-credential-of-a-session)).

**Values** (`LoginPorts.py`). `Login` (id, owner, kind, name, times, the
version of the text confirmed, `key_id`, `state`, the sealed token, the last
`UsageReading`, `usage_available`, `version`); `LoginState`: `ok`, `out`,
`rejected`, `unreadable`; `LoginOrder` (owner, kind, entries); `UsageReading`
(read time, `UsageWindow`s, extra usage). Out of the service, a login never
holds its sealed token (`sealed` is None).

**Operations** (`LoginService`, `service.logins`):

| Operation | Notes |
|---|---|
| `list_logins()` | the caller's logins, oldest first, and their orders |
| `get_login(id)`, `rename_login(id, name)`, `remove_login(id)` | a name is unique for an owner, case ignored, at most 100 characters |
| `add_login(kind, name, token, *, acknowledged)` | in process only (see below) |
| `replace_token(id, token, *, name=None)` | in process only; checked and sealed again, with a new nonce; with `name`, renamed in the same write (a name taken is refused before the vendor call, and nothing changes) |
| `set_order(kind, entries)` | each of the caller's logins of `kind` once, and `organisation` at most once |
| `refresh_usage(id)` | one vendor call a minute at most for a login |
| `open_login(id, *, session_owner)` | in process only: the token, for a session of its owner |

**An add.** A person only (a service account adds no login), with
`CreateLogin`, while the platform offers the feature `agent_session_logins`
(`OfferCheck.logins_offered(None)`; else `LoginsNotOfferedError`, 403), and
with `acknowledged` equal to `ACKNOWLEDGEMENT_VERSION` (the text a person
confirms, `ACKNOWLEDGEMENT_TEXT`; else `AcknowledgementRequiredError`, 422).
At most 20 logins of one kind for a person. A token that is empty, holds a space, a line
break or a control character, or has more than 4,096 characters is
`InvalidLoginError` (422), with no vendor call. Then one usage reading checks
the token:

* HTTP 200: sealed and stored, `ok`, with its reading.
* 403 whose error names the scope `user:profile`: sealed and stored, `ok`,
  with no reading and `usage_available` false (a `claude setup-token` token
  has the inference scope only). Nexus shows "usage not available for this
  token".
* 401, or another 403: nothing is stored; `TokenRejectedError`
  (`TOKEN_REJECTED`, 422, "Token rejected").
* No answer (a timeout, 429, 5xx, a redirect, an answer that is not JSON or is
  over 1 MiB): nothing is stored; `TokenCheckFailedError`
  (`TOKEN_CHECK_FAILED`, 503, "Could not check the token, try again").

**The limit of token checks.** An add and a token replaced each make one
vendor call. One owner makes at most `TOKEN_CHECKS_PER_MINUTE` (5) in a
minute, a refused or failed check included; one more is
`TooManyTokenChecksError` (`TOO_MANY_CHECKS`, 429) with no vendor call. The
count is kept in each process: N processes that serve one owner allow N
times the limit.

The first login of a kind makes its order (that login only: `organisation` is
added by the person); a new one goes at the end; a removal takes it out.

**Usage.** `LoginUsageReaderAnthropicAdapter` reads
`GET https://api.anthropic.com/api/oauth/usage` with the bearer token and
`anthropic-beta: oauth-2025-04-20`: no redirect is followed, 12 s, at most
1 MiB read. It keeps `five_hour`, `seven_day`, `seven_day_opus`,
`seven_day_sonnet` (utilization and reset time) and `extra_usage.is_enabled`.
A refresh that is refused marks the login `rejected` (an `ok` or no-scope
answer later makes it `ok` again); no answer keeps the last reading, whose
`read_at` tells its age.

**The seal** (`LoginSealerAesGcmAdapter`). AES-256-GCM, a new 12-byte nonce at
each write, bound by its associated data to the login id, the owner and the
kind (`["abi.agent_session.login",1,id,owner,kind]`): a sealed token copied to
another login does not open. The key is one 32-byte key in the secret service,
`agent_session_logins/sealing-key` (base64url), made at first use as the
engine. A key is never written over. The secret service has no create-only
write, so the first write is behind a claim: the create-only document
`login_key_claims/sealing-key` in the sessions' namespace (who and when, and
the key's `key_id` once it is made; never the key).

* Only the process that makes the claim writes the key. It reads the key
  back, then records its `key_id` in the claim (a compare-and-set).
* Another process that finds no key and loses the claim waits for that key
  (`KEY_WAIT_SECONDS`, 10 s), then answers `LoginKeyNotReadyError`
  (`LOGIN_KEY_NOT_READY`, 503, "try again"). It never writes.
* A claim with a `key_id` is never taken over. A process that does not see
  that key answers `LoginKeyNotReadyError` and logs a warning with the key id
  only ("the sealing key exists but this process does not see it"). This is
  the case of a secret adapter that reads its store only at start (dotenv,
  the default): the key that another process made after this one started is
  seen at this process's next start.
* A claim with no `key_id` after `KEY_CLAIM_LEASE_SECONDS` (120 s: its maker
  stopped before its write) is taken over with a compare-and-set on its
  version. The limit: a maker that stops for longer than the lease between
  its last check of the claim and its write can still write over the key of
  the process that took the claim over.
* With no Document Service, a stored key is read but a missing one is not
  made.
* **A key removed on purpose** (a new key, every login then unreadable): an
  operator removes the secret `agent_session_logins/sealing-key` and the
  document `login_key_claims/sealing-key` of the namespace
  `naas_abi_core.services.agent_session`, then restarts the engines. With
  the claim left in place, no process makes a new key.

The prefix
`agent_session_logins/` is sealed to the engine (`secret/iam_catalog.py`): no
person, the platform admin included, reads it. `key_id` is the first 8 hex
digits of the key's SHA-256. A login sealed under another key is
`unreadable`: its owner pastes the token again. **Back up the key with the
documents**: without it, every stored login is unreadable.

**Never the token.** `LoginToken` hides its value (`repr` is
`LoginToken(***)`; `reveal()` gives it); `Sealed` hides its ciphertext. No
answer, error text, audit event, activity entry or log line holds a token:
error texts are scrubbed of `sk-ant-` forms, the usage reader logs only an
error's type or an HTTP status. The token search test checks this after an
add, a replace, a refused add and a removal, in the database file too.

**Store** (`LoginStoreDocumentAdapter`). The collections `logins` (indexed
`owner`, `created_at`) and `login_orders` (id `<owner>#<kind>`, indexed
`owner`), in the sessions' namespace. A create is create-only; every write is
a compare-and-set on `version`.

**Activity log.** `agent_session.login.added`, `agent_session.login.token_replaced`
and `agent_session.login.removed`, with the login id, its kind and its name
(no token), when the engine has `services.activity_log`; and
`agent_session.login.used` at each start of an agent on a login, with the
login id, its kind, the session id and the workspace id;
`agent_session.login.out` and `agent_session.login.moved` (see
[The usage limit](#the-usage-limit)).

**Feature key.** `agent_session_logins` (Nexus `KNOWN_FEATURE_KEYS`), shipped
off: a platform admin offers it in Settings. Nexus serves the logins under
`/api/agent-logins` and the page Account › Logins (the "Own logins" section of
`libs/naas-abi/naas_abi/apps/nexus/AGENTS.md`).

**Live check.** `LoginUsageReaderAdapters_live_test.py`, on with
`AGENT_LOGINS_LIVE_TEST=1`: `CLAUDE_SUBSCRIPTION_TEST_TOKEN` (a setup token:
stored, no reading) and, when set, `CLAUDE_SUBSCRIPTION_PROFILE_TEST_TOKEN`
(a token with `user:profile`: stored, with its windows). Each case adds,
refreshes and removes; the asserts print no value.

## The credential of a session

A session on ABI runs its agent on the **organisation's key** (the secret
that its profile names for a slot) or on **its owner's own login**
(`SessionCredentials.py`). A session on an enrolled machine runs on its
node's credentials: it has none of these (`credential` stays None).

**The credential sources of a profile.** A program's slot may name the
logins that can fill it in place of its secret (`SecretSlot.logins`, engine
configuration `secrets[].logins`: `kind`, `env`, `provider`). Claude Code's
slot `model_key` (`ANTHROPIC_API_KEY`, provider `abi-claude-code`) takes a
`claude_code_token` as `CLAUDE_CODE_OAUTH_TOKEN`, provider
`abi-claude-code-subscription` (api.anthropic.com only, from
`/usr/local/bin/claude`). A slot with a login source is not required in a
profile: a profile with no key for it runs on a login only. A profile whose
program has no login source never uses a login. The engine checks at load
that a login's provider is an agent provider profile of ABI with one
credential, its own variable. A profile's view gives its `logins` (the kinds)
and `login_only` (no organisation key).

**The choice.** `start(..., credential=None)` and
`resume(session_id, *, credential=None)` take `organisation` or the id of
one of the caller's logins.

* Named: that credential. A start or a resume checks it in the caller's call,
  before anything is written (`check_choice`): another person's login id, or
  one that does not exist, is `LoginNotFoundError` (not found, the same
  answer); a login on a machine or of a kind the profile does not take, or
  `organisation` for a profile with no key, is `CredentialNotAvailableError`
  (`CREDENTIAL_NOT_AVAILABLE`, 409); a call that is not the owner's in person
  is `LoginNotInPersonError` (`LOGIN_NOT_IN_PERSON`, 403); a workspace that
  does not offer `agent_session_logins` is `LoginsNotOfferedError` (403).
* None: the session's own credential. A recorded login that has room runs
  it again. A recorded login that is `out` moves the session to the next
  login of the owner's order that has room, never to the organisation's key
  (none: `usage_limit`, and the session waits). A recorded login that was removed, or
  that is not usable for another reason, gives the same choice as a session
  with no credential: the first entry of the owner's order (Account ›
  Logins) that has room, a login `ok` and not out, or `organisation`. A
  person with no login of the kind runs on the organisation's key.

The runner chooses at each start of the agent, **before its sandbox**: a
refusal makes no sandbox and grants nothing. The choice is saved on the
session (`credential`). No credential with room: an `error` event
`usage_limit` with `resets_at` (the earliest reset of the logins that are
out) and `continues_at`, and the session waits, `stopped`, a first start
too ([The usage limit](#the-usage-limit)); else `no_credential`, and the
session is `failed` (a first start) or stays `stopped`.

**The owner rules.** A login is used only when all of these are true; else
the session runs on the organisation's key (when the profile has one; else
an `error` event with the rule's code):

* the session's owner is the login's owner (`open_login(session_owner=...)`,
  and `grant_login` checks the sandbox's owner again);
* the call is the owner's own, **in person** (`in_person`): the person's own
  session credential, or Nexus (`api`) for its signed-in person, in process
  or over NATS (`api`'s delegation, `abi:delegated:agent`). A coordinator, a
  schedule, Master, the work service, the engine, a module's delegation, a
  personal API key, a coding agent's key and a token narrowed to a scope (an
  agent's session key) are not (`login_not_in_person`); a work agent for its
  person has a rule of its own (below). Limit: Nexus puts a
  key's audience on the request's `CallContext`, but `api`'s delegation over
  NATS does not carry it. On an engine that Nexus calls over NATS, a request
  made with a personal API key or a coding key thus counts as in person. With
  `offer_check` on, this cannot occur: logins are offered only on the engine
  where Nexus's offer check is registered, which serves Nexus in process. It
  can occur only with `offer_check: false` (single-user development);
* or the owner asked for the start **in person, and it waited** (a run in the
  `work` service's queue for a free place). `who_asks` reads who makes the
  call as it is made, and the engine makes the start later inside
  `asked_by(...)`: it counts as in person, and so do the restarts of its
  agent. When the owner had a login of a kind that the profile takes, it is
  never moved to the organisation's key: with no login left it is
  `no_credential` (`LOGIN_GONE`), and with logins no longer offered
  `login_not_offered`. A start that a work agent's account asked for keeps
  that agent's rule (below), and records it (`started_by`). In process only:
  no request, token or operation carries it, so no caller can claim it;
* or **an agent on a login of the owner caused the start**, with a call it
  made with its session key (the `work` service: an agent moves its task, and
  the next one starts). `agent_asks(session id)` reads who asks: the session's
  owner, when the call is made with a session key (its audience) for that same
  owner, and the session runs on a login. The caller makes the change inside
  `follows(...)`, and what it starts, at once or in the background, runs on
  that login, call after call. The login is out: the next one of the owner
  that has room. None can run it, or logins are no longer offered: refused, as
  above. Never the organisation's key, not even when the owner's order names
  it. The id is the one of the verified key, and the person and the login are
  those of the session's record: no request names one. A session on the
  organisation's key gives nothing: what follows runs on that key. A session of
  a work agent's account keeps that agent's rule and records it. In process
  only, as above;
* the session's workspace offers `agent_session_logins`
  (`login_not_offered`; checked at each prompt too: a prompt after the offer
  ended is refused with that `error` event, and the agent stops). In Nexus
  the workspace's own offer and each offer above it count (its
  organisation's, the platform's), as the Features page says "offered": an
  organisation that turns the feature off stops its members' logins in each
  of its workspaces, even one whose own offer still names it;
* the login is `ok` and has room (`usage_limit`, `login_not_usable`).

**No key at all.** When the organisation's key in a slot that a login can fill
is not available (no value, or the owner may not use it:
`SecretNotAvailableError`), or the profile has none and the owner has no login,
the `error` event is `no_credential` and says what to do (`no_key`): connect a
login in Account › Logins, or, where logins cannot run agents, ask an
administrator for the key.

**A work agent: its person's own login.** A coordinator, a thread's agent or
a Master starts for its person through its own account, which acts on behalf
of that person (`iam.agent_accounts`, `on_behalf_of`; `SessionCredentials`
gets `agent_account`). It is not in person, but it runs on that person's own
login all the same, and **never on the organisation's key**: so each person's
use of the model shows on their own key. The rule is the session's: its start
records the account (`started_by`) and its name as the start read it
(`started_by_name`: the delegation carries it), and every start, resume or
recovery of it follows the rule, whoever calls (its owner in person too, who
may not choose the organisation's key for it). The rule reads that recorded
name, so an IAM that cannot name the id later (in another process, or once the
account is deleted) gives the same rule; a session whose account had no name at
its start counts as a work agent's (it fails closed). The session's own login while it has
room, else the first login of the person's order with room (`organisation` in
the order is passed over); a session recorded on the organisation's key moves
to a login at its next start. With none that can run it (no login, none with
room, logins not offered in the workspace, a delivery that gives no login), the
start is refused with the reason (`AGENTS_LOGIN`; `no_credential`,
`usage_limit` or `login_not_offered`). A profile whose program takes no
personal login at all is refused for a work agent too (`AGENTS_NO_LOGIN`,
`no_credential`, naming the profile and its program), at its start, a resume
and a recovery or move of the runner: there is no exception that runs a work
agent on the organisation's key. A person's own session of such a program
still runs on the key. The runner's own moves (`moving`) keep to the person's
logins as for any session.

**In the sandbox.** The OpenShell delivery (`takes_logins`) grants the
login with `coding_environment.grant_login` as the provider type of the
login source, and does not grant the slot's secret: the sandbox holds the
login's provider and **no `ANTHROPIC_API_KEY`**. Each start, on the key or on a
login, first removes every grant that a failed revoke left: the old token is
not in the sandbox even when the new grant fails. The agent sees a placeholder only;
the token is opened in the engine, for the session's owner, and is never in
a document, an event or a log. The local and in-process deliveries give no
login (`takes_logins` False; the in-memory one records it for tests).

**A removed or replaced token** stops each live agent on it at once
(`LoginService.on_token_end` -> `AcpRunner.stop_on_login`): its credentials
are revoked (the login's provider is deleted), an `error` event
`login_removed` (`reason` `removed` or `replaced`), state `stopped`. The owner
resumes it on another credential, or on the new token. Only the agents of
the runner in the same process stop: with `offer_check` on, that is the
serving engine, where the logins are offered. A standby engine during a
rollout does not see the event.

**Not yet.** Sessions of a small profile that share one sandbox are not
built: each session has its own sandbox.

## The usage limit

A subscription has usage windows (five hours, seven days). When a login
reaches one, its session moves to the owner's next login, or waits.

**The signal** (`claude-agent-acp`, checked on 0.113.0). `session/prompt`
fails with JSON-RPC `-32603`, `data`
`{"errorKind": "rate_limit", "rateLimit": {...}}`. `rateLimit` is the CLI's
`SDKRateLimitInfo`: `status` (`allowed`, `allowed_warning`, `rejected`),
`resetsAt` (epoch seconds), `rateLimitType` (`five_hour`, `seven_day`, ...),
`utilization`. It is absent when the turn had no rate-limit event. The
message is the CLI's text ("You've hit your limit · resets ..."): no value
reads it. `LoginPorts.limit_signal(data)` gives a `LimitSignal` (`rejected`,
`resets_at`), or None for any other error.

**Out.** After a rate-limit error the runner reads the login's usage at
once (`LoginService.limit_reached`, no one-minute guard). A window at 100 %
or more makes the login `out` until that window's `resets_at` (the latest of
the full windows; a full window with no reset: one hour). The signal's
`rejected` with a `resetsAt` still to come also makes it `out` until then,
whatever the reading: the vendor refused the turn for a limit, also one of a
window that the reading does not show (a model's own window). Else it is a
**throttle** (no `rateLimit`, not `rejected`, or a reset that has passed):
nothing is marked, and the turn fails as before (`acp_error`). A token with
no reading (a setup token has no `user:profile` scope) uses the signal:
`rejected` makes the login `out` until `resetsAt`, else one hour. An `out`
login stays `out` until its `out_until`: a later reading below 100 % does not
end it early, for the same reason. A login whose `out_until` has come has
room again (`Login.at(now)`: it reads as `ok` at once, and the next reading
writes it). A reading made with a token that the owner replaced meanwhile is
dropped: it never marks the new token. Activity log: `agent_session.login.out` (login id, kind,
`out_until`) when a login goes out or its reset changes.

**Readings while in use.** Every `USAGE_WATCH_SECONDS` (300) the runner
reads the usage of each login that a live agent of its owner runs on
(`watch_usage`, as the engine on behalf of the owner; the one-minute guard
applies). A reading at 100 % or more marks the login `out` at once; an agent
on it between turns moves to the next login with no prompt. No login with
room: it stays where it is, and its next turn gets the signal. No session on
a login: no reading.

**Switch.** On the signal, with a login that is `out`, the runner picks the
next login of the owner's order that has room (`SessionCredentials.choose`
with `moving`): never `organisation`, and with no in-person check (the
person started the session; the offer and the engine's delivery are still
checked). The turn ends with `error`, the old agent stops (its provider is
revoked), and the agent starts again on the new login with `session/load`.
A `status` event names the new login and the old login's reset time. Then
the runner sends the continue prompt (`CONTINUE_PROMPT`, a `user_message`
with `source: service`). Activity log: `agent_session.login.moved`
(session id, workspace id, kind, `from_login_id`, `to_login_id`). An agent
with no `session/load` does not move: its turn fails as before.

**Wait.** No login with room: an `error` event `usage_limit` with
`continues_at`, and the session is `stopped` with a `usage_wait`. A start or
a resume with no credential that has room waits the same way (a first start
too: it is `stopped`, not `failed`). At `continues_at` the runner starts it
again and sends the continue prompt (or, for a first start, the person's
own prompt again):

* The check runs in the runner's idle loop (each `idle_check_seconds`), on
  the serving engine (`sessions_waiting(now)`, the index `wait_until` only).
  A NATS job could run on an engine with no runner.
* It runs as the engine on behalf of the owner, with `moving`: never on the
  organisation's key. A later restart of that agent (a key renewal, the end
  of a terminal takeover) keeps `moving` and the login it runs on.
* It is safe to run twice: each run claims the wait with a compare-and-set
  write that clears it; the run that loses does nothing. An engine at its
  capacity puts the wait back.
* A start whose read of the owner's git name fails puts the wait back, with the
  same prompt, for 60 s (`MIN_WAIT_SECONDS`; a reset that is still to come stays):
  an `error` event `git_identity_not_read` with `continues_at`, no turn, and the
  session stays `stopped`, a first start too. A person with no email is an
  answer: the start fails, with no wait.
* The feature checks apply again: a workspace that no longer offers the
  model or `agent_session_logins` refuses the continuation with its `error`
  event.
* Still no room: it waits again, until the next reset.
* A first start that the offer refuses at the continuation is `failed` (no
  ACP session and no wait: it cannot start again).
* The person's prompt to send again is read back from the events (newest
  first, any age). Not found: an `error` event (`internal_error`, "send it
  again"), and the agent starts with no prompt.
* The owner can resume earlier, on any credential (`resume(credential=...)`);
  any start, prompt or close clears the wait. A resume that finds no login
  with room waits again, and keeps the prompt of the wait it came from (the
  continue prompt, or the person's prompt).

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
- **A wait the work service takes opens no item here.** A run's session is
  under a `work:project`. When its owner's coordinator holds the wait of its
  request, the work service puts one item for that wait in the owner's inbox
  when the wait reaches the owner (its `AGENTS.md`, "The waits' documents"),
  and this service opens none: one item per wait. `WaitNotifier.take_with`
  binds a `WaitTaker` (`AgentSessionService.take_waits_with`, which the work
  service calls with its host's answer). As a request of a session under a
  `work:project` opens, the runner awaits `WaitNotifier.taken(session)`: an
  async call, on the runner's loop, which stays free for its other sessions
  (at most `TAKE_SECONDS`, 2 s). The runner then records the answer with the
  request, before its event and the item: `Session.taken_requests` in the
  store (`"taken"` in each entry of `open_requests`), `RequestRef.taken` on
  the wire. That record is the one answer: this service opens no item for a
  request recorded there, and the work service reads it from the session
  (`Runs.taken`), the same on every engine and after a restart. A taker that
  is not bound, that raises, that says no (no coordinator of the owner is on,
  this process does not hold the work lease) or that does not answer in time
  records no: the owner gets this service's item, as before, and the work
  service opens none for that wait. Each request is recorded alone: a
  coordinator switched on after a request opened does not take that request's
  item away, and the session's wait stays this service's item while that
  request is open. The close of a taken wait is still sent: it closes
  nothing.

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
    max_file_bytes: 26214400     # a person's file, at most (25 MB; 1 to 1 GiB)
    max_prompt_files: 10         # the links of one prompt, at most (0 to 100)
    machines: false              # true: sessions may run on enrolled machines
    no_browser_seconds: 600      # a taken-over TUI with no browser tab is given back
    terminal_buffer_bytes: 262144  # the last TUI output kept in memory for a new tab
    max_terminal_streams: 64     # browser tabs on taken-over TUIs, per engine
    sandbox_policy:              # the network policy of the agents' sandboxes
      writer: coding_environment # the coding environment's backend (OpenShell), in_memory or none
      reconcile_seconds: 300     # the reconcile (10 to 86400): the job (NATS) or the runner's thread
      max_write_attempts: 3      # writes of one sandbox that meet another writer (1 to 10)
      write_workers: 8           # the sandboxes a save writes at a time (1 to 64)
      apply_seconds: 5           # a save answers after this at most (above 0, 8 at most)
      access_request_scan_seconds: 30  # the watchers' scan (5 to 3600); no watcher with writer none
      access_request_poll_seconds: 5   # the watchers read each sandbox's pending drafts (1 to 3600)
    ocsf_receiver:               # OpenShell's OCSF records to the activity log: off unless set
      path: /otlp/openshell      # Nexus serves POST <path>/v1/logs (outside /api and /idp)
      token_secret: OPENSHELL_OTLP_TOKEN  # the NAME of the secret that holds the bearer token
      max_body_bytes: 4194304    # 413 above (64 KiB to 64 MiB)
      abi_identities: []         # more gateway subjects of ABI's own calls (the client certificate's CN is one); user:<CN> for a client that is no operator
      sandbox_cache_seconds: 300 # the sandboxes' owners, listed again after this
      sandbox_refresh_seconds: 10  # a miss lists them again when the list is older
    logins_usage: anthropic      # the usage reader of own logins: anthropic, or static (tests)
```

With it, the engine loads the Document Service (store `document`), the bus
(live `bus`) and the event service, and wires them as the activity log does
(`set_services` → each adapter's `wire_services`). Waits go to the inbox when
the engine also has `services.notification` (see [Waits](#waits)); there is no
key for it. The machine store and the login store follow
`store` (document or in memory); with `document`, the logins' sealing key is
in the secret service, else in memory. `local_storage` reports the sessions,
the enrolled machines, the logins and the agents' folders for deploys that
hand over.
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
`tool`, `diff`, `plan`, `permission`, `pair` (a permission, then a second one
once a file `pair` is in `DIR`, with the first still open), `question` (only
with form elicitation),
`usage`, `mode`, `wait` (until a cancel), `hold` (until a file `release` in
`DIR`), `error`, `env`, `system` (the system prompt the client gave in
`_meta.systemPrompt`), `mcp` (the MCP servers of the session's new or load:
name, URL, headers), `stderr`, `spawn` (a child `sleep 300`), `exit`
(status 3), `servers` (the MCP servers it got: names, URLs, header names),
`agents` (calls `list_agents` on the server `abi`), `limit` (the turn fails
with the rate-limit error of a usage limit: `rejected`, `resetsAt` from
`$FAKE_ACP_LIMIT_RESETS_AT` or in one hour), `throttle` (the same error with
no `rateLimit`), `meta` (the `_meta` keys of the session's new or load,
with their values), `ask` (calls `ask`; a
cancel of the turn stops the call), `files` (one line for each
`resource_link` of the prompt: its name, then the file's size and sha256, or
`missing`; a blank line between them). A prompt that starts with `call`
calls ABI's tools instead: each line `call <tool> <JSON arguments>` calls
the tool on the server `abi` and answers with its result (or its error).
`FAKE_ACP_WORDS` (a profile's `env`, words separated by commas) limits the
words it acts on: a work agent's brief names many of them. With `call` among
them, the `call` lines of any prompt are run, wherever they are in it: a
column's recipe can say what its agent does (`call task_move
{"stage": "review"}`). Modes: `auto`
(first) and `default`. The in-memory transport runs it as a coroutine
(`serve`).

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
- **A person's file goes to the sandbox only** (see [Files](#files)): no
  object storage, no download, no preview; it goes with the session.

## Tests

```bash
uv run pytest libs/naas-abi-core/naas_abi_core/services/agent_session --import-mode=importlib
# The store contract on PostgreSQL documents too:
DOCUMENT_TEST_POSTGRES_DSN='postgresql://localhost/test' uv run pytest \
  libs/naas-abi-core/naas_abi_core/services/agent_session --import-mode=importlib
uv run pytest libs/naas-abi-core/naas_abi_core/engine/engine_configuration/EngineConfiguration_AgentSessionService_test.py --import-mode=importlib
uv run pytest libs/naas-abi-sdk/tests/test_agent_session.py
```

- `tests/agent_session_sandbox_policy_live_test.py` (skipped unless
  `SANDBOX_POLICY_LIVE_TEST=1`; Docker on the host and
  `OPENSHELL_LIVE_IMAGE`, the agent image by digest): sandbox policies,
  access requests and OpenShell's records on a real OpenShell 0.1.10 gateway
  that it starts itself (the images of `naas_abi_sdk.node.gateway`, mTLS, the
  Docker driver, telemetry off, OCSF to the receiver with a token made at run
  time), with ABI's services in process: a denied host becomes an access
  request, an approval for the sandbox lets it through; a workspace's host
  reaches the running sandbox, and a provider's endpoint still works after
  that `UpdateConfig`; the `abi.policy-hash` annotation, a write at an old
  `resource_version`, the reconcile of another write; the organisation's
  block denies the host again and refuses its request at once; the platform
  admin's activity data. Everything it makes has the label
  `abi.live=ospol-live`; it removes all of it. What it showed of OpenShell
  0.1.10:
  - A denial becomes a pending draft chunk 10 to 15 s later, with no event
    on `WatchSandbox` (hence the watchers' poll).
  - The supervisor loads a written policy a few seconds after `UpdateConfig`
    answers: `GetSandboxPolicyStatus` gives the loaded (`active_version`) and
    the latest revision. A connection before that is judged by the old one.
  - `resource_version` also moves with the supervisor's reports. A write at
    an old version that changes the policy is `ABORTED`; one that changes
    nothing (the same policy and annotations) succeeds at any version.
  - One denied `curl` gives two records: the policy DNS refuses the name
    (`policy_dns_ineligible`, no port), then the connection is denied
    (`transparent_tcp_policy_denied`, port and binary).
  - The gateway names ABI's plain mTLS client `User`, and a deleted
    sandbox's token `Unknown` (see [OpenShell's records](#openshells-records)).
- `tests/agent_session_sandbox_host_live_test.py` (the same needs and the same
  gateway fixture): the host that the sandbox runs on. A listener on the
  host's 127.0.0.1: `host.openshell.internal:<port>` is denied, no request
  for it stays pending, the workspace admin cannot allow it, an entry for it
  stored before is left out (`host`), and the listener gets no connection.
  Then a pending request: its chunk stays after a save, a provider attached
  and detached (what an agent's stop does) and a retry; another process
  makes its own request for the same host (one approval leaves it pending);
  when the sandbox no longer holds a chunk, ABI's approval is a conflict and
  closes the request. Then a public name of a private address of the host
  (`<a-b-c-d>.nip.io`, a listener on Docker's bridge or the VPC address): an
  approved request for it and a workspace's entry for it are written with
  the public addresses only, and its listeners get no connection; an
  approved public host still connects. What it showed of OpenShell 0.1.10:
  - With ABI's forge on `host.openshell.internal` (a development host), the
    sandbox resolves the name, and a rule for another port would open the
    host's 127.0.0.1 to it: the gap that `HOST_NAMES` closes. A denied
    connection to it gives no draft chunk.
  - A pending chunk keeps its id when the policy changes or a provider comes
    and goes; only its `review_token` changes (an approval reads it again).
  - Each process makes its own chunk for the same host and port.
  - A rule with no `allowed_ips` lets a public name through to a private
    address (`Policy DNS mapped ... resolved=172.x`, `NET:OPEN ALLOWED`); with
    the public addresses as `allowed_ips`, the sandbox refuses the name
    (curl exit 6). `EditDraftChunk` and `UpdateConfig` take the 161 CIDRs.

- `AgentSessionService_test.py`: each event kind, permission and question
  answers, cancel with an open permission (answered `cancelled`), close, a
  stream read with timeouts after a quiet time longer than
  `stream_poll_seconds`, a stream read with a timeout on a slow store,
  resume with `session/load` (no duplicate events), `RESUME_UNSUPPORTED`,
  `TURN_RUNNING`, `CAPACITY`, an agent that never asks, a turn with no event
  for more than 600 s (fake clock), the stream with lost live messages,
  truncation, waits.
- `agent_session_stop_all_test.py`: the stop of all agents (turns, terminals,
  starts in flight, usage waits, a restart, another engine, who may, the audit),
  an administrator who ends a session and cannot read it, the check of the live
  agents (suspended, denied, capped, withdrawn), and each read that fails.
- `agent_session_stop_test.py`: a stop while idle, during a turn, during a
  request, during the start and during a resume; an agent that does not hear
  the cancel; an idle stop at the same time; a terminal that its owner holds;
  the place free at the return, and the same ACP session loaded again; a start
  with no place, or that fails, leaves no session and no place held.
- `agent_session_files_test.py`: `add_file` writes a file that the fake
  agent reads from its link (`files`: the sha256), streamed in pieces, and an
  image named by its time; a prompt of links only; a link of another session,
  outside the paste folder, of another name, size or type, or with an extra
  key, and more than `max_prompt_files` links, are `INVALID_REQUEST`; a file
  over `max_file_bytes` (declared or counted) is `FILE_TOO_BIG` and leaves
  nothing; the audit event has the name and the size only; `closed` and
  `failed` are refused, `stopped` works and starts no agent; a session on a
  machine is refused; `close` removes the folder, and a failed removal does
  not stop the close; no runner is `UNAVAILABLE`; with IAM, another user gets
  not found, a platform admin and an owner without `AddFile` permission
  denied; over NATS, a file of 25 MB works and one more byte, or another
  user, is refused at the open (no byte sent). `paste_files_test.py`: the
  clean names, the content types, a link kept only in its folder. The
  transport contract (`agent_session_transport__generic_test.py`) writes,
  names and removes files on each transport; the local adapter never follows
  a planted symlink; the OpenShell unit tests check the commands, their
  arguments, stdin in pieces of 512 KiB at most, and a non-zero exit.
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
- `agent_session_sandbox_policy_test.py` (a real IAM and activity log): the
  floor, the boundary and blocks at a save (422 that names the boundary; an
  entry stored before a block stays inactive and does not stop a save),
  compare-and-set (409), the call's container, an organisation's, a
  workspace's and a project's admin, a viewer, the writes after a save with
  their counts, a write that meets another writer, a failure recorded once,
  the reconcile (and its thread without NATS), and `sandbox_policy.updated`
  by the person. For machines: the organisation's `direct_on_machines` (off
  by default, its changes in the summary, refused below the organisation, a
  store that cannot be read is off), `direct_mode` (the offer's check, the
  call's workspace), and the composed network policy of a machine's sandbox
  (ABI's rules left out, blocks, public addresses only, the node reads it).
  `sandbox_policy/SandboxPolicyComposer_test.py` and
  `SandboxPolicyPorts_test.py`: the composer (blocks, ABI's rules, the
  boundary, grants, names, the hash) and the checks and matching.
  `agent_session_authorization_test.py` checks the three operations in
  process and over NATS.
- `agent_session_access_requests_test.py` (a real IAM and activity log): a
  chunk makes one record, one event and one item (a second notification
  none); the floor refuses at once (a block, the platform's block, the
  boundary, `access_requests` off, an address, the host that the sandbox runs
  on) with no event and one `sandbox_access.refused`; an approval of a
  pending request for that host is refused at each scope, and a save that
  allows it too; an entry for it stored before never reaches a sandbox; an
  approval for the sandbox is a grant that a later save keeps and a block
  removes; for the workspace or the project, an `allowed` entry that each
  live sandbox of it gets; a rejection; 409 for an answered request and for
  a chunk the sandbox dropped; the owner rejects and does not approve; a
  member is refused; a workspace scope without `UpdateSandboxPolicy` is
  refused; lists; closes with the session and the sandbox; a watcher that
  reads the chunk while an answer is in progress waits for it; the floor
  checked again before a late announce; a backend error before and after
  something changed, and with no clear outcome after the sandbox took the
  answer; a long binary path kept for the rule; a process a policy cannot
  name refused (too long, none, relative, a glob, any) and a rule glob with
  no binary; a grant with no binary left out; an answer that does not wait
  for the inbox; an announce that never writes a record an answer holds; a
  second reader that writes no second event; an event not written, then
  written by the next read; an event not written in time not written later; the watchers (a live sandbox followed, a dropped
  watch read again, a follower started again when its sandbox comes back
  and not before, no follower after a stop, no close after a stop, starts
  and stops in a loop, a stop that waits once for all, a stop, the count
  of a drain); answers and lists over NATS.
  `agent_session_authorization_test.py` checks `answer_access` and
  `list_access_requests` in process and over NATS.
- `agent_session_sandbox_audit_test.py` (a real IAM and activity log, the
  synthetic records of `testing/ocsf_samples.py`): off unless configured,
  401 (no token, another one, another scheme, no secret), the token read by
  its name, no secret value in a log line, 413 (and after gzip), 400, 415,
  the partial success, a denial kept for the owner with its attributes, an
  allowed connection dropped, the retries of a deleted sandbox dropped (at
  most 64 for each sandbox that went, also with many sandboxes that went),
  the `stale_identity` of a live sandbox and of a sandbox ABI never had kept,
  ABI's own gateway record dropped, ABI's identity read again after a failed
  read, another identity's change kept, configuration records, a record that
  comes twice recorded once, a 503 and its retry (store, no activity log, an
  event not written and unmarked), a bad number refused, the owner as actor,
  the engine with no owner, a new sandbox found, the gap record, gaps without
  attributes, marks forgotten without delaying the answer.
  `sandbox_audit/OcsfRecords_test.py`: the filter table (reads and a
  supervisor's own calls included), bad numbers, and the attributes kept.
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
  grants; an owner who lost the right leaves no grant at an idle stop; after a
  revoke that failed, the next start removes the old grants (a secret that left
  the profile too) and the first MCP call has the current key, with a gateway
  that applies updates late, and the close removes the sandbox and its grants;
  the repository and branch checks; the `cwd` rules.
- `adapters/secondary/OpenShellSandboxAdapters_live_test.py`: the same with a
  real OpenShell gateway and agent image (skipped unless configured; see its
  docstring).
- `agent_session__primary_ports__generic_test.py`: the ports that callers use, on
  the service and on the NATS client over a real broker. It compares what a caller
  reads with what the service holds, so a field that the wire loses fails it; the
  few that stay with the engine on purpose are named there (`public`, `asked`,
  `shown`).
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
- `agent_session_agent_accounts_test.py`: a work agent's account (a
  coordinator's) acting for its person: its start is the person's session,
  with the account as `started_by` and as the audit events' `actor`, and the
  feature's use checked for the person; refused for another person, for a
  person kept from the feature, after a switch-off (a delegation made before
  included); its person's run session answered and prompted; another
  person's run session, and its person's outside its scope, refused; alone
  (by name or by id only), it owns no session (the refused action named, the
  MCP route's own error); the activity log names the acting account.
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
  and a resume loads the session in the same sandbox, and so does a node
  that stops (`1001`, at once) and a killed node whose output breaks before
  its heartbeat is stale; the 8 combinations of
  direct mode, with the organisation's real switch (its stored sandbox
  policy); the composed network policy in `OpenRequest.network_policy` and in
  the machine's sandbox (none for a direct session); a direct session whose direct mode was turned off (the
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
- Logins: `agent_session__login_store__generic_test.py` (in memory) and
  `adapters/secondary/LoginStoreDocumentAdapter_test.py` (SQLite, PostgreSQL);
  `agent_session__login_sealer__generic_test.py` and
  `adapters/secondary/LoginSealerAdapters_test.py` (a round trip, bound to the
  login, the owner and the kind, another key, a new nonce, the key made once
  and sealed to the engine; two key sources that find no key at once keep one
  key with one write; the claim records the key id, never the key; a claim
  of another process is waited for and never written over; two dotenv
  adapters on one file, past the lease: the process that does not see the
  key answers "not ready" and never writes; a claim with a key id is never
  taken over; a claim with no key after the lease is taken over; no
  Document Service makes no key); `agent_session__login_usage__generic_test.py` and
  `adapters/secondary/LoginUsageReaderAdapters_test.py` (each answer's status,
  no redirect, the 1 MiB cap, no answer); `agent_session_logins_test.py` (the
  token checks, the vendor's check at an add, the text, the offer, names, the
  order, replace, a name taken with a new token changes nothing, the limit of
  token checks, remove, the activity log, the usage throttle and states,
  `open_login`, another key); `agent_session_logins_authorization_test.py`
  (the owner with no policy, another user, the admin and a granted account get
  404, in process and over NATS); `agent_session_logins_token_search_test.py`.
- The usage limit: `agent_session_usage_limit_test.py` (the signal, the out
  rule, a full login moves and its turn continues, a throttle marks nothing,
  a token with no reading, the wait and the continuation at the reset on a
  fake clock, run twice at once, never `organisation`, the feature off during
  the wait, an early resume, a first start that waits, the 5-minute reading,
  the token search; the vendor's `rejected` over a reading, the person's next
  prompt after a switch, a restart after a continuation stays on the login, a
  reading of a replaced token, a continued first start that the offer
  refuses, an early resume still out keeps the continue prompt, the prompt to
  send again among old events or not found). Live:
  `agent_session_login_credential_live_test.py` (`AGENT_LOGIN_SESSION_LIVE_TEST=1`;
  its second case is the 5-minute reading on a real token).
- Store and transport contracts: see "Ports".

## Adding an adapter

1. Implement the port in `adapters/secondary/<Name>Adapter.py`.
2. Subclass the generic contract test (`GenericSessionStoreTest` or
   `GenericAgentTransportTest`) next to it.
3. Add it to `EngineConfiguration_AgentSessionService.py`.
