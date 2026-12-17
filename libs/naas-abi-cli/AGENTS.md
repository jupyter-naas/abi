# naas-abi-cli — AGENTS.md

> Scope: `libs/naas-abi-cli/`. Canonical reference for agents working on the `abi` command.

## Purpose

The `abi` command: scaffolds projects and modules (`abi new ...`), runs a project
natively (`abi dev ...`) or in Docker (`abi stack ...`, `abi deploy local`),
deploys it (`abi deploy dokploy|naas`) and administers a running Nexus (`abi user`,
`abi org`, `abi workspace`). Every command and option: `README.md` and
`https://docs.naas.ai/user-guide/reference/cli`.

## Files

| Path | Role |
|---|---|
| `naas_abi_cli/cli/__init__.py` | Click group; `main()` re-runs in the project's venv first |
| `naas_abi_cli/cli/bootstrap.py` | Inside a project the user trusts, `abi ...` re-runs as `uv run --project <root> abi ...`: the project's own CLI version runs |
| `naas_abi_cli/cli/trust.py` | `abi trust [PATH] [--remove]`: the projects whose own CLI `abi` runs |
| `naas_abi_cli/cli/new/` | `abi new project/module/agent/app/...`; templates in `new/templates/` |
| `naas_abi_cli/cli/dev.py`, `dev_modules.py`, `dev_supervisor.py` | `abi dev up/down/status/logs/ports`: native processes, per-project port offsets, state in `<project>/.abi/dev/` |
| `naas_abi_cli/cli/stack*.py` | `abi stack ...`: the Docker Compose stack |
| `naas_abi_cli/cli/deploy/` | `abi deploy local/dokploy/naas`; templates in `deploy/templates/` |
| `naas_abi_cli/cli/deploy/templates/images/docker-compose.yml`, `deploy/images.py` | The third-party images of the stacks, by version and digest (Dependabot updates them); Nexus web's tag |
| `naas_abi_cli/cli/deploy/build_context.py` | The `.dockerignore` lines that keep secrets and local state out of a project's image |
| `naas_abi_cli/cli/deploy/templates/coding/docker/docker-guard/guard.py` | The coding stack's Docker API guard (`coder-docker`, `ci-docker`): standard library only, mounted into a stock Python image |
| `naas_abi_cli/cli/iam.py` | `abi iam ...`: service accounts, keys, module manifests, invitations, IdP group bindings; also `provision_dev_modules` for `abi dev up` |
| `naas_abi_cli/cli/user.py`, `org.py`, `workspace.py`, `nexus_client.py` | `abi user/org/workspace ...`: HTTP admin client of a running Nexus; `abi user migrate` |
| `naas_abi_cli/cli/dev_mail.py` | `abi dev code`: reads the newest sign-in code from `storage/email` |
| `naas_abi_cli/cli/dev_modules.py` | SDK modules and the built-in IdP under `abi dev up`: their environment and keys |
| `naas_abi_cli/cli/admin_credentials.py` | Per-project secrets generated into `.env` (API key, IdP client secret, broker passwords, auth-callout seed) |
| `naas_abi_cli/cli/local_operator.py`, `engine_role.py` | Who a command that loads an engine runs as (`engine`), and whether it serves or is a client |
| `naas_abi_cli/cli/utils/Copier.py` | Renders a template tree (Jinja in file names and contents) |

## Identity, access and users

The commands below are the operator's side of the permission system: the engine's
side is [`services/iam/AGENTS.md`](../naas-abi-core/naas_abi_core/services/iam/AGENTS.md)
(policies, service accounts, keys, manifests, pending grants, IdP bindings) and
[`services/identity/AGENTS.md`](../naas-abi-core/naas_abi_core/services/identity/AGENTS.md)
(providers, provisioning); the built-in provider is
[`libs/naas-abi-idp/AGENTS.md`](../naas-abi-idp/AGENTS.md).

### Two kinds of command

- **`abi iam ...` acts as the engine, outside Nexus.** It never calls Nexus and needs no
  token: the operator who holds the project's config is trusted as the engine's own
  service account (`as_service_account("engine")`).
  - `service-account`, `key`, `module` open the IAM store named by `services.iam` in the
    config (`open_project_iam`). An in-memory store is refused (only the engine holding it
    could change it). After each write the command publishes `abi.iam.v1.changed` on the
    broker (`notify_engine`, best effort, 5 s deadline) so a running engine drops its IAM
    cache at once instead of within a minute. When the project's other config blocks name
    secrets the shell lacks, only `services.iam` and `services.secret` are rendered (a
    SQLite store needs none; a PostgreSQL DSN that names secrets is an error), and no
    change notice is sent.
  - `invite`, `invitation`, `group` need the engine's IAM and identity services
    (`open_engine_services`): they load an `Engine` with the engine role `auto`
    (`engine_role.py`: the serving engine's services over NATS when one runs, else this
    process's own).
- **`abi user/org/workspace ...` are a client of Nexus's HTTP API** (`nexus_client.py`),
  as whoever the token names. Nexus has no login of its own and no password: scripts hold a
  personal API key (`abi_pk_...`, made in Nexus under Account, API keys), or a session
  token the engine issued, as `--token` or `NEXUS_ACCESS_TOKEN`; the base URL is
  `--api-url` / `NEXUS_API_URL` (default `http://localhost:9879`). `--dry-run` prints the
  request. API keys cannot call `/api/auth/*`, so there is no `abi user me`.

### `abi iam` commands

| Command | Does |
|---|---|
| `service-account create NAME [--key]`, `list`, `delete ACCOUNT` | Accounts for modules (`module/<project>/<id>`), scripts and CI (`ci/<name>`). An account is named or given by its `sa_` id. Delete stops its keys at once |
| `key create ACCOUNT [--description] [--expires-in-days]`, `list`, `revoke ACCOUNT KEY_ID`, `rotate ACCOUNT KEY_ID` | Service keys `abi_sk_<key id>_<secret>`: stored hashed, printed once (on stdout, the hint on stderr). Revoking takes effect at the next exchange and broker connection; tokens already issued expire within ten minutes. `rotate` makes a new key and revokes the old |
| `module list [--status]`, `show ACCOUNT [--sha256]`, `approve ACCOUNT [--sha256] [--document FILE]`, `reject ACCOUNT [--reason]` | The module permission manifests a module submits when it registers. `approve` makes the manifest (or the narrowed `--document`, YAML or JSON) the managed policy `module.<project>.<id>`; the module reconnects with its new permissions. Name `--sha256` (first 12 characters in `list`) when you reviewed a particular version |
| `invite EMAIL [--org O --org-role R] [--workspace W --role R] [--provider P] [--name N] [--no-provision]` | Pending grants (`builtin.<role>` at the org or workspace scope) that attach at the person's first sign-in with that address verified, and an account made at the provider (`identity.provision_user`). With a provider that manages its own people (`provisioning: none`) only the grants are kept. A failure takes back the grants this call created |
| `invitation list [--email] [--provider]`, `invitation revoke GRANT_ID` | The pending grants; withdrawing one does not undo a membership already made |
| `group bind PROVIDER GROUP --role R (--org O \| --workspace W [--org O])`, `unbind`, `list [--provider]` | Give the members of an identity provider's group (a claim value) a role at an org or workspace |
| `migrate-access --dry-run [--database-url URL] [--json]` | The report of Nexus's access move (`access_model_v1`, #1587: per-person attachments become groups) on a copy of the project's IAM (read from its store, as the other `abi iam` commands: a client of IAM over NATS does not list everything the copy holds), with Nexus's database (`DATABASE_URL`, else the project's `nexus_config`) and the project's `nexus_config` (`migration.default_workspace_admin`); writes nothing. Without `--dry-run` it refuses: the move runs at Nexus's start |

