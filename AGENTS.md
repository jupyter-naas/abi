# AGENTS.md

Guidance for coding agents in `/Users/XXXX/abi`.

## Repo Overview

- Python monorepo managed with `uv`.
- Main packages: `libs/naas-abi-core`, `libs/naas-abi`, `libs/naas-abi-cli`, `libs/naas-abi-marketplace`.
- Core-free packages (SDK modules over NATS, never importing `naas_abi_core`): `libs/naas-abi-sdk`, `libs/naas-abi-proto`, and `libs/naas-abi-idp`, the built-in OIDC identity provider ([AGENTS.md](libs/naas-abi-idp/AGENTS.md)).
- Root project links local packages via editable `tool.uv.sources` in `pyproject.toml`.
- Python target is `>=3.10,<4`.
- Frontend: Next.js app at `libs/naas-abi/naas_abi/apps/nexus/apps/web` (requires `pnpm`). It speaks eleven languages, of which a pull request writes two, English and French (the others show the English until translated): every label a person reads comes from `apps/web/messages/en.json` and `fr.json` (next-intl), never a literal in the code, and a test fails the pull request otherwise. Before building a page, read "Decision: every label comes from the catalog (#2138)" in `libs/naas-abi/naas_abi/apps/nexus/AGENTS.md` and the checklist in `apps/web/src/i18n/README.md`.

## Navigating the Codebase (read this first)

**Before working in any service or domain, read the nearest `AGENTS.md`.** Each one is the canonical reference for that scope — port interface, public API, adapters, factory, test commands, and how to add a new adapter. They are kept up to date in-tree and supersede any external documentation.

Discovery rule:

1. Find the closest `AGENTS.md` walking up from your working file.
2. If none exists for the scope you're modifying, create one following the structure of the service files below.

Workflows, pipelines and jobs (`@job`, durable `@workflow`, `Workflow` / `Pipeline` classes in engine and remote modules, and the `workflow.<slug>` / `pipeline.<slug>` bridge) are documented in [`libs/naas-abi-sdk/README.md`](libs/naas-abi-sdk/README.md) (Jobs › Workflows; Workflows, pipelines and integrations) and [`libs/naas-abi-core/naas_abi_core/module/AGENTS.md`](libs/naas-abi-core/naas_abi_core/module/AGENTS.md) (Jobs, Workflows, Workflow/Pipeline bridge).

## Service Map

Core services live under `libs/naas-abi-core/naas_abi_core/services/`. Each has its own `AGENTS.md`:

| Service | What it does | AGENTS.md |
|---|---|---|
| `activity_log` | Per-actor activity event log (fail-open recording) | [services/activity_log/AGENTS.md](libs/naas-abi-core/naas_abi_core/services/activity_log/AGENTS.md) |
| `agent_session` | ABI's one agent system: ACP agents in sessions with typed, numbered events, long turns, permissions and questions (off unless configured) | [services/agent_session/AGENTS.md](libs/naas-abi-core/naas_abi_core/services/agent_session/AGENTS.md) |
| `agent` | LLM ↔ tools/sub-agents orchestration, memory, SSE streaming | [services/agent/AGENTS.md](libs/naas-abi-core/naas_abi_core/services/agent/AGENTS.md) |
| `bus` | Pub/sub + durable work-queue message broker | [services/bus/AGENTS.md](libs/naas-abi-core/naas_abi_core/services/bus/AGENTS.md) |
| `cache` | Multi-tier (hot/cold) cache with decorator API | [services/cache/AGENTS.md](libs/naas-abi-core/naas_abi_core/services/cache/AGENTS.md) |
| `discovery` | Module registry over NATS: leases, readiness, and the caller checks for remote agents, models, apps and jobs | [services/discovery/AGENTS.md](libs/naas-abi-core/naas_abi_core/services/discovery/AGENTS.md) |
| `document` | Portable mutable documents, scoped to modules (SQLite / PostgreSQL) | [services/document/AGENTS.md](libs/naas-abi-core/naas_abi_core/services/document/AGENTS.md) |
| `email` | Transactional email sending (SMTP / SES / FS) | [services/email/AGENTS.md](libs/naas-abi-core/naas_abi_core/services/email/AGENTS.md) |
| `event` | Durable typed event log + live pub/sub | [services/event/AGENTS.md](libs/naas-abi-core/naas_abi_core/services/event/AGENTS.md) |
| `iam` | Principals, AWS-style policies, roles and the deny-by-default authorizer every service asks (SQLite / PostgreSQL) | [services/iam/AGENTS.md](libs/naas-abi-core/naas_abi_core/services/iam/AGENTS.md) |
| `identity` | The OIDC providers the engine trusts: ID tokens verified against each issuer's discovery and JWKS, `(issuer, sub)` resolved to IAM users, the provider side of a relying party's PKCE sign-in | [services/identity/AGENTS.md](libs/naas-abi-core/naas_abi_core/services/identity/AGENTS.md) |
| `keyvalue` | Bytes-in/out KV store with TTL + atomic CAS/CAD | [services/keyvalue/AGENTS.md](libs/naas-abi-core/naas_abi_core/services/keyvalue/AGENTS.md) |
| `model_registry` | Canonical-ID catalog of chat/embedding models | [services/model_registry/AGENTS.md](libs/naas-abi-core/naas_abi_core/services/model_registry/AGENTS.md) |
| `object_storage` | S3-style blob storage (FS / S3 / Naas) | [services/object_storage/AGENTS.md](libs/naas-abi-core/naas_abi_core/services/object_storage/AGENTS.md) |
| `ontology` | LLM-powered NER against an RDF/OWL ontology | [services/ontology/AGENTS.md](libs/naas-abi-core/naas_abi_core/services/ontology/AGENTS.md) |
| `secret` | Layered secret store (dotenv / Naas / base64) | [services/secret/AGENTS.md](libs/naas-abi-core/naas_abi_core/services/secret/AGENTS.md) |
| `triple_store` | RDF/SPARQL named-graph store + view subscriptions | [services/triple_store/AGENTS.md](libs/naas-abi-core/naas_abi_core/services/triple_store/AGENTS.md) |
| `triple_store_snapshot` | Snapshots of every named graph to object storage (gzip N-Quads + manifest), restore, retention, scheduled job | [services/triple_store_snapshot/AGENTS.md](libs/naas-abi-core/naas_abi_core/services/triple_store_snapshot/AGENTS.md) |
| `vector_store` | Vector DB facade (Qdrant / SQLite-vec) | [services/vector_store/AGENTS.md](libs/naas-abi-core/naas_abi_core/services/vector_store/AGENTS.md) |

