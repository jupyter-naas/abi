# Marketplace — AGENTS.md

> Scope: `libs/naas-abi-marketplace/`. Canonical reference for agents working anywhere in the marketplace. Read this **before** opening any subdirectory.

## What this package is

`naas-abi-marketplace` is a registry of **pluggable modules** that extend the core `naas-abi-core` framework with concrete LLMs, third-party integrations, and domain expertise. Every module is independently installable as an optional extra (e.g. `pip install naas-abi-marketplace[ai-anthropic]`) and discovered at runtime by core's module loader.

A module is anything that subclasses `BaseModule` (from `naas_abi_core.module.Module`) and exposes:

- A `dependencies: ModuleDependencies` declaration (other modules + core services it needs).
- A `class Configuration(ModuleConfiguration)` with typed config fields (validated at load).
- An `on_load()` hook (or relies on `BaseModule.on_load()` auto-discovery).

If you're adding to the marketplace, you're almost always adding **one more module** under one of the four top-level categories below.

## Top-level layout

```
naas_abi_marketplace/
├── ai/                # AI provider modules (Claude, ChatGPT, Gemini, …)
├── applications/      # In-engine app integrations (git, bodo, naas, x); the others are remote modules
├── domains/           # Organizational capability, in 9 subsystems of the staff system (S1–S9)
└── __demo__/          # Reference implementations + sample apps
```

`ai/` and `applications/` are flat lists. `domains/` is bucketed — see below.

Every category follows the **same module shape** — once you understand one, you understand them all.

## The Module Shape (canonical)

Every module under `ai/<name>/`, `applications/<name>/`, `domains/<bucket>/<component>/<name>/` looks roughly like:

```
<name>/
├── __init__.py        # ABIModule(BaseModule) — dependencies + Configuration
├── agents/            # <Name>Agent.py + <Name>Agent_test.py
├── models/            # (AI modules) one file per concrete LLM
├── integrations/      # (application modules) third-party API wrappers
├── workflows/         # multi-step automations
├── pipelines/         # (some domains) data pipelines
├── ontologies/        # RDF/OWL/TTL schemas the module reasons over
└── on_load_test.py    # optional smoke test for ABIModule.on_load()
```

Not every subdirectory is required — pick the ones that fit. **All files keep `PascalCase.py` naming for production code** and `*_test.py` for tests (run with `uv run pytest`).

## Categories

Each category has its own quick index — read these for a full per-module list:

- [`ai/AGENTS.md`](naas_abi_marketplace/ai/AGENTS.md) — LLM providers (11 modules, 42 models)
- [`applications/AGENTS.md`](naas_abi_marketplace/applications/AGENTS.md) — the in-engine application modules (4); the others are remote modules in `libs/naas-abi-marketplace-modules`
- [`domains/AGENTS.md`](naas_abi_marketplace/domains/AGENTS.md) — organizational capability, 9 subsystems of the staff system (25 modules).
  See also [`domains/README.md`](naas_abi_marketplace/domains/README.md) for the framework and
  [`domains/AGENT.md`](naas_abi_marketplace/domains/AGENT.md) for how to file a new module.

### `ai/` — LLM provider modules

11 providers: `bedrock`, `chatgpt`, `claude`, `deepseek`, `gemini`, `gemma`, `grok`, `llama`, `mistral`, `perplexity`, `qwen`. See [`ai/AGENTS.md`](naas_abi_marketplace/ai/AGENTS.md) for the per-provider table.

Each contains:

- `__init__.py` — `ABIModule` declaring `services=[ObjectStorageService, ModelRegistryService]` and a `Configuration` with the provider's API key.
- `models/<model_id>.py` — one file per concrete model that exposes `CANONICAL_ID`, `MODEL_ID`, `PROVIDER`, and a `model: ChatModel` instance. Auto-registered in the `ModelRegistryService` by `BaseModule.on_load()`.
- `agents/<Name>Agent.py` — top-level conversational agent bound to the provider's default model.
- `ontologies/` — provider/model RDF schemas.

**To add a new model**: drop a new file under `models/` exposing `CANONICAL_ID` + a `model` instance — no further wiring needed.

### `applications/` — third-party integrations

