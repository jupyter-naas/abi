# Agent Service — AGENTS.md

> Scope: `libs/naas-abi-core/naas_abi_core/services/agent/`. Canonical reference for agents working on the agent runtime itself.

## Purpose

Orchestration layer binding a chat model to tools and sub-agents. Handles:

- Intelligent tool selection (LangGraph state graph).
- Conversation memory via pluggable checkpointers (in-memory, SQLite, Postgres).
- Event streaming (SSE) for real-time invocation monitoring.
- Lazy initialization, connection pooling, parallel execution, caching.

## Key Classes

| Class | File | Role |
|---|---|---|
| `Agent` | `Agent.py` | Base orchestrator binding LLM ↔ tools/sub-agents; manages state, memory, graph |
| `CoordinatorAgent` | `CoordinatorAgent.py` | Strict supervisor: refuses direct answers, routes to intent-matched agent; extends `IntentAgent` |
| `IntentAgent` | `IntentAgent.py` | Intent-aware router; multi-stage filtering (intent / entity / relevance) |
| `OpencodeAgent` | `OpencodeAgent.py` | External AI-IDE session orchestrator (subprocess + SSE streaming) |
| `OpencodeSessionService` | `OpencodeSessionService.py` | Session/message/file-event persistence (SQLAlchemy async or in-memory) |
| `SqliteCheckpointSaver` | `SqliteCheckpointSaver.py` | SQLite-backed LangGraph checkpointer (survives restarts) |
| `DocumentCheckpointSaver` | `DocumentCheckpointSaver.py` | Engine agent memory in the Document Service (sync + async LangGraph API); `LegacyDocumentCheckpointReader` reads schema 1 |
| `OwnerBoundSaver` | `OwnerBoundSaver.py` | Any checkpointer with each thread bound to its owner: what agents get (`create_checkpointer`) |
| `ThreadOwnersPort`, `ThreadNotOwned`, `memory_config`, `adopt_agent_thread` | `thread_owners.py` | Who a thread belongs to (the port), the run config naming the caller, adoption by the front end |
| `DocumentThreadOwners`, `PostgresThreadOwners`, `InMemoryThreadOwners` | `thread_owner_stores.py` | Where owners are kept: beside the engine's documents, a `PostgresSaver`'s tables, or in the process |
| `migrate_checkpoints` | `CheckpointMigration.py` | One-shot copy of LangGraph threads into document schema 2 (from PostgresSaver or schema 1) |
| `AgentMemoryJobs` | `AgentMemoryJobs.py` | Kernel jobs `agent_memory_migrate` (Run now) and `agent_memory_prune` (daily) |
| `needs_confirmation`, `run_confirmation` | `confirmation.py` | Tools that wait for the user's approval (see "Tools that ask the user first") |

## `Agent` Constructor

```python
Agent(
    name: str,
    description: str,
    chat_model: BaseChatModel | ChatModel,
    tools: list[Tool | BaseTool | Agent] = [],
    agents: list[Agent] = [],
    memory: BaseCheckpointSaver | None = None,
    state: AgentSharedState = AgentSharedState(),
    configuration: AgentConfiguration = AgentConfiguration(),
    event_queue: Queue | None = None,
    native_tools: list[dict] = [],
    enable_default_tools: bool = True,
    markdown_pretty_display: bool = False,
)
```

## Public API

```python
invoke(prompt) -> str                           # full sync turn
stream_invoke(prompt) -> Iterator[dict]         # SSE-formatted (event, data) chunks
stream(prompt)                                  # raw LangGraph streaming
duplicate(queue=None, agent_shared_state=None)  # independent copy with same config
as_api(router, route_name, ...)                 # mount invoke + stream on FastAPI router
as_tools(parent_graph=False) -> list[BaseTool]  # expose this agent as a tool for parents
build_graph(patcher=None)                       # construct LangGraph StateGraph
workflow -> StateGraph                          # compiled workflow
```

## Subclass Hooks

Override these on an agent that inherits from `Agent` to observe the
conversation. They are no-ops on the base class:

