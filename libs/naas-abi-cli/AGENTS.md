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
| `naas_abi_cli/cli/bootstrap.py` | Inside a project, `abi ...` re-runs as `uv run --project <root> abi ...`: the project's own CLI version runs |
| `naas_abi_cli/cli/new/` | `abi new project/module/agent/app/...`; templates in `new/templates/` |
| `naas_abi_cli/cli/dev.py`, `dev_modules.py`, `dev_supervisor.py` | `abi dev up/down/status/logs/ports`: native processes, per-project port offsets, state in `<project>/.abi/dev/` |
| `naas_abi_cli/cli/stack*.py` | `abi stack ...`: the Docker Compose stack |
| `naas_abi_cli/cli/deploy/` | `abi deploy local/dokploy/naas`; templates in `deploy/templates/` |
| `naas_abi_cli/cli/iam.py` | `abi iam ...`: service accounts, keys, module manifests, invitations, IdP group bindings; also `provision_dev_modules` for `abi dev up` |
| `naas_abi_cli/cli/user.py`, `org.py`, `workspace.py`, `nexus_client.py` | `abi user/org/workspace ...`: HTTP admin client of a running Nexus; `abi user migrate` |
| `naas_abi_cli/cli/dev_mail.py` | `abi dev code`: reads the newest sign-in code from `storage/email` |
| `naas_abi_cli/cli/dev_modules.py` | SDK modules and the built-in IdP under `abi dev up`: their environment and keys |
| `naas_abi_cli/cli/admin_credentials.py` | Per-project secrets generated into `.env` (API key, IdP client secret, broker passwords, auth-callout seed) |
| `naas_abi_cli/cli/local_operator.py`, `engine_role.py` | Who a command that loads an engine runs as (`engine`), and whether it serves or is a client |
| `naas_abi_cli/cli/utils/Copier.py` | Renders a template tree (Jinja in file names and contents) |
| `naas_abi_cli/cli/slides_chromium.py` | Chromium for the Nexus Slides render check: naas-abi's `slides-chromium` for `abi deploy local`, the headless shell for `abi dev up` |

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
| `migrate-org-access --dry-run [--database-url URL] [--json]` | What Nexus's conversion of each organization's access still in an older form (`organization_allow_lists_v1`, #2137: the wildcards `Modules` and `Features` become an allow-list) would write, per organization: the module items and features added, what its Denies take out, the statements dropped. The module items are those the project's IAM names and the workspaces offer (no module is loaded; Nexus also counts what the engine lists), the features the project's `nexus_config.feature_flags`; writes nothing. Without `--dry-run` it refuses: the conversion runs at Nexus's start |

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
  in-engine templates are unchanged. The SDK's rules for these classes (names, building,
  `expose_workflow`) are in `libs/naas-abi-sdk/AGENTS.md`; the module template's
  `workflows/`, `pipelines/` and `integrations/` folders each carry an `AGENTS.md`.
- Messages tell the user the next command to run; failures raise
  `click.ClickException` with what to do, never a traceback.
- Generated projects need Python 3.12+. A NATS project resolves the framework from
  its `.abi` submodule (`use_local_abi_sources`) until proto and the SDK are on PyPI.

## Decision: what the Compose stacks publish, and their data services' credentials

Decision:

- Only the edge faces the network: Caddy's 80 and 443 in `abi deploy local` and the
  repository's `docker-compose.yml`, Traefik in `abi deploy dokploy`, which publishes no
  port. Every other published port is bound to `127.0.0.1`, for tools on the same
  machine (`abi user` on `localhost:9879`, `psql`, the Fuseki backup script). Workspaces
  reach coderd as `http://coder:7080` on the stack network.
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

## Decision: enrolled machines on Dokploy (the `nats-ws` relay)

Context: enrolled machines connect to the broker's WebSocket listener at
`wss://<PUBLIC_API_HOST>/nats` (`nats.conf`, port 8080, `no_tls`; the auth callout
admits `machine/` accounts only there). Dokploy's Traefik reaches only containers on
the external `dokploy-network`, which every stack on the server shares. A container on
two networks looks up a bare name on the network whose name sorts first, so `nats` on
`dokploy-network` would let the other stacks reach its client port (4222), and their
engines, which call `nats:4222` by its bare name, could pick this broker.

