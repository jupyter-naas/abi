# abi-node: the node of an enrolled machine

`abi-node` (extra `naas-abi-sdk[node]`, Python 3.11 or later) runs on a
person's own laptop or devbox. It enrols with a one-time code, connects out to
ABI's broker over `wss://<api host>/nats` with the machine's own key, and
serves the `node/v1` contract (`naas_abi_proto/node/v1/node.proto`, subjects in
`naas_abi_proto/node/contract.py`) on its own subtree `abi.node.<token>`. It
runs agent processes for the engine: in a sandbox of a local OpenShell gateway
(the default), or directly as the user (only with `--allow-direct` and an
`open` that asks for it). It relays bytes; it does not speak ACP.

Keep it core-free: no `naas_abi_core` import (`tests/test_node_units.py`
checks it). `cli.py` is the console script: it checks the Python version and
imports nothing else first (`tests/test_node_python.py` runs on 3.10).

## Files

| File | What it holds |
| --- | --- |
| `cli.py` | `abi-node` entry: the Python check, exit statuses, default profiles |
| `commands.py` | `enrol`, `up`, `status`, `credential add/list/remove`, `down`, `remove`; `Context` holds what a test replaces |
| `state.py` | Folders (XDG on Linux, `~/Library/Application Support/abi-node` on macOS), 0600/0700 modes and their checks, `node.json`, the key, credentials, the lock |
| `enrol.py` | `POST /api/machines/enrol`; the key goes to its file only; `https://` (and a `wss://` broker), plain only to a loopback host |
| `gateway.py` | The local gateway in Docker: image pinned by digest, TLS material, configuration, start, stop, remove |
| `jailed.py` | One sandbox per session in the node's OpenShell workspace; credentials as providers |
| `direct.py` | Direct processes: own process group, the session's folder, the user's environment |
| `policy.py` | `OpenRequest.network_policy`: JSON, see below |
| `server.py` | `NodeServer`: the `node/v1` operations, the heartbeat, the 60 s rule, key rotation, revocation |

The gRPC client of the gateway is `naas_abi_sdk.openshell` (extra
`naas-abi-sdk[openshell]`), shared with the engine's sandbox adapter in core.

## State

Linux: `$XDG_CONFIG_HOME/abi-node` (`node.json`, `key`, `credentials/`,
`credentials.json`) and `$XDG_STATE_HOME/abi-node` (`gateway/` with the TLS
material and `gateway.toml`, `sessions/` for direct mode, `images.json`,
`node.lock`). macOS:
both in one folder. Every file is 0600 and every folder 0700; `NodeState.check`
refuses a file or folder that is a symbolic link, belongs to another user or
that another user may read or write, with the `chmod` to run. `node.json` never
holds the key. `node.lock` holds the pid of the running `up` (an `flock`): a
second `up` on the same folders stops, and `down` signals that pid.

## The gateway

