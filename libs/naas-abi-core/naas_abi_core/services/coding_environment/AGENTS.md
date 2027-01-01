# CodingEnvironment Service - AGENTS.md

## Purpose

Provision and manage environments through interchangeable providers: the sandboxes of
the agent sessions (OpenShell), and what a module asks for. The Code, Documents, Sheets
and Slides pages of Nexus start none: they read and write the forge (`source_control`).

## Files

- `CodingEnvironmentPorts.py`: port, value types, and domain errors.
- `adapters/secondary/OpenShellSandboxPolicyWriter.py`: the sandbox policy
  writer of the OpenShell adapter (`UpdateConfig`), and the sandboxes'
  draft policies (the access requests of `agent_session`).
- `CodingEnvironmentService.py`: service orchestration and event publication.
- `CodingEnvironmentFactory.py`: composition helpers.
- `adapters/primary/`: NATS RPC server.
- `adapters/secondary/`: local/provider implementations and NATS RPC client.
- `tests/`: generic adapter contract tests.

## Port

Implement every abstract method of `ICodingEnvironmentAdapter` in `CodingEnvironmentPorts.py`.
Keep provider dependencies in secondary adapters and preserve typed domain errors.

`list_all_environments()` is the platform admin view (the Nexus System app): every
user's workspaces. Coder pages `GET /workspaces` with the admin token; in-memory and
local-directory list every record; compose returns its one shared editor.
`WorkspaceStatus` carries `owner`, `template` and `created_at` when the backend knows
them (`""`/`None` otherwise); keep filling them in new adapters.

## Service API

`CodingEnvironmentService(adapter)` authorizes each operation (below), delegates to the port and publishes domain events.
See its public methods for orchestration beyond the adapter contract.

## Authorization

Every operation is checked inside `CodingEnvironmentService` (`iam_catalog.py`)
once the service is wired with IAM, so in-process and NATS callers are checked
alike. A NATS facade is not wired and checks nothing itself: the owner it calls
does. The guard is described in [`services/iam/AGENTS.md`](../iam/AGENTS.md)
("Enforcing in a domain service"). An environment is a personal resource: a role
reaches it only through its owner, as `environment/${principal.id}/*`.