```python
onHumanMessage(message)              # a new human message entered the conversation
onAImessage(message, agent_name)     # a new AI message was emitted
```

Fire-and-forget by contract: the runtime discards whatever they return and
swallows (logs) any exception they raise, so a hook can never alter or break a
turn. They run inline on the streaming thread — keep them cheap, and hand slow
work off to a queue or thread yourself.

- `onHumanMessage` fires once per turn from `stream()` (and so from `invoke()` /
  `stream_invoke()`), before the message reaches the model.
- `onAImessage` fires for messages from this agent *and* its sub-agents;
  `agent_name` identifies the producer. Assistant messages that only carry tool
  calls do not count — those surface through the `on_tool_usage` callback.

Distinct from the `on_tool_usage` / `on_tool_response` / `on_ai_message`
*callback registration* methods, which take a callable and are set per-instance.

## Tool calls the agent runs

The agent runs the tool calls the model made: the native `tool_calls` of its
answer. Some models (`text_tool_call_models`, matched in the chat model's name:
Qwen, Hermes) write a handoff as text instead (`<tool_call>{...}</tool_call>`,
`[tool_call: transfer_to_X]{...}[/tool_call]`). For those models only, such
markup becomes a call when the whole answer is the markup and every call in it
is a handoff (`transfer_to_*`). Markup inside prose, as a summary of a page or a
quoted tool result repeats it, stays text. The SDK runtime
(`naas_abi_sdk.agents._messages`) keeps the same rule; `tests/agent_parity`
holds both to it.

## Tools that ask the user first (`confirmation.py`)

A turn that has read untrusted content (a document, a web page, a tool result)
must not change access, write, run a shell or send data out by itself. A tool
that does is wrapped with `needs_confirmation(summary, when=...)` (under
`@tool`): called in a turn it changes nothing, stores the call
(`PendingToolCall`, in `PENDING`) and answers `awaiting_confirmation` to the
model. Read-only tools are not wrapped.