- Roles are `owner`, `admin`, `member`, `viewer`; `--org` / `--workspace` take the ids
  Nexus shows, turned into the containers Nexus registers in IAM:
  `abi:nexus:organization/<org>` and `abi:nexus:organization/<org>/nexus:workspace/<ws>`
  (`_scope`). `--workspace` alone works when IAM knows the workspace (its registry,
  `iam.container`), else name `--org` too; a workspace IAM registered in another
  organisation than `--org` is refused.
- `abi iam invite` never sends mail and keeps no invitation list: Nexus's
  `abi user invite` does (`POST .../members/invite`), and records the invitation for the
  people UI. Prefer it where Nexus runs; `abi iam invite` is the lower level.
- The provider is `--provider`, else the engine's default, else the only one configured.

### Module accounts, keys and approval

A remote module runs as service account `module/<project>/<module_id>` and reads its key
as `ABI_SERVICE_KEY`; the broker accepts it with the permissions of its approved manifest
only.

- **`abi dev up`** creates the account and a fresh key for each `dev.modules` entry
  (`provision_dev_modules`, as the engine; keys of earlier runs it made are revoked, so
  each start hands out new ones), puts it in the module's environment, and sets
  `services.iam.modules.auto_approve: true` in the generated dev overlay (dev only: the
  templates keep `false`). The module's environment never carries the CLI's `NATS_*`
  variables, `iam/` secrets or another module's key (`dev_modules.py`).
- **Elsewhere** (`abi deploy`, a module by hand): `abi iam service-account create
  module/<project>/<id> --key`, give the module the key, start it, then
  `abi iam module list --status pending` and `abi iam module approve`. Until approved the
  module registers but every other call is `PERMISSION_DENIED`. A changed manifest is a new
  pending version; the previous approved one stays in force. `abi new module` prints these
  steps for a remote module.
- The built-in identity provider is such a module (`module/<project>/idp`): `abi dev up`
  runs it by default in NATS mode (when the config names no `identity.providers`, or names
  one with `provisioning: builtin`), whether the mode comes from the config's `nats:` block
  or from `--with-nats`; `abi dev down`/`status`/`logs` follow the mode of the last run.
  `abi new project` and `abi deploy local` set it up, and a
  deployment outside them creates its account and key by hand as above.

### Signing in during development

Nexus signs people in at an identity provider, so a fresh project has no password.
`abi dev up` prints how to sign in as the platform administrator: the superadmin
`users:` of the Nexus configuration seeds, the address `abi new project --admin-email`
asked for (this repository's configs read it from `NEXUS_USER_ADMIN_EMAIL` in `.env`, which
`abi dev up` and `abi stack start` ask for once). The API makes it exist at the built-in
provider when it starts, and its first sign-in links it. In dev the email adapter writes
messages to `storage/email`, so the 8-digit code is one command away:

```bash
abi dev code                          # the newest code mailed to the administrator
abi dev code --email bob@example.com  # an address; --email "" for anyone's
```

`dev_mail.py` reads the newest `.eml` whose body says "sign-in code is: NNNNNN"; with no
match it fails and says to ask the login page for a code first. Per-project secrets
(the client secret Nexus uses at the provider, the broker's passwords and auth-callout
seed, the data services' credentials) are generated into `.env` once and never defaulted
(`admin_credentials.py`); `abi deploy local --regenerate` drops the keys of the old
password login. The CLI makes no shared deployment key (see the decision below).

### Pending invitations become invited users (`abi user migrate-invitations`)

Nexus moves every pending invitation into an invited user once, at the start after the upgrade
(`services/invites/migration.py` of the Nexus API, ADR `docs/adr/20261119_platform_user_directory.md`).
`abi user migrate-invitations` lists those still pending (a dry run); `--apply` moves them, whatever the
start recorded (a provider that did not answer then). Same `--database-url` as below; it opens the engine's
IAM and identity like `abi user migrate`. Running it twice changes nothing; exit is an error while some
failed or wait for their provider.

### Upgrading a project from the old login (`abi user migrate`)

Nexus's old built-in login (password, magic link) is gone. An older project runs:

```bash
abi user migrate            # dry run: what would be made at the provider
abi user migrate --apply    # make each person exist at the built-in provider
```

- Reads Nexus's own database (`--database-url`, else `DATABASE_URL`, else
  `nexus_config.database_url` of the config) for accounts no provider signs in yet, and
  makes each exist at the built-in provider (`--provider`, default the engine's default)
  with the same email and a new `sub`. Re-running creates nobody twice; one failure does
  not stop the others (exit is an error if any failed). Addresses a provider cannot mail a
  code to (placeholder domains) are skipped.
- Only a provider with `provisioning: builtin` is accepted: it alone proves an address by
  mailing a code, so it alone may take over an existing account. People of other providers
  are managed in the provider.
- Nothing is linked by the command. At the person's first sign-in with the mailed code,
  Nexus links the provider's `(issuer, sub)` to the existing account (`iam.link_user`), so
  roles, groups, keys and data stay. No password moves. Sessions and tokens signed before
  the upgrade end: people sign in again.
- Related upgrade facts: `secret_key` signs and encrypts nothing any more (workspace
  secrets use `secrets_encryption_key`, `NEXUS_SECRETS_KEY`); a deployment with several
  replicas whose secret store is per replica must set `NEXUS_SECRETS_KEY` before upgrading.
  An organization whose domain routes to an external provider cannot link its old
  accounts this way (see `services/identity/AGENTS.md`).

Authorization of the old data (roles, graph assignments, workspace prefixes) is migrated by
Nexus at its start, not by a CLI command. A fresh install enforces policies from the
start; `authorizer: allow_all` in `services.iam` is the explicit opt-out and warns at boot.

### `abi module list`

Lists the modules of the project's configuration (`modules:`) and whether each is enabled.
It reads the config only: remote modules, which run on their own account, show in
`abi dev status` and in Nexus.

## Tests

Unit tests sit beside the code (`<name>_test.py`). They render templates and stub
`subprocess`; none runs the CLI for real.

```bash
uv run pytest libs/naas-abi-cli                                  # from the repo root
uv run pytest libs/naas-abi-cli/naas_abi_cli/cli/new/project_test.py -v
```

### End-to-end smoke test

`scripts/cli_smoke.sh` runs the CLI for real, as a user would. CI runs it on every
PR into `main` (`.github/workflows/cli_e2e.yml`, one job per variant). In a temp dir
it installs the CLI from the checkout, runs `abi new project --abi-source <checkout>`,
adds a remote module, an in-engine one, an agent and apps, and in the remote module a
workflow (with job settings), a pipeline, an integration and a second ontology, runs
their scaffolded tests, starts the project with `abi dev up -d` and waits for the API's
`/docs`, the remote module READY in discovery with the workflow's job, the agents and
apps in Nexus, the remote ontologies in the engine's schema graph (a SPARQL query on the
dev Oxigraph, with the per-run token `abi dev` keeps in `.abi/dev/oxigraph.token`), and
Nexus web. `scripts/cli_smoke_processes.py` (run with the project's
Python, since it needs `naas_abi_sdk`) then calls the workflow and the pipeline over NATS
with a token for the module's own id, checks an undeclared process is refused, and runs
the workflow as a job, then `abi dev down`. The `without-nats` variant does the same
for a legacy project with one in-engine module.