Decision:

- `nats` never joins `dokploy-network`. In NATS mode, `abi deploy dokploy` renders the
  listener in `nats.conf` (internal, no host port) and a relay service, `nats-ws`: one
  `caddy reverse-proxy --from :8080 --to ${ABI_STACK_NAME}-nats:8080` line (the Caddy
  image tag of `abi deploy local`, no config file, plain HTTP: TLS ends at Traefik).
- The relay joins `dokploy-network` and the internal network `nats-ws`, which only it
  and `nats` join. It calls the broker by the stack-unique alias
  `${ABI_STACK_NAME}-nats` on that network, never by `nats`, a name another stack's
  service can hold on `dokploy-network`. It forwards to the WebSocket port only.
- It is off by default: `profiles: ["machines"]`, as `mcp-server` has `["mcp"]`. The
  operator adds `machines` to `COMPOSE_PROFILES` in Dokploy's Environment tab. Without
  it there is no `/nats` router.
- Traefik: router `${ABI_STACK_NAME}-nats`, ``Host(`${PUBLIC_API_HOST}`) &&
  Path(`/nats`)`` on `websecure`, priority 1000, above the API router (whose priority
  is the length of its rule).
- The relay has no `env_file`, no environment, no secret, no volume (the image's
  `/data` and `/config` are `tmpfs`) and no published port.
- Classic mode (RabbitMQ) has no listener and no relay.

Consequences:

- Other stacks on the server can reach the relay on `dokploy-network`, as Traefik
  does. That is the public way in: the callout admits machine keys only.
- NATS does not read `X-Forwarded-For`: the broker and the callout see the relay's
  address, not the machine's.
- Tests: `deploy/dokploy_test.py`, `deploy/stack_access_test.py`.
## Decision: Jaeger in the Compose stacks, traces on disk for 7 days

Decision:

- The repository's `docker-compose.yml` (`abi stack start`), the `abi deploy local`
  template and the `abi deploy dokploy` template run a `jaeger` service by default (no
  profile): Jaeger v2, a pinned `jaegertracing/jaeger` tag. Its config is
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
  which only the engine joins: `abi` (the engine and the Nexus API). Remote modules, the IdP, mcp-server and nexus-web are on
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

- Coding workspaces join the `coding` network (`CODING_WORKSPACE_DOCKER_NETWORK`,
  `<project>_coding`, `${ABI_STACK_NAME}-coding` on Dokploy): coderd, Forgejo and the
  API, which calls each workspace's exec sidecar by container name. No data service is
  on it. CI job containers run on the `ci` network (Forgejo only) with
  `docker_host: "-"`, so no job gets the Docker socket.
- The workspace template (`.deploy/docker/coder_prototype/*/main.tf`) starts
  code-server on `127.0.0.1` (the Coder agent proxies it behind Coder's sign-in), keeps
  the system's trust store as the image ships it, maps no host address, and fixes
  `docker_network` at creation (`mutable = false`). Nexus sets it from its
  configuration: `POST /api/coding-environments` takes only the template parameters
  in `CLIENT_TEMPLATE_PARAMS` (`dev_port`) from the client and refuses any other.
- Coder's owner exists before coderd serves anyone: the `coder-owner` one-shot runs
  coderd on its own loopback, creates the owner from `CODER_ADMIN_*`, and exits;
  `coder` starts once it succeeded. coderd runs as its own user and provisions
  through `coder-docker`, a Docker API proxy limited to containers, images, networks
  and volumes (no exec start, no swarm, no secrets) on an internal network.

Consequences:

- `abi deploy local` moves an older project's `CODING_WORKSPACE_DOCKER_NETWORK` off
  `<project>_abi-network`; workspaces made before keep their network until rebuilt.
- coderd can still create containers through `coder-docker`: that is its job. The proxy
  keeps the rest of the Docker API from it.
- Tests: `deploy/coding_stack_test.py`; the route's in
  `coding_environment__primary_adapter__FastAPI_test.py`.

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
- an app: an app or preview link `abi_gk_` and its cookie (`POST /api/apps/access-token`);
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

## Decision: Chromium in every image that runs the Nexus API (Slides render check)

Every Slides create and save goes through the render check, a headless Chromium
(`naas_abi/apps/nexus/slides/`, `docs/adr/20261223_nexus_slides_render_check.md`). It is
blocking: without a Chromium, the API answers 503. Only the repository's
`docker/images/Dockerfile`, which nothing built, installed one, so a project made with
`abi new project`, or deployed with the CLI's templates, could not use Slides (#2201).
The repository's own API images (`.deploy/docker/images/Dockerfile`,
`docker/images/Dockerfile.linux.x86_64`) now use these templates' lines
(`tests/unit/test_slides_chromium_image.py`).