`git`, `bodo`, `naas` (ontology YAML publishing) and `x` run in-engine. Every other application is a remote module in [`libs/naas-abi-marketplace-modules`](../naas-abi-marketplace-modules/README.md) (jupyter-naas/abi#1423). Index in [`applications/AGENTS.md`](naas_abi_marketplace/applications/AGENTS.md).

Each contains:

- `__init__.py` — `ABIModule` listing required modules (usually an `ai/<provider>` for the agent's LLM) and config (API keys, tokens, datastore path).
- `integrations/<Name>Integration.py` — typed Python wrapper over the third-party API (REST / GraphQL / SDK).
- `agents/<Name>Agent.py` — an `IntentAgent` that exposes the integration's capabilities as tools.
- `ontologies/` — RDF representation of the third-party domain.

**To add a new application**: scaffold the directory with `__init__.py` + `integrations/` + `agents/`, model dependencies in `ModuleDependencies.modules`, declare config fields. Wire intents in the agent.

### `domains/` — organizational capability, in 9 subsystems of the staff system

25 modules organized by the **continental staff system** (S1–S9) rather than by job title, so the
structure maps onto any organization — government, university, non-profit or commercial:

| Subsystem | Covers | Modules |
|---|---|:--:|
| `personnel/` | HR, staffing, records | 1 |
| `intelligence/` | Research, OSINT, situational awareness | 5 |
| `operations/` | Revenue, delivery, support — the current mission | 7 |
| `logistics/` | Procurement, supply, facilities — *reserved* | 0 |
| `plans/` | Strategy, roadmaps, campaign design | 2 |
| `signals/` | Engineering, IT, data & knowledge infrastructure | 5 |
| `training/` | Onboarding, enablement — *reserved* | 0 |
| `finance/` | Accounting, treasury, control | 4 |
| `external/` | Community, brand, partnerships | 2 |

Modules are filed as `domains/<bucket>/<component>/<module>/`, where `<component>` is the
module's **primary component** (`agents/`, `apps/`, `pipelines/`, `ontologies/`, …). Full index in
[`domains/AGENTS.md`](naas_abi_marketplace/domains/AGENTS.md); the framework and per-module
rationale in [`domains/README.md`](naas_abi_marketplace/domains/README.md).

Each module contains:

- `__init__.py` — `ABIModule` listing the LLM module it uses (usually `ai.chatgpt` or a specific provider).
- `agents/<RoleName>Agent.py` — an `IntentAgent` with role-specific `SYSTEM_PROMPT`, default `MODEL`, exposed `NAME` / `SLUG` / `DESCRIPTION` / `AVATAR_URL`.
- `workflows/` — role-specific automations (e.g. `CodeReviewWorkflow`, `ArchitectureDesignWorkflow`).
- `pipelines/` — (when present) reusable data pipelines.
- `ontologies/` — domain vocabulary (e.g. `ProgrammingLanguages.ttl`, `DesignPatterns.ttl`).
- `models/` — (when present) pinned model overrides for this domain.

**To add a new domain module**: read [`domains/AGENT.md`](naas_abi_marketplace/domains/AGENT.md) — it covers picking the bucket (*what organizational function does this serve?*) and the component folder (*what is this module primarily?*). Then create the dir with `__init__.py` declaring the LLM dependency, and add the agent + workflows + ontology TTL. The role-naming convention is **kebab-case directory** (`software-engineer`), **PascalCase agent file** (`SoftwareEngineerAgent.py`), and `SLUG = "software-engineer"` inside the agent.

Note: every bucket and every filed module carries an `__init__.py` declaring an `ABIModule`. `personnel/` is the one bucket with no filed module — its `PersonnelAgent.py` sits directly in `personnel/agents/`.

### `__demo__/`

- `__demo__/` — reference implementations: `agents/MultiModelAgent.py`, `workflows/ExecutePythonCodeWorkflow.py`, `apps/` (Streamlit + dashboard / kanban / calendar / network visualization demos), `orchestration/` (Dagster definitions). Use these as the canonical "how it's done" examples when scaffolding.

`alpha/` no longer exists — its two modules were promoted into the domains: `wsr` is the loadable module `domains/intelligence/modules/wsr/`, `financial_cockpit` an app at `domains/finance/apps/financial_cockpit/`.

## Agent file conventions

Every `<Name>Agent.py` exposes a stable surface that downstream code (registries, UIs, the marketplace catalog) relies on:

```python
NAME         = "..."                              # human-readable
SLUG         = "..."                              # kebab-case routing id (domains)
TYPE         = "domain-expert" | "ai-provider" | "application"
DESCRIPTION  = "..."                              # one-line catalog blurb
AVATAR_URL   = "https://..."                      # public asset
MODEL        = "claude-sonnet-4.5" | ...          # canonical model id (resolved via ModelRegistryService)
SYSTEM_PROMPT = """..."""                         # role prompt
INTENTS      = [Intent(...), ...]                 # IntentAgent routing

def create_agent(
    shared_state: AgentSharedState | None = None,
    configuration: AgentConfiguration | None = None,
) -> IntentAgent:
    ...
```

Tests live next to the agent as `<Name>Agent_test.py` and exercise `create_agent().invoke(prompt)`.

## Module loading & configuration

Modules are enabled in `config.yaml` / `config.local.yaml` at the repo root:

```yaml
modules:
  - module: naas_abi_marketplace.ai.anthropic
    enabled: true
    config:
      anthropic_api_key: "{{ secret.ANTHROPIC_API_KEY }}"

  - module: naas_abi_marketplace.applications.git
    enabled: true

  - module: naas_abi_marketplace.domains.operations
    enabled: true
    config:
      datastore_path: "operations"
```

The `{{ secret.X }}` syntax is resolved by the `secret` service (see [services/secret/AGENTS.md](../naas-abi-core/naas_abi_core/services/secret/AGENTS.md)). `dependencies.modules` are auto-loaded; you don't need to list a module's deps in `config.yaml`.

## Module scopes: who may use what a module exposes

Each agent, app, workflow and pipeline of a module is a **module scope**, granted per
workspace one item at a time: `module:<type>/<module>/<name>`, where `<module>` is the
module's configured key (`naas_abi_marketplace.applications.github`), `<name>` the
agent's `NAME`, the app's folder, or the workflow's name (`workflow.<slug>`,
`pipeline.<slug>` for a `Workflow` or `Pipeline` class). No built-in role holds a
module scope, owners included: in Nexus, the access-level policies grant them. "Viewer
access" holds `module:OpenApp`; "Member access" holds `module:UseAgent` and
`module:OpenApp`; only "Workspace admin access" holds `module:RunWorkflow` and
`module:RunPipeline` (every agent, app, workflow and pipeline). So viewers open the apps
but use no agent, and members use the agents but start no workflow or pipeline. For a
narrower or wider grant, attach a policy, for example `module:UseAgent` on
`${scope}/module:agent/naas_abi_marketplace.applications.github/GitHub` at the workspace
(Nexus [`services/iam/AGENTS.md`](../naas-abi/naas_abi/apps/nexus/apps/api/app/services/iam/AGENTS.md),
levels table). Nexus checks it in chat, `/v1`, the agent pickers, the Apps
page, app links and workspace workflows; an agent's sub-agents and its tools from a
module's workflows and pipelines are bounded by the user's scopes too. A module has
nothing to declare for these, but renaming its key, an agent's `NAME` or a workflow
class changes the scope that grants it. Reference: core
[`services/iam/AGENTS.md`](../naas-abi-core/naas_abi_core/services/iam/AGENTS.md),
"Module scopes".

A module may also **declare actions of its own**, for what its tools and apps do (export
a report, approve a payment): `iam_catalog.yaml` beside its `__init__.py`, under its own
service name, the module key with `_` for every other character
(`naas_abi_marketplace.applications.github` is `naas_abi_marketplace_applications_github`;
leave `service` out and it is filled in). The engine registers it when the module loads;
a catalog naming a kernel service, `nexus`, `module` or another module's is refused.

```yaml
# naas_abi_marketplace/applications/acme/iam_catalog.yaml
version: 1
resource_types:
  - {name: report, id: path, description: "A report of the module."}
actions:
  - {name: ExportReport, level: read, resource_types: [report], description: "Export one."}
```

```python
# In the module's code, for the user the call is made for (raises PermissionDeniedError):
ABIModule.get_instance().require_action("ExportReport", "report", ["q3"])
```

The resource is placed in the workspace of the call (`abi:<org>:<ws>:<service>:report/q3`):
a user needs `<service>:ExportReport` on `${scope}/<service>:report/*` there.

## Decision: agents act only within what they are given

An agent's tools run in the engine for whoever may use the agent. Two things are not
theirs to lend: the engine host, and a credential the module configures once for the
deployment.

Decision:

- **No agent runs code or commands on the engine host.** Code runs in the caller's
  coding workspace, through the default workspace tools (`write_file`, `run_terminal`),
  which act only on the workspace bound to the request (Bodo). An agent whose tools
  act on the engine's own working directory (the git module's `GitAgent` and
  `PullRequestDescriptionAgent`) names a module flag in `enabled_by`
  (`single_user_development`): it is a module agent, and carries those tools, only
  when the module's configuration sets it, on a developer's machine. `__demo__`
  workflows are references no module agent carries.
