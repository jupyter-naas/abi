# Secret Service — AGENTS.md

> Scope: `libs/naas-abi-core/naas_abi_core/services/secret/`. Canonical reference for agents.

## Purpose

Unified interface for reading / writing secrets across multiple backends. The service composes a **list** of adapters: `get` consults them in order (first hit wins), `set` / `remove` propagate to all, `list` merges (earlier adapters override later ones).

Emits `SecretSet` / `SecretRemoved` / `SecretError` events.

## Files

```
secret/
├── SecretPorts.py     # ISecretService, ISecretAdapter, SecretAuthenticationError
├── Secret.py          # public service
├── Secret_test.py
├── iam_catalog.py     # IAM action catalog and seals (idp/, iam/ keys)
├── Secret_authorization_test.py  # authorization contract
├── adaptors/secondary/
│   ├── Base64Secret.py
│   ├── NaasSecret.py
│   └── DotenvSecretSecondaryAdaptor.py
└── ontologies/        # SecretSet, SecretRemoved, SecretError
```

## Port (`SecretPorts.py`)

```python
class ISecretAdapter:
    def get(key: str, default=None) -> str | Any | None
    def set(key: str, value: str) -> None
    def remove(key: str) -> None                    # no-op on missing keys
    def list() -> Dict[str, str | None]

class ISecretService:                              # same surface
    ...

class SecretAuthenticationError(Exception): ...
```

## Service API (`Secret.py`)

```python
Secret(adapters: List[ISecretAdapter])

get(key, default=None) -> str                       # first adapter that returns non-default wins
set(key, value)                                     # writes to all adapters; → SecretSet
remove(key)                                         # removes from all adapters; → SecretRemoved
list() -> Dict[str, str | None]                     # merged view (earlier overrides later)
```

## Available Adapters

| Adapter | Backend / Notes |
|---|---|
| `DotenvSecretSecondaryAdaptor(path=".env", read_only=False, environment_first=False)` | Reads / writes `.env` files with thread-safe locking; never reads or writes the process environment, but with `environment_first` (see "Decision: the store is not the process environment"). The file keeps only names docker compose reads (`[A-Za-z0-9_.[\]-]+`, `COMPOSE_NAME`, checked against compose v5.6); other keys, such as the engine's own `iam/...` and `idp/...` keys, go to the sidecar `<path>.sidecar` (mode 0600, not set in `os.environ`), since compose reads the project's `.env` too and refuses the whole file over one `/`. Reads cover both files. Opening the adapter never writes: `move_keys_to_sidecar(path)` moves such keys an earlier version wrote into the file (each file rewritten once, the lines as they are). `SecretAdapterConfiguration.load` runs it before opening a dotenv adapter that is not `read_only`, and `abi deploy local` before compose reads `.env`; the bootstrap adapter the config loader opens to resolve `ENV` only reads. `read_only=True` serves a file another process owns (e.g. a volume mounted `:ro`): `set` / `remove` skip it, so the fan-out still writes to the other adapters, and a `remove` leaves the key served from the file. `environment_first=True` reads the environment before the file, matching how `{{ secret.X }}` is rendered, except for reserved names |
| `NaasSecret(naas_api_key, naas_api_url=None)` | Naas API over HTTPS (Bearer token); the key is one quoted path segment (`/secret/mod%2Fx`); a 401 raises `SecretAuthenticationError` naming the URL, never the key |
| `Base64Secret(secret_adapter, base64_secret_key)` | **Decorator** — wraps another adapter; keeps every secret in one base64 JSON object under a single key. Values are literal (no interpolation, no line syntax); an older dotenv blob is read without interpolation and rewritten as JSON on the next write |

## Instantiation

No factory file. Wire directly:

```python
from naas_abi_core.services.secret.Secret import Secret
from naas_abi_core.services.secret.adaptors.secondary.DotenvSecretSecondaryAdaptor import (
    DotenvSecretSecondaryAdaptor,
)
from naas_abi_core.services.secret.adaptors.secondary.NaasSecret import NaasSecret

secret = Secret(adapters=[
    DotenvSecretSecondaryAdaptor(".env"),       # local override wins
    NaasSecret(naas_api_key=os.environ["NAAS_API_KEY"]),
])
```

## Authorization