Every service AGENTS.md follows the same structure: **Purpose → Files → Port → Service API → Adapters → Factory → Tests → Adding a new adapter** — so once you've read one, you know how to navigate them all.

## Built-in identity provider

`libs/naas-abi-idp` is an SDK module, not a core service: the default OIDC provider of `abi dev up` and small installs (email-code sign-in, authorization code + PKCE, refresh tokens, JWKS, client credentials, an admin app for provisioning). It runs as `module/<project>/idp`, its data and keys are sealed to that account, Nexus serves it at `/idp` and the engine reads it over NATS. It is how everyone signs in to Nexus: Nexus has no login of its own ([libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/oidc/AGENTS.md](libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/oidc/AGENTS.md): sign-in, sessions, credentials), and accounts of the old login are linked at their first sign-in (`abi user migrate`, `iam.link_user`). The IAM admin pages (policies, attachments, groups, service accounts and keys, module approvals, simulator, audit) are Nexus `services/iam_admin`: [libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/iam_admin/AGENTS.md](libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/iam_admin/AGENTS.md). Invitations (`services/identity` provisioning port, IAM pending grants, Nexus `services/invites`) create people there: see [libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/invites/AGENTS.md](libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/invites/AGENTS.md). Read [libs/naas-abi-idp/AGENTS.md](libs/naas-abi-idp/AGENTS.md) before touching it, [libs/naas-abi-core/naas_abi_core/services/identity/AGENTS.md](libs/naas-abi-core/naas_abi_core/services/identity/AGENTS.md) for the engine's side and for plugging in another provider.

## Marketplace Map

The marketplace (`libs/naas-abi-marketplace/`) is a registry of pluggable modules — LLM providers, third-party integrations, and domain expert agents — that extend core. Read its master guide before working in any subdirectory:

| Scope | What's there | AGENTS.md |
|---|---|---|
| Marketplace overview | Module shape, categories, config, discovery cheat sheet, how to add a module | [libs/naas-abi-marketplace/AGENTS.md](libs/naas-abi-marketplace/AGENTS.md) |
| AI provider modules | Claude, ChatGPT, Gemini, Grok, Mistral, Llama, Qwen, DeepSeek, Gemma, Perplexity, Bedrock | `libs/naas-abi-marketplace/naas_abi_marketplace/ai/` |
| Application integrations | GitHub, LinkedIn, Postgres, Notion, Salesforce, Slack, … (47 apps) | `libs/naas-abi-marketplace/naas_abi_marketplace/applications/` |
| Domain expert agents | Software Engineer, Accountant, DevOps, Data Engineer, … (24 roles) | `libs/naas-abi-marketplace/naas_abi_marketplace/domains/` |
| Reference scaffolds | Demo agents, workflows, Streamlit apps, and a legacy Dagster orchestration (projects without NATS only; NATS projects schedule with `@job` and `@workflow` triggers) | `libs/naas-abi-marketplace/naas_abi_marketplace/__demo__/` |