```bash
scripts/cli_smoke.sh                  # both variants, 5-10 minutes each
scripts/cli_smoke.sh nats             # the default project only
scripts/cli_smoke.sh without-nats     # the legacy project only
ABI_SMOKE_DIR=~/abi-smoke ABI_SMOKE_KEEP=1 scripts/cli_smoke.sh nats   # keep it
```

- Needs `uv`, `git`, `curl`, `python3`, `pnpm` (Node.js 18.17+) and, for `nats`,
  `nats-server` 2.14+ on `PATH`. No Docker; no model is downloaded and nothing chats
  (the AI key is a placeholder).
- The project's `.abi` is a clone of the checkout's **HEAD**: commit what you want
  tested under `libs/`. The CLI that creates the project is installed from the
  working tree; inside the project, the `.abi` copy runs (`bootstrap.py`).
- On failure it prints `abi dev status` and `abi dev logs` for every service and
  keeps the work dir; the logs are in `$ABI_SMOKE_DIR/logs/<variant>/` (CI uploads
  them as the `cli-smoke-logs-<variant>` artifact).
- The checks live in `scripts/cli_smoke_checks.py` (standard library only; it also takes
  `--remote-jobs`, `--oxigraph`, `--ontologies` and `--ontology-class`) and
  `scripts/cli_smoke_processes.py` (the SDK). A new
  user-facing step of the quickstart belongs in the script, and a bug it finds gets
  a unit test beside the code it fixes.

## Conventions

- A template change gets a render test (`config_template_test.py`,
  `pyproject_template_test.py`, ...). Rendered TOML/YAML is parsed in the test.
- Inside a remote module (`is_remote_module`), `abi new agent|workflow|pipeline|integration`
  write SDK scaffolds from `templates/remote_*` (imports `naas_abi_sdk` only, a
  `<Name>_test.py` beside each, the target folder made a package). The default path
  is the package's `workflows/`, `pipelines/` or `integrations/` folder
  (`component_destination`), the only folders discovery scans; an explicit path
  elsewhere warns and prints no "builds it" promise. Elsewhere the
  in-engine templates are unchanged. `abi new orchestration` still refuses
  (`_REMOTE_ALTERNATIVES`). The SDK's rules for these classes (names, building,
  `expose_workflow`) are in `libs/naas-abi-sdk/AGENTS.md`; the module template's
  `workflows/`, `pipelines/` and `integrations/` folders each carry an `AGENTS.md`.
- Messages tell the user the next command to run; failures raise
  `click.ClickException` with what to do, never a traceback.
- Generated projects need Python 3.12+. A NATS project resolves the framework from
  its `.abi` submodule (`use_local_abi_sources`) until proto and the SDK are on PyPI.

## Decision: what the Compose stacks publish, and their data services' credentials

Decision:

- Only the edge faces the network: Caddy's 80 and 443 in `abi deploy local`, Traefik in
  `abi deploy dokploy`, which publishes no port. Every other published port is bound to
  `127.0.0.1`, for tools on the same machine (`abi user` on `localhost:9879`, `psql`,
  the Fuseki backup script). Workspaces reach coderd as `http://coder:7080` on the
  stack network.
- The repository's own `docker-compose.yml` (`abi stack start` in this checkout) is a
  development stack: nexus-web is `next dev` and `abi` mounts the checkout. Its Caddy
  is bound to `127.0.0.1` too, and it runs no coding service (no Coder, Forgejo or CI
  runner; the repository's config keeps coding environments in memory). Its Caddyfile
  routes to `nexus-web` and `abi` only. A coding stack is `abi deploy local --coding`.
- Fuseki, Redis and Qdrant take a credential and refuse to start without one:
  `FUSEKI_ADMIN_PASSWORD` and `FUSEKI_ENGINE_PASSWORD`, `REDIS_PASSWORD`,
  `QDRANT_API_KEY`, generated into `.env` (`ensure_data_service_secrets`) by
  `abi deploy local`, `abi stack start` and `abi deploy dokploy`. The engine's config
  carries them: `http://abi:...@fuseki:3030/ds`, `redis://:...@redis:6379`, the Qdrant
  adapter's `api_key`.
- Fuseki's start script writes its access rules (`shiro.ini`) and its dataset on every
  start, over what the image wrote: nothing but `/$/ping` is anonymous, the admin API
  and web UI need the `admin` role, the dataset the `engine` role, which the `abi` user
  holds. The dataset has `query`, `sparql` and `update`, no graph store endpoints, and
  SPARQL `SERVICE` is off.
- The broker's monitoring port has no login: nats.conf binds it to the `nats-monitor`
  alias, on an internal network that only `nats` and `abi` join
  (`nats.monitoring_url: http://nats-monitor:8222`). It is not published.
- No service in the stacks proxies requests to a URL its caller names, and no web
  console reads a data service without the service's own credential (Redis Commander
  and graph-explorer are gone).

Consequences:

- A project made before this keeps its `docker-compose.yml` until
  `abi deploy local --regenerate`. That run adds the credentials to `.env` and rewrites,
  in `config.local.yaml`, the Redis URLs, the Qdrant block and the monitoring URL the
  older templates wrote (`upgrade_data_service_config`); `abi deploy dokploy` applies the
  same rewrite to `config.dokploy.yaml`. A config whose lines differ is left as it is.
- Tests: `deploy/stack_access_test.py` renders every Compose file and runs the Fuseki,
  Redis and Qdrant start scripts.

## Decision: production defaults of the deployed stacks (#914)

Decision:

- The engine of `abi deploy local` and `abi deploy dokploy` runs with
  `ENVIRONMENT=production` (the templates' `abi` service; `ENV` still only picks the
  config file). Nexus then sends HSTS and its default CSP, serves no docs and drops
  the any-localhost CORS rule; the engine's `/docs`, `/redoc` and `/openapi.json` are
  off; both trust `https://` CORS origins only. `LOG_LEVEL` is `${LOG_LEVEL:-INFO}`,
  never `DEBUG`. The Nexus side is `app/core/transport_security.py`: HSTS and
  https-only origins also follow from an https `frontend_url` that is not a loopback
  host; the any-localhost rule needs `environment: development` and a plain-HTTP
  frontend, which is `abi dev up`.
- `config.local.yaml` and `config.remote.yaml` of `abi new project` list the https
  origins of their hosts only; `config.yaml` (`abi dev up`) keeps its http ones.