Every operation is checked in the domain service against IAM
(`ResourceGuard`, see "Enforcing in a data service" in
[`../iam/AGENTS.md`](../iam/AGENTS.md)),
for the caller of the current `CallContext`, so in process and over NATS answer
the same. The catalog is `iam_catalog.py`, registered by the serving engine at
boot. A caller who cannot see a resource gets the default, as for a missing key; one who can see it but not
act gets `PermissionDeniedError` (`PERMISSION_DENIED`). A service not wired into
an engine with IAM (a library use, a NATS facade whose server checks) does not
check. The contract test is `Secret_authorization_test.py`: no policy, granted and denied
principals, in process and over NATS.

Resource type: `secret/<key>` (`opaque`, so `/` is `%2F`), placed by key prefix.

| Action | Level | Resource | Subject (`abi.svc.secret.v1.`) |
|---|---|---|---|
| `List` | list | each `secret/<key>` | `list` |
| `Get` | read | `secret/<key>` | `get` |
| `Set` | write | `secret/<key>` | `set` |
| `Remove` | write | `secret/<key>` | `remove` |

* **Keys are validated before the check.** IAM percent-encodes an id, so any
  string matches a prefix pattern whatever follows the prefix; a store that
  interpolated the raw string would run something else (a newline is `%0A` for
  the check and a second line in `.env`). A key must match
  `[A-Za-z0-9_./:-]+` with no `.` or `..` segment (`checked_key` in
  `SecretPorts.py`; `NaasSecret` builds a URL from the key, and `requests`
  collapses `mod/../../admin/x` to `/admin/x`): `set` and `remove`
  raise `InvalidSecretKey` (`INVALID_ARGUMENT` over NATS) with no denied or
  not-found oracle, the dotenv adapter checks again, and `get` of any other key
  returns the default, since no such key exists.
* `get` of a key the caller may not see returns `default`; `set` and `remove`
  raise `ResourceNotFoundError` (`NOT_FOUND`).
* `list` returns the keys the caller may `List`, with a value only where it may
  also `Get`.