## Extra Rules Discovery

- Checked `.github/copilot-instructions.md`: not present.
- Additional instructions are defined in `~/.claude/CLAUDE.md`:
  - Use `gh` CLI for GitHub operations.
  - Follow Hexagonal Architecture.
  - Keep business logic technology-agnostic.
  - Organize as self-sufficient domains with ports/adapters/factories.
  - Prefer TDD (tests first).

## Setup Commands

Run from repository root unless noted.

### First-Time Setup (CRITICAL)

```bash
# 1. Python dependencies
uv sync --all-extras

# 2. Install missing Python deps (greenlet required for asyncpg)
uv pip install greenlet

# 3. Frontend dependencies
cd libs/naas-abi/naas_abi/apps/nexus/apps/web
pnpm install
cd ../../../../..

# 4. Configure for local development
# Edit .env and change Docker hostnames to localhost:
#   POSTGRES_HOST=localhost (not postgres)
#   QDRANT_HOST=localhost (not qdrant)
#   MINIO_HOST=localhost (not minio)
#   RABBITMQ_HOST=localhost (legacy RabbitMQ bus only)

# 5. NATS: the repo runs on it by default. `abi dev up` needs nats-server 2.14+
#    on PATH (https://github.com/nats-io/nats-server/releases); `abi stack start`
#    runs it in Docker. Both generate its secrets into .env.
```

Alternative bootstrap:

```bash
make deps
```

## Build Commands

```bash
# Python package build (hatchling)
uv build

# Build root Docker image
make build

# Build specific package project
uv build --project libs/naas-abi-core
```

Two repository images run the Nexus API: `.deploy/docker/images/Dockerfile`, which the root `docker-compose.yml` builds for `abi stack start` (the API as root), and `docker/images/Dockerfile.linux.x86_64`, which `make build` and the `Build ABI Container` workflow build and publish as `ghcr.io/jupyter-naas/abi/abi` (the API as `abi`). Both carry the headless Chromium of the Slides render check, which is blocking (without it, every Slides create and save answers 503), with the playwright `uv.lock` pins; the root image runs it as the user `chromium` through naas-abi's `slides-chromium`. Rebuild them when the lock moves playwright. See [docs/adr/20261223_nexus_slides_render_check.md](docs/adr/20261223_nexus_slides_render_check.md) (D3, D6) and `tests/unit/test_slides_chromium_image.py`. Both also carry LibreOffice, for the Files office previews and the Slides PPTX parity gate ([docs/adr/20261223_nexus_slides_exports.md](docs/adr/20261223_nexus_slides_exports.md)).

## Lint, Format, Type Check

```bash
# Main quality gates
make check
make check-core
make check-marketplace

# Formatting
make fmt

# Lint only, with the ruff of uv.lock like `make check` and CI (`uvx ruff` is the latest release)
uv run --frozen --only-group lint ruff check libs/naas-abi-core libs/naas-abi libs/naas-abi-cli

# Wheel and sdist size of every published package, against the 10 MiB budget
make check-package-size
```

Direct mypy examples:

```bash
cd libs/naas-abi-core && uv sync --all-extras && .venv/bin/mypy -p naas_abi_core --follow-untyped-imports
cd libs/naas-abi-cli && uv sync --all-extras && .venv/bin/mypy -p naas_abi_cli --follow-untyped-imports
```

## Test Commands

```bash
# Full test run
make test
# equivalent
uv run python -m pytest .

# Package-scoped runs
uv run pytest libs/naas-abi-core
uv run pytest libs/naas-abi
uv run pytest libs/naas-abi-cli
uv run pytest libs/naas-abi-marketplace

# CLI end to end: new project, modules, `abi dev up`, checks, `abi dev down`
# (no Docker, no model). See libs/naas-abi-cli/AGENTS.md.
scripts/cli_smoke.sh [nats|without-nats]
```

Single-test execution (important):