One container `<prefix>gateway` (prefix `abi-node-`, or `ABI_NODE_DOCKER_PREFIX`),
image pinned by digest (`GATEWAY_IMAGE`; the supervisor and runtime images too),
published on `127.0.0.1:<port>` only (17680 by default), telemetry off, mTLS with
a CA the gateway image makes once (`generate-certs`, run as the user, files
0600), its SQLite state on the named volume `<prefix>gateway-state`, labels
`abi.node=true` and `abi.node.machine=<id>`. It runs as root with the Docker
socket: it starts the sandbox containers (on the host network: on macOS,
Docker Desktop's host networking must be on; `up` checks its settings file,
`ABI_NODE_SKIP_HOST_NETWORK_CHECK=1` skips the check). The gateway stays up when
`up` stops, so that the sandboxes outlive the node; `down` stops it (its volume
stays). The sandboxes' containers stop with the gateway (or stay bound to the
old one), and at its next start the gateway shows each sandbox in its old
phase, then starts it again: some go to `Error` ("already bound to another
supervisor"), which `StartSandbox` refuses. So when `up` starts the gateway,
`JailedSessions.settle` waits for that (at most 20 s), then stops each sandbox
in `Error`; the session's next `open` starts it again with its files
(`OpenShellClient.ensure_running`: stop an `Error` sandbox, wait for a
stopping one, start a stopped one); `remove` deletes it, its volume, the sandbox containers and volumes of
its namespace, and its images: the gateway's and the sandbox images the node
used (`images.json` in the state folder), when no other container uses them.

## node/v1, as the node serves it

- Operations come on `<prefix>.<op>` in the queue group `abi-node`, one task
  each. Answers go to the request's reply inbox, on the node's current
  connection (`reply(..., client=)`).
- One `open` or `close_session` at a time for a session (a lock per session
  id, dropped when no call holds it): two first opens make one sandbox, or
  one folder in direct mode.
- `open`: the owner must be the machine's owner. The session id, the command,
  the env names and `cwd` (relative, no `..`) are checked. Jailed: the image
  must be pinned by digest (`IMAGE_NOT_PINNED`). The sandbox (`s` + hash of the
  session id) is made at the first `open` with the call's network policy and
  the providers of the credentials it names, then reused until
  `close_session`, across processes and node restarts. A credential the
  machine does not have: `CREDENTIAL_MISSING`; one whose endpoints the policy
  blocks: `CREDENTIAL_BLOCKED`. Direct without `--allow-direct`:
  `DIRECT_NOT_ALLOWED`. An `open` may take minutes the first time (the image
  pull).
- Jailed processes start under the run wrapper and its guardian, with
  `TMPDIR=/tmp` and `DISABLE_AUTOUPDATER=1` and the call's env (an exec does
  not get the image's ENV). A tool's permission mode is the engine's business.
- Output: stdout as app.v1 frames (`FrameSource`) on
  `<prefix>.out.<process id>.<secret>` (`contract.output_subject`), which
  the engine pulls with `FrameReader`. The engine refuses any other subject
  (`contract.output_subject_ok`): it pulls with its own NATS rights. It is on the node's own subtree, not a connection inbox, so
  it outlives a key rotation; it is in the queue group too. stderr: a 4 KiB
  tail for `status`. The end: a close frame `1000 exit <n>` (1011 when the
  stream was lost; `1001 The node stopped` when the node stops it, at
  `abi-node down` or a revoked key: the engine then takes the node as lost
  and ends a running turn `interrupted`, not as an agent exit). At a stop
  (`NodeServer.shutdown`, its docstring has the order) the node kills the
  processes, waits for their pumps, and then waits until the engine took
  each close 1001 (`FrameSource.settled`, `STOP_GRACE_SECONDS`, 5 s at most,
  usually milliseconds) before it releases the sources and closes the
  connection: else the engine learns of the stop only from the stale
  heartbeat, 30 s later. No wait for an output that no reader pulled, whose
  reader left, or whose last pull is older than `PULL_TIMEOUT_SECONDS` (a
  reader gone with no cancel), nor when the key is revoked or the connection
  is closed. An `open` that ends once the stop began is refused
  (`UNAVAILABLE`) and its process killed. The source releases itself `LINGER_SECONDS` after the
  close was taken (a reader whose last pull was lost pulls it again).
- `kill` stops the process tree (the gateway's stop wrapper; in direct mode
  TERM to the group, KILL after 5 s). A process not pulled for 60 s
  (`UNPULLED_SECONDS`, on the node's clock), or whose reader cancelled, is
  killed; a late reader gets `DEADLINE_EXCEEDED`. An ended process stays for
  `status` for 10 minutes or until `close_session`.
- `close_session` kills the session's processes and deletes its sandbox and
  its direct folder.
- Heartbeat every 10 s on `<prefix>.heartbeat`: `NodeFacts` (OS, arch,
  version, `direct_allowed`, `gateway_ready`, open sessions: sandboxes and
  direct folders, at most `MAX_HEARTBEAT_SESSIONS` (256)). It is the node's
  only raw send (core's `engine/nats_send_sites_test.py`).

## Network policy (`OpenRequest.network_policy`)

UTF-8 JSON. Empty bytes: no egress. Otherwise
`{"allowed": [EgressRule, ...], "blocked": ["host", "*.domain"], "allowed_ips": ["CIDR", ...]}`:
`allowed` entries as `naas_abi_sdk.openshell.EgressRule` (`host`, or `*.` and
a domain for one label under it; `binaries` by absolute path, `port` 443,
`protocol` `rest`, `access` `read-write` by default, `name`, and its own
`allowed_ips`). `allowed` is final: the engine composed it with its blocks,
each on its own port, and the node does not filter it again (a block of a
host on 443 keeps a rule of that host on 22). `blocked` (the hosts blocked
on the providers' port 443 or on every port) refuses a credential whose
provider profile needs a blocked host; `allowed_ips` (top
level) limits every allowed entry that names no address range of its own:
the host connects only when it resolves into one of them. The engine sends
the organisation's composed sandbox policy, with the public addresses only
as `allowed_ips`, so no name reaches the person's private network. Unknown
keys, at the top and in an entry, are refused: a newer engine's rule or limit
is never left out in silence. At most 256 KiB. The providers' endpoints are
allowed by the gateway for the providers' binaries.

## Credentials

`credential add NAME` reads the value from stdin only (no echo on a terminal),
stores it 0600 and registers it with the gateway as a provider (`k` + hash of
the name, label `abi.kind=credential`), now if the gateway runs, else at the
next `up`. The default profile follows the variable: `ANTHROPIC_API_KEY` →
`abi-claude-code`, `OPENAI_API_KEY` → `abi-codex`, `OPENROUTER_API_KEY` →
`abi-opencode`; `--profile` and `--env-var` choose others. A sandbox sees a
placeholder that the gateway's proxy replaces at the profile's endpoints. In
direct mode the named credentials' values go into the process's environment.
No value goes to a log, a message, `node.json` or `credentials.json`
(`test_no_credential_value_in_logs_events_or_messages`).

## Key rotation and revocation

At `up` and every hour the node reads its key's expiry (`iam.list_keys`).
With less than 15 days left it makes a new key for its own account and
connects with it (30 s at most). Then, in two phases:

1. It subscribes on the new connection to its operations and to every output
   source (`FrameSource.subscribe_on`), next to the old subscriptions, and
   flushes. A process opened meanwhile is taken too.
2. Only when all of that worked, with no await in between: every source
   answers on the new connection (`FrameSource.switch`), the node writes the
   key and `node.json`, leaves the old subscriptions, closes the old
   connection and revokes the old key.

A failure in phase 1 leaves the new subscriptions, closes the new connection
and revokes the new key: the node goes on as before and tries again after 10
minutes. A key it could not revoke (the old one, or the new one of a failed
rotation) is kept in `retired_key_ids` and revoked at the next check (IAM keeps
at most 5 active keys for an account). No process is stopped.

When the broker refuses the key three times in a row ("authorization
violation"), at `up` (the transport of `up` tries again for ever otherwise)
or at reconnects, the key was revoked or the machine removed: the node stops
its processes, keeps the sandboxes and exits 3 with a clear message. The
refusals of a rotation's new connection do not count. If the connection
closes for good otherwise, it exits 4. Limit: a broker that refuses logins for
another reason (its auth service down during the reconnects) looks the same;
the supervisor (systemd, launchd) starts the node again, and the next login
decides.

## Exit statuses

0 a clean stop (SIGINT, SIGTERM); 1 a refusal or an error (the message says
why: one line `abi-node: ...`, never a traceback; `-v` logs it); 2 usage; 3
key revoked; 4 connection lost; 5 Python too old.

## Tests

- `tests/test_node_python.py`: every Python (3.10 included).
- `tests/test_node_units.py`: each command and refusal, no broker, no Docker.
- `tests/test_node_server.py`: a real nats-server, a fake engine, the fake
  gateway (`naas_abi_sdk.openshell.fake_gateway`): frames, input, kill,
  resize, status, the 60 s rule with a fake clock, `close_session`, the
  heartbeat, a node restart, a sandbox in `Error` after the gateway stopped
  (stopped, started, its files kept) and `settle`, direct mode, two first
  opens of one session, an ended process's output for a late pull, a stop
  that hands each output's close 1001 to the engine (and adds no wait when
  no pull can come), an open that ends during a stop, the credential scan.
- Core `engine/nats_websocket_integration_test.py`: rotation (no process
  dropped, the old key refused), a rotation that fails part of the way (the
  old connection stays, the new key is revoked or kept to revoke), revocation
  (exit within seconds) and `up` with a revoked key (exit 3 within seconds, no
  WebSocket session left open) with the real auth callout, warden and IAM over
  the TLS WebSocket listener.

Run them with the core environment (it has the `openshell` package):
`uv run --project libs/naas-abi-core --no-sync pytest libs/naas-abi-sdk/tests -k node`.