* Seals (`SEALS`): `idp/` keys belong to the built-in IdP and `iam/` keys to
  the engine (the sealed `iam/` secrets hold IAM's signing keys), wherever a
  placement puts them (`abi:secret:secret/idp%2F*` and `abi:*/secret:secret/idp%2F*`,
  `names.anywhere`); no policy opens them to
  anyone else.
* The endpoint's allowlist (`NATS RPC adapters` below) is checked first, so
  a module granted `secret:*` still reaches only its own prefix.

## Decision: the store is not the process environment

The dotenv adapter used to read `os.environ` after its files and to write
`os.environ[key]` on `set`. Whoever may set secrets (Nexus sysadmin, the `api`
account's `secret:Set` on `secret/*`) could then set `PYTHONPATH` or
`LD_PRELOAD` (code in the next child process), a `*_PROXY` (provider traffic and
its keys) or `ABI_API_KEY`, and `get` returned process secrets the files do not
hold (`NATS_ENGINE_PASSWORD`).

Decision:

- No adapter writes `os.environ`. A value saved by this process wins over the
  environment for its key until the process restarts.
- `get` and `list` read the files only. The environment is read where the
  configuration is rendered (`{{ secret.X }}` looks in `os.environ` first), and
  by a dotenv adapter configured `environment_first: true` (what `abi deploy
  dokploy` writes, for its Environment tab).
- Reserved names (`is_reserved_name` in `SecretPorts.py`, without case:
  `LD_*`, `DYLD_*`, `PYTHON*`, `GIT_*`, `NATS_*`, `*_PROXY`, `PATH`, `HOME`,
  `SHELL`, `IFS`, `BASH_ENV`, `NODE_OPTIONS`, `JAVA_TOOL_OPTIONS`, `PERL5LIB`,
  the certificate-authority variables, `ABI_API_KEY`, `ABI_CONFIG_OVERLAY`) are
  never read from the environment, and `Secret.set` refuses them with
  `ReservedSecretKey` (an `InvalidSecretKey`: `INVALID_ARGUMENT` over NATS,
  `InvalidResource` in Nexus sysadmin). A value already in a file is still read,
  and `remove` takes it out: a file written before the refusal may hold one
  (`GIT_TOKEN`, `http_proxy`).

Consequences:

- A key that only the environment holds (a shell `export`, a compose
  `environment:` entry) reaches the configuration, not `Secret.get`. A caller
  that reads such a key at run time reads the environment itself, at its call
  site: Nexus's provider keys go through `services/platform_secret.py` (the
  store as `api`, then the environment, never for a reserved name), `abi stack`
  reads `NEXUS_WEB_PORT` and the admin email from the environment first
  (`_get_secret`), and agent memory jobs read `POSTGRES_URL` the same way.
- A reserved name is set in the deployment (`.env` by hand, the compose file,
  the platform's environment), never through the store; the store can still
  remove one. The config loader's
  prompt for a missing reserved secret uses the value for that boot without
  saving it.

## Tests

```bash
uv run pytest libs/naas-abi-core/naas_abi_core/services/secret/Secret_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/secret/adaptors/secondary/Base64Secret_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/secret/adaptors/secondary/NaasSecret_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/secret/adaptors/secondary/dotenv_secret_secondaryadaptor_test.py
```

## Adding a new adapter

1. Implement `ISecretAdapter` in `adaptors/secondary/<Name>.py`. All four methods.
2. `remove` **must be idempotent** — never raise on missing keys.
3. Raise `SecretAuthenticationError` for auth-related failures so callers can differentiate.
4. Add `<Name>_test.py` and verify `list()` round-trips against `set()` / `remove()`.

## NATS RPC adapters

`adaptors/primary/secret__primary_adapter__NATS.py` exposes the service's
protobuf endpoints. `adaptors/secondary/SecretSecondaryAdapterNATSClient.py` implements the outbound
port. Wire contracts live under `naas_abi_core/proto/secret/v1/`.

Every primary runs its domain call as the verified caller: it authenticates the
request with `nats_rpc.authenticate_request` (built on `engine/nats_identity.py`,
it answers a refusal itself) and hands that `CallContext`
(`engine/call_context.py`) to its dispatcher. The actor is the
token's identity; the user it acts for is named by the token itself: a
delegated token (`abi:delegated:agent`, `act` the acting service, `sub` the user)
made by IAM's token exchange, never a header (the old `Abi-On-Behalf-Of` header is
refused); trace and container come from the request's `context`. Never read identity from request fields
(`principal_id` and `tenant_id` are reserved). Clients of `api` and `engine` send a
delegation for the current call's user, and the call's trace and container. The domain service then authorizes per key (see
"Authorization"), and the endpoint stays an allowlist, a layer before IAM
(`secret_nats_contract.may_use`, answered `PERMISSION_DENIED`): `engine` reaches every name but `idp/...`, `idp` its own,
any other service account only the names under its own prefix (`<module id>/...`
for a module), a user nothing; in `get`, `set`, `remove` and `list`. IAM's
signing keys, the broker's passwords and the callout seed live in this store, so
a module granted `secret:*` must never reach them.

A backend's refusal of its own credential (`SecretAuthenticationError`) is answered
`SECRET_AUTH_FAILED` with a fixed message: what the adapter put in its error never
reaches a caller.

Clients inherit connection, JWT renewal, deadlines, and error handling from
`naas_abi_core.engine.nats_rpc.NatsRPCClient`; keep domain conversion and exception
mapping in the adapter. Primaries use `respond_protobuf` for bounded replies.
Requests and replies above the broker limit (8 MiB, or lower) overflow as
transfer frames up to 256 MiB (`naas_abi_core/engine/nats_rpc.py`); above
that, at the overflow host's capacity, or with an older peer, the call fails
with non-retryable `PAYLOAD_TOO_LARGE`. Micro-service error headers raise
instead of becoming an empty success. Overflowed values are held whole in
memory; results that should not be require streaming or a storage reference. No RPC is automatically replayed after transport failure:
a timeout can hide a completed operation. Reconcile its outcome before retrying.
`close()` releases only the client's transport, including for vector storage.

In NATS mode a fanout may mix local adapters and `nats_rpc` ones
(`[dotenv, nats_rpc]`): the engine serves only the local adapters, and its
modules read them through the engine's endpoint before the `nats_rpc` upstream,
in the configured order (`engine/engine_loaders/AGENTS.md`).

Run the colocated NATS tests with `--import-mode=importlib`; shared regressions
are in `engine/nats_rpc_test.py` and `engine/nats_rpc_integration_test.py`.
The latter uses a local `nats-server` executable without Docker.