```bash
# single file
uv run pytest libs/naas-abi-core/naas_abi_core/apps/api/api_test.py -v

# single class
uv run pytest libs/naas-abi-core/naas_abi_core/services/keyvalue/adapters/secondary/PythonAdapter_test.py::TestPythonAdapter -v

# single test function
uv run pytest libs/naas-abi-core/naas_abi_core/services/keyvalue/adapters/secondary/PythonAdapter_test.py::TestPythonAdapter::test_set_get_exists_delete -v

# keyword filtering
uv run pytest libs/naas-abi-core -k "postgres or checkpointer" -v
```

Notes:

- `pytest.ini` enables strict markers/config and coverage output.
- Test naming in this repo uses both `*_test.py` and `test_*.py`; follow nearby files.
- Test **placement** follows the scope of what is under test. Both forms are intentional —
  do not consolidate them:
  - **Beside its source** for a test covering one file: `users.py` → `users_test.py`.
    It is found where the code is, and moves with it when the code moves.
  - **In the module's `tests/`** for a test with no single natural neighbour — module-wide
    behaviour, or something defined in `__init__.py`. `tests/` also holds shared
    `artifacts/` fixtures. Example: `naas_abi_apps/linkedin/tests/module_test.py`
    (in `libs/naas-abi-marketplace-modules`), which covers the module declared in its `__init__.py`.

## Architecture Guidelines

- Keep strict Ports-and-Adapters boundaries.
- Domain logic must not depend on concrete infrastructure details.
- Preserve self-contained domain structure: interfaces, domain, primary adapters, secondary adapters, factories, tests.
- Reuse/add generic adapter tests for new adapters when relevant.
- Do not bypass architecture with direct infra calls from domain code.
- **All secondary adapters MUST implement ALL abstract methods from their port interface**, even if returning `NotImplementedError` for unsupported operations.

## Common Issues & Fixes

### Missing Abstract Methods in Adapters

**Problem:** `TypeError: Can't instantiate abstract class X with abstract methods Y`  
**Solution:** Implement all abstract methods from the port interface. For unsupported features, raise `NotImplementedError` with a clear message.

Example:

```python
def unsupported_method(self, arg: str) -> None:
    raise NotImplementedError("Feature not supported by this adapter")
```

### Local Development Environment Configuration

**Problem:** Services can't connect when running outside Docker  
**Solution:** `.env` file must use `localhost` for host services, not Docker service names:

- ✅ `POSTGRES_HOST=localhost`
- ❌ `POSTGRES_HOST=postgres`

**Problem:** Missing Python dependencies (e.g., `greenlet`)  
**Solution:** `uv pip install greenlet` (required for SQLAlchemy asyncpg)

**Problem:** Frontend won't start (`next: command not found`)  
**Solution:** Run `pnpm install` in `libs/naas-abi/naas_abi/apps/nexus/apps/web`

### Local Access

After `abi stack start`, the web UI is at `http://localhost:3042`.

Nexus has no login of its own and no password: people sign in at an identity provider (`identity.providers`; the built-in one, `libs/naas-abi-idp`, is the default of `abi dev up`, `abi deploy local` and `abi new project`). The only seeded account is the platform administrator (`users:` in the configuration; this repository's configs read it from `NEXUS_USER_ADMIN_EMAIL` in `.env`, which `abi dev up` and `abi stack start` ask for once, and `abi new project --admin-email` writes a project's): the API makes it exist at the built-in provider when it starts, and its first sign-in links it to the account, which keeps the roles configured there. Enter the address on the login page; the provider emails a 8-digit code. In `abi dev` the mail is a file in `storage/email`, and the code is one command away:

```bash
abi dev code            # the newest sign-in code mailed to the administrator
abi dev code --email bob@example.com
```

Self-registration is off in Nexus (there is no signup route): add people by invitation (`abi user invite`, the Nexus invite UI) or through `users:` in the configuration. Whether the provider lets anyone register is the provider's setting (`ABI_IDP_SIGNUP`; `abi dev up` turns it on). Scripts use a personal API key (`abi_pk_`, made in Nexus under Account, API keys): `NEXUS_ACCESS_TOKEN=abi_pk_... abi workspace list`.

An older project upgrades with `abi user migrate` (dry run), then `abi user migrate --apply`: each account of the old password / magic-link login is made at the built-in provider with the same email; the person's first sign-in with the mailed code links it and keeps roles, groups and data. The API logs a reminder at start while accounts are not linked. `secret_key` no longer signs or encrypts anything: workspace secrets use `secrets_encryption_key` (generated as `NEXUS_SECRETS_KEY`; the API re-encrypts what is still under the old key at start).

### Deploying with Dokploy