- **An integration agent on a deployment credential reads; it writes only through the
  tools its configuration names, and only where it is configured to.** GitHub: the
  read tools (`READ_TOOLS`) plus `agent_write_tools`, every request inside
  `repositories` when set, path segments checked; Support: every call pinned to
  `default_repository`; SendGrid: `sendgrid_allowed_senders` only; Postgres: one
  statement in a read-only transaction unless `postgres_read_only: false`, with secret
  names of its own.
- **No agent tool deletes what it cannot restore or reveals a secret value**:
  repository deletes, Actions secret writes, Naas secret values, storage
  credentials, workspace deletes and membership changes are integration methods only.
- **What an agent saves goes to the caller's own storage** (`users/<user>/...`,
  written as the caller), never into the installed package, whose files a module
  loads at boot.

Consequences:

- A new agent tool that writes outside the caller's workspace, or with a shared
  credential, is opt-in through the module's configuration.
- Per-user credentials (OAuth on behalf of the user) are the way to give an
  integration agent more than this; until a module has them, its write tools stay off
  by default.

## Discovery cheat sheet

| I want to … | Look here |
|---|---|
| Find available LLMs / providers | `naas_abi_marketplace/ai/<provider>/models/` |
| See which third-party apps are wrapped | `naas_abi_marketplace/applications/` |
| Find a role-specific agent | `naas_abi_marketplace/domains/<bucket>/agents/<role>/agents/` |
| Work out which bucket something belongs in | [`domains/AGENT.md`](naas_abi_marketplace/domains/AGENT.md) |
| Browse reusable workflows | `*/workflows/`, especially `__demo__/workflows/` and per-domain |
| Find a working scaffold to copy | `__demo__/agents/MultiModelAgent.py`, `__demo__/workflows/ExecutePythonCodeWorkflow.py` |
| Understand a module's config schema | Its `__init__.py` → `class Configuration` |
| Find a module's tests | `*_test.py` next to the file under test; `on_load_test.py` for module-load smoke tests |
| Install only what I need | `pip install naas-abi-marketplace[<group>-<name>]` — see `README.md` for extras list |