- The API believes `X-Forwarded-For` from the stack's proxy only, by name:
  `FORWARDED_ALLOW_IPS=${FORWARDED_ALLOW_IPS:-127.0.0.1,::1,caddy}` (local) and
  `...,dokploy-traefik` (Dokploy). Never a network: coding workspaces call `abi:9879`
  on the networks the API shares with them (`coding` and each workspace's own), and
  every Dokploy app shares `dokploy-network`. The coding Docker guard reserves the
  name (`DOCKER_GUARD_RESERVED_NAMES`), so no workspace answers for the proxy on a
  network the API is on.
- Under `abi dev up`, the broker's monitoring port (client port + 1000) has no login:
  it is bound to `ABI_DEV_BIND_HOST` (`127.0.0.1`), where the readiness probe
  (`/healthz`) and the Nexus System app read it. Every user of the machine can read
  it (connections, subscriptions, client names; no message and no password). On a
  machine shared with people you do not trust, do not run `abi dev`; use your own VM.

Consequences:

- An older project's `docker-compose.yml` is refused until
  `abi deploy local --regenerate` (`outdated_stack`: no `ENVIRONMENT=production`, no
  `FORWARDED_ALLOW_IPS`). The same run removes the `http://` origins from
  `config.local.yaml` (`upgrade_data_service_config`), as `abi deploy dokploy` does
  in `config.dokploy.yaml`.
- A deployed stack is used through its TLS hosts: `abi stack start` opens
  `https://<PUBLIC_WEB_HOST>`, not the `127.0.0.1` web port, whose origin the API
  no longer trusts. The repository's own `docker-compose.yml` stays a development
  stack (no `ENVIRONMENT`), and keeps the port.
- A deployment behind another proxy (a CDN, a load balancer) sets
  `FORWARDED_ALLOW_IPS` to it, in `.env` or the Dokploy Environment tab.
- Tests: `deploy/local_test.py`, `deploy/dokploy_test.py`,
  `new/config_template_test.py`, `admin_credentials_test.py`, `stack_test.py`,
  `repository_stack_test.py`.

## Decision: Jaeger in the Compose stacks, traces on disk for 7 days

Decision:

- The repository's `docker-compose.yml` (`abi stack start`), the `abi deploy local`
  template and the `abi deploy dokploy` template run a `jaeger` service by default (no
  profile): Jaeger v2, `jaegertracing/jaeger` pinned by version and digest (`IMAGES.jaeger`
  in the templates, as every stack image). Its config is
  `.deploy/docker/jaeger/jaeger.yaml` (`deploy/templates/local/docker/jaeger/jaeger.yaml`,
  which `abi deploy dokploy` writes too): OTLP/HTTP in on 4318, query API and UI on
  16686, no self-tracing, no metrics endpoint, the health endpoint on the container's
  loopback (13133).
- Spans are in Badger on the `jaeger_data` volume (`/badger`, `ephemeral: false`), so a
  restart loses none; Badger deletes them after 7 days (`ttl.spans: 168h`). No stack uses
  `memstore`.
- The image runs as uid 10001 and a new volume belongs to root: the one-shot
  `jaeger-init` (the same image, as root) gives `/badger` to that user, and `jaeger`
  starts once it succeeded.
- Nothing waits for Jaeger. The engine sends spans in the background and drops them
  while Jaeger is down, so a tracing problem never stops the platform.
- OTLP and the query API have no login, so Jaeger is on the `tracing` network only,
  which only the engines join: `abi` (the engine and the Nexus API) and, where it runs,
  `dagster` (legacy: `abi stack start --legacy`, a project without NATS, Dokploy
  without NATS), which builds an `Engine()` from the same config and so sends spans to
  `telemetry.otlp_endpoint`. Remote modules, the IdP, mcp-server and nexus-web are on
  `abi-network` and cannot read traces (`/api/v3/traces`) or write spans. `jaeger-init`
  is on `tracing` too (it only changes the volume owner). A remote module reaches the
  platform through NATS only.
- Remote modules send no spans in the Docker stacks: OTLP is on `tracing` with the
  query API, and the Compose service `abi new module` writes sets no
  `OTEL_EXPORTER_OTLP_ENDPOINT`. Their work shows in traces as the engine's NATS calls.
  A module that writes to the trace store could also put false spans in the Traces
  tab. (`abi dev up --with-tracing` still gives modules the endpoint: one machine, one
  developer.)
- The UI has no login. The repository and local stacks publish 16686 on `127.0.0.1`
  only (the query API shares the port); OTLP is not published. There `tracing` is a
  normal bridge network, because Docker publishes no port from an `internal` network.
  Dokploy publishes no port and has no Traefik route for it, and its `tracing` network
  is `internal`.
- `config.local.yaml` (the repository's and `abi new project`'s) has `telemetry:` on:
  `otlp_endpoint: http://jaeger:4318`, `query_url: http://jaeger:16686`,
  `ui_url: http://localhost:16686`. The Nexus System app reads traces through the API
  at `query_url`, else at `ui_url`. `abi deploy dokploy` (`_without_trace_ui`):
  - removes `telemetry.ui_url` from `config.dokploy.yaml`: the key at the first level
    of the block, the lines of its value, and the comment lines right above it (a
    commented-out key such as `# sample_ratio: 0.1` stays);
  - refuses a config that has `ui_url` and no `query_url`, which would leave Nexus
    with no traces and no error: it tells the user to add `query_url`;
  - refuses a config where `ui_url` is not on its own line of the block in
    `config.local.yaml` itself (a flow mapping, an include).
- The file is `jaeger.yaml`, not `config.yaml`: the repository's `.gitignore` ignores
  every `config.yaml`, and the CLI package build leaves out what git ignores.

Consequences:

- A project made before this has no `jaeger` service until
  `abi deploy local --regenerate`, and no tracing until its `config.local.yaml` has the
  `telemetry:` block (see the CLI README, `abi deploy local`).
- `abi stack status` lists `jaeger` and `jaeger-init` (`stack_services.py`); the service
  portal links the UI.
- Tests: `deploy/jaeger_stack_test.py` (every Compose file, the config, the `tracing`
  network, and with Docker a real Jaeger restarted on a new volume and the
  repository's `jaeger` service out of reach from `abi-network`), `deploy/local_test.py`,
  `deploy/dokploy_test.py`, `repository_stack_test.py`, `new/config_template_test.py`,
  `stack_services_test.py`.

## Decision: `abi dev` Jaeger, traces on disk for 7 days

Decision:

- `abi dev up --with-tracing` runs the native `jaeger` (v2) from a config it writes on
  every start, `storage/jaeger/config.yaml` (`_jaeger_config`, `_launch_jaeger` in
  `dev.py`). The spans are in one Badger store, apart from the config:
  `storage/jaeger/data/keys` and `storage/jaeger/data/values`, made owner-only (0700)
  before Jaeger starts. `ephemeral: false`, `ttl.spans: 168h`. No `memstore`.
- The query extension and the exporter use the same store, so the Nexus Traces tab
  shows the traces sent before a restart of Jaeger.
- The paths are written as JSON strings without ASCII escapes: Jaeger's YAML loader
  refuses the surrogate pair escapes of a character outside the BMP in a folder name.

Consequences:

- Disk use has no size limit within the 7 days (`memstore` kept at most
  `max_traces: 100000`). Badger deletes spans older than 7 days.
- To reset only the traces, stop Jaeger (`abi dev down --service jaeger`) and delete
  `storage/jaeger/data`. `abi dev nuke` deletes all of `storage/`, the traces too.
- When Jaeger does not become ready, the error points to its log and to
  `storage/jaeger/data` (a Badger lock held by another `jaeger`, or a store a kill
  damaged), not to `abi dev nuke`.
- Tests: `dev_test.py` (the Badger config, a path outside the BMP, the private
  folders, `abi dev nuke`, and with a `jaeger` binary on `PATH`, a trace read back
  after a restart).

## Decision: the coding stack's networks and Coder's owner

Decision:

- The `coding` network (`CODING_WORKSPACE_DOCKER_NETWORK`, `<project>_coding`,
  `${ABI_STACK_NAME}-coding` on Dokploy) holds the workspaces' hubs: coderd, Forgejo
  and the API, which calls each workspace's exec sidecar by container name. No data
  service is on it. A workspace the template connects to it goes on a network of its
  own instead, with the hubs (next decision). CI job containers run on the `ci`
  network (Forgejo only) with `docker_host: "-"`, so no job gets the Docker socket.
- The workspace template (`.deploy/docker/coder_prototype/*/main.tf`) starts
  code-server on `127.0.0.1` (the Coder agent proxies it behind Coder's sign-in), keeps
  the system's trust store as the image ships it, maps no host address, and fixes
  `docker_network` at creation (`mutable = false`). Nexus sets it from its
  configuration: `POST /api/coding-environments` takes only the template parameters
  in `CLIENT_TEMPLATE_PARAMS` (`dev_port`) from the client and refuses any other.
- Coder's owner exists before coderd serves anyone: the `coder-owner` one-shot runs
  coderd on its own loopback, creates the owner from `CODER_ADMIN_*`, and exits;
  `coder` starts once it succeeded. coderd runs as its own user and provisions
  through `coder-docker`, its Docker API guard (below), on an internal network.

Consequences:

- `abi deploy local` moves an older project's `CODING_WORKSPACE_DOCKER_NETWORK` off
  `<project>_abi-network`; workspaces made before keep their network until rebuilt.
- Tests: `deploy/coding_stack_test.py`; the route's in
  `coding_environment__primary_adapter__FastAPI_test.py`.

## Decision: Docker reached through a guard, never the host's socket

The CI runner used to hold the host's Docker socket, and act_runner passes a
workflow's `container.options` to Docker except `--privileged` and `--network`: a
repository writer pushed `--pid=host --cap-add=SYS_ADMIN --security-opt
seccomp=unconfined` and `nsenter -t 1` was root on the host (on Dokploy, every app of
the server). coderd's socket proxy allowed any container shape, so a template admin
had the same.

Decision:

- No service a user's code, template or workflow drives holds the host's Docker socket.
  coderd and the CI runner each reach Docker through a guard (`docker-guard/guard.py`):
  `coder-docker` and `ci-docker`, each on an internal network with its one client,
  read-only, no capabilities. The host socket is mounted by the two guards and the
  `coding-init` one-shot (a fixed script that runs Forgejo's CLI at deploy), nothing
  else.
- The guard forwards an allow-list of Docker API routes and checks their bodies. A
  container it creates gets no privileged mode, added capability, security option,
  device, host namespace (pid, ipc, uts, user, cgroup), host path, published port,
  sysctl, runtime, log driver that reaches the network, or volume driver option; every
  other host setting must be empty. It starts only when it is on the guard's networks
  (`DOCKER_GUARD_NETWORKS`: `ci` for jobs) and nothing else, or, for Coder, on its
  own network only (next decision), which lets Terraform's Docker provider create on
  the default bridge and move the workspace before starting it. Field names are matched without case and repeated
  ones refused (Docker reads them case-insensitively), and the body forwarded is the
  one checked, as `application/json`. A field of the wrong type is refused (403), not
  a dropped connection.
- One request per connection: nothing past a request reaches the daemon unchecked.
  On an upgrade route (attach, exec start) the client's further bytes are the
  process's input only once the daemon has answered `101`: on any other answer
  (Docker keeps the connection open after an error) the guard relays it and closes
  both sides. An attach takes no body.
- No container takes a name, network alias, hostname or domain name listed in
  `DOCKER_GUARD_RESERVED_NAMES` (Docker 25+ resolves a container's hostname on its
  network): no job answers as `forgejo` to other repositories' checkouts, no
  workspace as `coder`, `forgejo` or `abi`. Containers drop `NET_RAW` and take no
  chosen MAC or IP address, so none ARP-spoofs a neighbour on the shared bridge.
- Labels: a container gets no `traefik.*`, `com.docker.compose.*` or guard label,
  from the request or from its image, and `traefik.enable=false` is forced. The guard
  makes the container itself and inspects what the daemon made (it resolves the
  image again: a tag moved after the check, another platform's variant): one whose
  effective labels carry such a label is removed and refused, since Compose would
  adopt and start a stopped container of its project. They are checked again before
  it starts or restarts. The image keeps its name: Terraform reads it back and would
  replace the workspace at every build. Volumes take no such label either (a job's
  `volume-label=org.naas.abi.docker-guard=coder` would make a volume the Coder guard
  takes for its own).
- API versions below 1.41 are refused (older versions answer otherwise:
  `GET /v1.27/networks` lists every network with its containers). A container gets
  its own cgroup namespace (`CgroupnsMode: private`, the host's being the default on
  cgroup v1 hosts). The named volumes a create mounts are made only once every other
  check of it passed.
- `coding-init` finds Coder and Forgejo by their Compose service label within its
  own Compose project (`stack_container` in `bootstrap-coding.sh`), and on Dokploy its
  stack network too, before it hands them the admin tokens.
- The guard labels what it creates (`org.naas.abi.docker-guard=<its name>`) and acts
  only on that: other containers, volumes and exec sessions answer as missing (404), so
  the stack's containers cannot be read, exec'd into or removed, and its volumes not
  mounted. Lists are filtered to its label. Each guard's name is its stack's
  (`DOCKER_GUARD_NAME`: `<compose project>-coder` / `-ci` from `abi deploy local`,
  `${ABI_STACK_NAME}-coder` / `-ci` on Dokploy): with one name for every stack, one
  stack's Coder would read the agent token of, write files into and remove another
  stack's workspaces on the same Docker host.
- The guard makes a container itself and inspects what the daemon made; anything it
  cannot check (a failed inspect) is removed and refused, as is a container it refuses.
- A named volume the guard makes is checked as Docker made it: a create of a name
  that exists answers with that volume, so a volume another guard made meanwhile is
  refused. CI (`DOCKER_GUARD_VOLUME_SCOPE`, `^GITEA-ACTIONS-TASK-<id>-`): a container
  mounts the named volumes of its own task only. act_runner names a job's containers
  and volumes after the task.
- Sharing a container's network namespace (`container:<id>`, how act runs a Docker
  action's step) only with `DOCKER_GUARD_SHARED_NETNS=1`, which `ci-docker` alone
  sets, and only with a container of the same task, checked at create (the mode is
  then pinned to that container's full id); at start, that container must be on the
  guard's networks only.
  `coder-docker` refuses it: a container in a workspace's namespace would reach its
  loopback, where code-server listens without a sign-in.
- `GET /networks/<id>` answers for the guard's networks only; start and restart take
  `detachKeys`, `t` and `signal` and no checkpoint.
- CI only: exec into its own containers (act runs steps that way, never privileged),
  builds tagged `act-*` with the classic builder and no remote context, host network,
  cgroup parent, security option, isolation, session or outputs (the empty values
  act_runner's Docker client v25 sends on every build pass), so no build replaces an
  image the stack runs; the shared `act-toolcache` volume becomes each job
  container's own. act names a Docker action's image after the action's path only
  (`./hello` → `act-hello-dockeraction:latest`), the same tag in every repository and
  every stack on the host. So: the guard labels each image it builds with its name,
  and runs an `act-*` image only when that image (checked by the id of the container
  the daemon made) carries its name, so another stack's runner re-tagging the name
  gets nothing run here; `force_rebuild: true` rebuilds it for each job; and the
  runner takes one job at a time (`capacity: 1`), so no concurrent job of the stack
  re-tags it between a job's build and its run. act_runner is pinned (0.6.1 by digest), whose
  `actions/cache` server scopes entries to their repository. The runner is registered
  for the coding organization only, never instance-wide.
- coderd gets no exec and no builds.

Consequences:

- A workflow whose job or service container asks for host access (`--privileged`,
  `--cap-add`, `--pid=host`, `-v /x:/y`, `ports:`) fails at container creation with
  the guard's reason. Reach a service container by its name instead of a published port.
- Jobs and workspaces have no raw sockets (`tcpdump` fails; `ping` works through
  ICMP sockets). The workspace templates declare `capabilities { drop =
  ["CAP_NET_RAW"] }`, spelled as Docker reports it, so Terraform plans no change.
  A workspace named `coder`, `forgejo` or `abi` is refused.
- The CI task scope relies on act_runner's container names (`GITEA-ACTIONS-TASK-<id>`
  prefix); a runner that names them otherwise mounts no named volume. The name is the
  client's choice: the scope keeps act's tasks apart (a workflow does not choose its
  containers' names), but it is no boundary against a raw client of `ci-docker`,
  which only the runner is.
- A Docker action's image is built with the classic builder: its `RUN` steps run on
  the daemon's default bridge with Docker's default capabilities (`NET_RAW`
  included), not on the `ci` network. Builds keep the network, since action
  Dockerfiles install packages; the build container gets no host access the guard
  refuses elsewhere (no host network, cgroup parent or security option).
- The guard does not make an unprivileged container a sandbox against a kernel
  exploit: jobs still share the host's kernel. Untrusted CI at scale belongs on a
  separate VM or daemon (`DOCKER_HOST` of `ci-docker` can point there).
- A project generated before this refuses `abi deploy local` until `--regenerate`
  (`outdated_stack`: "CI jobs reach the host's Docker without the guard", or "the Docker
  guards share their names with other stacks").
- Containers and volumes made before the upgrade, without the guard or under another
  guard name (the bare `coder` / `ci` of an earlier build), are foreign to the new
  guards on purpose: accepting the old names would keep one stack's guard able to act
  on another's. Coder can neither start, stop nor remove such a workspace through the
  guard, which answers "no such container" for it. After the upgrade, the
  operator removes them once (`docker ps -a --filter network=<project>_coding`, then
  `docker rm -f`) and people rebuild their workspaces; the workspace template keeps
  nothing in a volume. Old CI containers and volumes are a job's, gone with it.
- CI runs one job at a time (`capacity: 1`): slower with many repositories, the price
  of Docker actions sharing one tag per action path. More throughput means more
  runners on separate Docker daemons, not a higher capacity.
- `Copier` skips `__pycache__` and `.pyc`: pip byte-compiles `guard.py` where it
  installs the templates.
- Tests: `deploy/docker_guard_test.py` (the policy, and the proxy against a fake daemon
  on a Unix socket), `deploy/coding_stack_test.py` (every stack's socket holders, the
  guards' settings, the repository stack), and `deploy/docker_guard_e2e_test.py`
  (`ABI_DOCKER_GUARD_E2E=1`: the pushed escape reads the host on the raw socket, is
  refused through the guard; a plain job with a service and a job with a local
  Dockerfile action still run; requests riding a refused attach or exec start never
  reach the daemon).

## Decision: each coding workspace on a network of its own

Finding Cn4 of the #904 audit: every workspace joined the one `coding` bridge, so a
workspace reached every other workspace's dev servers (started on `0.0.0.0`, most
without a login) and its exec sidecar port.

Decision:

- `coder-docker` isolates (`DOCKER_GUARD_WORKSPACE_SUBNETS`, from
  `CODING_WORKSPACE_SUBNETS`, default `10.213.0.0/16`; `DOCKER_GUARD_HUBS:
  coder,forgejo,abi`). When a client connects one of its containers to the coding
  network, or creates one on it, the guard puts the container on a network of its
  own instead: `<guard name>-ws-<container id[:12]>`, a bridge with a gateway (the
  way out, as `coding` was), a `/28` of the pool that overlaps no network of the
  daemon, labelled with the guard's name and the container's id. The guard answers
  the connect itself.
- The hubs join that network: the containers on the coding network whose Compose
  service is in `DOCKER_GUARD_HUBS`, never a container a guard made (the guards
  refuse Compose labels), under their aliases on `coding` (`abi`, `forgejo`, `coder`,
  and the container name), with `GwPriority: -1000`, so no hub's default route moves
  to a workspace network. Workspaces reach coderd, Forgejo and the API by the names
  they use today; the API reaches each sidecar by its container name.
- A workspace starts or restarts only on its own network, made for it (labels
  checked), and the hubs missing from it join first. Removing the container through
  the guard removes its network, hubs disconnected first. A loop in the guard
  (`DOCKER_GUARD_RECONCILE_SECONDS`, 10) joins hubs recreated since
  (`docker compose up`), removes the networks whose container is gone, and moves a
  container of the guard still on `coding` (made before this) to its own network.
- A workspace answers by its container name only (#913's security review: Docker
  resolves a hostname, an alias and a DNS name on the network, so a workspace that
  named another's container would get the API's sidecar calls with the other's
  secret; the API is on every workspace network). The rule: besides its container
  name and its short id, a container answers for no name at all.
  - At create: one `name` at most (Docker names the container after the first; a
    second one could pass the checks), a hostname empty or that name, no domain
    name, no alias but that name.
  - At start and restart, before the loop moves a container off `coding`, and before
    a hub joins its network: its inspected hostname, domain name, aliases and DNS
    names hold nothing else. Strict on purpose: a hostname that names no container
    today (`ws1`, the old template's workspace name) can name one tomorrow, as
    workspace names are the users'.
  - The templates set no hostname (Docker's is the short id): a hostname has 64 bytes
    at most, and `coder-<owner>-<workspace>` up to 71.
- Terraform's Docker provider does not read `networks_advanced` back when the
  configuration sets it (`resourceDockerContainerRead`, kreuzwerker 3.x and 4.x), so
  the move plans no change; the e2e test applies and plans the template's block
  through the guard.
- Not taken: `enable_icc=false` on `coding` drops the hubs' traffic too; a host
  firewall (`DOCKER-USER`) needs a privileged host-network one-shot that differs by
  host (iptables, nftables, firewalld) and goes when Docker restarts; the API calling
  sidecars through Coder's agent tunnel routes every tool call through coderd and
  leaves the dev ports open on the bridge; Kubernetes `NetworkPolicy` is another
  runtime, not this stack.

Consequences:

- Coding workspaces need Docker 28 or later (API 1.48, `GwPriority`): on an older
  daemon the guard refuses to make a workspace network, with that reason.
- `CODING_WORKSPACE_SUBNETS` (in `.env`, or Dokploy's Environment tab) must overlap
  no route of the host: the guard skips the subnets Docker networks use, not the
  host's own LAN or VPN routes. The default holds 4096 workspaces; the stacks of one
  server share it, each taking free subnets.
- Each hub has one interface per running workspace. A hub recreated reaches the
  workspaces again within the loop's interval, or at a workspace's next start.
- A workspace still reaches every port of the hubs and the internet, as before.
  Dev servers reach their owner through the Coder agent's tunnel (`coder_app`), not
  the bridge, so no template change was needed for them.
- A project generated before this refuses `abi deploy local` until `--regenerate`
  (`outdated_stack`: "coding workspaces share one network"); `abi deploy dokploy`
  rewrites its compose file. Running workspaces of the guard move to their own
  network at its first loop (their address changes; the Coder agent reconnects),
  except those made with the old template's hostname (their workspace name), which
  is nearly all of them: the loop leaves them on `coding`, logs each once ("left as
  it is ... rebuild the workspace"), and they never start again through the guard.
  Coder makes a new container at each start, from the new template, so a stop and a
  start moves each. Until then they share `coding` with each other, as before the
  upgrade.
- A container name of more than 63 characters is no DNS label: the API cannot reach
  that workspace's sidecar by its name (true before this too; the naming scheme,
  `coder-<owner>-<workspace>`, is #917's, with Cn5). Without a hostname, such a
  workspace still builds and starts.
- CI jobs still share the `ci` network with Forgejo, one job at a time
  (`capacity: 1`).
- Tests: `deploy/docker_guard_isolation_test.py` (the policy against a fake daemon
  that keeps networks), `deploy/coding_stack_test.py` (the guard's settings in both
  stacks, the templates' names, `outdated_stack`), and
  `deploy/docker_guard_isolation_e2e_test.py` (`ABI_DOCKER_GUARD_E2E=1`, on Docker:
  through a guard that shares `coding` one workspace reaches another's dev server;
  through `coder-docker` it reaches no other workspace by name or address, still
  reaches coderd, Forgejo and the API, the API reaches every sidecar, the hubs keep
  their default route, a hostname naming another container or a second `name` is
  refused, the loop moves an older workspace but not one whose hostname names
  another container, a recreated hub rejoins, a removed workspace's network goes;
  with `terraform` on `PATH`, the template's container block applies through the
  guard with a 71-character name and plans no change).

## Decision: pinned inputs, images without secrets, a trusted project's CLI (#915)

Decision:

- Every image a stack pulls is named by its version and its digest. The local and
  Dokploy templates take their third-party images from
  `deploy/templates/images/docker-compose.yml` (`{{ IMAGES.<name> }}`), a plain
  compose file Dependabot's `docker-compose` ecosystem reads (it loads each file as
  YAML, so it cannot read the Jinja templates). The repository's
  `docker-compose.yml` and the Nexus development stack hold their pins directly. No
  service has `pull_policy: always`.
- Nexus web is the project's own image: `NEXUS_WEB_TAG` defaults to the `naas-abi`
  release installed with the CLI (`deploy/images.py`), in the form of its git tag,
  which the release workflow publishes the image under (`1.0.6.dev1` installed is
  `1.0.6-dev.1`; `release_tag`). It is read when a deploy applies the `.env`
  defaults (`default_env_values`), never at import: `abi --help` needs no
  `naas-abi` metadata. `abi deploy local` and `abi deploy dokploy` move a `.env` off
  `latest` (or `stable`) to it; a release the project chose stays.
- Every Dockerfile starts from a pinned image and runs nothing it downloads
  unchecked: uv comes from its image (`FROM ghcr.io/astral-sh/uv:<version>@<digest>
  AS uv`, then `COPY --from=uv`; Dependabot reads `FROM` lines only), the AWS CLI and
  OpenCode are one release each, checked against its sha256 (the AWS files were
  checked with the AWS CLI team's GPG key when the release was chosen: a GPG check at
  build time fails once the key's published expiry passes). No `curl | sh`.
- Fuseki is built from `.deploy/docker/fuseki` in every stack (Fuseki 5.6.0 on the
  pinned `stain/jena-fuseki:5.1.0` base): the repository's stack and Dokploy too,
  which renders the files.
- The project image (`abi new project`'s Dockerfile, built by `abi deploy naas` and
  `abi deploy dokploy`) runs the engine as `abi` (uid 10001), installs with
  `uv sync --locked`, and owns `/app`, `/var/lib/abi-secrets` and
  `/var/cache/huggingface` (`HF_HOME`). On Dokploy the `abi-volumes` one-shot gives the
  engine's volumes to uid 10001 before `abi` and `dagster` start, so a volume made when
  the engine ran as root stays writable.
- The project's `.dockerignore` keeps out every `.env` and `.env.*` (but
  `.env.example`), `.abi-backups`, `.abi/dev`, `.abi/stack` and `*.pem` / `*.key`, at
  any depth (`build_context.py`; a pattern without `**/` matches at the root only),
  as the last lines of the file. `abi deploy dokploy` and `abi deploy naas` add the
  block to an older project. `docker login` reads the registry password on stdin.
- No secret goes on a command line, which every user of the host reads (`ps` lists
  the processes of every container): Fuseki's health check, its compaction sidecar
  and the backup scripts give curl the credential in its config on stdin (`-K -`);
  `bootstrap-coding.sh` does the same for Coder's and Forgejo's tokens
  (`curl_auth`; `curl_auth_body` when a body takes stdin, the header then in a
  0600 file removed after the call) and registers the runner with
  `--secret-stdin`. Forgejo's CLI takes a password as an argument only: the admin
  is made with a random password, then gets `FORGEJO_ADMIN_PASSWORD` through the
  API as the admin token, at each start until Forgejo took it once
  (`FORGEJO_ADMIN_PASSWORD_SET=1` in the coding secrets file). An admin that
  exists already, or a start Forgejo did not answer, is covered the same way;
  `CODING_INIT_STRICT` (Dokploy) fails while it is not set.
- Inside a project, `abi` runs the project's own CLI (`uv run --project`, which
  installs and runs the project's code) only for a project in the user's list
  (`$XDG_CONFIG_HOME/naas-abi/trusted-projects`): `abi new project` adds the one it
  makes, `abi trust` adds one. Elsewhere the installed `abi` runs the command, with a
  notice on stderr (none for `abi trust` itself). `[tool.uv.sources]` alone marks no
  ABI project. In the project's own environment (`uv run abi`, a venv inside the
  project or the `.venv` of the uv workspace it is a package of) nothing re-runs.
  `abi new project` goes on, with a warning, when the list cannot be written.
- `outdated_stack` checks the images of the stack's own services only (the image
  names of `templates/images` and the stain Fuseki) and names the unpinned ones: an
  image the templates never name is a service of the user's, theirs to pin. The
  headscale service a later `--with-headscale` adds takes the pinned image too.

Consequences:

- Dependabot proposes the image updates: `templates/images/docker-compose.yml`, the
  root and Nexus compose files (`docker-compose`), and every Dockerfile directory
  (`docker`). A major Postgres, Redis or RabbitMQ release never comes as a pull
  request (their volumes need a migration). The AWS CLI and OpenCode releases are
  updated by hand: version and both sha256 in every Dockerfile that installs them.
- The engine of `abi deploy local` and of the repository's stack still runs as root:
  it mounts the project (`.:/app`) and rewrites its `.env` in place, and files earlier
  runs made are root's. Those stacks run on the operator's machine; the images that
  carry their code (project, release, IdP, MCP, Nexus) run as a user of their own.
- A project generated before this refuses `abi deploy local` until `--regenerate`
  (`outdated_stack`: "the stack pulls its images by tags that move (<images>)"). Its
  Dockerfile is the project's and is not rewritten: copy the template's to get the
  pinned inputs and the `abi` user. A project image now fails to build when `uv.lock`
  is out of date.
- After an upgrade, `abi` in an older project prints the notice until `abi trust`.
- On an older coding stack, the first start after the upgrade sets
  `FORGEJO_ADMIN_PASSWORD` on the admin once: a password changed in Forgejo since is
  replaced that one time.
- The coding bootstrap needs a Forgejo whose `forgejo-cli actions register` has
  `--secret-stdin`: the pinned 9.0.3 has it (checked on that image).
- Tests: `deploy/supply_chain_test.py` (every compose file and Dockerfile, Dependabot,
  the non-root images), `deploy/build_context_test.py` (Docker's pattern rules; with
  `ABI_DOCKER_BUILD_E2E=1`, a real build), `deploy/secrets_off_argv_test.py`,
  `bootstrap_test.py`, `tests/unit/test_secrets_off_argv.py`,
  `tests/unit/test_container_scan.py`.

## Decision: the admin tokens of the coding stack

Audit #904, Hn10. `abi` held a Coder owner token of one year and a Forgejo admin token
of scope `all`.

Decision:

- `coding-init` (`bootstrap-coding.sh`) mints the Forgejo admin token with the scopes
  abi uses: `write:admin` (users), `write:organization`, `write:repository`,
  `write:issue` (pull request comments) and `read:user`. It records them as
  `FORGEJO_ADMIN_TOKEN_SCOPES`. A token without that record is replaced only when
  Forgejo lists it with scope `all` (an older bootstrap's, found by its last eight
  characters among the admin's tokens, `fj_token_scopes`); an operator's own token is
  kept and recorded as `own`, and one Forgejo does not describe is kept and read again
  at the next start. Known limits: the lookup signs in with `FORGEJO_ADMIN_PASSWORD`,
  so once that password is changed in Forgejo the answer is always "not described"
  and an older `all` token is never replaced (replace it by hand); and a token minted
  with an older list of scopes than `FJ_SCOPES` is kept.
- Coder admin tokens live 30 days (`CODER_MAX_ADMIN_TOKEN_LIFETIME: "720h"`).
  `coding-init` mints a new one at each start when the stored one ends within ten
  days, Coder refuses it, or it has the one-year lifetime of before
  (`coder_token_current`). `coding-token-renew` (both stacks) runs the same script in
  its renewal loop (`CODING_RENEW_LOOP=1`, every six hours, no Docker socket, nothing
  else), so the copy `abi` reads at its start stays current however long the stack
  runs. The engine also renews its own in the process before it ends (core
  `coding_environment/AGENTS.md`).

Consequences:

- A replaced token stays valid until its own end: once `abi` has restarted on the new
  one, delete the old one (Coder: the owner's tokens, `nexus-admin-*`; Forgejo: the
  admin's applications, `nexus-*`). `coding-init` says so in its log.
- `coding-init` waits for Coder at each start (it reads the token's end), up to three
  minutes when Coder is down.
- A project generated before has no `coding-token-renew`: `abi deploy local
  --regenerate` (or a new `abi deploy dokploy`) adds it; until then, `abi deploy`
  within 20 days of the token's end keeps it current.
- Tests: `deploy/coding_stack_test.py` (scopes, lifetime, `coder_token_current`, the
  renewal service and its loop).

## Decision: the platform administrator and the tailnet

Decision:

- `abi new project` asks for the platform administrator's address (`--admin-email`) and
  writes it into `config.yaml` and `config.local.yaml` (`users:`, `owner_email`). An
  address whose domain receives no mail (`example.com`, `.test`, `.invalid`, ...,
  `is_placeholder_address`) is accepted with a warning: it works with `abi dev`, where
  codes are files. `abi deploy local` and `abi deploy dokploy` refuse a config that makes
  one a superadmin (`refuse_placeholder_admins`), and the Nexus API logs a warning at
  start for each (`org_seed.warn_on_placeholder_superadmins`).
- The headscale `abi deploy local --with-headscale` renders applies `acl.hujson`, which
  allows no connection until rules are added; its metrics listen on the container's
  loopback, its gRPC admin API on loopback without plaintext (the CLI uses the unix
  socket), and only its HTTP port is published, on 127.0.0.1, behind Caddy.

Consequences:

- Scripts that run `abi new project` pass `--admin-email` (`scripts/cli_smoke.sh`).
- Tests: `new/project_test.py`, `deploy/local_test.py`, `deploy/stack_access_test.py`.

## Decision: no shared deployment key (`ABI_API_KEY`)

The CLI generated `ABI_API_KEY`, one key for all callers of a deployment, into `.env`
(`abi dev up`, `abi deploy local`, `abi deploy dokploy`). Each caller now uses its own
credential, and IAM decides each call (#1354):

- a script or an agent caller: a personal key `abi_pk_` (Nexus, Account, API keys), to
  Nexus `/api/v1/chat/completions`, `/api/workflows` or
  `/api/workspaces/{workspace_id}/workflows`;
- an app: an app or preview link `abi_gk_` (`POST /api/apps/access-token`);
- an engine process: an engine token.

Decision:

- `abi dev up`, `abi deploy local` and `abi deploy dokploy` generate no `ABI_API_KEY`, and
  pass none to a process. `ensure_api_key` and `API_KEY` are gone from
  `admin_credentials.py`; `_SHIPPED_DEFAULTS` stays for the data services and RabbitMQ.
- A `.env` that has an `ABI_API_KEY` line keeps it as it is: the CLI does not delete a
  line a person wrote. `abi deploy local --regenerate` keeps it under "Preserved custom
  values"; `abi deploy dokploy --regenerate` keeps it like any key it does not generate.
- The repository's templates, configs (`config*.yaml` `deploy.env`), `docker-compose.yml`,
  Caddyfiles, `Makefile` and workflows do not name the key. `scripts/publish_remote_agents.py`
  (the old Naas-space flow, which put the key in a `?token=` URL) is deleted, with its
  `make publish-remote-agents` targets.

Consequences:

- An existing line is ignored. Remove it by hand once no old caller sends it.
- A project config that still reads `{{ secret.ABI_API_KEY }}` renders only while `.env`
  holds the line: remove the reference from the config.
- Tests spell the name in two parts, so `git grep -i abi_api_key` finds only this text and
  the CHANGELOGs in the CLI. `repository_stack_test.py` fails if the repository's root
  files, `.github/`, `scripts/`, `docker/` or the CLI name it again.
- Tests: `admin_credentials_test.py`, `dev_test.py`, `deploy/local_test.py`,
  `deploy/dokploy_test.py`, `repository_stack_test.py`.
