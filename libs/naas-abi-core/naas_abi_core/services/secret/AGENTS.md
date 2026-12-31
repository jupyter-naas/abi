# Secret Service — AGENTS.md

> Scope: `libs/naas-abi-core/naas_abi_core/services/secret/`. Canonical reference for agents.

## Purpose

Unified interface for reading / writing secrets across multiple backends. The service composes a **list** of adapters: `get` consults them in order (first hit wins), `set` / `remove` propagate to all, `list` merges (earlier adapters override later ones).

Emits `SecretSet` / `SecretRemoved` / `SecretError` / `SecretUsed` / `SecretScanned` events. No event holds a value or a scanned text: `SecretUsed` names the key, `SecretScanned` the keys scanned and the keys found.

## Files

```
secret/
├── SecretPorts.py     # ISecretService, ISecretAdapter, SecretAuthenticationError
├── Secret.py          # public service
├── Secret_test.py
├── Secret_use_test.py   # Use: hand a value on, unread
├── Secret_scan_test.py  # Scan: which keys have their value in these texts
├── masking.py         # masking_strings: the strings that count as a value (the scan)
├── iam_catalog.py     # IAM action catalog and seals (idp/, iam/, agent_session_logins/ keys)
├── Secret_authorization_test.py  # authorization contract
├── adaptors/secondary/
│   ├── Base64Secret.py
│   ├── NaasSecret.py
│   └── DotenvSecretSecondaryAdaptor.py
├── tests/secret__secondary_adapter__generic_test.py  # ISecretAdapter contract, bound in each adapter's test file
└── ontologies/        # SecretSet, SecretRemoved, SecretError, SecretUsed, SecretScanned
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
use(key) -> str | None                              # in process only: hand a value on, unread; → SecretUsed
scan(keys, texts) -> tuple[str, ...]                # in process only: the keys whose value is in texts; → SecretScanned
```

## Available Adapters

| Adapter | Backend / Notes |
|---|---|
| `DotenvSecretSecondaryAdaptor(path=".env", read_only=False, environment_first=False)` | Reads / writes `.env` files with thread-safe locking; reads fall back to the process environment. The file keeps only names docker compose reads (`[A-Za-z0-9_.[\]-]+`, `COMPOSE_NAME`, checked against compose v5.6); other keys, such as the engine's own `iam/...` and `idp/...` keys, go to the sidecar `<path>.sidecar` (mode 0600, not set in `os.environ`), since compose reads the project's `.env` too and refuses the whole file over one `/`. Reads cover both files. Opening the adapter never writes: `move_keys_to_sidecar(path)` moves such keys an earlier version wrote into the file (each file rewritten once, the lines as they are). `SecretAdapterConfiguration.load` runs it before opening a dotenv adapter that is not `read_only`, and `abi deploy local` before compose reads `.env`; the bootstrap adapter the config loader opens to resolve `ENV` only reads. `read_only=True` serves a file another process owns (e.g. a volume mounted `:ro`): `set` / `remove` skip it, so the fan-out still writes to the other adapters, and a `remove` leaves the key served from the file. `environment_first=True` reads the environment before the file, matching how `{{ secret.X }}` is rendered |
| `NaasSecret(naas_api_key, naas_api_url=None)` | Naas API over HTTPS (Bearer token); a 401 raises `SecretAuthenticationError` naming the URL, never the key |
| `Base64Secret(secret_adapter, base64_secret_key)` | **Decorator** — wraps another adapter; keeps every secret in one base64 JSON object under a single key. Values are literal (no interpolation, no line syntax); an older dotenv blob is read without interpolation and rewritten as JSON on the next write |

## Instantiation

No factory file. Wire directly:

```python
from naas_abi_core.services.secret.Secret import Secret
from naas_abi_core.services.secret.adaptors.secondary.DotenvSecretSecondaryAdaptor import (
    DotenvSecretSecondaryAdaptor,
)
from naas_abi_core.services.secret.adaptors.secondary.NaasSecret import NaasSecret

secret = Secret(
    adapters=[
        DotenvSecretSecondaryAdaptor(".env"),  # local override wins
        NaasSecret(naas_api_key=os.environ["NAAS_API_KEY"]),
    ]
)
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
| `Use` | write | `secret/<key>` | none: in process only |
| `Scan` | write | `secret/<key>` | none: in process only |

* **`Use` hands a secret on without showing it.** `Secret.use(key)` returns the
  value only when the call's actor is a first-party account (`api`, `engine`)
  acting for a user, and both may `Use` the key (`api` holds `secret:Use`
  everywhere; the user bounds it). Any other actor, or a call for no user, gets
  `None`; a key the user sees but may not use raises `PermissionDeniedError`.
  `Get` is not needed and does not change: a member has `Use` (write), a viewer
  has not. Its one caller is `coding_environment`'s `grant_secret`, which gives
  the value to one sandbox as a credential that the sandbox's processes never
  read. No NATS subject sends the value to a remote caller; `use` reads the
  local adapters (a NATS secret adapter's owner checks `Get`). In NATS mode the
  engine's dependency container reads secrets through a NATS client of the
  engine's own endpoint, but its `use` asks the engine's own service
  (`Secret(routes, use_in=owner)`, `EngineNATSDependencies.build`): `Use` is
  checked in process, and the person never needs `Get`. Tests:
  `Secret_use_test.py`, `agent_session/tests/agent_session_nats_wiring_test.py`.

* **`usable` names the keys a first-party service may hand on for its user.**
  `Secret.usable(keys)`: those `use` would give a value for now (the
  first-party account and its user may `Use` them, and they hold a value), in
  the order given. No value leaves the service. It asks and uses nothing, so
  IAM's action log records neither a use nor a refusal (`use` does). Another
  actor, or a call for no user, gets none. `agent_session` asks it, as the session's owner, before a
  launch records and delivers keys; the work service asks it for the starter of
  a run whose session recorded none. Tests: `Secret_scan_test.py`.
* **`Scan` finds a value in texts and gives keys only.**
  `Secret.scan(keys, texts)` returns the keys of `keys` whose value, or one of
  its masking strings, is in one of `texts`: each once, in the order given.
  The masking strings (`masking.py`, `masking_strings`) are the value itself and
  each of its lines of 8 characters or more without surrounding spaces (the
  lines of a PEM key), but for PEM armor. It is a copy of the work service's
  rule (`work/board/domain/leaks.py`): the secret service imports no other
  service. Change both together; `masking_test.py` holds the same cases as
  `leaks_test.py`. The work service sends the added lines of a change before it
  lands, with the keys of the secrets given to the project's agents.
  * The caller needs `Scan` on each key (`api` holds it everywhere; the user it
    acts for bounds it). The work service's account (`work`) holds `Scan` alone
    (no `Get`, no `Use`) on every key not sealed: the landing's check is the
    work service's own, so the person who moves a task needs no `Scan`. It
    scans only the files a branch brings, for the keys its task's runs got,
    only those their starters may `Use` (`usable`); no route gives it a key or
    a text. A person's direct call still needs their
    own `Scan`. A first-party account (`api`, `engine`) scans only
    for a user, as for `use`: with no user (`on_behalf_of`), each key is not
    scannable. Each key is checked before any value is read. A key
    the caller may not scan, seen or not, raises the same
    `ResourceNotFoundError` ("No secret KEY to scan.") as a key that does not
    exist. `Get` is not needed and is not enough.
  * It gives keys only. No value, no position and no part of a value goes into
    the result, a log, an error or an event. The scan emits no event.
  * Limits: at most `MAX_SCAN_KEYS` (256) keys and `MAX_SCAN_CHARACTERS`
    (4 MiB) characters in all texts together, else `ScanTooLarge`
    (`ValueError`); a caller with more text scans it in parts. The scan is
    synchronous: one search of the texts for each masking string, the texts
    joined by NUL (a masking string with a NUL in it is searched in each text,
    so no match spans two texts). At the limits, with 2048-bit PEM keys (about
    27 masking strings each, 6,912 in all), a scan takes about 5 s on one
    core; a key of one line costs one search. A bad key raises `InvalidSecretKey`; one string in place of
    a list raises `TypeError`.
  * **Risk.** The answer says "this value is in this text", so a caller can
    test guesses of a value one scan at a time. The guards: no NATS subject (a
    remote caller cannot ask; in a NATS engine's container the scan asks the
    engine's own service, as `use` does), and the `write` level (a member has
    it, a viewer has not). Do not give `Scan` to a caller that may not hold the
    value's power.
  Tests: `Secret_scan_test.py`, `masking_test.py`.
* **Keys are validated before the check.** IAM percent-encodes an id, so any
  string matches a prefix pattern whatever follows the prefix; a store that
  interpolated the raw string would run something else (a newline is `%0A` for
  the check and a second line in `.env`). A key must match
  `[A-Za-z0-9_./:-]+` (`checked_key` in `SecretPorts.py`): `set` and `remove`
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
  anyone else. `agent_session_logins/` keys belong to the engine as well: the
  key that seals the people's own logins (`agent_session_logins/sealing-key`,
  made at first use by the agent session service, as the engine; see the
  "Logins" section of `services/agent_session/AGENTS.md`). A person, the
  platform admin included, gets nothing for it, and does not see it listed.
  Back it up with the documents: without it, each stored login is unreadable.
* The endpoint's allowlist (`NATS RPC adapters` below) is checked first, so
  a module granted `secret:*` still reaches only its own prefix.

## Tests

```bash
uv run pytest libs/naas-abi-core/naas_abi_core/services/secret/Secret_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/secret/Secret_scan_test.py libs/naas-abi-core/naas_abi_core/services/secret/masking_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/secret/adaptors/secondary/Base64Secret_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/secret/adaptors/secondary/NaasSecret_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/secret/adaptors/secondary/dotenv_secret_secondaryadaptor_test.py
# Over NATS (needs nats-server on PATH):
uv run pytest libs/naas-abi-core/naas_abi_core/services/secret/adaptors/secondary/SecretSecondaryAdapterNATSClient_test.py --import-mode=importlib
```

## Adding a new adapter

1. Implement `ISecretAdapter` in `adaptors/secondary/<Name>.py`. All four methods.
2. `remove` **must be idempotent** — never raise on missing keys.
3. Raise `SecretAuthenticationError` for auth-related failures so callers can differentiate.
4. Add `<Name>_test.py` and bind `SecretAdapterContract` (`tests/secret__secondary_adapter__generic_test.py`) in it.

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