| Tool | Where | Asks |
|---|---|---|
| `invite_workspace_member`, `remove_workspace_member`, `update_workspace_member_role` | `naas_abi/tools/nexus_admin_tools.py` | always |
| `invite_organization_member`, `remove_organization_member`, `update_organization_member_role` | same | always |
| `create_skill`, `update_skill`, `delete_skill` | `naas_abi/tools/skills_tools.py` | always |
| `write_text_file` | `naas_abi/tools/files_tools.py` | always |
| `run_orchestration`, `cancel_orchestration_run`, `pause_orchestration` | `naas_abi/tools/orchestrations_tools.py` | always; the prompt shows a start's input |
| `delete_collection_vectors`, `delete_vector_collection` | `naas_abi/tools/vectors_tools.py` | always |
| `run_terminal` | `tools/workspace_tools.py` | always; the prompt names the files the agent wrote without asking since the last confirmed command on the same checkout (the coding workspace's sidecar), or in the conversation when none is bound (`with_unconfirmed_writes`, `UNASKED_WRITES`; cleared when a confirmed command runs) |
| `write_file` | `tools/workspace_tools.py` | outside `~/project` or under `.git/` in any case (`write_needs_asking`); other writes are recorded (`note_unconfirmed_write`), an approved one is not |
| `run_in_coding_sandbox`, `run_coding_harness_task` | `naas_abi/tools/coding_tools.py` | always, naming the files written unasked; an approved harness task answers `once` to the requests of its session and of the subagent sessions it creates, until it ends (`OpencodeHarnessClient._ApprovedTaskPermissions`: the task is sent once the event stream is subscribed; a failed answer is retried and does not stop the watch) |
| `write_coding_file` | same | outside the checkout or under `.git/` |
| `web_fetch` | `naas_abi/tools/web_tools.py` | a URL the user did not give: not in their message, not a result of this turn's `web_search` (`TurnTrust`); a URL with userinfo (`user:pass@`) is refused outright (`refuse_userinfo`) |
| `resolve_person_portrait` | `naas_abi/tools/slides_tools.py` | a `profile_url` the user did not give; userinfo refused; the image URLs it returns become this turn's (`trust_urls`) |
| `replace_slide_image` | same | an http(s) `new_src` the user did not give (their message, `web_search`, `resolve_person_portrait`), asked after the deck's IAM check and before any download; the approved call checks IAM again; userinfo refused. `adapt_deck_images` downloads only its own image-search results |
| OpenCode permission requests (`bash`, `edit`, `webfetch` set to `ask`, `OPENCODE_PERMISSION`, given to every `opencode serve` the engine starts: `OpencodeAgent.start` and the sandbox's `LocalDirectoryAdapter._start_opencode`; no Coder template runs one). `opencode_permission_environment` also pins it on each built-in agent in the inline config and turns project configuration off (`OPENCODE_DISABLE_PROJECT_CONFIG`), so a cloned repository's `opencode.json` or `.opencode/agent` cannot allow commands | `OpencodeAgent.py` (`request_confirmation`), so `CodingAgent` too | always; approved: answered `once`, declined or expired: `reject` |

- **Who can confirm.** The boundary that runs the turn and can show a prompt
  binds it (`bind_turn(..., channel=True)`): the Nexus chat stream
  (`chat__primary_adapter__streaming.py`), which streams each asked call as a
  `{"event": "confirmation", "confirmation": {...}}` frame (the web shows
  Approve / Decline) and takes the answer at `POST /api/chat/confirmations/{id}`
  (`start_confirmation`, 202). Where nothing can confirm (the OpenAI-compatible
  `/v1` gateway and `POST /api/chat/complete` bind `channel=False`, a script,
  the CLI) a wrapped tool refuses (`needs_confirmation: true`).
- **The answer does not wait for the action.** Approved, the call starts on a
  thread of its own and the POST answers `running`; `GET` on the same path
  (`confirmation_status`) reads `pending`, `running`, `done`, `failed` or
  `declined`, kept a day. A command may run for minutes, past a proxy's
  timeout. The web polls the GET, and shows a timeout, a network failure, a
  5xx, or any refused status read (401 after the session expired, 403, 429, 404
  after a restart) as "unknown, may still be running", never as failed, so the
  user does not ask again for something still running. A refused answer (the
  POST) leaves the card pending: nothing ran.
- **A turn sent while an approved action runs** hears "approved, still running"
  (a resolution recorded when it starts), then how it ended.
- **Unanswered is declined.** A call nobody answers within 15 minutes expires
  and is declined: its `on_decline` runs (an OpenCode request is answered
  `reject`, so its turn does not wait forever). `PENDING` sweeps every 30
  seconds on a daemon thread (`sweep`).
- **What runs.** The stored call, in a copy of the context it was called in
  (the turn's user, workspace, coding workspace), never the approving
  request's. Only the turn's user answers it, once, within 15 minutes; a
  credential with a limit (a coding agent's key) answers nothing. Pending calls
  live in the API process: an answer after a restart finds nothing (404) and the
  user asks again.
- **What the model hears.** The next turn of the conversation starts with the
  answers given since (`take_resolutions`, `resolutions_note`, prepended by
  `provider_runtime.stream_with_abi_inprocess`).
- **What the model hears** is taken only by a turn that runs (a refused turn
  leaves it for the next).
- **Trusted URLs.** `TurnTrust` holds the URLs of the user's own message (bound
  by the chat stream, `/complete` and the gateway with the user's message,
  never with the preamble the server adds: skills, document or feature context)
  and those `web_search` returned (`trust_urls`). `Agent.stream` binds its own
  prompt's when no boundary did, for that call only (reset when it ends: each
  prompt of the terminal agent trusts its own). One URL has one spelling
  (`_url_key`: lower-case scheme and host, no default port, `/` for an empty
  path, no fragment); a URL with userinfo is never trusted (it would carry
  data to the host as Basic credentials), and the fetching tools refuse it.
- **Tests.** `confirmation_test.py`; each guarded tool's own test shows a turn
  waiting and an approved call running; the stream, the answer route and the
  gateway in Nexus `chat/.../*confirmation*_test.py`,
  `chat__primary_adapter__FastAPI_test.py`, `openai_gateway__..._test.py`.

### Decision: privileged agent tools wait for the user (#908)

The agent service had no interrupt mechanism to reuse, and LangGraph interrupts
would need the graph resumed on the same thread by an agent Nexus rebuilds per
request. The confirmation is a stored call instead, run by the user's own
request.

Consequences:

- A new tool that changes access, writes user content, runs a command or sends
  data to a host the user did not name (any `outbound.fetch` of a URL the model
  chose) is wrapped with `needs_confirmation`, and added to the table above.
- The `/v1` gateway and scripts cannot run these tools; the user does it from
  the Nexus chat or the app.
- Membership tools act only on the turn's workspace and its organization
  (`turn_workspace_id()`); naming another is refused before anyone is asked.
- `confirmations_granted()` runs wrapped tools directly: for tests, never for a
  turn.

## Subdirectories

| Path | Contents |
|---|---|
| `beta/` | `IntentMapper.py` (embedding-based intent matching), `LocalModel.py`, `VectorStore.py` |
| `intents/` | `default_intents.py` — predefined `Intent` objects (name/desc match, supervisor help, …) |
| `ontologies/` | `modules/AgentEventOntology.py` — event dataclasses (`AgentUserMessageReceived`, `AgentAIMessageEmitted`, `AgentToolCalled`, `AgentToolResponded`, `AgentModelCalled`, `AgentRouted`, `AgentInvocationCompleted`); `classes/` auto-generated from RDF |
| `tools/` | `default_tools.py` (`get_time_date`, `get_current_active_agent`, `get_supervisor_agent`); `utils.py` (`can_bind_tools`) |

## Memory / Checkpointing

`memory=None` (every module factory) calls `create_checkpointer()`, which returns,
in order: the engine's agent checkpointer when an engine is loaded, else a shared
`PostgresSaver` when `POSTGRES_URL` is set, else a new `MemorySaver`, each behind
an `OwnerBoundSaver` (below). An explicit `memory=` always wins, as given.

- `Engine.load()` binds `OwnerBoundSaver(DocumentCheckpointSaver.for_engine(...),
  DocumentThreadOwners(...))` through `engine.context.set_default_agent_checkpointer`
  before modules load (the jobs get the plain saver);
  `shutdown()` unbinds it. It uses the engine's own document root, never the NATS
  client view (snapshots must not hit the broker payload limit). No document
  service, or no naas-abi-sdk (core `[nats]`), keeps the fallback above.
- Scope: every engine agent shares namespace `naas_abi_core.services.agent` and
  agent_id `engine.v1`, as they shared one PostgresSaver. A thread is keyed by
  `thread_id` (+ `checkpoint_ns`) whichever agent writes it. Load-bearing: Nexus
  and the OpenAI gateway rebuild agents per request and restore history and the
  active agent (`current_active_agent`) from the thread; sub-agents run in their
  supervisor's graph and checkpointer; a sub-agent invoked directly continues its
  supervisor's thread. Do not split the scope per agent or module without
  replacing that. SDK agents keep their own module namespace.
- Owners: in that one scope a thread id alone would name anyone's conversation,
  so agents reach it through `OwnerBoundSaver`, which binds each thread to its
  owner. See "Decision: agent memory bound to its owner" below.
- Restored routing is checked against the running graph: `current_active_agent`
  and `supervisor_agent` from the thread are adopted only when they name this
  agent or one of its sub-agents, at any depth (a deeper one is reached through
  the direct sub-agent that holds it). A thread another agent left (Nexus keeps
  one thread per conversation when the user switches agents) starts with the
  agent now running. `Agent_routing_test.py` covers these cases.
- Documents are those of `naas_abi_sdk.langgraph.DocumentCheckpointSaver`
  (`naas_abi_sdk.langgraph_documents`, schema 2): change the schema there, for
  both savers; the savers only do I/O. Each step stores what changed (values
  content-addressed in blobs / items / parts), no document holds more than
  256 KiB of a value and reads fetch in batches of at most 2 MiB. Schema 1
  (`*_v1`, full snapshots) is still read; new writes are schema 2.
- A saver remembers what checkpoints it loaded or wrote reference
  (`KnownReferences`), so a put skips it. Keep the write order (parts, items,
  blobs, checkpoint last): a stored checkpoint must always be complete.
- Concurrent turns on one thread fork from the same parent; the newest checkpoint
  becomes the head (as with PostgresSaver). Checkpoint documents are create-only
  and values content-addressed, so nothing is overwritten. There is no run lease.
- Retention: `prune(thread_id, keep_last=N)` (`aprune` async, on both savers;
  rules in `langgraph_documents.kept_checkpoints`) keeps a thread's newest N
  root-namespace checkpoints and the subgraph steps they ran (a child namespace,
  one per sub-agent task, goes with the root checkpoint in its
  `metadata["parents"][""]`, so an interrupted sub-agent still resumes), and
  deletes older checkpoints (schema 2 and 1), their pending writes and every
  value document no kept checkpoint or write references. Values younger than
  `grace` (1 minute) are kept; nothing is deleted before the kept references
  are known, and checkpoints go first. Stop the thread's runs first, as for
  `delete_thread`: each turn re-reads its head (exact references), so a saver's
  remembered references never point at a pruned value. `abi agent
  prune-memory` (dry run; `--apply`; `--keep-last`, default 20; `--thread`;
  `--min-age`; `--namespace`/`--agent-id`) runs it over a scope.
- Secrets are never stored: values are serialized through
  `langgraph_documents.RedactingSerializer`, so a `SecretStr`/`SecretBytes`
  anywhere in state, writes, tool artifacts or metadata is stored (and read
  back) as one holding `REDACTED_SECRET`. Engine and SDK agent state holds no
  secret (messages, system prompt, routing); a graph that needs a credential
  across steps keeps its name and resolves it from the secret service when it
  uses it. Documents written before this keep their values until pruned or
  deleted.
- Stored values decode as data: both savers default to
  `langgraph_documents.CheckpointSerializer`, which rebuilds only value classes
  (messages, standard date, number and collection types, and the pydantic models,
  dataclasses, enums and named tuples of `langchain_core`, `langgraph` and
  `naas_abi*` modules already imported, and `langgraph.types.Send`). A stored value naming anything else
  reads as its fields or `None`, and is never imported or called. A graph whose
  state holds its own classes passes `serde=CheckpointSerializer(packages=(...))`.
- Migration into schema 2: `abi agent migrate-memory` (dry run; `--apply` to
  write; `--thread` to select; `--from postgres` with `$POSTGRES_URL` or
  `--source-url`, or `--from documents-v1`; `--namespace`/`--agent-id` for
  another scope). Idempotent. Stop the engines first: threads they served on
  documents before the copy are reported as `diverged`.
- In NATS mode the engine hosts both as jobs (`AgentMemoryJobs`, owner
  `naas_abi_core.agent_memory`, registered by `Engine.job_owners` when the
  document saver is bound). `agent_memory_migrate` runs from the System app's
  Jobs tab at release, engines running: `{}` is a dry run that also lists
  `diverged` threads, `{"apply": true}` copies. Payload keys: `from`,
  `threads`, `apply`. `POSTGRES_URL` comes from the engine's secrets, then the
  environment, never the payload. `agent_memory_prune` runs daily at 03:00 UTC
  with the CLI's defaults.
- `SqliteCheckpointSaver` is available for file-backed persistence.
- Conversation state keyed by `thread_id` on `AgentSharedState`. No thread given
  (`AgentSharedState()`, an agent built or duplicated without a state): a fresh
  `uuid4`, in every environment. There is no shared default thread, and an
  agent built without a state gets its own (no shared default instance). Never
  name a fixed thread in a factory (`AgentSharedState(thread_id="0")`): a turn
  names its conversation through `duplicate`. `Agent_thread_test.py` scans every
  package for one.

### Decision: agent memory bound to its owner

Context: agents share one checkpoint scope, and a thread id came from the client
(the OpenAI gateway's chat marker, the core API's `thread_id`, a Nexus
conversation id the client may choose). Naming another person's thread read its
history, tool output included, or wrote into it (#909, F1).

Decision:

- Agents reach memory through `OwnerBoundSaver(inner, owners)`, whatever the
  backend: the engine's documents (`DocumentThreadOwners`, NATS mode), the
  shared `PostgresSaver` of `POSTGRES_URL` without NATS (`PostgresThreadOwners`,
  tables `abi_agent_thread_owners` and `abi_agent_memory_settings` beside the
  saver's, on its connection and lock), or the process's `MemorySaver`
  (`InMemoryThreadOwners`). One set of rules, owners kept behind
  `ThreadOwnersPort`.
- A thread's owner is recorded once, create-only (the first claim wins a race;
  a claim that races a release is retried once, then `ThreadClaimRace`: not a
  refusal and not a `PermissionError`, the core API answers 409 and Nexus stops
  the turn for a retry). The owner is the run's principal: `memory_owner`, the caller its
  config names (`MEMORY_OWNER`, set by `memory_config` when `Agent.stream`
  starts, in the caller's context), else `call_subject()`. The config carries it
  because LangGraph saves a step's writes from a worker thread's done-callback,
  outside the caller's context.
- Anyone else naming the thread reads nothing (`get_tuple` is `None`, `list` is
  empty) and may not write (`ThreadNotOwned`, a `PermissionError`). The core API
  answers it 403; a streamed turn ends with `FOREIGN_THREAD_MESSAGE`, never a
  trace. A bound saver lists one thread at a time (`list(None)` is refused).
- A call for nobody reads nothing and may not write (`NoMemoryCaller`, its own
  message, `NO_CALLER_MESSAGE`): the turn fails clearly instead of running
  without memory. Only the in-memory fallback without `POSTGRES_URL` keeps
  memory for it as one more principal (`anonymous=True`), so a script still
  remembers. Neither the shared PostgreSQL saver nor the in-memory one used when
  `POSTGRES_URL` was unreachable does: they serve every caller of a legacy
  engine. A script on `POSTGRES_URL` runs as a principal (`use_call_context`).
  Accepted: a legacy engine with neither NATS nor `POSTGRES_URL` keeps that
  anonymous principal in its process memory, and IAM refuses model use to a
  call for nobody, so such a turn never runs.
- Reading claims nothing. Memory stored before owners (checkpoints, no owner
  record) is nobody's and reads as empty. Only a write or an adoption creates a
  record:
  - `put` claims from the checkpoint it stores, and `put_writes` from the one
    it attaches to (LangGraph saves a run's first checkpoint and first writes on
    worker threads in either order), when that id is greater than every stored
    one (just generated by the run); else from now and above everything stored
    (`max(uuid6(), newest + "~")`). A floor is never at or below a stored
    checkpoint (`DocumentCheckpointSaver.newest_checkpoint_id`: schema 2 and 1;
    a `PostgresSaver`'s first listed row; the in-memory saver read through).
    A stored id ahead of this host's clock is logged: the owner's new
    checkpoints stay hidden until the clock passes it;
  - its owner sees only checkpoints from the floor on: the thread works and never
    shows what was stored before.
- Only adoption hands stored memory over: `adopt(thread_id, existed_at)` (core
  `adopt_agent_thread`, on the memory agents share: the engine's, else the shared
  `POSTGRES_URL` saver, `shared_postgres_checkpointer`, which builds it when no
  agent has yet (Nexus builds agents lazily, after the turn binds its memory):
  one connection, no sleep, and after a failure `AgentMemoryNotShared` without
  connecting again for `SHARED_POSTGRES_RETRY_SECONDS` (30 s); with neither, a
  process's own memory, nothing to adopt), called by a front end that
  authorized the conversation as the caller's, before an engine turn. It adopts
  only when the conversation was created before the scope started binding owners
  (`ThreadOwnersPort.since`, recorded once, read from the store each time and
  written only when missing);
  otherwise it claims fresh. Nexus calls it with the conversation's `created_at`
  on in-process engine turns only (`ChatService.adopt_agent_memory`): a refusal
  is logged and the turn's writes are refused; any other failure stops the turn
  (`AgentMemoryUnavailable`: 503 on the stream, an error answer on `/complete`),
  so its first write never claims a thread a retry could still adopt. A
  conversation created since, even under a client-chosen id (`"1"`, `"0"`, an
  old `openai-<chat id>`), adopts nothing, on any turn.
- Migration carries owners: `migrate_checkpoints(..., source_owners,
  target_owners)` (the `agent_memory_migrate` job and `abi agent
  migrate-memory`, from `POSTGRES_URL`) moves the documents' `since` back to
  PostgreSQL's when that is earlier, and copies each thread's owner and floor
  before its checkpoints. Copied owners win over adoption. A record new on the
  documents starts above what they already hold under that id (nobody's there,
  schema 1 included). Not copied, and reported, so no checkpoint shows to who
  must not see it: a thread the documents hold for another owner, for the same
  owner with a lower floor, or, when nobody owns it in PostgreSQL, for anyone
  (`owner_conflicts`); and one whose floor on the documents sits above every
  PostgreSQL checkpoint (`hidden_by_floor`: the documents hold newer memory
  from before owners, or the floor hid it all already), neither copied nor
  recorded nor counted as carried. An operator settles those; their PostgreSQL
  history stays there. The CLI's dry run reads the documents' owners only when
  PostgreSQL bound owners, and then reports what the job's would.
- `delete_thread` is its owner's; a thread never stored is a no-op that records
  no owner; one stored before owners and never claimed is maintenance, deleted
  through `inner`.
- Maintenance does not check owners: `thread_ids`, `prune`, migration, the jobs
  and the CLI use the plain saver (`Engine` keeps it for `AgentMemoryJobs`).
- A saver reads a thread's owner once per run (`MEMORY_RUN`, set by
  `memory_config`), and every run asks the store again: a thread deleted and
  claimed again through another process is never served from what a run
  verified before. A config naming no run reads the store each time.

Consequences:

- A client-chosen thread id selects only the caller's own thread, or a fresh
  one: no path reads another principal's memory, and reading never takes a
  thread from the conversation it belongs to.
- After the upgrade, memory that is not a conversation older than owners (old
  gateway chats, core API threads, the `"1"`/`"0"` defaults, a Nexus remote
  `abi` provider's engine) is out of reach: those threads start fresh. A
  conversation created before the upgrade under a shared id (a client-chosen
  `"1"`) adopts what was stored there, as it already shared it then.
- A graph run on agent memory without `memory_config` relies on the call
  context, which LangGraph does not carry into every write: such a write is
  refused, never attributed to someone else. Use `memory_config(thread_id)`.
- An explicit `memory=` (a test's `MemorySaver`) is used as given, unbound.
- Without NATS, an agent built while `POSTGRES_URL` was unreachable keeps its
  in-memory memory (bound to owners, nothing for nobody) until the process
  restarts, even once adoption reaches PostgreSQL again: its turns run, without
  their older memory.
- Tests: `OwnerBoundSaver_test.py` (engine documents and in-memory),
  `thread_owner_stores_test.py` (the port's contract; PostgreSQL with
  `DOCUMENT_TEST_POSTGRES_DSN`), `Agent_fallback_memory_test.py` (fallbacks,
  adoption on `POSTGRES_URL`, 403 and stream message), `CheckpointMigration_test.py`
  and `AgentMemoryJobs_test.py` (owners carried), `Agent_thread_test.py`;
  `tests/callers.py` (`acting_for`) runs a test as a user.

## Request Context (`context.py`)

Request-scoped `ContextVar`s used to tag emitted events:

```python
agent_user_id: ContextVar[str | None]       # set by auth middleware
agent_chat_id: ContextVar[str | None]       # falls back to AgentSharedState.thread_id
agent_container: ContextVar[str | None]     # the container of the call (its name)
```

Propagate across async tasks / raw threads with `contextvars.copy_context()`.

`agent_user_id` and `agent_container` are views of the call's `CallContext`
(`engine/call_context.py`, through the event service's `event_actor_user_id` and
`event_actor_container`): there is no second source of identity. The context
decides what an agent run may do, because every kernel service the agent's tools
call authorizes the call's principal (`services/iam/AGENTS.md`, "Enforcing in a
domain service"). So:

- A run carries the context of the user who is chatting to its tools, and a
  platform tool acts for that user, not for the process that built the agent.
  An agent built once at boot as the engine is still checked for each user that
  chats: model use (`model_registry:Chat`) is checked per invocation, in the
  invoking call's context.
- A raw `Thread`, a worker pool or a background warmup starts with an empty
  context, which IAM denies as anonymous. Start it with
  `contextvars.copy_context().run` (as `Agent`, `OpencodeAgent` and
  `IntentMapper` do), or the work is denied. The intent-index warmup embeds as
  whoever started it (`beta/IntentMapper_context_test.py`).
- Jobs hosted for the engine (`AgentMemoryJobs`) run as the engine.

## Tests

```bash
uv run pytest libs/naas-abi-core/naas_abi_core/services/agent/Agent_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/agent/Agent_routing_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/agent/Agent_events_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/agent/Agent_hooks_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/agent/IntentAgent_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/agent/OpencodeAgent_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/agent/OpencodeSessionService_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/agent/AgentMemory_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/agent/test_agent_memory.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/agent/DocumentCheckpointSaver_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/agent/OwnerBoundSaver_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/agent/thread_owner_stores_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/agent/Agent_fallback_memory_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/agent/Agent_thread_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/agent/Agent_document_memory_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/agent/CheckpointMigration_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/agent/AgentMemoryJobs_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/agent/confirmation_test.py
```

`tests/checkpoint_saver__generic_test.py` is the saver contract, held to LangGraph's
`InMemorySaver`; `DocumentCheckpointSaver_test.py` runs it for the engine saver
(sync and async API) and the SDK saver on one document backend.
`Agent_document_memory_test.py` runs agent scenarios against today's shared saver
and the document saver across restarts; their transcripts must match.
`DocumentCheckpointSaver_test.py` also asserts flat bytes per turn over a 30-turn
chat and a 20 MB value under a capped transport; `tests/legacy_checkpoints.py`
writes schema 1 documents for the fallback and migration tests.

Integration tests (require infra):

- `OpencodeAgent_integration_test.py` — running OpenCode IDE server.
- `test_postgres_integration.py` — running PostgreSQL.
- `CheckpointMigration_test.py` / `AgentMemoryJobs_test.py` copy from LangGraph's
  PostgreSQL tables in a throwaway schema when `DOCUMENT_TEST_POSTGRES_DSN` is
  set (`tests/langgraph_postgres.py`); they skip otherwise.

## Adding a new agent type

1. Subclass `Agent` (or `IntentAgent`) and override `build_graph` only if you need a custom topology.
2. Register intents in `intents/default_intents.py` (or a domain-local module) if you want the router to dispatch to it.
3. Emit events via the dataclasses in `ontologies/modules/AgentEventOntology.py` — never invent ad-hoc event types.
4. Mirror the test pattern: `MyAgent_test.py` next to the implementation.


## Remote hosting

RemoteAgentAdapter wraps an existing Agent/IntentAgent as an async SDK host
handler without importing the SDK. It duplicates per invocation with an isolated
thread ID and preserves SSE events. Cancellation must wait for the synchronous
worker to stop before the host releases its conversation claim. Cover both
invocation and cancellation in RemoteAgentAdapter_test.py; the full network
regression is examples/standalone_module/agent_integration_test.py.