| Level | Action: resource (NATS subject: the operation under `abi.svc.coding_environment.v1.`) |
|---|---|
| list | `ListTemplates`: each `template`; `ListEnvironments`: each `environment` of the user |
| read | `GetStatus`, `GetLogs` (deprecated: nothing calls it): `environment` |
| write | `GetAccess` (returns a credential), `Start`, `Stop`, `Delete`: `environment`; `Provision`: `environment/<the call's user>/-` (creates); `Exec` (`open_process`, `credential_placeholder`, `set_git_identity`), `GrantSecret` (`grant_secret`, with `secret:Use` on the key; `grant_credential`, `grant_login` (to a sandbox of the login's owner only), `rotate_credential`, `revoke_credential`, `credential_grants`): `environment`, in process only (no NATS subject) |
| admin | `ListAllEnvironments`: each `environment`; `EnsureUser`: `coder_user/<principal id>` |

- **Resources.** `environment/<owner principal id>/<environment id>` is personal,
  placed in the container of the call when provisioned; `template/<id>` and
  `coder_user/<principal id>` are platform-level.
- **The principal is the call's**, never a request field: the call's user, or the
  actor when the call is on behalf of no one. `user_id` and `external_id` in
  requests are ignored: `ensure_user` binds the orchestrator user to the principal
  (`ICodingEnvironmentAdapter.find_user`; local adapters use the principal itself,
  Coder keeps the binding for the process, re-made by every `ensure_user`), and
  `provision`, `list_environments` and `get_access` act for that user. An
  existing orchestrator account is the caller's only when bound to it, or when it
  predates the binding and a first party (`api`, `engine`) vouches for the email
  it carries; an administrator account is never handed over, nor one bound to
  another principal (`AccessDeniedError`).
- The proto's `workspace_id` field is the environment id.
- **The owner of an environment** comes from the orchestrator's records: the
  environments it lists for the owner's orchestrator user (cached per process). An
  environment whose owner the service cannot tell is named with owner `-`, which
  only grants on every environment reach.
- `Provision` is checked on `environment/<principal>/-` as placed (the create rule); the new
  environment is then placed in the container of the call. A container IAM does
  not know is refused as not found.
- `list_environments` keeps the caller's own; `list_all_environments` needs the
  admin `ListAllEnvironments`. `get_runtime_binding` returns a credential, so
  it needs `GetAccess` (None when denied).
- Wire codes `PERMISSION_DENIED` and `NOT_FOUND`; an invisible environment is
  `WORKSPACE_NOT_FOUND`.
- Audit events go through `EventService.emit`. `Exec` records
  `SandboxProcessOpened` (the program's base name, the number of arguments and
  the tty flag; never the arguments or the environment). `GrantSecret` records
  `CredentialGranted` (`kind` secret, credential or login, and its `source`: the
  key or the caller's label), `CredentialRotated` and `CredentialRevoked`; never
  a value.
- Tests: `tests/coding_environment_authorization_test.py` (the
  `AuthorizationContract` for `GetStatus` and `Provision`, ownership, placement)
  and `tests/coding_environment_sandbox_test.py` (`Exec`, `GrantSecret` with
  `secret:Use`, the git token of a clone).

## Adapters

OpenShellAdapter (sandboxes, below), CoderAdapter, CodeServerComposeAdapter, LocalDirectoryAdapter, InMemoryAdapter, plus `CodingEnvironmentSecondaryAdapterNATSClient`.

- **Names.** `provision` takes an environment name of lowercase letters, digits
  and `-` (`environment_name_ok`), whoever calls; anything else is
  `InvalidRequestError` (422).
- **`local_directory` is single-user development only.** It runs each workspace
  on the engine host, as the engine's own OS user: no sandbox. It must be turned
  on with `single_user_development: true` (the engine configuration and the
  constructor refuse it otherwise), ABI's `config.yaml` does not select it, and
  it serves one user (another user's `provision` is `AccessDeniedError`). Its
  checkouts stay under `workspaces_root/<user>/<name>`, an existing directory is
  never replaced, and it clones only the platform's forge: an `<owner>/<name>` of
  the local git root (`repos_root`) or of `forge_url`. The sidecar starts with
  an allow-listed environment (`naas_abi_core.utils.process_environment`) and a
  home of its own under `workspaces_root/<user>/.home/<name>`, never the
  engine's: the engine's environment (its provider keys included) does not
  reach it. Tests: `adapters/secondary/LocalDirectoryAdapter_test.py`.
- **Retired settings.** The adapter no longer starts a coding harness (agent
  sessions replaced it). `harness`, `harness_port_start`, `harness_port_end`,
  `opencode_bin`, `opencode_model` and `opencode_startup_timeout` in its
  configuration are accepted and ignored, with one warning each per process
  (`engine_configuration/utils/RetiredKeys.py`); remove them.
- **A failed provision leaves nothing.** Once `provision` has made the checkout,
  any failure (port, clone, sidecar, the record) stops what it started and
  removes the checkout and the home: the name provisions again.
- **Network settings pass.** The allow-list keeps proxies (`HTTP(S)_PROXY`,
  `ALL_PROXY`, `NO_PROXY`) and certificate authorities (`SSL_CERT_FILE`,
  `SSL_CERT_DIR`, `REQUESTS_CA_BUNDLE`, `CURL_CA_BUNDLE`, `NODE_EXTRA_CA_CERTS`).
  Proxy URLs pass without their `user:password@`: a proxy that needs
  credentials is configured for the runtime itself, never with the engine's.
Unsupported methods must explicitly raise `NotImplementedError`.

## OpenShell sandboxes

`adapters/secondary/OpenShellAdapter.py`, engine adapter key `openshell`, needs
the `openshell` extra (`naas-abi-core[openshell]`, which installs
`naas-abi-sdk[openshell]`: the `openshell` package at one exact version, whose
gRPC stubs are a private module of the package). The gateway client is the
SDK's `naas_abi_sdk.openshell` (mTLS, workspaces, sandboxes, the policy,
providers and profiles, commands, process streams with the run wrapper and its
guardian), shared with the node of an enrolled machine (`naas_abi_sdk.node`);
the adapter keeps tenancy, names and labels, templates, the clone, grants and
the port's errors (`_port_error`). Each environment is one OpenShell sandbox.
The adapter implements `ISandboxAdapter`: the base port plus a typed process
stream, credentials and a clone.

```yaml
coding_environment_adapter:
  adapter: openshell
  config:
    gateway: "openshell-gateway:17670"
    ca_cert_secret: OPENSHELL_CA_CERT          # secret keys, never the PEM
    client_cert_secret: OPENSHELL_CLIENT_CERT
    client_key_secret: OPENSHELL_CLIENT_KEY
    templates:
      - id: agents
        image: "ghcr.io/jupyter-naas/abi/agent-sandbox@sha256:<digest>"
    git_url: "https://forge.example.com"       # the forge, as the sandbox reaches it
    forges:                                    # source_control's named forges
      github:
        git_url: "https://github.com"
      gitlab:
        git_url: "https://gitlab.com"
        token_secret: GITLAB_BOT_TOKEN         # only for a forge with no repository token
    egress:                                    # the allow-list
      - host: pypi.org
        binaries: [/usr/bin/python3]
    blocked:                                   # the platform's blocks (host, port: none for every port)
      - host: host.openshell.internal
```

- **Identity.** One mTLS client certificate. The CA, the certificate and the
  key are read by name from the secret service, as the engine
  (`CodingEnvironmentService.set_services` hands the adapter a reader), once
  per adapter and off the event loop: a new certificate needs a restart. A
  value is PEM, or base64 of PEM for a one-line `.env`. No value is in the
  configuration, a log or an error (an error text is scrubbed before it is cut).
- **Tenancy.** One OpenShell workspace per ABI workspace (from the container
  of the call), named by a hash (OpenShell names are DNS labels of at most 19
  characters), with labels `abi.managed`, `abi.org`, `abi.workspace`. ABI's
  members are not synced: the engine is the only actor in the gateway's
  workspaces. On a gateway with OIDC (Kubernetes), the engine is an mTLS
  operator (`OU=operator`, `GetCurrentUser` gives the role `operator`), an
  admin of every workspace: the adapter adds no member (a membership names only
  a subject, which an OIDC token with the same `sub` would hold). Another mTLS
  client (a gateway with the Docker driver and no OIDC) is added as each
  workspace's admin.
- **Names and ownership.** A sandbox is named by a hash of its organization,
  workspace, owner and name; its environment id is
  `<OpenShell workspace>.<sandbox>`. Labels (`abi.owner`, `abi.environment`,
  ...; a value that is not label-safe becomes a hash) select, annotations keep
  the ABI values. Ownership and lists are read from the gateway: a restart or
  another process finds them; the service reads the owner of a sandbox from
  the gateway too (`get_status`), not only from its cache. `ensure_user` and
  `find_user` return the principal id (no accounts in the gateway);
  `get_access` raises `NotImplementedError` (no editor URL).
- **A second provision** of the same name, by the same owner, in the same ABI
  workspace and work project, gives the existing sandbox (`find_sandbox`),
  started if it was stopped. A sandbox of another workspace, or of another
  project (or none), is never adopted: the project is part of the sandbox's
  name when the request names one, and `find_sandbox` checks the
  `abi.project` annotation too. So each sandbox keeps its own project's
  policy, and a block of one project always applies to its sandboxes. The existing
  sandbox keeps its clone: a `repository` asked again is not cloned, and no
  token is minted.
- **A purpose** (`provision(purpose=...)`, in process only: no NATS field sets
  it) marks a sandbox that the engine makes for its own use: the label
  `abi.purpose`, read back as `WorkspaceStatus.purpose` (`agent_session` marks
  its sessions' sandboxes `agent-session`, and its sweep deletes only those).
  A second provision adopts a sandbox only with the same purpose, or both
  with none; else `WorkspaceNameConflictError`. A purpose is 1 to 40
  lowercase letters, digits and `-`.
- **Images.** A template is an image pinned by digest
  (`<name>@sha256:<digest>`); a reference without a digest is refused, in the
  configuration and in the constructor. ABI's agent image is
  `docker/images/agent-sandbox`, for `linux/amd64` and `linux/arm64`,
  published by `.github/workflows/build_agent_sandbox_image.yml`: each
  platform builds on a runner of its own architecture and its CLIs must start
  (`--version`, ACP `initialize`); then one multi-arch index joins them, and
  the workflow prints the index digest. Use that digest: the runtime pulls the
  platform of its host. The CLI versions are in the image folder's
  `package.json`, with the sha512 of each package (both architectures'
  binaries too) in its `package-lock.json`, which `npm ci` checks.
- **Policy.** The adapter writes the whole policy at create: files read-write
  on `/sandbox` and `/tmp` only (not `/var/tmp`), the network denied except the
  `egress` hosts (by host, port and binary), the sandbox's own repository for
  `/usr/bin/git` (see "What git opens"), and
  the endpoints of the attached providers (for their binaries). The network
  part is the **composed sandbox policy** of the sandbox's organisation,
  workspace and project (`agent_session`'s `AGENTS.md`, "Sandbox policy"):
  `policy_base(repositories)` gives the base (the `egress` list as the platform's
  rules `abi_egress_<i>`, which a block removes; git's rule `abi_git` and the MCP
  endpoint `abi_mcp` as ABI's own, which no block removes; the `blocked`
  list as the platform's blocks, checked at start as a `blocked` entry of a
  sandbox policy; a `public_only` rule, of an entry or a grant, is written
  with `allowed_ips` = `PUBLIC_ADDRESSES`, so its host never reaches a private
  address), and
  `composed_policy(placement, repositories)` asks the bound `SandboxPolicySource`
  (`use_sandbox_policy`). With no source, or no document, the policy is the
  one of earlier versions. The fixed part (filesystem, Landlock, process) is
  the same in each sandbox: the gateway refuses to change it on a live one.
  A denied connection becomes a pending chunk of the sandbox's draft policy:
  `agent_session`'s access requests (see "Drafts" below).
- **What git opens.** The repository of the sandbox's clone, and no other
  repository of its person. The token is a person's or the bot's, for each
  repository that they can write, so the network rule holds the limit.
  - The rule `abi_git` (`abi_git_<forge>` for a named forge) has **git's own
    routes** (`GIT_ROUTES`: `info/refs`, `git-upload-pack`, `git-receive-pack`,
    `info/lfs`) under `/<owner>/<name>.git/` and `/<owner>/<name>/`, with the
    whole path for groups in groups (`git_routes`). The forge's API is refused: a
    program that git starts, an alias or a hook, passes for git. A sandbox with no
    clone has no git rule.
  - A sandbox may do what its own rule **or** the profile of an attached provider
    allows, and all sandboxes of a workspace share the git profiles. So these
    profiles allow one path that no forge has (`GIT_CLOSED`). They must name the
    host and one rule: OpenShell 0.1.10 withholds the credential of a profile with
    no endpoint, and refuses an endpoint with no rule. With it, the token goes into
    the requests that the sandbox's own rule lets through (checked on a real gateway).
  - **The repositories** are in `abi.git-repositories` when they are not only the
    one of `abi.repository`. The policy and this annotation go in one write.
  - **A renamed repository** opens under its old and its present name.
    `use_repository_names` (set by the engine that serves) reads the present name at
    provision, at each start or adoption, and at a loan. A read that fails changes
    nothing. Git itself does not follow Forgejo's redirect for a **private**
    repository (it gets 401 first, then sends its POST to the old address): use
    `git remote set-url` with the present name.
  - **A loan** (`lend_git_credential`: a push for a person who left, a take-over)
    opens the repository of the loan alone, before the lender's token comes in. Each
    loan puts the forge's profile and the policy of the sandbox right first, also for
    the repository of the clone: the sandbox can be one of an earlier version. A
    profile or a policy that cannot be written gives no token.
  - **Sandboxes that run already** get the rule from the reconcile of the sandbox
    policies (each 5 minutes), which closes the profiles first. On a named forge, a
    sandbox made by an earlier version has no git between these two writes.
  - **LFS does not work in ABI's agent image**: it has no `git-lfs`, and git gives
    the pointer files. The rule has the routes of Forgejo and GitHub (`info/lfs`) for
    an image that has it. GitLab also serves the objects under
    `/<project>.git/gitlab-lfs/objects/`, which the rule does not open.
  - **A second repository** (a submodule, for example) is refused with 403, and no
    access request comes: OpenShell proposes nothing for a refused path of a host
    that is allowed. Do that work in a session of the other repository. An
    administrator can allow the forge's host for `/usr/bin/git` in the sandbox
    policy, but this opens **each** repository of the person, and the forge's API.
- **Project label.** A sandbox provisioned for a work project
  (`SandboxRequest.project`, set by the service from a `work:project` step of
  the call's container) has the label and annotation `abi.project`, besides
  `abi.org` and `abi.workspace`. A sandbox outside a workspace has none.
- **A policy that is not composed** at create (the Document Service is down,
  for example) is a `ProvisionFailedError` that names the sandbox: nothing is
  made.
- **Policy writer** (`OpenShellSandboxPolicyWriter.py`, the adapter's
  `sandbox_policy_writer()`; `agent_session` binds its source to it):
  - `live_sandboxes(container)` selects by labels: `abi.managed=true` and
    `abi.org` for an organisation, the workspace's OpenShell workspace for a
    workspace, and `abi.project` too for a project. It skips sandboxes that
    are deleting, a workspace not found, and sandboxes that are not ABI's.
    Each `LiveSandbox` has `backend_id`, the gateway's sandbox id
    (`metadata.id`): OpenShell's OCSF records name a sandbox by it
    (`agent_session/AGENTS.md`, "OpenShell's records").
  - `gateway_identities()` is the subject (CN) of ABI's client certificate
    (`OpenShellAdapter.operator_subject`, read from the secret once, with
    `cryptography`), as the gateway's records name ABI's calls: `<CN>` when
    ABI is an mTLS operator (an `Admin`), `user:<CN>` when it is not (a
    `User`: the Docker driver with no OIDC, checked on a live gateway). The
    OCSF receiver drops the gateway's records of ABI's own calls. A
    certificate that cannot be read gives none, and a warning without it.
  - `write(sandbox, policy)` calls `UpdateConfig` with the **full** policy
    (never a merge), `expected_resource_version` = the sandbox's
    `metadata.resource_version` as read, and the annotation
    `abi.policy-hash` = the composed hash. `ABORTED` (another writer changed
    the sandbox) and `NOT_FOUND` are a `PolicyWriteConflict`: the service
    reads the sandbox again, composes again and writes again, with a limit.
  - **A start writes the policy**: the service calls the adapter's
    `sandbox_started` after a start and when it takes a running sandbox again
    (`_adopt_sandbox`). It never raises.
  - **Drafts** (the connections a sandbox denied, for `agent_session`'s
    access requests): `drafts(sandbox)` reads the pending chunks
    (`GetDraftPolicy`, `status_filter: pending`) as `DraftChunk`s: the host,
    port, protocol and access of the proposed rule's first endpoint (an
    access preset `READ_ONLY`, `READ_WRITE`, `FULL`; `tcp` is `full`), its
    binaries, the binary that tried, the review token. A sandbox that is gone
    has none. `approve_draft(sandbox, chunk)` (`ApproveDraftChunk` with the
    chunk's review token: OpenShell merges the rule) and
    `reject_draft(sandbox, chunk_id, reason)` (`RejectDraftChunk`); a chunk
    that is not pending (`NOT_FOUND`, `FAILED_PRECONDITION`) is
    `DraftNotPending`. `watch_drafts(sandbox, after_cursor)` follows
    `WatchSandbox` (`follow_events`, `resume_after_cursor`): it gives the
    cursor of each `draft_policy_update`, and its `cursor` is the last event
    read, to resume after a dropped stream.
  - The SDK's `OpenShellClient.update_policy` sends the request;
    `named_rules` and `policy_of` build the policy from named rules. The fake
    gateway (`naas_abi_sdk.openshell.fake_gateway`) has `UpdateConfig`: the
    compare-and-set (`ABORTED`), a change of the fixed part
    (`FAILED_PRECONDITION`), the reserved `_provider_` names
    (`INVALID_ARGUMENT`), and `conflicts` and `failing_updates` for tests;
    and the drafts: `propose` (a pending chunk and its
    `draft_policy_update`), `GetDraftPolicy`, `ApproveDraftChunk` (the
    review token checked, the rule merged), `RejectDraftChunk`,
    `WatchSandbox` (resumes after a cursor; `cut_watches` drops the next
    streams with `UNAVAILABLE`).
  - **Binaries in OpenShell 0.1.10** (read in its source and docs, not
    checked on a live gateway): each `network_policies` rule needs a
    `binaries` list, and only the listed binaries reach its endpoints. A rule
    with **no binaries lets no process through** (the supervisor's Rego
    `binary_allowed` needs a match). A **glob path is accepted**: `*` is one
    path component, `**` any depth, matched against the process's path and
    its ancestors (`glob.match` with `/`). `/**` lets any binary through, so
    ABI writes `/**` for an allowed entry that names no binary, and a
    document that names binaries narrows the rule to them.
- **Provider profiles.** `naas_abi_sdk/openshell/profiles/*.yaml`, imported
  into each workspace, and updated when the gateway holds another one (see
  "Profiles that changed"): `abi-claude-code`,
  `abi-claude-code-subscription` (a person's own Claude subscription login,
  `CLAUDE_CODE_OAUTH_TOKEN` as a bearer `authorization` header,
  api.anthropic.com only, from `/usr/local/bin/claude`), `abi-codex`
  (an API key; with a `websocket` endpoint for `/v1/responses`, else Codex falls
  back to HTTPS), `abi-opencode` (OpenRouter, Anthropic or OpenAI key, and
  the three hosts: for a person's own grant), `abi-opencode-anthropic` (an
  Anthropic key, api.anthropic.com only: the model key slot of agent
  sessions' OpenCode program) and `abi-forgejo-git`, and `abi-mcp` (ABI's MCP route: a bearer credential
  `ABI_MCP_KEY` with a **stable placeholder**, its endpoint the host of the
  MCP URL; imported once `use_mcp_endpoint` sets it). A profile names binaries by their real path: OpenShell
  checks the kernel path of the process, not a link, so the image puts the real
  `claude`, `codex` and `opencode` binaries at `/usr/local/bin`.
- **Profiles that changed.** A host name of the forge or of ABI's API, or a
  rule, can change after a workspace has its profiles. `OpenShellClient.
  import_profiles` reads the profile that the gateway holds, and writes ABI's
  when it is another one, with the version that it read
  (`expected_resource_version`: OpenShell answers `updated: false` to an update
  without one, and changes nothing). A profile that changes meanwhile
  (`ABORTED`) is read and written again, five times. A refusal is logged with
  the workspace, the profile and the reason, the other profiles are written,
  and the caller gets `PROFILE_REFUSED`. It runs at a new sandbox (a refusal
  fails it), at a start (which goes on with a warning), and at the policy
  reconcile run (`refresh_backend`, for each of ABI's workspaces), so a sandbox
  that runs gets the new host with no step by hand; the gateway gives it to the
  sandbox in about 10 seconds. A grant puts right only the profile that it asks
  for: a refusal of another one does not stop it. **Nothing is remembered as
  done**: each of these reads the gateway, since another process with an old
  configuration, or a gateway restored from a backup, can bring back an old
  profile. While two processes with different hosts run on one gateway, each
  reconcile run writes its own; the one that stays corrects the last write.
- **Grants (`grant_secret`).** The service checks `GrantSecret` on the
  environment and `secret:Use` on the key, reads the value
  (`Secret.use`, never `Get`) and hands it to the adapter, which sends it only
  in `CreateProvider` and attaches that provider to the one sandbox, then
  waits until the sandbox has applied it (about ten seconds). The sandbox sees
  `openshell:resolve:env:...`; the proxy puts the value in at the profile's
  endpoints only. A second grant of the same variable replaces the first. The
  value is never returned, logged or in an error (gRPC error texts are scrubbed).
  A key with no value for the caller is `SecretNotGivenError`, an
  `AccessDeniedError` of its own: a refusal of the gateway is the plain one.
- **A caller's own credential** (in process only, for the engine's
  `agent_session`; see its `AGENTS.md`, "Sandboxes"):
  - `grant_credential(workspace_id, profile, env_var, value, label)`: a value
    that the caller made (an agent session's MCP key), not a secret of the
    secret service, in a provider of `profile` attached to this one sandbox
    (`GrantSecret`). `label` says where it comes from, never the value.
  - `grant_login(workspace_id, login_owner, profile, env_var, token, label)`:
    a person's own login, in a provider of `profile` attached to this one
    sandbox. `token` comes from `agent_session` (its `open_login`), never from
    a request: an object whose `reveal()` gives the value. Checks
    `GrantSecret` on the environment, and that the sandbox's owner as the
    gateway records it (its `abi.owner` label, read again at the call) is
    `login_owner`: a login never reaches another person's sandbox
    (`AccessDeniedError`). It never returns the value; its error texts are
    scrubbed of it and of `sk-ant-` forms, with no chained cause.
  - `rotate_credential(workspace_id, provider, value)`: a new value of that
    provider (`GrantSecret`), with OpenShell's `UpdateProvider`.
    `RotateProviderCredential` is not used: it takes no value (it starts a
    refresh that the gateway owns). A credential with a stable placeholder
    keeps it, and a process that runs sends the new value at its next request
    (checked live: about 8 seconds). A provider of another sandbox is never
    changed.
  - `revoke_credential(workspace_id, provider)`: detach and delete it
    (`GrantSecret`); safe to repeat.
  - `credential_grants(workspace_id)`: the credentials granted to the sandbox
    that are still attached (`grant_secret` and `grant_credential`: its
    providers of kind `grant`), each with its provider, profile and
    variable, never a value (`GrantSecret`). An unknown sandbox has none. An
    engine that starts after a crash finds there what to revoke.
  - `credential_placeholder(workspace_id, env_var)`: the placeholder that the
    sandbox's processes see in `env_var` (`Exec`), read from the sandbox. A
    stable placeholder (`openshell:resolve:env:s<hex>_NAME`) is resolved only
    in that form: give that text to a process (a header), not the bare
    `openshell:resolve:env:NAME`. The text is checked to be a placeholder; an
    error never shows it.
  - `use_mcp_endpoint(url)`: ABI's MCP route as a sandbox reaches it. Its host
    goes on the allow-list of new sandboxes for the agent binaries, and the
    `abi-mcp` profile's endpoint becomes that host and port.
- **Branches.** `provision(repository=..., branch=..., cut_from=...)` checks
  out `branch` after the clone when the remote has it (tracking it). Else it
  makes it from the first branch of `cut_from` that the remote has (no
  upstream: the agent pushes it with `-u`); none of them is a
  `ProvisionFailedError` (the clone script exits 3), and an empty `cut_from`
  is the default branch. The names are checked (`branch_name_ok`: segments of
  letters, digits, `.`, `_`, `-`, split by `/`, no `..`, no segment that ends
  with `.lock` or `.`, not `HEAD` and not under `refs/`) and given after `--`.
  A branch needs a repository, `cut_from` a branch (at most `MAX_CUT_FROM`,
  4). The script's rules run with real git in
  `OpenShellAdapter_forges_test.py`.
- **Git.** `git_url` is the default forge's root (`http(s)://host[:port]`; a
  sub-path is refused). `provision(repository="<owner>/<name>")` needs the
  caller's forge user (Nexus calls `source_control.ensure_user` first; else
  `InvalidRequestError`, and nothing is made). It mints a revocable token for
  the call's principal (`source_control.mint_revocable_git_token`), puts it in
  an `abi-forgejo-git` provider of the sandbox (`ABI_GIT_TOKEN`), and clones into
  `/sandbox/<name>`. A credential helper in `~/.gitconfig` gives git the
  placeholder as the BASIC password; the proxy replaces it. No file holds the
  token or its placeholder. `delete` revokes the sandbox's tokens first, as the
  call's principal, when it is the owner (read from the gateway, so a restart
  changes nothing). A failed provision leaves no sandbox and no provider, and
  the service revokes its token. A repository of a named forge: see "Git on
  each forge".
- **Whom git names (`set_git_identity`).** `set_git_identity(workspace_id,
  name, email)` checks `Exec` and writes `user.name` and `user.email` in the
  global git configuration of the sandbox's user (`~/.gitconfig`), in place of
  every value it holds, with or without a clone. The values are arguments of a
  fixed script, after `--`: a name with quotes, spaces or accents is kept as it
  is and runs nothing. A line break or a control character is an
  `InvalidRequestError`. False when git refused (its file is broken, or the
  image has no git). `provision` names nobody: the agent session service calls
  this at each start of an agent, with the name and the email that IAM has for
  the session's owner. The email is then visible in each commit.
- **A person who left.** `revoke_git_credential` takes the git credential out of
  a sandbox that stays, and revokes its token at the forge. The engine alone
  may do it for another person: it revokes the token on behalf of the person
  whose token it is. `git_credential_held` says if one is
  left, so that a failed revoke is tried again.
- **A loan for one push.** `lend_git_credential(workspace_id, repository, lender)`
  gives a sandbox of another person a git credential of `lender`, for the
  engine alone: a workspace administrator who takes work over. The caller
  revokes it (`revoke_git_credential`) once the push ended. A credential of
  another person goes only in a sandbox that is held.
- **A hold before a loan.** `hold(workspace_id)` stops the sandbox and starts
  it again, so no process of its owner is alive. A stop signal is not
  sufficient: a timer of the kernel can wake a process that is stopped. Until
  `release(workspace_id)` only the engine takes the sandbox, starts it, or
  starts a process in it. A credential that could not be revoked keeps the
  hold. An engine that stopped meanwhile does not know the hold: the owner is
  refused as long as the sandbox has a git credential of another person, on
  each forge: the credential's provider says whom it was made for.
- **The main process is ABI's own.** The gateway starts a login shell when a
  sandbox names no command, and that shell runs `~/.profile` at each start.
  `MAIN_COMMAND` of the adapter reads no file of the owner. `starts_alone`
  reads it in the gateway's record, which no process of the sandbox can
  change. A sandbox made before has none: `hold` refuses it (`NotAloneError`).
- **A short use by the engine.** `borrow(workspace_id)` has a sandbox run for a
  look or a save, and `give_back(workspace_id, idle=...)` ends that. A sandbox
  that a borrow started stops with the last borrower, but not when its owner
  took it meanwhile (`provision`, `start`) or `idle()` says no. One lock for
  each sandbox: a resume that comes during that stop waits, then starts the
  sandbox again. In this process only, so `idle` asks the session's state too.
- **The engine alone revokes the git token of another person.** It names the
  token and its holder, as the gateway keeps them for this sandbox
  (`git_token_names`, `git_token_principals`), and `source_control` takes that
  from the engine's own account only (`revoke_git_token(name=, holder=)`). It
  never asks for the holder: over NATS that needs a token of IAM, and there is
  none for a person who is suspended or deleted. A token that is not revoked is
  `GitTokenStaysError`, with its name: the sandbox and its git provider stay,
  and the next try finds them.
- **Limit: a delete by another principal** (an administrator, not the engine)
  cannot revoke the owner's tokens: `revoke_git_token` reaches the caller's own tokens only. The
  sandbox and its git provider are deleted, and the token names are only in a
  warning of the engine log. No sandbox holds them then, so the engine that
  serves revokes them after its time of grace (`source_control/AGENTS.md`,
  "Access ends with the right").
- **Processes (`open_process`).** The service checks `Exec`, then the adapter
  starts the process over the gateway's interactive exec stream and returns a
  `SandboxProcess`: `write`, `close_stdin`, `read` (stdout, stderr, then one
  `exit` item, then `None`), `resize` (with `tty`), `kill`. One task reads the
  gRPC stream into a queue: a `read` that is cancelled (`asyncio.wait_for`)
  loses nothing and does not stop the process, and `kill` may come from another
  task while a reader waits; the reader then gets the `exit` item (143). The environment is
  `DEFAULT_PROCESS_ENVIRONMENT` (`TMPDIR=/tmp`, `DISABLE_AUTOUPDATER=1`), then
  the caller's values, then the sandbox's placeholders. **The image's `ENV`
  does not reach these processes**: give each setting in `env` (for Claude
  Code's ACP adapter, `CLAUDE_CODE_EXECUTABLE=/usr/local/bin/claude`). `HOME`
  is `/sandbox`. A process of one exec cannot read the environment of another
  exec's processes (it can signal them), so each process runs under a small
  `sh` wrapper in its own exec: the wrapper marks the command and its children
  with `ABI_PROCESS_ID=<random>` and kills every marked process when the command
  ends, and on `TERM`. `kill` sends `TERM` to the wrapper from another exec
  (a pid file in `/tmp`). A lost stream makes the gateway kill the wrapper's
  process group at once; a guardian that the wrapper starts in a session of its
  own then kills what is left. So a child that left the process group (`setsid`)
  goes too, in all three cases. A command that clears its environment escapes
  the mark. `resize` needs stdin open. A background child that keeps stdout open
  makes the gateway end the exec with code 74.
- **In process only.** `open_process`, `grant_secret`, `grant_credential`, `grant_login`,
  `rotate_credential`, `revoke_credential`, `credential_grants`,
  `credential_placeholder`, `set_git_identity` and `use_mcp_endpoint` have no
  NATS subject, and
  no NATS field sets `provision`'s `purpose`:
  the NATS client and a service on another adapter raise
  `NotImplementedError`. An agent session service runs in the engine that owns
  the adapter and speaks ACP over the `SandboxProcess` stream. In NATS mode
  that engine's dependency container holds this service itself, not its NATS
  client, when the adapter runs sandboxes (`EngineNATSDependencies.build`).
- **Tests.** `adapters/secondary/OpenShellAdapter_test.py` runs against
  `naas_abi_sdk/openshell/fake_gateway.py`, a gRPC servicer in the test process (local
  processes stand for the sandbox's): no Docker. The generic contract is
  `GenericSandboxAdapterTest`. `OpenShellAdapter_live_test.py` runs the whole
  path against a real gateway and a real Forgejo when `OPENSHELL_LIVE_TEST=1`
  (its docstring lists the settings): a private clone, the leak checks (from
  the host, so no value enters the sandbox), egress, a granted key, processes
  and delete with the token revoked. `OpenShellAdapter_profiles_test.py`
  holds the profiles that changed, and `OpenShellAdapter_profiles_live_test.py`
  (`SANDBOX_POLICY_LIVE_TEST=1`) changes a profile's host on a real gateway:
  the sandbox that runs then uses the new host. The Kubernetes variant is described
  under "Kubernetes".
- **Networks.** With the Docker driver, the supervisor (the sandbox's proxy)
  uses the host network: `host.openshell.internal` is the host's loopback there.
- **Kubernetes.** The gateway runs from OpenShell's Helm chart with ABI's
  values: `.deploy/kubernetes/openshell/` (`values.yaml`, `README.md`). Images
  by digest, telemetry off, a Kata runtime class (`kata-qemu` by default; the
  RuntimeClass needs the label `openshell.ai/sandbox-attachable: "true"`),
  `workspaceMode: managed` (one namespace per OpenShell workspace), OIDC with
  ABI's IdP for people (one break-glass group) and the engine as an mTLS
  operator. `gateway-pki.sh` makes the gateway's PKI and the operator
  certificate (the chart's own Job keeps no CA key); the engine reads it by
  the same three secret names. Reach the gateway over direct TLS only (an
  ingress that ends TLS removes the client certificate); use `server_name`
  when the address is not in the certificate. No adapter setting names a
  runtime class: the chart's default applies. `render_check.sh` is the CI
  check of the rendered chart (job `openshell-chart`).
  `OpenShellAdapter_kubernetes_live_test.py` runs against such a gateway when
  `OPENSHELL_K8S_LIVE_TEST=1`; `.deploy/kubernetes/openshell/live/k3d_live_test.sh`
  makes a k3d cluster for it (Kata is a stand-in there: no KVM).

## Git on each forge

A sandbox clones one repository, named by its `source_control` id: a bare
`<owner>/<name>` on the default forge, `<forge>:<owner>/<name>` on a named
forge (`source_control`'s `forges:`; GitLab's subgroups:
`gitlab:group/sub/app`, up to 20 owner segments). The clone is in
`/sandbox/<name>` (`repository_folder`: the last segment), and the agent
commits and pushes the task's branch from there. The service chooses the git
credential (`_mint_git_credential`), always for the call's principal (an
agent session's: the engine on behalf of the session's owner):

| Forge | Credential (`GitCredential.kind`) | Its life | Revoked |
|---|---|---|---|
| Default (`<owner>/<name>`) | `user`: a token of the owner's forge user (`mint_revocable_git_token`, `MintGitToken` on the owner's own `forge_user`) | No end | At `delete`, by its name, when the caller is the owner (else named in a warning, see "Limit") |
| Named, which mints repository tokens (GitHub `auth: app`, GitLab `repo_tokens: true`) | `repo`: a token for that one repository (`mint_repo_token`, write, `MintRepoToken` on the repository) | The forge's: GitHub one hour, GitLab the next day. Renewed 15 minutes before its end | At `delete`, by its value (`revoke_repo_token`), whoever deletes; a renewal revokes the token it replaces |
| Named, which mints none (`NotImplementedError`: GitHub `auth: token`, GitLab `repo_tokens: false`) | `bot`: the forge's bot token, from the secret service by the key `forges.<name>.token_secret` names (`secret.use`: the caller needs `secret:Use` on it, as a secret grant) | The bot's | Never: it is the forge's own token. `delete` removes only the sandbox's provider |

- **Risk of a bot token.** The bot can push to each repository that it can
  reach. Only the sandbox's processes use its token (they see a placeholder), and
  only `/usr/bin/git`, whose rule opens the sandbox's repository alone ("What git
  opens"). The network rule is then the one limit: an agent can push any branch of
  that repository, and a rule that opens more opens more of the bot. Give such a forge a bot that holds only the repositories of its
  projects, or use repository tokens (GitHub `auth: app`, GitLab
  `repo_tokens: true`).
- **The forge's host.** `forges.<name>.git_url` is the forge's git root as a
  sandbox reaches it (`https://github.com`); the adapter imports one provider
  profile for each named forge, `abi-git-<name>` (`FORGE_GIT_PROFILE_PREFIX`),
  whose endpoint is that host and port, for `/usr/bin/git`, with one path of no
  use (`GIT_CLOSED`) and a **stable
  placeholder** (a renewed token reaches a running git under the same
  placeholder). The credential goes in a provider of that profile, attached
  to this one sandbox, whose own rule `abi_git_<name>` opens its repository there,
  for git only. Another sandbox does not reach the forge. A
  repository of a forge that the adapter does not name is refused before
  anything is minted or made.
- **The provider** has the label `abi.kind=git` and the annotation
  `abi.git-kind` (`user`, `repo`, `bot`); a `user` token's name is in
  `abi.git-token` (`git_token_names`; `held_git_tokens()`, in process only, gives
  those of every sandbox to the engine, which revokes the others), a `bot` token's key in `abi.secret`. A
  `repo` token's value is nowhere but in the provider and in the memory of
  the process that minted it. `git_grant(workspace_id)` reads the sandbox's
  repository and its credential's kind and provider, never a value.
- **Renewal.** The service keeps each `repo` token of its sandboxes in memory
  (`_RepoToken`: the repository, the value, its end, and the call that minted
  it). `renew_git_credentials()` (in process only) renews each token that ends
  in less than 15 minutes, as that call: `GrantSecret` on the environment and
  `MintRepoToken` on the repository are checked again, so an owner who lost
  the right gets no new token, and the old one runs to its end. The new value
  goes to the same provider (`update_git_credential`, OpenShell's
  `UpdateProvider`), then the old token is revoked. `agent_session`'s runner
  calls it at each of its checks (`SessionSandboxes.renew_credentials`, every
  `idle_check_seconds`). A sandbox taken again (`provision` of an existing
  one: a resumed session) renews its token when it is due, or when this
  process does not hold it (a restart: the old token is not known, and runs
  to its end). A renewal that IAM refuses (`PermissionDeniedError`) is not
  tried again: the token runs to its end and is still revoked with the
  sandbox. A token past its end is forgotten. Another failure (a forge that
  does not answer) is tried again at the next check.
- **One at a time for each sandbox.** A renewal, a renewal on adopt and the
  revocation at `delete` hold the sandbox's lock, and read the held token
  again under it. So a delete during a renewal revokes the new token, and two
  renewals at once mint one token: the second finds the token replaced and
  does nothing.
- **Limits.** After a restart the engine does not know a `repo` token's
  value: it cannot revoke it, and the token ends at its expiry (GitHub one
  hour, GitLab the next day). A delete revokes the token as the call that
  minted it, also when an administrator deletes the sandbox (a revocation
  only takes a right away).
- **No token in a log, an error or a repr.** `GitCredential.token` and
  `_RepoToken.token` are `repr=False`; the gateway's errors are scrubbed of
  the value (`scrub=`); a failure to revoke or renew names the repository and
  the error's type only.
- **Tests.** `tests/coding_environment_forges_test.py` (the service, with a
  fake `source_control` that routes full ids: each kind of forge, the
  revocations, the renewal, a restart, no value in a log or a repr) and
  `adapters/secondary/OpenShellAdapter_forges_test.py` (the profiles, the
  providers, the clone URLs, the renewal on the fake gateway, the clone
  script with real git).

## Factory

Use `CodingEnvironmentFactory` for the existing provider composition helpers.
Engine configuration can also construct adapters, including `nats_rpc`.

## Tests

```bash
uv run pytest libs/naas-abi-core/naas_abi_core/services/coding_environment/ --import-mode=importlib
```

`adapters/secondary/OpenShellSandboxPolicyWriter_test.py` runs the policy
writer against the fake gateway: the composed policy and the `abi.project`
label at create, a save that reaches only its container's sandboxes, a
compare-and-set lost and written again, the reconcile of an old hash, a
failing gateway recorded once, a start, the fixed part refused, the
gateway's sandbox id, and ABI's identity from a certificate made in the
test; the pending chunks, an approval (a stale review token refused, the
rule merged) and a rejection, and a watch that drops and resumes after
its cursor. It runs
in CI with the kernel services over a real broker (`standalone_sdk.yml`).

## Adding a new adapter

1. Implement the complete port with constructor-injected configuration.
2. Add colocated tests and run the generic adapter contract tests.
3. Add the relevant factory/configuration wiring.

## NATS RPC adapters

A `NotImplementedError` in the wrapped adapter crosses NATS as the non-retryable
code `UNIMPLEMENTED` and is raised again as `NotImplementedError` by the client.
`adapters/secondary/CodingEnvironmentSecondaryAdapterNATSClient_broker_test.py` runs
`list_all_environments` against a local `nats-server` (no Docker).

`adapters/primary/coding_environment__primary_adapter__NATS.py` exposes the service's
protobuf endpoints. `adapters/secondary/CodingEnvironmentSecondaryAdapterNATSClient.py` implements the outbound
port. Wire contracts live under `naas_abi_core/proto/coding_environment/v1/`.

Every primary runs its domain call as the verified caller: it authenticates the
request with `nats_rpc.authenticate_request` (built on `engine/nats_identity.py`,
it answers a refusal itself) and hands that `CallContext`
(`engine/call_context.py`) to its dispatcher. The actor is the
token's identity; the user it acts for is named by the token itself: a
delegated token (`abi:delegated:agent`, `act` the acting service, `sub` the user)
made by IAM's token exchange, never a header (the old `Abi-On-Behalf-Of` header is
refused); trace and container come from the request's `context`. Never read identity from request fields
(`principal_id` and `tenant_id` are reserved). Clients of `api` and `engine` send a
delegation for the current call's user, and the call's trace and container. The domain service then authorizes the call (see "Authorization").

Clients inherit connection, JWT renewal, deadlines, and error handling from
`naas_abi_core.engine.nats_rpc.NatsRPCClient`; keep domain conversion and exception
mapping in the adapter. Primaries use `respond_protobuf` for bounded replies.
Requests and replies above the broker limit (8 MiB, or lower) overflow as
transfer frames up to 256 MiB; above
that, at the overflow host's capacity, or with an older peer, the call fails
with non-retryable `PAYLOAD_TOO_LARGE`. Micro-service error headers raise
instead of becoming an empty success. Overflowed values are held whole in
memory; results that should not be require streaming or a storage reference. No RPC is automatically replayed after transport failure:
a timeout can hide a completed operation. Reconcile its outcome before retrying.
`close()` releases only the client's transport, including for vector storage.

Run the colocated NATS tests with `--import-mode=importlib`; shared regressions
are in `engine/nats_rpc_test.py` and `engine/nats_rpc_integration_test.py`.
The latter uses a local `nats-server` executable without Docker.
