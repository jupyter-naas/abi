# naas-abi-sdk

Small, async Python clients for ABI engine services over NATS, and the runtime
of remote modules: modules that run in their own process and reach the engine
only through NATS. Guide: [Build a Remote Module](https://docs.naas.ai/user-guide/build/sdk/build-a-remote-module);
architecture: [Remote Modules and Jobs](https://docs.naas.ai/developer-guide/architecture/remote-modules). Runtime dependencies:
`naas-abi-proto`, `protobuf` (transitive), and `nats-py`. No ABI core, LangChain,
Dagster, RDF library, database drivers, or HTTP framework (workflows and
pipelines bring pydantic and rdflib through the `[workflows]` and `[rdf]` extras).

```python
from dataclasses import dataclass
from naas_abi_sdk import BaseModule, ModuleConfiguration, ModuleDependencies


class ABIModule(BaseModule):
    @dataclass
    class Configuration(ModuleConfiguration):
        prefix: str = "my-module"

    dependencies = ModuleDependencies(services=("object_storage", "document"))

    async def run(self):
        storage = self.engine.services.object_storage
        await storage.put_object(self.configuration.prefix, "hello.txt", b"hello")
        content = await storage.get_object(self.configuration.prefix, "hello.txt")
        keys = await storage.list_objects(self.configuration.prefix)
        await storage.delete_object(self.configuration.prefix, "hello.txt")
        return content, keys
```

`engine.services` exposes async service methods accepting ordinary Python values
and returning bytes, lists, dictionaries, or portable SDK dataclasses from
`naas_abi_sdk.services.models`. Request construction and response conversion are
internal. Argument names and defaults follow the corresponding core methods where
the v1 contract supports them. No core classes are imported.

Explicit protobuf access remains available through `engine.rpc` or the low-level
`ABIClient`. Those clients cover every v1 RPC endpoint listed in `catalog.py`.
Services: activity_log, cache, coding_environment, dataset, document, email, event,
keyvalue, object_storage, secret, source_control, triple_store, vector_store.
The bus retains its native publish/subscribe and enqueue/dequeue API, including
explicit `msg.ack()` after processing or `msg.nak()` on failure.

Use one client per asyncio event loop. Connections are lazy, shared by all services,
and released by the async context manager. `ABIClient.close()` only closes the
local connection. Explicit `vector_store.close(request)` and
`activity_log.shutdown(request)` are remote administrative operations; do not
call them to dispose of your client on a shared engine.

The token is a service key (`abi_sk_...`): the connection logs in to the broker
with it and each call carries the token it is exchanged for (see
[Service key and permissions](#service-key-and-permissions)). A process of the
engine passes its own token instead, or a synchronous `Callable[[], str]` that
supplies a refreshed one per request. The SDK never holds a signing key and does
not depend on a JWT library. TLS options can be passed as nats-py connection
keyword arguments.

Default deadline: 10 seconds, covering connect and request. Each RPC is attempted
once. A timeout or lost connection may hide a completed write: reconcile before
retrying. Reconnect buffering is disabled. Requests include a trace ID and timeout;
this does not make server execution cancellable. Errors raise `RPCError` with
`code` and the original protobuf `response` for typed domain details. Native
transport exceptions and malformed protobuf errors propagate. The payload ceiling
is 8 MiB, or the broker's lower limit, including request headers.

The unary v1 contract does not serialize process-local model objects, ontology
execution, or arbitrary remote callbacks. Object and model facades use the
chunked transfer contract described below. Agent invocation
uses the separate contract described below. Cache v1 addresses
the engine's cold adapter by default; `cache.tier(index)` selects an explicit tier. Decorators remain local. Event v1 is the durable
log port; live messages use the bus. The engine's triple-store service rejects
`handle_view_event`, an adapter-internal callback, with `NOT_SUPPORTED`. Its `load_schema`
takes the content of a Turtle file, for ontologies (see Ontologies).

See `../../examples/standalone_module/README.md` for the executable full-surface
module and wheel-only dependency isolation check. Run `make deps test lint build`
for this package. Raw client generation is owned by the proto package's `make generate`.
Run `make generate` here to regenerate SDK DTOs and straightforward facade methods.

## Modules

A remote module exports `ABIModule`, extending the SDK's `BaseModule`. It has a
nested `Configuration`, a `ModuleDependencies` declaration, `self.engine.services`,
and `on_load`, `on_initialized`, `on_unloaded` hooks. The runner calls them in that
order around `run()`, and unloads/closes on failure or cancellation. Hooks may be
sync or async. `kv`/`events` aliases and `<service>_available()` checks are supported;
availability indicates a declared capability, not remote health or authorization.
Undeclared access fails explicitly. Module dependencies require discovery enabled.

Pass the module or a narrower service dependency into ordinary components:

```python
class ReportWriter:
    def __init__(self, module):
        self.storage = module.engine.services.object_storage
        self.prefix = module.configuration.prefix

    async def write(self, content: bytes):
        await self.storage.put_object(self.prefix, "report.txt", content)


# In ABIModule.on_initialized(): self.writer = ReportWriter(self)
```

When explicit injection is impractical, `current_module()` resolves the running
module for the current async task. It works inside lifecycle hooks, `run()`, child
tasks, and `asyncio.to_thread`. Concurrent instances of the same module class
remain isolated. There is no `get_instance()` registry. Calling it outside a
runner scope or after unload raises `RuntimeError`. Pass dependencies explicitly
to raw threads or callbacks without a copied context. Own and stop background
tasks in `on_unloaded`; context scoping does not cancel them automatically.

```python
from naas_abi_sdk import current_module


async def save_report(content: bytes):
    module = current_module()
    await module.engine.services.object_storage.put_object(
        module.configuration.prefix, "report.txt", content
    )
```

Install your module package alongside the SDK, supply `ABI_SERVICE_KEY` and
`ABI_NATS_URL`, then run `naas-abi-module my_module --config module.json`.
Alternatively call `await run_module(ABIModule, url=..., token=service_key, configuration=...)`.
The configuration file contains fields for your dataclass, not engine configuration
or credentials. `global_config` is a plain mapping.

### Enrolled machines: the broker over a TLS WebSocket

A machine outside the host (an enrolled laptop or devbox) connects to the
broker's WebSocket listener through the deployment's TLS edge, with the key of
its own service account `machine/<name>`:

```bash
pip install 'naas-abi-sdk[websocket]'   # nats-py's aiohttp transport
abi iam machine create ada-laptop       # an operator: shows the key once
export ABI_SERVICE_KEY=abi_sk_...       # the machine's key
export ABI_NATS_URL=wss://<api host>/nats
```

`Transport` refuses a `ws://` or `wss://` URL at once without the extra, and
names it. The server certificate is checked against the system's CAs;
`SSL_CERT_FILE` names another CA file, or pass `tls=<ssl.SSLContext>` to
`Transport` (and `run_module`). The stacks of `abi deploy local` and ABI's
own `.deploy` serve the listener, and `abi deploy dokploy` with the Compose
profile `machines`; `abi dev up` does not. The listener admits `machine/` keys only; a module key is refused there.
A machine holds no policy at creation, so it gets only the broker's "Always"
subjects (IAM's self-service requests, its own inboxes) until a policy grants
more. Machine keys expire
in 90 days by default. When a key is revoked (`abi iam machine revoke`), the
engine ends the machine's connections within seconds and refuses its
reconnects.

### abi-node: agent sessions on your own machine

`abi-node` runs the agent sessions that ABI sends to an enrolled machine, in
local sandboxes. It needs Python 3.11 or later and Docker (Docker Desktop on
macOS).

```bash
pipx install --python python3.12 'naas-abi-sdk[node]'  # or: uv tool install --python 3.12 'naas-abi-sdk[node]'
abi-node enrol https://<api host> --code XXXX-XXXX     # the code Nexus shows
abi-node credential add ANTHROPIC_API_KEY              # paste the value: not shown
abi-node up                                            # foreground; Ctrl-C stops it
```

From a checkout of this repository (before a release of `naas-abi-sdk` has
the `node` extra), build the two wheels and install the proto package of the
same checkout first, so that a newer `naas-abi-proto` from PyPI does not take
its place:

```bash
W=$(mktemp -d)    # an empty folder: one wheel of each package
uv build --wheel --out-dir "$W" libs/naas-abi-proto
uv build --wheel --out-dir "$W" libs/naas-abi-sdk
pipx install --python python3.12 \
  --preinstall "naas-abi-proto @ file://$(ls "$W"/naas_abi_proto-*.whl)" \
  "naas-abi-sdk[node] @ file://$(ls "$W"/naas_abi_sdk-*.whl)"
```

A deployment whose certificate comes from a private CA (a test stack): put
the CA in `SSL_CERT_FILE` for `enrol` and `up` (`export
SSL_CERT_FILE=/path/to/ca.pem`).

- `enrol <api url> --code XXXX-XXXX [--name NAME]` stores the machine's key
  in a file of mode 600 and never prints it. The API URL is `https://`
  (`http://` only to this machine: `localhost`, `127.0.0.1`, `::1`).
- `up [--allow-direct]` starts a local OpenShell gateway in Docker (loopback
  only, mTLS, telemetry off, image pinned by digest), connects to ABI over
  `wss://` and serves the sessions: one sandbox per session, with no network
  but the session's policy and the endpoints of its credentials' providers.
  A session's sandbox stays until ABI closes the session, across restarts.
  With `--allow-direct`, a session that ABI opens in direct mode runs as you,
  with your files and logins and no sandbox; without the flag the node
  refuses it.
- `credential add NAME [--profile ID] [--env-var NAME]` reads the value from
  stdin only; `credential list` shows names only; `credential remove NAME`.
  The sandbox sees a placeholder; the gateway puts the value in the requests
  to the provider's endpoints only.
- `status` shows the enrolment, the node, the gateway and the sessions.
- `down` stops the node and the gateway; the sandboxes stay. A turn that
  runs then ends `interrupted` in ABI. After the next `up` (or a restart of
  the machine), the session's next prompt or resume starts its sandbox again,
  with the agent's files.
- `remove` revokes the machine's key and deletes the sandboxes, the gateway,
  its volume and the node's files.

The node rotates its own key when it has less than 15 days left, with no
break in a running session; a rotation that fails changes nothing and is
tried again later. When ABI revokes the key (or someone removes the machine),
the node stops its processes and exits with status 3, also when the key is
refused at `up`.

Files: `~/.config/abi-node` and `~/.local/state/abi-node` (or
`$XDG_CONFIG_HOME`, `$XDG_STATE_HOME`); on macOS
`~/Library/Application Support/abi-node`. The node refuses to start when
another user may read them; the message gives the `chmod` to run.

Run it as a service. systemd (Linux), `~/.config/systemd/user/abi-node.service`:

```ini
[Unit]
Description=ABI node
After=network-online.target docker.service

[Service]
ExecStart=%h/.local/bin/abi-node up
Restart=on-failure
RestartPreventExitStatus=3
TimeoutStopSec=30

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload && systemctl --user enable --now abi-node
loginctl enable-linger "$USER"     # keep it running after you log out
journalctl --user -u abi-node -f
```

launchd (macOS), `~/Library/LaunchAgents/ai.naas.abi-node.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>ai.naas.abi-node</string>
  <key>ProgramArguments</key>
  <array>
    <string>/Users/YOU/.local/bin/abi-node</string>
    <string>up</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key>
  <dict><key>SuccessfulExit</key><false/></dict>
  <key>StandardErrorPath</key><string>/Users/YOU/Library/Logs/abi-node.log</string>
</dict>
</plist>
```

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/ai.naas.abi-node.plist
```

macOS notes:

- Docker Desktop 4.34 or later, with Settings > Resources > Network >
  "Enable host networking" on: the sandboxes use the host network. `up`
  reads Docker Desktop's settings and stops with these steps when it is off.
- launchd starts the node with a short `PATH`: keep the folder of `docker`
  in it (above). Docker Desktop must run before the node starts; launchd
  starts the node again when it stops with an error.
- After a revocation (exit status 3) launchd starts the node again and it
  stops again at once: run `abi-node remove`, then enrol again.

Check a Mac from end to end (Apple silicon or Intel, Docker Desktop):

1. **Docker Desktop.** Version 4.34 or later. Settings > Resources >
   Network: turn on "Enable host networking", then "Apply & restart".
   `docker version` must answer.
2. **Install.** `brew install pipx` (or use `uv tool install`), then
   `pipx install --python python3.12 'naas-abi-sdk[node]'` (or from a
   checkout, above). `abi-node --version` must answer.
3. **A code.** In Nexus, Account > Machines > "Add a machine". The code is
   good for 10 minutes, one time.
4. **Enrol.** `abi-node enrol https://<api host> --code XXXX-XXXX --name
   <a name>`. `abi-node status` shows the machine, its account and the
   broker URL (`wss://<api host>/nats`).
5. **A credential.** `abi-node credential add ANTHROPIC_API_KEY`, paste the
   key, then Enter (nothing shows). `abi-node credential list` shows the
   name only.
6. **Up.** `abi-node up`. It starts the gateway container
   (`abi-node-gateway`), connects, and says `Serving abi.node.<token>`. If
   host networking is off, it stops and says how to turn it on. In Nexus the
   machine shows online within 10 s.
7. **A session.** Start an agent session on the machine (in Nexus, or
   `POST /api/agent-sessions` with `machine_id`) with a profile whose
   program runs Claude Code in ABI's agent image: the program's `image` is
   the index digest that `.github/workflows/build_agent_sandbox_image.yml`
   prints, and its `machine_credentials` has `ANTHROPIC_API_KEY`. The
   workspace must offer the profile's model. The first start pulls
   the `linux/arm64` image of the index: it can take minutes. The session's
   first status says that it runs jailed, in the machine's sandbox. Send a
   prompt: the answer comes from the model with your key. `docker ps` shows
   the sandbox and its supervisor.
8. **Remove.** Remove the machine in Nexus: the node stops its processes and
   exits with status 3 within seconds. Then `abi-node remove --yes`: it
   deletes the sandboxes, the gateway, their volumes and images, and the
   node's files. `docker ps -a` and `docker volume ls` show nothing of the
   node.

Exit statuses: 0 stopped, 1 refused or failed, 2 usage, 3 key revoked,
4 connection lost, 5 Python too old. See `naas_abi_sdk/node/AGENTS.md`.

### Service key and permissions

A module runs as its own service account, `module/<project>/<module_id>`, and
holds a service key (`abi_sk_...`), never a signing secret. An admin creates both:

```bash
abi iam service-account create module/default/acme.research --key
```

The SDK logs in to the broker with the key (user `sa`, the key as password) and
exchanges it at `abi.iam.v1.token` for an engine-signed token of at most ten
minutes, renewed at half its life. The broker gives the connection only the
subjects its approved policy allows, until the engine ends the connection on an
IAM change: a revoked key or a narrowed manifest reaches the broker within
seconds, and the transport never reconnects on a timer. A call to another module's agent, model or app carries a
token addressed to that host (`abi:host:<sa>`, from its subject), exchanged
with the same key: the host reads it, no kernel service accepts it, and
discovery accepts it from that host only.

At start the module submits its permission manifest, a policy document, and
waits until an admin approves it (`abi iam module approve
module/default/acme.research`, optionally `--document narrowed.yaml`). Until then
it can call nothing but IAM. The manifest is `BaseModule.permissions`, else
`permissions.yaml` beside the module's code, else derived from `dependencies`:
its own `document`/`dataset` namespace, the secrets named `<module id>/...`,
every action of the other services it declares (sending only for `email`, and no
`source_control:AddCollaborator` or `RemoveCollaborator`), the agents, models and apps of
the modules it depends on, and its own jobs. Bus topics are never derived:
declare `bus:Publish` and `bus:Consume` on `abi:bus:topic/<topic>` yourself.

```python
class Research(BaseModule):
    module_id = "acme.research"
    dependencies = ModuleDependencies(services=("document",))
    permissions = {
        "version": "2026-10-13",
        "statements": [
            {
                "effect": "Allow",
                "actions": ["document:Get", "document:Put"],
                "resources": ["abi:document:document/${module.id}/*"],
            }
        ],
    }
```

A changed manifest waits for approval again while the module keeps running on
the approved one. Revoke a key with `abi iam key revoke`: the next exchange and
the next broker connection fail, and tokens already issued expire within ten
minutes. `abi dev up` creates the account and a fresh key for each dev module
and approves its manifest.

Migration preserves module structure/lifecycle; it is not binary compatibility
with arbitrary engine modules. Change the base imports, declare service names
instead of core classes, use dataclass configuration, and await SDK operations
with ordinary Python arguments. Workflow/agent/FastAPI auto-discovery, live model objects,
and access to another module's Python objects are not silently emulated. Port business logic
separately from those framework-specific components.

`client.cache.tier(index)` addresses a configured cache tier by its order in the
engine's `services.cache.adapters` list. The default `client.cache` remains the
v1 cold endpoint. Tier contracts use the same protobuf messages, with subjects
`abi.svc.cache.v1.tier.<index>.<method>`.

## Jobs

A module declares jobs and runs them in its own process; JetStream schedules
and delivers the triggers. One replica takes
each trigger, and delivery is at least once.

```python
from datetime import timedelta
from naas_abi_sdk.jobs import Cron, Every, JobContext, OnEvent, job


class ABIModule(BaseModule):
    @job(triggers=(Every("1h"),), timeout=timedelta(minutes=5), max_attempts=3)
    async def refresh(self, ctx: JobContext) -> dict:
        if not await self.has_work():
            ctx.skip("nothing to do")  # SKIPPED, hidden by default
            return {}
        ctx.log("refreshing")
        return {"ok": True}  # stored on the run record
```

- Triggers: `Cron` (six fields, seconds first, optional `time_zone`), `Every`
  (a Go duration or a timedelta, at least 1 s), `OnEvent(subject)` or
  `OnEvent(event_type=..., filter={...})`.
- `max_concurrency` (default 1: no overlap), `timeout` (sets `ctx.cancelled`),
  `max_attempts` (default 1).
- `skip_if_running=True` (on `@job`, `@workflow`, `declare_workflow` and
  `JobSettings`): one run per input at a time. A run claims its input before it
  starts; one whose input another active run (`RUNNING` or `RETRYING`) holds
  ends `SKIPPED`, naming that run, instead of queueing behind it (a poller's
  next tick). A retry holds its own claim and never skips itself; the claim of
  a finished run, or of one whose heartbeats stopped, is taken over. The
  skipping run takes a slot to start, so set `max_concurrency` to at least two
  per input that can overlap. A caller waiting on a skipped workflow gets no
  output (`None`).
- `self.trigger_job(name, payload, idempotency_key=...)` (sync) or
  `await self.atrigger_job(...)` triggers the module's own jobs; another
  module's: `await self.engine.modules[id].get_job(name)`, then
  `run = await job.trigger(payload)` and `run.status()`, `run.wait()`,
  `run.cancel()`. A repeated `idempotency_key` within 2 minutes is the same run.
- Runs are documents in the module's namespace (`QUEUED`, `RUNNING`,
  `RETRYING`, `SUCCEEDED`, `SKIPPED`, `FAILED`, `TIMED_OUT`, `CANCELLED`),
  pruned after 7 days (1 hour for skipped runs, at most 1,000 per job). Modules
  host jobs only with discovery; the engine that hosts it creates the jobs
  stream.

### Workflows

A workflow is a job with a typed input and output whose handler checkpoints its
steps (the decision is in `AGENTS.md`): when a run is retried, the
steps that finished return their stored results and only the rest run.

```python
from naas_abi_sdk.workflows import FlowContext, workflow


class ABIModule(BaseModule):
    @workflow(triggers=(Cron("0 0 * * * *", input={"topic": "db"}),), max_attempts=3)
    async def digest(self, ctx: FlowContext, inp: DigestInput) -> DigestOutput:
        items = await ctx.step("collect", self.collect, inp.topic, retries=2)
        await ctx.map_call("map", "acme.items", "enrich", [{"id": i} for i in items])
        return DigestOutput(count=len(items))
```

- Input and output are pydantic v2 models (duck-typed: the SDK does not depend on
  pydantic) or `dict` with `input_schema=`/`output_schema=`. The JSON Schemas are in
  the descriptor. An invalid input fails the run without a retry.
- `ctx.step`, `ctx.map` (in-process fan-out), `ctx.call` and `ctx.map_call` (child
  runs on any replica of any module). Step keys are unique per run and the same on
  every attempt; a step result is JSON, at most 256 KiB.
- Callers: `await ABIClient(...).get_workflow(module_id, name, project=...).run(input)`,
  `await self.engine.modules[id].get_workflow(name)`, `self.get_workflow(name)`;
  `start(input)` returns a `WorkflowRun` (`status`, `wait`, `result`, `steps`, `cancel`).
- `Cron(..., input={...})` and `Every(..., input={...})` are the run's payload;
  changing the input republishes that schedule only.

## Document state and LangGraph checkpoints

Modules can declare `"document"`. `self.engine.services.document` binds requests
to the module's Python module name; it rejects rebinding and conflicting request
namespaces. Direct ABIClient users explicitly call
`client.document.for_namespace("my_package.agents")`. The document service asks
IAM on every call: a module reaches the namespaces its approved policy names (its
own, `${module.id}`, by default).

Document RPCs cover collection declarations/list/drop, put/get/delete,
find/pagination, and count. `if_version=0` is create-only, positive versions are
compare-and-swap, and omission is unconditional. The document facade encodes and decodes Python dictionaries automatically;
bytes, datetimes and large integers retain their types. No database credentials are needed by clients.

Install `naas-abi-sdk[langgraph]` only in modules that run LangGraph:

```python
from naas_abi_sdk.langgraph import DocumentCheckpointSaver

# In your async ABIModule.on_initialized():
self.checkpointer = DocumentCheckpointSaver(
    self.engine.services.document, agent_id="reviewer-v1"
)
await self.checkpointer.setup()
self.graph = builder.compile(checkpointer=self.checkpointer)

# In an async module operation:
result = await self.graph.ainvoke(
    {"messages": [...]}, {"configurable": {"thread_id": conversation_id}}
)
```

Use `ainvoke`/`astream`; synchronous graph invocation is not supported by this
saver. It supports history, pending writes, interrupts/resume, and thread deletion.
A stable agent ID and module namespace let another process resume the same graph;
different agents remain isolated even when conversation IDs match. Run only one
execution per agent/thread at a time; shared persistence is not an execution lock.
Stop a thread's runs before deleting it. Metadata filtering is performed while
paging history; full snapshots remain subject to RPC payload limits.

Existing core agents keep their current PostgreSQL/memory selection. This optional
saver does not migrate old checkpoints, launch remote agents, or provide discovery.
Those are outside the saver's scope.

## Facade compatibility boundaries

- All remote I/O is async. SDK dataclasses and exceptions are independent of core
  types; catch SDK service errors or `RPCError` and inspect its `code`.
- Cache reads visit configured tiers in order, writes select cold, and deletes
  visit all tiers. `cache.hot`/`cache.cold` and `await cache.hot_available()` use
  the authenticated `cache.describe` endpoint added with this SDK. Upgrade the
  engine alongside this SDK. Transport failures propagate; only cache misses and
  expiry cause tier fallback. Pickle and cache decorators are not supported.
- Install `[rdf]` for RDF graph/query results; the base package never imports
  rdflib eagerly. RDF callback subscriptions and schema helpers are not exposed.
- Events use SDK `Event(event_type, payload)` values instead of core ontology
  instances. Vector methods accept lists of floats. Raw cache/vector operations
  produce mutation audit events at the owner, matching in-engine callers.
- KV lock contexts, local model objects and framework-specific
  helpers have no equivalent here. Unsupported operations are not silently run
  locally. Use `engine.rpc` for administrative or lower-level contract operations.
- `current_module()` finds the current instance only. `engine.modules` resolves
  declared dependencies through discovery; `get_agent` returns an AgentProxy.

See `examples/standalone_module/user_module.py` at the repository root for a
protobuf-free module exercising the facades against a separate engine process.

## Module discovery

Configure exactly one engine to host the registry for a project:

```yaml
nats:
  nats_url: nats://127.0.0.1:4222
  discovery:
    project: default
    lease_seconds: 20
```

Without `discovery`, existing engine startup is unchanged. The registry needs
JetStream enabled and bucket permissions on its broker connection. It stores an
atomic bounded snapshot (256 live instances / 512 KiB) and verifies logical expiry
on every read. This first version supports one configured owner per project.
A separate process can host it through core's `start_discovery` factory.

```python
from naas_abi_sdk import (
    BaseModule,
    ModuleDependencies,
    AgentDescriptor,
    DiscoveryConfiguration,
    run_module,
)


class Provider(BaseModule):
    module_id = "acme.research"  # Stable even when launched as __main__.
    package_version = "1.0.0"
    agents = (AgentDescriptor("Researcher", "Find supporting evidence"),)

    async def run(self):
        await stop_event.wait()  # Your application's shutdown event.


class Consumer(BaseModule):
    module_id = "acme.consumer"
    dependencies = ModuleDependencies(modules=("acme.research",))

    async def on_initialized(self):
        research = self.engine.modules["acme.research"]
        self.agents = await research.list_agents()

    async def run(self):
        return self.agents


# In separate processes, each with its own service key:
# await run_module(Provider, url=url, token=provider_key, discovery=DiscoveryConfiguration())
# await run_module(Consumer, url=url, token=consumer_key, discovery=DiscoveryConfiguration())
```

For package entrypoints the CLI accepts `--discovery-project default`. Registration
starts after on_load. Dependencies must become READY before on_initialized runs;
the default startup bound is 60 seconds, with 2-second dependency refresh. SDK
string dependencies currently request module contract major 1. Registration
publishes the module's explicit contract_major; clients can use DiscoveryClient
for explicit version lookup. Replicas of one contract declare identical dependency
and agent metadata. Changing that metadata requires a new contract major.

The heartbeat runs every 5 seconds (or a quarter lease for shorter leases), with
jitter. `module.discovery_status` exposes last-confirmed readiness and becomes
UNAVAILABLE after confirmation expires. Dependency loss yields DEGRADED on the
registry without killing independent module work. Every ModuleProxy lookup queries
fresh state; missing, incompatible and not-ready modules have distinct RPC error
codes. Recovery after lease loss keeps the instance id with a fresh lease. A rollout id
and its module list cut a deploy over together: the previous generation stays
ready until every listed module is up, then it drains. `SIGTERM` stops new
work, finishes runs and jobs already started, and unregisters. A hard crash is
handled by lease expiry.

Set `ABI_HEALTH_PORT` to open a probe with no extra dependency. `GET /health` is
liveness and stays up while the process is draining. `GET /ready` is 200 only
when discovery reports `READY` (or discovery is off). Other statuses return 503.
`ABI_HEALTH_HOST` defaults to `0.0.0.0`. Leave the port unset and nothing listens.

`list_agents()` returns descriptors; `get_agent(name)` returns an invocable
proxy when its capability is registered. Legacy engine modules are not automatically
published. A module registers under its own name only: discovery binds a
module id to the service account `module/<project>/<module_id>`, and the
module's hosting subjects carry that account's token. Declaration checks are not
authorization.

Run the standalone demo to see a consumer wait, discover a provider's agent,
observe provider death, and recover after a replacement process registers.

## Remote agents

With discovery enabled, `await module.get_agent(name)` returns an `AgentProxy`.
The proxy preserves the Agent/IntentAgent prompt API with async network calls:

```python
research = self.engine.modules["acme.research"]
agent = await research.get_agent("Researcher")
answer = await agent.invoke("Explain the result")
async for event in agent.stream_invoke("Explain it step by step"):
    print(event["event"], event["data"])
```

Each proxy has `name`, `description` and `state.thread_id`. `duplicate()` creates
an independent conversation; `state.set_thread_id(...)` selects a stable one.
Intent matching stays in the owner process. Raw graphs, model clients, Python
callbacks and parent-graph handoffs are not serialized.

Providers declare the invocation capability and bind a handler before readiness:

```python
import asyncio
from naas_abi_sdk import BaseModule, ModuleDependencies, AgentDescriptor
from naas_abi_sdk.agent_host import InvocationContext


class Researcher:
    async def invoke(self, prompt: str, context: InvocationContext) -> str:
        return f"Received: {prompt}"


class ABIModule(BaseModule):
    module_id = "acme.research"
    dependencies = ModuleDependencies(services=("document",))
    agents = (
        AgentDescriptor(
            "Researcher", "Research a question", capabilities=("agent.invoke.v1",)
        ),
    )

    async def on_initialized(self):
        self.expose_agent("Researcher", Researcher())

    async def run(self):
        await asyncio.Event().wait()
```

A handler may also implement async `stream_invoke(prompt, context)`, yielding
`{"event": ..., "data": ...}` string pairs. Core SSE types (`message`, `done`,
`ai_message`, tool events and routing events) pass through unchanged. Without that
method, the host emits the completed invoke result as a message followed by done.
Streaming status reconstructs result text from message events joined by newlines;
`invoke()` preserves the handler's exact string result.

A module hosting an existing core Agent or IntentAgent can use:

```python
from naas_abi_core.services.agent.RemoteAgentAdapter import RemoteAgentAdapter

self.expose_agent("Researcher", RemoteAgentAdapter(existing_agent))
```

Only that provider needs ABI core. The adapter duplicates the agent with a scoped
thread ID and retains its configured checkpointer. It does not convert a synchronous
core graph to the async document checkpointer. Native async handlers can use
DocumentCheckpointSaver with `context.thread_id`, which is scoped to project,
module, agent and authenticated caller. The default SDK stays at four packages.

Install `[agents]` for `agent.as_tools()`. Use the resulting tool's `ainvoke` in
async LangGraph parents. Tools created inside the module event loop also support
synchronous core agent worker threads; they dispatch back to that loop. Calling
synchronous `tool.invoke` on the loop itself fails explicitly. Parent RunnableConfig
thread IDs propagate into separate remote conversations. Pass these as tools;
an AgentProxy is not an instance of the core Agent class for `agents=[...]` checks.

### Invocation status, replay and cancellation

```python
handle = await agent.submit("Research this", invocation_id="job-123")
status = await handle.status()
answer = await handle.result(timeout=120)

# Reattach after a lost reply or reconnect:
handle = agent.invocation("job-123")
async for event in handle.events(after_sequence=42):
    print(event)

# Explicit, cooperative cancellation:
await handle.cancel()
```

Submission uses a stable ID and document create-only/CAS operations. Repeating an
ID with identical caller, prompt, thread, mode and deadline returns the stored run;
changed input raises INVOCATION_CONFLICT. Ambiguous submission failures raise
SubmissionUncertain with a handle. There is no automatic invocation retry or
execution takeover. Status can be read through a replacement provider with the
same module/agent identity. A lost owner remains an unknown execution outcome,
not proof of failure. Live discovery does not guarantee a worker is making progress.

Conversation claims never expire automatically. Worker death or an ambiguous
storage write can leave one behind; reconcile the run and prove the old worker is
stopped before an operator removes a claim. Do not use the discovery lease to
unlock execution. This is intentionally conservative and is not exactly-once tool
side effects or a fenced failover scheduler.

Execution has no total deadline by default; an explicit deadline allows 1..3600
seconds. The provider also enforces a 300-second inactivity timeout, reset after
each persisted stream event. Configure it with
`run_module(..., agent_idle_timeout_seconds=600)` (positive and finite).
Non-streaming invocation must finish within that inactivity budget. Active streams
have no total-duration limit. Wait timeouts and
abandoning a stream do not cancel remote execution. Cancellation marks CANCELLING;
CANCELLED/TIMED_OUT is persisted only after execution stops. Synchronous core
inference cannot be forcibly interrupted: the adapter waits for its worker thread
before releasing the claim. Completed side effects cannot be undone. Graph
interrupt/resume is not yet part of this protocol.

The host admits at most 200 active runs per process (`MAX_ACTIVE_RUNS`),
shared by every agent it hosts; one more fails with `AGENT_BUSY`. Prompts remain bounded to
64 KiB. Events and results are stored separately as immutable 8 KiB fragments;
there is no 64 KiB output limit or 1024-event cap. The run record holds committed
sequence counters and stays small. Status returns up to 64 event references;
the SDK retrieves and reconstructs their exact text, including UTF-8 boundaries.
The new wire format is explicitly negotiated (`output_format=2`); upgrade SDK
providers and consumers together. Older consumers fail with `UPGRADE_REQUIRED`
instead of receiving empty events. Existing inline records can still be read.

Records/fragments are retained until explicitly cleaned by an operator; no
automatic retention policy is installed, because deleting deduplication records
changes retry safety. Reserve `agent_runs_*`, `agent_claims_*`, and `agent_events_*`.
Interrupted writes can leave unpublished fragments, which must be cleaned with
their invocation after reconciliation. Status membership views cache for at most
one second; routing failures invalidate the caller cache without replaying calls.

Providers authenticate incoming issued tokens through discovery's authorize_agent
RPC using their own issued token and lease. Signing keys stay in the engine.
This forwards the caller's bearer token to the trusted provider for verification;
use broker TLS. Each module's approved policy decides which agents it may
invoke, and the broker refuses the rest. Caller identity guards invocation status
and cancellation; declaration checks alone are not authorization.

## Remote models

Install `naas-abi-sdk[models]` to use models already registered by the engine's
provider modules. The engine exposes its model registry automatically when
its top-level NATS configuration is enabled. No additional model configuration
or provider credentials are needed in the consumer.

```python
from naas_abi_sdk import BaseModule, ModuleDependencies

class ABIModule(BaseModule):
    dependencies = ModuleDependencies(services=("model_registry",))

    async def run(self):
        registry = self.engine.services.model_registry
        registered = await registry.get_default_chat_model()
        chat = registered.model  # LangChain BaseChatModel proxy
        response = await chat.ainvoke("Explain this result")
        print(response.content)
        async for chunk in chat.astream("Explain it step by step"):
            print(chunk.content, end="")

        embedding = (await registry.get_default_embedding_model()).model
        vector = await embedding.aembed_query("A document to index")
        return vector
```

The module `timeout` controls each transport exchange, not total inference time.
Explicit model lookups use
`await registry.get_chat_model(canonical_id, provider=None)` or
`get_embedding_model(...)`; `get`, `list_models`, and `list_canonical_ids` are
also available. Like core, lookups return a wrapper whose `.model` is the usable
LangChain model. Pass `.model` to your agent. Core's NATS registry client returns
core wrappers automatically for existing local agents.

`chat.bind_tools([tool])` sends tool definitions; tool execution stays with your
agent. Tool calls/results, streamed tool arguments, usage metadata and portable
multimodal message content survive the boundary. Generic LangChain
`with_structured_output(schema)` uses tool calling and parses locally. Provider
support still determines which tools, formats and JSON generation options work.
Python callbacks, credentials, live model objects, and non-JSON provider options
cannot be sent. The proxy is not a provider-specific model subclass.

Sync `invoke`, `stream`, `embed_query` and `embed_documents` are supported from
worker threads while the module's event loop remains running. On that loop, use
async methods; otherwise a sync call would deadlock. No inference call is replayed
automatically. Transfers are ephemeral and have bounded packet queues. SDK model
inputs, results and streamed chunks are fragmented across broker-sized packets;
there is no 512 KiB logical-message ceiling or default total generation deadline.
Polling keeps an active generation alive even before its first token. Transfers
expire after 60 seconds without client activity by default.
Closing a stream requests cancellation, which cannot guarantee that provider
billing or synchronous work stops. Registry/model ownership stays with the
configured engine; publishing models from SDK provider modules is future work.

Runnable example: `examples/standalone_module/model_module.py`. `make demo-sdk`
launches it in a separate environment containing LangChain, SDK and proto, with
no ABI core installed. The base worker still verifies its four-package install.


## Workflows, pipelines and integrations

A module holds them like an in-engine module does, written on `naas_abi_sdk`
only. They run in the module's process, for its own agents, and each workflow or
pipeline class is also a durable workflow other modules start by name (see "Calling
another module's workflows and pipelines").
The decisions, with what stays out of scope, are in
`AGENTS.md`, Decision (2026-10-26).

```python
# <package>/workflows/GreetWorkflow.py   (pip install 'naas-abi-sdk[workflows]')
from naas_abi_sdk.workflow import Workflow, WorkflowConfiguration, WorkflowParameters


class GreetWorkflowParameters(WorkflowParameters):
    name: str


class GreetWorkflow(Workflow[GreetWorkflowParameters]):
    """Greets someone: an agent reads this to decide when to call it."""

    async def run(self, parameters: GreetWorkflowParameters) -> dict:
        return {"message": f"Hello, {parameters.name}!"}
```

- `Workflow[P]` and `Pipeline[P]` (`naas_abi_sdk.pipeline`, needs `[workflows,rdf]`)
  have `async def run(self, parameters: P)`; parameters are a pydantic model
  (`WorkflowParameters`, `PipelineParameters`). A workflow returns a
  JSON-serializable value or a pydantic model, a pipeline an rdflib `Graph`.
  Each has a `<Name>Configuration` dataclass. `Integration`,
  `IntegrationConfiguration` and `IntegrationConnectionError`
  (`naas_abi_sdk.integration`) are standard library only: a code pattern, as in
  engine modules. The module neither finds nor serves integrations.
- `BaseModule` finds the `Workflow` and `Pipeline` subclasses defined under the
  package's `workflows/` and `pipelines/` (recursively; `*_test.py`, `test_*.py`,
  `tests/`, abstract classes and classes that are only imported are skipped). Set
  `workflows = (...)` or `pipelines = (...)` on the class to declare them instead.
  `ABIModule.get_workflow_classes()` and `get_pipeline_classes()` return them by
  name at class level, before the module registers. The name is the class name
  in snake case (`GreetWorkflow` is `greet_workflow`), one NATS subject token,
  unique per kind; its durable workflow is `workflow.greet_workflow`.
- After `on_initialized` the module builds each one: `New(module)` (a
  classmethod, sync or async) if the class defines it, else the class with an
  empty `<Name>Configuration`. A class that needs arguments is bound in
  `on_initialized` with `self.expose_workflow(name, instance)` or
  `self.expose_pipeline(name, instance)`. A discovered class that is neither
  buildable nor bound stops the module from starting, with a message naming it.
- An agent takes its tools when it is built, and agents are built in
  `on_initialized`, before that build. Call `await self.build_processes()` there
  first (bind the classes that need arguments with `expose_*` before it); it builds
  what is not bound yet, and is idempotent, so the build after `on_initialized`
  leaves those instances alone:

  ```python
  async def on_initialized(self):
      await self.build_processes()
      tools = self.get_workflow_instance("greet_workflow").as_tools()
      agent = IntentAgent(..., tools=tools)
      self.expose_agent("greeter", agent.as_handler())
  ```
- `self.get_workflow_instance(name)`, `self.get_pipeline_instance(name)`,
  `self.get_workflows()` and `self.get_pipelines()` return the built instances.
  `self.get_workflow(name)` is the module's durable workflow (see "Workflows").
- `instance.as_tools()` returns a LangChain `StructuredTool` (extra `[agents]` or
  `[agent]`): named by the slug, described by the class docstring, taking the
  parameters model, and running `run` on the module's loop (call it from
  `on_initialized` after `build_processes()`, or later, on that loop). A pydantic result comes back as JSON
  data and a graph as `{"format": "text/turtle", "triples": n, "data": ...}`.
- `import naas_abi_sdk` needs none of pydantic, rdflib or LangChain. Importing
  `Workflow` without pydantic, `Pipeline` without rdflib, or calling `as_tools()`
  without LangChain raises an `ImportError` that names the extra.
- `abi new workflow|pipeline|integration <Name> <folder>` inside a remote module
  writes these classes and a test beside them.
- A module with workflows or pipelines publishes them as durable workflows:
  `run_module` needs `discovery=` and the `document` service in
  `dependencies.services` (it raises before connecting without them).

### Calling another module's workflows and pipelines

Each `Workflow` and `Pipeline` class is published as a one-step durable workflow
(see "Workflows"), as the engine publishes an in-engine module's classes:
`workflow.<slug>` or `pipeline.<slug>`, the parameters model as input schema, the
class docstring (cut to 512 UTF-8 bytes) as description, the `run` return
annotation as output schema. Declare the module in `dependencies.modules`, then:

```python
a = self.engine.modules["a"]
greet = await a.get_workflow("workflow.greet_workflow")
result = await greet.run({"name": "Ada"})                  # a JSON value
run = await greet.start({"name": "Ada"}, idempotency_key="ada")
tools = greet.as_tools()                                   # one LangChain tool, "greet_workflow"

out = await (await a.get_workflow("pipeline.load_pipeline")).run({"count": 3})
graph = Graph().parse(data=out["data"], format="turtle")   # out["triples"] is the count
```

- A run is a job run: a run record, the System app's Jobs tab (with a launch form),
  `run.cancel()` (which cancels `run`). Its one step, `run`, is journaled: a retried
  run does not run a finished `run` again.
- The result is JSON as pydantic dumps it (nested models, dataclasses, datetimes,
  UUIDs, decimals). A graph is `{"format": "text/turtle", "triples": n, "data":
  "<turtle>"}`, `data` left out with a `note` above 60 KiB; any other result above
  60 KiB is `{"omitted": true, "bytes": n, "limit": 61440, "note": ...}`. Write a
  large graph to the triple store from the pipeline itself.
- The input is validated into the parameters model before `run`: an input it refuses
  fails the run without a retry (`InvalidWorkflowInput`), naming the fields, not
  their values.
- `WorkflowProxy.as_tools()` (extra `[agents]`) returns one tool named after the
  last segment of the workflow name, described by its descriptor, taking its input
  schema.
- Like any job, a workflow is started by publishing its trigger: any module of the
  project may start it. There is no per-caller authorization.
- The kernel REST API mounts no workflow or pipeline route, remote or in-engine. Start
  them through Nexus (`/api/workflows` for platform admins, `/api/workspaces/{id}/workflows`
  with `module:RunWorkflow` or `module:RunPipeline`; NATS mode).

### Workflows and pipelines on a schedule

`job` on the class sets its workflow's triggers and limits:

```python
from datetime import timedelta
from naas_abi_sdk.jobs import Cron, JobSettings


class IngestPipeline(Pipeline[IngestParameters]):
    """Loads the nightly export."""

    job = JobSettings(
        triggers=(Cron("0 0 2 * * *", input={"source": "export"}),),
        timeout=timedelta(minutes=10),
        max_attempts=3,
    )

    async def run(self, parameters: IngestParameters) -> Graph: ...
```

- `job` is a `JobSettings(triggers=(), timeout=None, max_attempts=1, max_concurrency=1)`
  (`naas_abi_sdk.jobs`). A class without `job` has no trigger and these defaults:
  one attempt and one run at a time. Callers start it by name either way.
- A `Cron` or `Every` trigger's `input` (default `{}`) is the run's parameters. An
  `OnEvent` run takes the event's `data`.
- Startup fails (`run_module` raises before it connects) when a `Cron`/`Every`
  input does not validate against the parameters model, when `job` is not a
  `JobSettings`, or when `workflow.<slug>` is also an explicit `jobs`, `@job` or
  `@workflow` name.
- Delivery is at least once and `max_attempts` may retry: `run` must be safe to
  repeat. `timeout` cancels `run` and ends the run `TIMED_OUT`.

## Apps

A module serves web apps through Nexus without a port, hostname or route of its
own. Each `apps/<name>/manifest.json`
next to the module's package is an app: discovery announces it, Nexus lists it
and forwards its requests under `/app-remote/<grant>/<module_id>/<name>/` over
NATS, and the module answers. Files of the folder (HTML, scripts, styles,
images, fonts, JSON) are served as they are. Any other request goes to the ASGI
application bound to the app, so an app can have a backend:

```python
from fastapi import FastAPI, Request
from naas_abi_sdk import BaseModule, ModuleDependencies

api = FastAPI()

@api.get("/api/report")
async def report(request: Request):
    user = request.scope["abi"]["user_id"]  # the user the caller's credential acts for
    return {"user": user}

class ABIModule(BaseModule):
    module_id = "acme.research"
    dependencies = ModuleDependencies(services=("document",))

    async def on_initialized(self):
        self.expose_app("console", api)  # apps/console/manifest.json
```

The app's page calls `fetch("api/report")`, relative to its folder. The ASGI
app runs in the module's process with `root_path` set to the Nexus path, and its
lifespan (startup and shutdown) runs with the module. Nexus checks the user's
access, then forwards the request without the user's credential.

`request.scope["abi"]` holds `user_id` (the user the caller's verified credential
acts for, empty for a caller acting for nobody), `principal` (`id`, `kind`, `name`:
whoever holds the credential, which may act for that user), `container` (the name
of the container the user opened the app from, `abi:...`, the one its calls for the
user are made in; empty without a `user_id`) and `workspace_id` (the Nexus workspace
id of that container, kept for the apps that read it; empty without a `user_id`) and `files`
(what that user may do in that workspace with the drives outside it, `{"platform_files": mode,
"org_files": mode}`, each `off`, `read` or `write`). The app host takes the user and the principal from
discovery's verification of the caller's token, never from the request, so
another module can call an app, but never on behalf of a user it does not act
for. Keep each container's data apart with `container`. A lifespan's state (`yield {...}`) reaches each request
(`request.state`).

Platform Files and Organization Files are not the workspace's own: a user may use them in a
workspace only when IAM lets them **and** the workspace's offer gives them (Workspace
settings > Files). IAM alone cannot tell the second, so do not ask it
`explain(nexus:ListPlatformFiles, ...)` for the user: read the decision Nexus sends with the
request. The app host keeps `files` only when the verified actor is Nexus's own service
account; anything else, and an older Nexus that says nothing, reads `off`:

```python
from naas_abi_sdk import drives

@api.get("/api/gallery")
async def gallery(request: Request):
    if not drives.may_use_platform_files(request):  # write=True for a change
        raise HTTPException(403, "Platform Files are not available in this workspace")
    ...
```

`drives.drive_mode(request, "org_files")` gives the mode itself. The decision is the
request's: pass what a job needs as its input, from the request that starts it.

The page runs sandboxed, in an opaque origin, apart from the Nexus session. The
grant in its URL is its only credential:

- Use URLs relative to the page, or built from `root_path`: both keep the grant.
- `localStorage`, `sessionStorage` and `document.cookie` throw. Keep state in
  memory or in the backend.
- Nexus passes on an allow-list of headers each way.
- Do not keep a session in a cookie. The page's `fetch()` calls are
  cross-origin and carry no cookie. Only navigations and form posts inside the
  frame send one, and only with a `Path` under `root_path`, no `Domain` and
  `SameSite=None; Secure`. The user is already known: `request.scope["abi"]["user_id"]`.

Bodies stream. A large upload reaches `request.stream()` chunk by chunk as the
app reads it, never faster, so a module can pass it on without holding it:

```python
@api.put("/api/files/{name}")
async def upload(name: str, request: Request):
    await storage.put_object_stream("uploads", name, request.stream())
    return {"stored": name}
```

A `StreamingResponse` (a download, server-sent events) leaves as the app sends
it; when the browser leaves, the app is cancelled, even while it waits for its
next event. Set `Content-Length` when you know it: Nexus forwards it, and a
browser then tells a cut download from a whole one (a stream that fails is
aborted either way). When the module stops, a stream still open ends with an
error. Nexus refuses uploads above the app's `max_upload_bytes` (manifest;
default 1 GiB), and the module stops reading there too. Uploads run 16 at
once per module process (`AppHost(max_uploads=)`), apart from other requests.
An app that neither reads nor answers for 60 s gets 504; there is no total
limit. An exception the app raises, an `RPCError` of a service it called
included, is a 502 for the browser. Multipart forms
work, but FastAPI's `UploadFile` spools each file (to disk above 1 MB): send a
very large file as the raw body instead. Declare `apps = (AppDescriptor(...),)` on the class instead
of the folder for an app without files.

### WebSockets

An app's ASGI application can have WebSocket routes. The page opens the socket
at a URL relative to the page, so that it keeps the grant, and with the `ws`
scheme of the page's own address:

```javascript
// In the page, at .../console/index.html: the socket opens at .../console/ws/terminal.
const url = new URL("ws/terminal", location.href);
url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
const socket = new WebSocket(url, ["terminal.v1"]);
socket.binaryType = "arraybuffer";
```

The route is a usual FastAPI (or Starlette) WebSocket route:

```python
from fastapi import WebSocket, WebSocketDisconnect

@api.websocket("/ws/terminal")
async def terminal(websocket: WebSocket):
    user = websocket.scope["abi"]["user_id"]  # as for HTTP
    await websocket.accept(subprotocol="terminal.v1")
    try:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return
            if message.get("text") is not None:
                await websocket.send_text(message["text"])
            else:
                await websocket.send_bytes(message["bytes"])
    except WebSocketDisconnect:
        return
```

Nexus checks the grant at the handshake, and again every 60 seconds while the
socket is open: a grant that is revoked or expired, or whose user is
suspended, closes the socket with 1008. A link made in "view as" opens no
WebSocket (403): a socket lets the page write as the person. The scope has the
same `abi` block, `root_path`, `state` and allowed headers as an HTTP request,
and `subprotocols` (what the browser asks for). An app that closes the socket
before it accepts it refuses it: the browser's handshake fails (403).

The frames go over NATS in the two directions, text and binary, as pulled
batches. A slow side stops the other: the app's `send` waits while Nexus has
not taken its frames, and Nexus stops reading the browser while the app has
not taken its frames. A message is 1 MiB at most (`AppHost(max_message_bytes=)`):
a larger one closes the socket with 1009. A module process opens 256 sockets
at most (`AppHost(max_sockets=)`); Nexus then opens the next one on another
instance. When the module drains, its sockets close with 1012 (service
restart): open the socket again, and it opens on another instance. When it
stops, they close with 1001. When the browser leaves, the app gets
`websocket.disconnect` with the browser's code. A `send` after the socket
closed raises `WebSocketDisconnect`. A socket stays open while the engine
reconnects the module's NATS connection (an IAM change).

## Ontologies

A module sends its ontologies to the engine's schema graph, as an in-engine module does.
Put `.ttl` files under `ontologies/` next to the package (for example
`ontologies/modules/FooOntology.ttl`) and declare the `triple_store` service:

```python
class ABIModule(BaseModule):
    module_id = "acme.foo"
    dependencies = ModuleDependencies(services=("triple_store",))
    # ontologies = None   # the default: every ontologies/**/*.ttl, except under "sandbox"
    # ontologies = ("modules/FooOntology.ttl",)   # or name the files; () sends none
```

Once the instance is `READY` or `DEGRADED`, `run_module` sends each file as
`module/<module_id>/<path relative to ontologies/>` (`module/acme.foo/modules/FooOntology.ttl`):
the schema graph then holds an `internal:Schema` with that `filePath` and the file's triples.
A restart with the same file writes nothing; a changed file applies the difference. A module
can load only under its own id (`PERMISSION_DENIED` otherwise), and the engine refuses content
that is not Turtle (`INVALID_ARGUMENT`).

- A `STAGED` generation (behind a live one, in a rollout) sends nothing until it takes over,
  and a process asked to drain first sends nothing at all.
- Sending is in the background. A failure (the engine down, a timeout, invalid Turtle) is
  logged as an error by `naas_abi_sdk.ontologies` and retried after 1 s, then twice as long
  up to a minute; it never changes readiness or stops the module.
- Loading is additive, as for in-engine modules: a file you remove or rename later stays in
  the schema graph.
- A module with ontologies that does not declare `triple_store`, or has a file name the engine
  would refuse (letters, digits, `_`, `.`, `-`, ending in `.ttl`), stops at start with a message.
- `await engine.services.triple_store.load_schema(source, content)` sends one ontology built at
  runtime; it returns whether the graph was written.

## Object streams and transfer configuration

Object `get_object` uses chunked transfers; small byte `put_object` calls use one
unary RPC, while larger or streamed uploads use transfers. `get_object` still
returns all bytes in memory, matching the local API. For bounded reads:

```python
storage = module.engine.services.object_storage
with open("report.bin", "rb") as source:
    await storage.put_object_stream("reports", "report.bin", source)
async with storage.get_object_stream("reports", "report.bin") as source:
    async for chunk in source:
        await consume(chunk)  # or await source.read(65536)
```

For older object-storage owners, clients fall back to bounded unary operations
only when transfer-open reports no responders. Large objects still require an
updated owner; timeouts never trigger fallback or replay. Modern GET streams
fetch their first bounded fragment before entering the caller context, surfacing
missing objects early. Model transfers require updated owners. Existing
configurations need no new fields. Without a `nats` block, services remain local.
Optional engine settings (shown with defaults):

```yaml
nats:
  nats_url: "nats://127.0.0.1:4222"
  object_storage_streaming:
    chunk_bytes: 65536
    idle_seconds: 60
    max_sessions: 32
    max_upload_bytes: 1073741824  # 1 GiB per object upload
    max_buffered_upload_bytes: 4294967296  # 4 GiB spooled at once
  models:
    generation_timeout_seconds: null
    streaming:
      chunk_bytes: 65536
      idle_seconds: 60
      max_sessions: 32
      max_upload_bytes: 16777216  # 16 MiB per model request
      max_buffered_upload_bytes: 67108864  # 64 MiB across retained model uploads
```

Chunk size is reduced for the broker's advertised packet limit. Uploads spool to
temporary disk and execute only after upload completion. Every upload budget is
finite and configurable (`max_upload_bytes` per session, `max_buffered_upload_bytes`
for a host), enforced before accepting each chunk; one caller (actor and user)
gets a quarter of a host's sessions and spooled bytes. Only the operations that
read an upload take one (object PUT, dataset writes, model requests), and an
object PUT or a dataset write is authorized at `open`, before any byte is spooled. They bound serialized
input, not total generation duration or output length. Decoded protobuf and
provider objects require additional memory. Each domain limits active sessions and
buffers two output packets per session. Model providers and callers still hold
logical messages in memory; provider context windows still apply. Slow consumers
must read within the configured idle period. An optional generation deadline
covers execution, including output backpressure, after upload completion.

Cancellation closes streams and cleans temporary files; abandoned sessions expire.
Cleanup removes sessions immediately and retires them independently. Close and
host shutdown wait at most one second for cleanup. Synchronous backend work must
finish before its resources can be safely closed; deferred resources retain their
upload budget. At most `max_sessions` deferred cleanups are allowed before new
sessions are rejected. Backend socket timeouts remain necessary: Python cannot
kill a blocked thread, and interpreter exit can still wait for worker threads.
Transfers cannot resume after an owner restart and uncertain operations are never
replayed automatically. Original low-level unary endpoints, discovery records,
checkpoints and durable agent invocation records retain their own size limits;
chunking here covers object content and model inference payloads.


## Multiple engine owners and configuration checks

Stateless model/discovery requests and transfer opens use queue groups, so one
owner handles each request. Transfer IDs route subsequent packets to that owner;
legacy model stream requests are answered only by their encoded owner. Replicas
must share compatible model catalogs, service configuration and persistent stores.
This does not provide automatic domain placement, migration or inference failover.

NATS mode rejects an explicit non-NATS bus adapter or a bus URL different from
`nats.nats_url`. Omit the bus block to use NATS defaults, or configure
`services.bus.bus_adapter.adapter: nats_jetstream` with the matching URL.
`services.bus.emit_message_events` is preserved for engine bus facades. SDK native
bus operations still use the broker directly; they do not pass through BusService.
Mixed local/remote cache tiers are rejected: define the complete topology at its
owner rather than advertising tier indices that have no endpoint. Projects without
`nats` retain their existing adapter choices and wiring.

Heartbeats retry transient failures with exponential backoff and jitter, capped
after jitter at half the remaining confirmed lease (50 ms minimum retry interval).
Expired leases use half the nominal lease as the cap.
Authentication/configuration errors remain fatal and visible. Unexpected renewal
or endpoint-binding failures receive at most three consecutive attempts. Failed
endpoint rebinds clean up partial subscriptions and retain the previous bindings.

## Documentation

- [Quickstart](https://docs.naas.ai/user-guide/get-started/quickstart)
- [Module jobs and scheduling](https://docs.naas.ai/user-guide/build/modules/module-jobs)
- [SDK and proto internals](https://docs.naas.ai/developer-guide/sdk-and-proto)
- [Deploy](https://docs.naas.ai/user-guide/deploy/overview)