Decision:

- The images the templates build install Playwright's headless shell and its system
  libraries in `PLAYWRIGHT_BROWSERS_PATH=/ms-playwright`, with the playwright version
  the project's `uv.lock` pins: `abi new project`'s `Dockerfile` (which `abi deploy
  dokploy` builds) runs the venv's playwright after `uv sync`; `abi deploy local`'s
  `.deploy/docker/images/Dockerfile`, built before the mounted project's venv is
  synced, reads the version from `uv.lock`; `Dockerfile.linux.x86_64` runs the venv's.
- Where the API runs as root (the first two), the image also creates the system user
  `chromium` and installs `slides-chromium` at `/usr/local/bin/slides-chromium`, as the
  repository's root API image does: the browser never runs as root. The headless shell
  is found as `chrome-headless-shell` or `headless_shell` (Playwright's name before its
  Chrome for Testing builds, 1.49 for one, which a project's lock may pin: naas-abi
  allows `playwright>=1.49`), and the build stops with a message when there is not
  exactly one. The script has one copy, in the naas-abi package
  (`naas_abi/apps/nexus/slides/slides-chromium`): the project image takes it from its venv, and `abi deploy local` copies the CLI's naas-abi one into
  `.deploy/docker/images/` (`slides_chromium.install_script`).
- The API's container runs with `chromium-seccomp.json` (#2281): Docker's default
  seccomp profile plus the user namespaces Chromium's sandbox needs, nothing else. One
  copy, `deploy/templates/local/docker/chromium-seccomp.json`: `abi deploy local` ships
  it with its templates, `abi deploy dokploy` with its `.deploy/docker` files
  (`_LOCAL_FILES`), and the `abi` service of both compose templates sets `security_opt:
  ["seccomp=./.deploy/docker/chromium-seccomp.json"]`. Rules, trade-off and upgrade of
  older deployments: `docs/adr/20261223_nexus_slides_render_check.md`, D9.
- `abi dev up`, when it starts the api on a machine with no Chrome or Chromium
  (`SLIDES_CHROMIUM` or one on `PATH`) and no headless shell for the project's
  playwright, runs `uv run python -m playwright install --only-shell chromium` once, and
  stops with that command (and `--with-deps` for the system libraries) if it fails. A
  project without playwright (no naas-abi) is left alone.

Consequences:

- Upgrading a project made before this: `abi deploy local --regenerate` renders the new
  `.deploy/docker/images/Dockerfile` and copies `slides-chromium`; then rebuild
  (`docker compose build abi`). For `abi new project`'s `Dockerfile` (Dokploy), copy the
  two Chromium steps of `naas_abi_cli/cli/new/templates/project/Dockerfile` into the
  project's own `Dockerfile`. Until then, Slides answers 503.
- The images grow by the headless shell and its libraries (about 440 MB, measured on
  the local image). Rebuild the local image when the lock moves playwright: its shell
  must be the build the venv's playwright drives.
- With the profile, the browser runs in its sandbox: as `chromium` in the root images,
  as `abi` in `Dockerfile.linux.x86_64`, whose API is not root. Without it (Docker's
  default profile, a deployment made before #2281) it runs unsandboxed, sealed, logged
  at each launch; saves never fail for it.
- Tests: `slides_chromium_test.py` (the templates against the repository image's rules,
  the shell lookup under either name, the copy, `abi dev up`), `deploy/local_test.py`
  and `deploy/dokploy_test.py` (the profile and `security_opt`), `dev_test.py`; the CLI's tests stub the install
  (`naas_abi_cli/cli/conftest.py`).
