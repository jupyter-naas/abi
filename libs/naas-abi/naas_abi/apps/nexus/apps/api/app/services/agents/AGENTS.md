# Agents domain - AGENTS.md

## Purpose

A workspace's agents (`agent_configs`): the modules' agents, engine and remote, reconciled into
rows (`_reconcile_workspace_agents`), and the agents the workspace builds itself (a model and a
prompt). Who may use a module's agent is its module scope (`scopes.py`, `module:UseAgent`); one
the workspace built is `nexus:UseAgent` and the roles. The rows hold each agent's configuration
(name, prompt, model, the workspace default), never an on/off state.

## Files

| File | Role |
|---|---|
| `port.py`, `service.py` | `AgentService` over the agent rows |
| `adapters/primary/agents__primary_adapter__FastAPI.py` | The class registry, the reconciliation and the routes (`GET /`, `POST /sync`, CRUD) |
| `scopes.py` | `agent_scope`, `class_scope`, `scope_resolver`; the workflows an agent may run as tools |
| `remote/` | Remote modules' agents from discovery |

## Rules

- **IAM alone decides the roster.** The listing (`GET /`, `POST /sync`, `GET /{id}`) is exactly the agents the
  caller may use: a module's agent by its module scope, the platform admin included (no role holds one by itself), an
  office agent also by its feature (`core/agent_feature_access`); an agent the workspace built is always listed (its
  use is `nexus:UseAgent`, checked by chat). A workspace that should not offer an agent denies it in a policy.
- **A view never reconciles the roster.** `GET /` and `POST /sync` list and nothing else in a view of another person
  (`viewing()` makes `may_sync` false: no seed, no deleted stale row, no backfill). `POST /sync` is on the reads sent by
  POST a view allows (`../view_as/reads_by_post.py`).
- **No on/off switch.** `agent_configs.enabled` and `enabled_override` are read and written by nothing here (the
  upgrade reads them once and drops them): `enabled` is no field of the record nor of `PATCH /{id}`, a sync aligns no
  row to the `agents:` seed (its `default_agent` still marks the default), and the pickers
  (`pick_workspace_chat_agent_id`, `pick_workspace_*_agent_id`) pick among the agents the caller may use. Chat
  (`authorize_agent_use`), `/v1` and the in-process turn (`bind_usable_agents`, `caller_usable_class_names`) ask IAM
  alone.
- **No roster, no agent.** The in-process turn (`provider_runtime._turn_copy`) runs an agent only when its route
  bound the agents the caller may use (`agent_workspace_enabled_class_names`); unset, it runs none (fails closed).
- **A `model_id` is a name.** `POST /` and `PATCH /{id}` refuse one that is not letters, digits and `. _ : @ + / -`
  with no empty, `.` or `..` part (`model_id_refusal`, 422): it names a model or an agent on a workspace's ABI
  server, and chat places it in that server's URL as one encoded path segment, with the server's token in a header.
- **Writing an agent is the admins'.** `CreateAgent`, `UpdateAgent` and `DeleteAgent` are admin level (catalog 26),
  still behind the `agents` feature: a workspace agent's prompt is the system prompt of everyone who chats with it,
  admins included, so a member who holds the feature lists and reads agents but writes none (audit #904, C1; the
  decision is in `../skills/AGENTS.md`). The settings pages show members a read-only view, and the chat
  sidebar offers "Set as default" (`is_default`, an `UpdateAgent`) to admins only. A workspace agent whose prompt a
  member edited before this change keeps it, and the web still sends it as the system prompt to whoever picks the
  agent (custom cloud agents run without tools; class-backed in-process agents ignore it): an admin should review
  the prompts of the workspace's own agents once.
- **A remote agent is listed while its module is READY** (`served_agents`, from discovery; all rows when discovery
  cannot be read). Its row is kept while the module is away, never deleted.
- **A listing reads discovery from its snapshot and locks only to reconcile.** `served_agents` and the presentation
  of remote rows share one snapshot per API process (`_remote_presentation`), read again when older than
  `REMOTE_PRESENTATION_SECONDS` (one read in flight per event loop) and by every reconcile. A plain `GET /` takes no
  lock; a reconcile (`POST /sync` by a writer, or the seeding of an empty roster) takes the workspace's lock and reads
  the roster again under it before writing.
- **A remote agent runs in its own workspace.** The run is placed in its agent row's workspace, the one
  `authorize_agent_use` cleared it in (`ResolvedProvider.run_workspace_id`), never the workspace a request names: a
  turn with only a conversation id, or naming another workspace, changes nothing.
  `RemoteAgentDirectory.stream(..., workspace_id=)` submits under it (`SubmitRequest.context.workspace_id`), and the
  module's host runs the handler for the user there: an action the module declares is decided in that workspace
  (`require_action`).

## Tests

```bash
uv run --frozen pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/agents -q --no-cov
```

`adapters/primary/agents__primary_adapter__FastAPI_iam_test.py`: who lists, changes and reads agents, the roster
exactly what IAM allows (a Deny removes an agent), no role listing a module agent without a policy, remote agents
listed while served; chat's refusal is in `chat/.../chat__primary_adapter__FastAPI_test.py`.
`adapters/primary/agents__primary_adapter__FastAPI_list_cache_test.py`: the discovery snapshot (one read within the
TTL, read again when stale, every row when unreadable) and the workspace lock (plain reads concurrent, reconciles
serialized, an empty roster seeded once).