## Test commands

```bash
# Whole package
uv run pytest libs/naas-abi-marketplace

# One module
uv run pytest libs/naas-abi-marketplace/naas_abi_marketplace/ai/anthropic
uv run pytest libs/naas-abi-marketplace/naas_abi_marketplace/domains/signals/agents/software-engineer

# A single agent test
uv run pytest libs/naas-abi-marketplace/naas_abi_marketplace/applications/git/agents/GitAgent_test.py -v
```

## Adding a new module (checklist)

1. Pick the category: `ai/`, `applications/`, or `domains/`.
   For `domains/`, also pick the staff bucket and component folder — see [`domains/AGENT.md`](naas_abi_marketplace/domains/AGENT.md).
2. Create `<name>/__init__.py` with an `ABIModule(BaseModule)`:
   - `dependencies` — list the modules and core services it needs.
   - `Configuration` — typed config fields; include a docstring config example for operators.
   - Override `on_load()` only if `BaseModule.on_load()` auto-discovery doesn't fit.
3. Add the appropriate sub-folders (`agents/`, `models/`, `integrations/`, `workflows/`, `ontologies/`) — only what you need.
4. Implement the agent with the conventional constants (`NAME`, `DESCRIPTION`, `SYSTEM_PROMPT`, `MODEL`, `create_agent`).
5. Write at least:
   - `<Name>Agent_test.py` — exercises `create_agent().invoke(...)`.
   - `on_load_test.py` — verifies `ABIModule().on_load()` works with a minimal config.
6. Register the module in `config.yaml` for stack-level enablement, and add a `pyproject.toml` optional-extra group if it pulls heavy dependencies.
7. Update `README.md` if the module is user-facing.

## See also

- Per-service docs (ports, adapters, factories): [`libs/naas-abi-core/naas_abi_core/services/*/AGENTS.md`](../naas-abi-core/naas_abi_core/services/)
- Root agent guidance: [`AGENTS.md`](../../AGENTS.md)