`abi deploy dokploy --domain <domain> [--coding] [--wildcard-cert-resolver <name>]` renders `docker-compose.dokploy.yml`, `config.dokploy.yaml` and a gitignored `.env.dokploy` for a Dokploy server: Traefik labels instead of Caddy, no host ports, `abi` built from the project `Dockerfile`. In NATS mode, the Compose profile `machines` adds the `nats-ws` relay, which serves the broker's WebSocket listener to enrolled machines at `wss://<PUBLIC_API_HOST>/nats`; `nats` stays off `dokploy-network` (see the decision in `libs/naas-abi-cli/AGENTS.md`). Code: `libs/naas-abi-cli/naas_abi_cli/cli/deploy/dokploy.py`, template in `deploy/templates/dokploy/`, tests in `deploy/dokploy_test.py`. Guide: https://docs.naas.ai/user-guide/deploy/dokploy.

## Stack Management

The repo runs on NATS by default, like a project from `abi new project`: its
`config.yaml` (`abi dev up`) and `config.local.yaml` (`abi stack start`) have a
`nats:` block. Kernel services, the bus (JetStream), module jobs and remote
module discovery go through the broker. The broker's passwords
(`NATS_ENGINE_PASSWORD`, `NATS_AUTH_PASSWORD`, `NATS_SYSTEM_PASSWORD`) and the seed of its auth callout
(`NATS_AUTH_CALLOUT_SEED`) are generated into `.env` on first run (see
`.env.example`); modules log in with their own service key, not a shared password.

The RabbitMQ bus is legacy, to be removed in the next major. In
`docker-compose.yml` it sits behind the `legacy` profile, and nothing in the
default stack depends on it. The CLI and the compose files no longer run Dagster
(#1335): module jobs and workflows on NATS schedule work, and an engine without
NATS schedules nothing. What is left of it is the legacy `naas-abi-core[dagster]`
extra.

```bash
# Start the Docker stack on NATS (Postgres, Fuseki, Qdrant, Redis, MinIO, NATS,
# Jaeger with traces on disk for 7 days, UI on 127.0.0.1:16686, ...)
abi stack start

# Legacy: also RabbitMQ, the engine without NATS, its bus on RabbitMQ
# (writes .abi/stack/legacy.overlay.yaml for the abi container)
abi stack start --legacy

# Start only infrastructure (Postgres + Fuseki + NATS). The nats service needs
# its passwords in .env: run `abi stack start` once, or `make local-up`.
docker compose up -d postgres fuseki nats

# Check status
abi stack status

# View logs
abi stack logs          # All services
abi stack logs core     # Core API only
abi stack logs api      # Nexus API only
abi stack logs web      # Frontend only

# Stop services (the legacy profile's too)
abi stack stop
```

Without Docker, `abi dev up` runs the same engine on a native `nats-server`
(see "Hosted development environment instructions" below); `abi dev up
--without-nats` is the legacy in-process engine, where nothing schedules work.

`abi chat`, `make api` and tests that build an `Engine()` from the root config
are on NATS too: they need a broker at `127.0.0.1:4222`, the Docker stack's. To
load the engine in-process without one, point `ABI_CONFIG_OVERLAY` at a YAML
file holding `nats: null`.

### Configuration Adapters

Services can be configured to use different adapters in `config.yaml`:

**NATS (`nats:` block):** with it, the bus is JetStream on the broker and needs
no `bus:` block (an explicit one must be `nats_jetstream`); other engines and
remote modules reach the kernel services over NATS. Without it, the engine runs
in-process and uses the `bus:` adapter below.

**Bus Service** (without NATS):

- `python_queue` - SQLite-backed local queue (no external deps; the default)
- `rabbitmq` - RabbitMQ (legacy, to be removed in the next major; needs the
  `naas-abi-core[rabbitmq]` extra and the `legacy` compose profile)

**Triple Store:**

- `fs` - Filesystem-based (local dev, no server required)
- `fuseki` - Apache Jena Fuseki (requires Docker container)
- `oxigraph` - Oxigraph (requires separate service)

**Vector Store:**

- `qdrant` - Qdrant vector DB (requires Docker container)
- `python` - In-memory (local dev, non-persistent)

**Key-Value Store:**

- `redis` - Redis (requires Docker container)
- `python` - In-memory dictionary (local dev, non-persistent)

## Code Style Guidelines

### Imports

- Prefer absolute imports from package roots (`naas_abi_core...`, `naas_abi...`).
- Group imports: standard library, third-party, local package.
- Keep imports explicit and remove unused ones.

### Formatting

- Use `ruff format` as canonical formatter.
- Preserve local style in touched files.
- Keep diffs clean (trailing commas in multiline blocks where appropriate).

### Typing

- Add type hints to new/changed public APIs.
- Prefer modern built-in generics (`list[str]`, `dict[str, Any]`).
- Keep port interfaces strongly typed; adapters must conform to port signatures.

### Naming

- Match naming conventions of the directory you modify.
- In `naas_abi_core`, many production files use `PascalCase.py`; keep that style in-place.
- Test functions use `test_...`; test classes use `Test...`.

### Error Handling

- Raise specific exceptions at domain/service boundaries.
- Catch exceptions at adapter or API boundaries for translation/fallback.
- Log actionable errors with repository logger utilities.
- Do not silently swallow exceptions.

### Testing Discipline

- Prefer TDD for new behaviors.
- Update colocated tests whenever behavior changes.
- Keep tests deterministic; isolate integration requirements explicitly.

## Agent Operating Rules

- Use `gh` CLI for PRs/issues/comments/checks/releases.
- Keep changes scoped; avoid broad refactors unless requested.
- Preserve existing architecture patterns over stylistic rewrites.
- If unsure, follow nearest module conventions.
- When a change introduces or updates an architecture-level decision (boundaries, ownership, cross-cutting configuration, major tradeoffs), record it as an ADR in `docs/adr/YYYYMMDD_topic.md` (Status, Date, Context, Decision, Consequences) and point to it from the nearest `AGENTS.md`. Do not add other narrative docs under `docs/`.
- Product docs live at https://docs.naas.ai. Do not revive a docs site in this repository.

## Decision: PyPI size limit and package-size budget

PyPI caps a project at 10 GiB in total (`MAX_PROJECT_SIZE` in `pypi/warehouse`). `naas-abi` hit it on 2026-10-22: about 30 releases a month at ~45 MB each (wheel + sdist), of which ~20 MB per file was the images under `libs/naas-abi/naas_abi/apps/nexus/apps/api/public/`. Every upload since then was refused with `400 Project size too large`. PyPI has no deletion API, so the space was freed by hand, by deleting the large 1.x releases.

Decision:

- Every file (wheel and sdist) of every package the Release job publishes (`naas-abi-proto`, `naas-abi-sdk`, `naas-abi-idp`, `naas-abi-core`, `naas-abi-marketplace`, `naas-abi`, `naas-abi-cli`) stays under **10 MiB**.
- `make check-package-size` (`scripts/check_package_size.sh`) builds the seven packages, prints each file's size and fails, naming the file, when one is over budget. `PACKAGE_SIZE_BUDGET_MIB` overrides the budget. The `package-size` job in `.github/workflows/pull_request.yml` runs it on every pull request to `main`.
- The same run checks that each wheel holds the data files its code reads (`scripts/check_package_data.py`, folders listed in its `CHECKED`): a file left out of `[tool.setuptools.package-data]` passes every test in a checkout and breaks the package installed from PyPI.
- Images under `api/public` are sized for display: avatars and organization logos ≤ 256 px, logos ≤ 512 px. The Nexus API serves them as `/avatars`, `/organizations` and `/logos`.

Consequences:

- A change that bloats a package (a bundled asset, a dataset, a model) fails the pull request instead of failing the release.
- Large data belongs in object storage or a download at runtime, not in a published package.
- Deleted PyPI releases are gone for good and their filenames cannot be reused, so deleting is a last resort. The size is the thing to keep down.

## Decision: container images and `:latest`

`build_nexus_web_container.yml` built `linux/arm64` under QEMU, where `pnpm build` sometimes crashed (`qemu: uncaught target signal 4`) and hung until GitHub cancelled the job at 6 hours, publishing nothing (naas-abi 4.1.2, 5.0.1, 7.0.0). Both image workflows also moved `:latest` for any release whose commit main contains, so an older release that finished last, or was built again, took it back.

Decision:

- Only `naas-abi-v*` releases build images (`ghcr.io/jupyter-naas/nexus-web`, `ghcr.io/jupyter-naas/abi/abi`). The other packages' releases skip both workflows.
- nexus-web is one image index for `linux/amd64` and `linux/arm64`, each built natively (`ubuntu-24.04`, `ubuntu-24.04-arm`) and pushed by digest, then joined and tagged by a `merge` job that needs both builds and checks both platforms are in it. No QEMU. The abi image is amd64 only.
- A release moves `:latest` only when main contains its commit **and** it is the highest published, non-draft, non-prerelease `naas-abi-vX.Y.Z` release, compared numerically. The rule is `.github/scripts/release_is_latest.sh`, shared by both workflows and run right before tagging; a failed GitHub API call fails the job instead of moving `:latest`.
- Every job of both workflows has `timeout-minutes` (nexus-web prepare 5, build 30, merge 10; abi 45).

Consequences:

- If either nexus-web build fails, no tag is created or moved, and no single-platform image is published under a tag.
- Building an old release again republishes its version tags and leaves `:latest` alone; building the newest again moves `:latest` to the rebuilt image.
- `deploy_api.yml` (disabled by hand) runs after every successful abi build. Whoever turns it back on must gate it on the same rule, or it will run after a build that did not move `abi:latest`.
- Tests: `tests/unit/test_container_images.py`.

## Quick Cheat Sheet

```bash
# Setup (first time)
uv sync --all-extras
uv pip install greenlet
cd libs/naas-abi/naas_abi/apps/nexus/apps/web && pnpm install && cd ../../../../..

# Development
make deps           # Install/sync dependencies
make check          # Lint + type check
make check-package-size  # Wheel/sdist size vs the 10 MiB budget
make fmt            # Format code
make test           # Run tests
uv build            # Build packages

# Stack management (Docker, on NATS)
abi stack start     # Start all services
abi stack status    # Check health
abi stack logs      # View logs
abi stack stop      # Stop services
abi stack start --legacy   # Legacy: + RabbitMQ bus, engine without NATS

# Dev runtime (no Docker, needs nats-server on PATH)
uv run abi dev up -d   # oxigraph, nats, api, nexus-web
abi dev status         # Services and ports
abi dev down           # Stop them
abi dev up -d --without-nats   # Legacy: in-process engine, no broker

# Docker services
docker compose up -d postgres fuseki nats       # Infrastructure
docker compose ps                               # Check status
docker compose logs -f <service>                # View logs
```

## Critical Adapter Implementation Rule

When creating or modifying secondary adapters, **ALL abstract methods from the port interface MUST be implemented**. Python will refuse to instantiate the class otherwise. For features not supported by an adapter, implement the method to raise `NotImplementedError` with a descriptive message.

## Hosted development environment instructions

The Cloud VM has no Docker, so use the **no-Docker `abi dev` runtime** (backed by `config.yaml`: Oxigraph/SQLite/filesystem adapters, on NATS). `abi stack start` and `config.local.yaml` require Docker (Postgres/Fuseki/Qdrant/Redis/MinIO/NATS) and will not work here. The update script installs deps (`uv sync --all-extras` + `pnpm install` for the web app) and Ollama if missing; it does **not** pull the ~2 GB models on every boot. Do not re-run those to "start" anything. `abi dev up` also needs **`nats-server` 2.14+ on `PATH`**: check with `nats-server --version`, and if it is missing install a release binary (https://github.com/nats-io/nats-server/releases) into `~/.local/bin`.

Default is **local-first Ollama** (`qwen-2.5-3b` chat + `nomic-embed-text` embeddings). Before first chat: `ollama serve` (if not already running) and `make ollama-models`.

Run all four services with `uv run abi dev up -d`, then `abi dev status` / `abi dev ports` / `abi dev logs <service> -f` (services: `oxigraph`, `nats`, `api`, `nexus-web`). Stop them with `abi dev down`. Standard lint/test/build commands are documented above (`make check`, `make test`, targeted `uv run pytest ...`).

Non-obvious gotchas discovered during setup:

- **`.env` is required and gitignored.** It is auto-created on first `abi dev up`, seeding the broker's secrets (`NATS_ENGINE_PASSWORD`, `NATS_AUTH_PASSWORD`, `NATS_SYSTEM_PASSWORD`, `NATS_AUTH_CALLOUT_SEED`) and the identity provider's client secret (there is no admin password). The engine renders `config.yaml` through Jinja and **hard-fails non-interactively (no TTY) on missing `{{ secret.X }}` in active (non-comment) YAML**. Full-line YAML comments are left unrendered, so commented-out modules can keep example `{{ secret.X }}` placeholders. Deploy placeholders are in `.env.example` (`NAAS_API_KEY`, `NEXUS_API_URL`): copy those if missing. The root config also names `OPENAI_API_KEY`, `OPENROUTER_API_KEY` and `GITHUB_ACCESS_TOKEN` in active YAML, so set them (a placeholder lets the API boot) through environment secrets or `.env`.
- **NATS ports are offset too.** `abi dev up` starts its own `nats-server` on an offset client port and hands the api its URL through `.abi/dev/dev.overlay.yaml`; the `127.0.0.1:4222` in `config.yaml` is the Docker stack's broker. `abi dev ports` lists the live ones; the broker's monitoring endpoint is the client port + 1000 (`/healthz`, `/connz`).
- **For capable cloud models:** set `global_config.ai_mode: "cloud"`, uncomment a cloud provider module in `config.yaml`, replace `SECRET_REF` with a real Jinja secret, and add its key via environment secrets or `.env`.
- **First API boot is slow (~2-3 min):** the worker loads every module/ontology and runs Nexus SQLite migrations before serving. Watch `abi dev logs api`; it is ready when `/docs` returns 200 (`GET http://localhost:<api-port>/docs`).
- **Ports are offset per worktree** (see `abi dev ports`), so they are not the config defaults. `abi dev` injects `OXIGRAPH_URL` into each service; the `config.yaml` default `:7878` is not the live port. To run a test that builds its own engine against the live triple store, pass `OXIGRAPH_URL=http://127.0.0.1:<oxigraph-port>`.
- **Login:** the platform administrator (`NEXUS_USER_ADMIN_EMAIL`) at the built-in identity provider, with the code it emails: `uv run abi dev code` prints the newest one (dev mail is a file in `storage/email`). There is no password. Web UI is the `nexus-web` port.

## Decision: no AI tool credited in the history

Commits are signed by the people who make them. An AI coding tool (Claude Code, Cursor, Copilot, Codex, Devin, ...) is never an author, a committer or a co-author, and a commit message or a pull request carries no "generated with" footer and no link to an agent session. Naming a product in prose (a model, a provider module) is fine.

Decision:

- `scripts/check_commit_messages.py` refuses those lines and identities. The `commit-messages` job (`.github/workflows/commit_messages.yml`) runs it on every pull request to `main` over the pull request's commits, its title and its description (fenced code blocks left out), again whenever they are edited, since a squash merge builds its message from them.
- `make check-commit-messages` runs it locally (`RANGE`, default `origin/main..HEAD`); `--message-file` checks one message, as a `commit-msg` hook.
- Agents working in this repository turn their tool's attribution off (for Claude Code, `"attribution": {"commit": "", "pr": ""}` in the settings).

Consequences:

- A credited commit fails its pull request: reword it (`git rebase -i`) and push again.
- The commits already on `main` are left as they are; the check looks at a pull request's own commits only.
- Tests: `tests/unit/test_commit_messages.py`.

## Decision: release and dependency inputs

Decision:

- Every action in `.github/workflows/` is pinned by commit, with its tag in a comment;
  Dependabot (`.github/dependabot.yml`) proposes updates once a release is a week old.
- Dependabot checks weekly: uv (root, Nexus API), npm (Nexus), GitHub Actions and Docker
  (the ABI images, Nexus, IdP). Minor and patch bumps come grouped, one pull request per
  ecosystem and directory; a major bump comes alone. At most 5 version-update pull
  requests stay open per entry and directory. `python` and `ubuntu` image bumps stay out
  of the Docker group; non-LTS `ubuntu` releases and odd `node` majors are ignored.
  The IdP's uv lock is not on Dependabot: its image installs a hashed `uv export` of it
  (`libs/naas-abi-idp/requirements.txt`) that Dependabot would leave stale, so it is
  upgraded by hand with the export.
- Tooling the workflows install comes from hashed files in `.github/requirements/`
  (`*.in` and the `uv pip compile` command in each `.txt` header). Docker logins to
  ghcr.io use the job's `GITHUB_TOKEN`.
- `release.yml` has two jobs. `release` versions, builds and tags each package and makes
  its GitHub release; the release PAT is in one step's environment and the checkout keeps
  no token. `publish` uploads the files `release` built (an artifact) to PyPI as the
  trusted publisher (workflow `release.yml`, environment `pypi`), with `id-token: write`
  and nothing else.
- `deploy_api.yml` runs only after a `Build ABI Container` run that succeeded.
- The root `uv.lock` and the Nexus API's resolve with a release-age cooldown
  (`[tool.uv] exclude-newer = "7 days"`, uv 0.9.17 or later). `make check-advisories`
  (`scripts/check_advisories.sh`, the `advisories` job of `pull_request.yml`) runs
  `uv audit` on both and fails on any advisory that `.github/advisories-allowlist.txt`
  does not list with its reason.
- Projects that are never published carry names under the `naas-abi-` prefix:
  `naas-abi-workspace` (the root) and `naas-abi-nexus-api`.

Consequences:

- A lock refresh that moves past an allow-listed advisory leaves a stale line: remove it.
  An advisory with no fixed release is listed `until-fixed`, and fails the check once a
  fix exists.
- A Dependabot security-update pull request on the IdP's `uv.lock` fails
  `libs/naas-abi-idp/tests/test_image.py` until `requirements.txt` is exported again on
  its branch.
- Tests: `tests/unit/test_release_pipeline.py`.
