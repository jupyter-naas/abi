# CHANGELOG

## Next release: a stop of all agents, and limits asked again at each act

- **agent_session**: A platform administrator stops all agents
  (`stop_all_agents`, `allow_agents_again`, `agents_stop`; IAM actions
  `StopAllAgents` and `GetAgentsStop`). Live turns and terminals end, no agent
  starts (`AGENTS_STOPPED`, 503), also after a restart, until a person allows
  agents again. Audit events `AllAgentsStopped` and `AllAgentsAllowedAgain`.
- **agent_session**: A workspace administrator lists the live sessions of their
  workspace (`list_live`, without titles) and ends one (`cancel`, `stop`,
  `close`; IAM action `EndSessions`). They do not read it or write in it.
- **agent_session**: Each 30 seconds (`standing_check_seconds`) the live agents
  of a suspended person, of a person who lost the right, or of a withdrawn offer
  end. A read of IAM that fails ends nothing.
  A session of a service account is asked for as that account. A usage wait keeps
  the groups of its owner's sign-in (`UsageWait.groups`), so a right that comes
  from one of them counts at its end.
- **work**: The `work` feature, the right and the stop of all agents are asked
  again right before a start from the queue, a schedule's fire and a merge. A
  read that fails keeps the act waiting.

## Next release: terminal takeover of an agent session

- **agent_session**: The owner takes a session over in the agent's own TUI
  (`take_over`, `give_back`, `attach_terminal`; IAM action `TakeOver`, write, on
  the session). The TUI runs on a PTY in the same sandbox and on the same ACP
  session; state `taken_over` refuses prompts (`TAKEN_OVER`). The lease ends with
  a give-back, the TUI's exit, 10 minutes with no browser tab
  (`no_browser_seconds`), an engine stop or crash, or a close. At the give-back
  the TUI's turns become events with `source: "terminal"` (import `done`, or
  `skipped` when the history does not match the mark), with the new events
  `takeover` and `give_back`. One PTY, many tabs: output to every tab, input from
  the writer only, a 256 KiB ring buffer in memory only
  (`terminal_buffer_bytes`), 64 tabs an engine (`max_terminal_streams`). No
  terminal byte is stored, logged, audited or traced. Programs set `terminal`
  and `terminal_env`. Over NATS, a tab's frames are app.v1 frames on stream
  inboxes. `take_over` and `give_back` take longer than one call's default
  deadline: the engine answers `TERMINAL_TIMEOUT` (504) after 90 s while the
  work goes on, and the clients wait 120 s for these two calls; `give_back`
  returns the session `starting` when its agent is not up by then. A
  terminal tab checks the caller's use of the feature, as a prompt does. Work
  runs count a taken-over session as busy. The Claude Code and OpenCode
  example programs have their TUI (checked live on OpenShell); Claude Code's
  merges its first-run answers into `~/.claude.json` first. **Clients and the serving engine
  must know the new event kinds and the state `taken_over`: update the
  clients first, or with the engine.**
- **agent_session**: `AgentTransport.open(spec, terminal=)` and
  `AgentConnection.resize` (the local-process, in-memory and OpenShell
  adapters); the machine adapter refuses a terminal. The fake ACP agent has a
  TUI mode (`--tui SESSION_ID`).

## Upgrade notes (next release): module scopes

- **Workspace members and viewers need a grant to use what modules expose.** Every
  agent, app, workflow and pipeline of a module, naas_abi's own included (Abi too), is
  now a module scope, `module:<type>/<module>/<name>`, granted per workspace. The
  built-in `viewer` and `member` roles hold none, and the upgrade adds no grant: after
  it, members and viewers see no module agent in the pickers, no app on the Apps page
  and no workflow, and chat, `/v1` and app links refuse them, until a policy allows
  them in their workspace. Admins and owners keep everything. Give access in
  Nexus (IAM, Policies; the editor suggests the ids) with a policy such as
  `module:UseAgent` on `${scope}:module:agent/naas_abi/*` (every naas_abi agent) or
  `module:OpenApp` on `${scope}:module:app/<module>/<app>`, attached to the people or
  group at the workspace. To keep the old behaviour for a workspace, attach a policy
  allowing `module:*` on `${scope}:module:*` to its members.
- The `apps` feature now governs only the apps settings and app projects; opening an
  app is its module scope.
- Workspace users start workflows and read their own runs at
  `/api/workspaces/{ws}/workflows`; Nexus migration `0063` adds `workflow_run_owners`.
- A module may declare actions of its own (`iam_catalog.yaml` beside an engine
  module, the manifest's `catalog` for a remote one); see core
  `services/iam/AGENTS.md`, "Module scopes".

## Next release: WebSockets for module apps

- **discovery**: `discovery:OpenApp` also reaches `abi.mod.*.*.*.app.*.ws`, in the
  catalog and in the broker's permissions: the subject where Nexus opens a remote
  app's WebSocket.
- **api**: The module route guard checks a WebSocket's handshake too. It built a
  `Request` from the WebSocket scope, which Starlette refuses, so a module's
  WebSocket route mounted through `api(app)` failed at every handshake. It now opens
  with a valid credential (`?token=`) and closes with 1008 without one.

<!-- version list -->

## v7.13.4 (2026-12-27)

### Bug Fixes

- **core**: Close the gaps found in review ([#2340](https://github.com/jupyter-naas/abi/pull/2340),
  [`1ef3a08`](https://github.com/jupyter-naas/abi/commit/1ef3a0824b88af12ff074530d46332388edd682f))

- **core**: Say why a model provider refused a call
  ([#2340](https://github.com/jupyter-naas/abi/pull/2340),
  [`a73bbfe`](https://github.com/jupyter-naas/abi/commit/a73bbfe510bc77c8d7b30559209fb218ffec2389))

- **onto2py**: Lint generated code with the ruff of the running environment
  ([#2341](https://github.com/jupyter-naas/abi/pull/2341),
  [`662194a`](https://github.com/jupyter-naas/abi/commit/662194aa2f6088523c100277a38d2fd6afbc8431))

### Refactoring

- **core**: One place for the model error sentences
  ([#2340](https://github.com/jupyter-naas/abi/pull/2340),
  [`4d3c677`](https://github.com/jupyter-naas/abi/commit/4d3c67768afe9a8be8436d00f1865ad65fbdfa7c))


## v7.13.3 (2026-12-27)

### Bug Fixes

- **iam**: Grantable with Denies searches a pattern once, not per workspace
  ([#2335](https://github.com/jupyter-naas/abi/pull/2335),
  [`d09429a`](https://github.com/jupyter-naas/abi/commit/d09429aa810984f0e5a7b4ef59323625dab42339))

### Refactoring

- **iam**: Keep the new search helpers away from _breadth
  ([#2335](https://github.com/jupyter-naas/abi/pull/2335),
  [`138d698`](https://github.com/jupyter-naas/abi/commit/138d69812d774d38a313a009c24457469f00b091))

- **iam**: Overlaps shortcuts spend no more states than the search
  ([#2335](https://github.com/jupyter-naas/abi/pull/2335),
  [`c4327c1`](https://github.com/jupyter-naas/abi/commit/c4327c11b5cd80381a005e76b64a5b01fb67c2b5))

- **iam**: Share the search between containers instead of guessing before it
  ([#2335](https://github.com/jupyter-naas/abi/pull/2335),
  [`b242e94`](https://github.com/jupyter-naas/abi/commit/b242e942e45f1ec595016ae411b12bf08535571d))

### Testing

- **iam**: A wildcard after a variable is held as after an id
  ([#2335](https://github.com/jupyter-naas/abi/pull/2335),
  [`6231063`](https://github.com/jupyter-naas/abi/commit/6231063d9e4849695975e7d6aa43c0f899ba3e14))


## v7.13.2 (2026-12-27)

### Bug Fixes

- **core**: List every branch of a Forgejo repository
  ([#1301](https://github.com/jupyter-naas/abi/pull/1301),
  [`6407ac9`](https://github.com/jupyter-naas/abi/commit/6407ac94ad846d5e48d8c60cc0607d56fb74b008))

- **nexus**: Refuse a stale save of a workbook or a document
  ([#1301](https://github.com/jupyter-naas/abi/pull/1301),
  [`b0f5b01`](https://github.com/jupyter-naas/abi/commit/b0f5b0162879cdc36e0ccfe80d71dc9ae32ac635))

### Build System

- **repo**: Lint with the ruff of uv.lock everywhere
  ([#1305](https://github.com/jupyter-naas/abi/pull/1305),
  [`da6ae32`](https://github.com/jupyter-naas/abi/commit/da6ae326f148f215726a07319fe6a41a33c0e2ca))

### Documentation

- **repo**: Shorter notes on the ruff that lints
  ([#1305](https://github.com/jupyter-naas/abi/pull/1305),
  [`ca2ee3d`](https://github.com/jupyter-naas/abi/commit/ca2ee3dd3ee16dfbaf4eaa6a18c7283485e8b971))

### Refactoring

- **nexus**: One place decides an office save conflict
  ([#1301](https://github.com/jupyter-naas/abi/pull/1301),
  [`e454b15`](https://github.com/jupyter-naas/abi/commit/e454b1579a758cef9bb6a77f8d4ad4516c527fec))


## v7.13.1 (2026-12-27)

### Performance Improvements

- **iam**: Grantable compares a pattern with the Denies that may meet it only
  ([#2330](https://github.com/jupyter-naas/abi/pull/2330),
  [`56be502`](https://github.com/jupyter-naas/abi/commit/56be5024dd3104194e32336cd7945c86b4569ae6))

- **iam**: Grantable no longer compares every pattern of every workspace
  ([#2330](https://github.com/jupyter-naas/abi/pull/2330),
  [`3f88f9a`](https://github.com/jupyter-naas/abi/commit/3f88f9a6357ea507e3ff26bbccb7cf0e42af2e3e))


## v7.13.0 (2026-12-27)

### Code Style

- **core**: Leave a test file as it was ([#2326](https://github.com/jupyter-naas/abi/pull/2326),
  [`57ca17c`](https://github.com/jupyter-naas/abi/commit/57ca17c8fbe9b9780ad316ddec998c9fa6cae121))

- **core**: Leave a test file as it was ([#2326](https://github.com/jupyter-naas/abi/pull/2326),
  [`84f7e58`](https://github.com/jupyter-naas/abi/commit/84f7e583a3cf80f9c040dfc55da4b886c60b28ab))

### Documentation

- **core**: What SQLite binds in one aggregate
  ([#2326](https://github.com/jupyter-naas/abi/pull/2326),
  [`b0699a3`](https://github.com/jupyter-naas/abi/commit/b0699a3308a83eb95840c041acf86ea7422525d1))

### Features

- **core**: Figures for up to 10,000 named actors in the store
  ([#2326](https://github.com/jupyter-naas/abi/pull/2326),
  [`12605f6`](https://github.com/jupyter-naas/abi/commit/12605f603a879e5ae9735b7829c1616853ffe230))

- **core**: The SQL stores group the figures themselves
  ([#2325](https://github.com/jupyter-naas/abi/pull/2325),
  [`872f91a`](https://github.com/jupyter-naas/abi/commit/872f91a7d38f8aa37bc8a131bed2fbf27d7051d0))

### Refactoring

- **core**: An aggregate reads each value once
  ([#2325](https://github.com/jupyter-naas/abi/pull/2325),
  [`e2a884e`](https://github.com/jupyter-naas/abi/commit/e2a884e5c07ef8f998ae506c8f22a09162875954))


## v7.12.0 (2026-12-27)

### Bug Fixes

- **core**: A statement PostgreSQL cancels is a timeout for the caller
  ([#2312](https://github.com/jupyter-naas/abi/pull/2312),
  [`9343a7a`](https://github.com/jupyter-naas/abi/commit/9343a7aaee317d1196a0bd398639075fccdc8784))

- **core**: The activity log says when a read ran out of time
  ([#2312](https://github.com/jupyter-naas/abi/pull/2312),
  [`c7c2e4e`](https://github.com/jupyter-naas/abi/commit/c7c2e4e39ddf7c512c8bee01e20e106fcd1491d3))


## v7.11.0 (2026-12-27)

### Features

- **iam**: The platform's own graphs are sealed for their writes
  ([#2235](https://github.com/jupyter-naas/abi/pull/2235),
  [`934c10f`](https://github.com/jupyter-naas/abi/commit/934c10f48c58eab335fdf8289183aac13cac0600))

### Performance Improvements

- **core**: Do not parse a read of a caller who reads every graph
  ([#2235](https://github.com/jupyter-naas/abi/pull/2235),
  [`e4cc1db`](https://github.com/jupyter-naas/abi/commit/e4cc1db74580e87f7f3e4259f8e4d0280b0ae1d4))


## v7.10.2 (2026-12-27)

### Bug Fixes

- **agent**: Read the coordinator's routing from response.tool_calls
  ([`d4d3d0e`](https://github.com/jupyter-naas/abi/commit/d4d3d0e3e4ebcfbc44a99680741bf963bd68c104))


## v7.10.1 (2026-12-26)

### Bug Fixes

- **chatgpt**: Add the GPT-6 replacements of the retired GPT-5 models
  ([`688d02d`](https://github.com/jupyter-naas/abi/commit/688d02d14faf780c4ba016888d5f522bc4a1230c))

### Testing

- **core**: Type the content blocks of the Markdown pass test
  ([`ce9bc57`](https://github.com/jupyter-naas/abi/commit/ce9bc571535558e714a65c7262c72f6eeed6ae99))


## v7.10.0 (2026-12-23)


## v7.9.0 (2026-12-23)

### Features

- **ontology**: One platform ontology of ABI, generated from code, read in every workspace
  ([#2234](https://github.com/jupyter-naas/abi/pull/2234),
  [`1f68d33`](https://github.com/jupyter-naas/abi/commit/1f68d3327d8a1cfaefd9a655563319b78973ad81))

### Refactoring

- **ontology**: One choke point for the platform ontology, one shared graph
  ([#2234](https://github.com/jupyter-naas/abi/pull/2234),
  [`e1647ca`](https://github.com/jupyter-naas/abi/commit/e1647ca3c035691ac8991e2a415361b10f9fce16))


## v7.8.0 (2026-12-23)

### Bug Fixes

- **core**: The Oxigraph adapter writes exactly what it is given, in its graph
  ([`c41532c`](https://github.com/jupyter-naas/abi/commit/c41532c811e719b43231428520ba1cee9382f530))

- **iam**: A clock step back no longer makes a new signing key that verifiers refuse
  ([`f6d7148`](https://github.com/jupyter-naas/abi/commit/f6d7148d6576cee8532bd1cef8824333684cf668))

- **iam**: A module that leaves the engine frees its module id
  ([`51d4973`](https://github.com/jupyter-naas/abi/commit/51d49737d59146850092225c93fba9673b710521))

- **iam**: Reserve the nexus bus topic root
  ([`68a5f55`](https://github.com/jupyter-naas/abi/commit/68a5f5592f50ebb12dc5bbfd3ca67577142fa13a))

### Documentation

- **iam**: Record why the serving engine retires jobs accounts
  ([`09bbfae`](https://github.com/jupyter-naas/abi/commit/09bbfae67d822c502d057062fc0ca90f30f96aef))

### Features

- **core**: The abi dev SPARQL server bulk loads into a named graph
  ([`70439a6`](https://github.com/jupyter-naas/abi/commit/70439a60b45c967d995f4d7120a7f2ff327828af))


## v7.7.0 (2026-12-22)

### Bug Fixes

- **marketplace**: Reuse main's DeepSeek and Qwen embedding canonical ids for Scaleway
  ([`ab118a3`](https://github.com/jupyter-naas/abi/commit/ab118a3af0cc8f4a4e39703927968d2d1f7d1b5f))


## v7.6.0 (2026-12-22)

### Features

- **openrouter**: Refresh models from the OpenRouter catalog, add qwen
  ([`5adec76`](https://github.com/jupyter-naas/abi/commit/5adec765f502b5e9e8a176e75f03f2f92b9dab2f))


## v7.5.1 (2026-12-21)

### Bug Fixes

- **iam**: Keep organization allow-lists small and grantable fast
  ([`cab0e4c`](https://github.com/jupyter-naas/abi/commit/cab0e4c6e2c1013bb56859accad3ce919bf9444d))


## v7.5.0 (2026-12-20)

### Features

- **nexus**: Trace in-process IAM gateway calls
  ([#2127](https://github.com/jupyter-naas/abi/pull/2127),
  [`5206d38`](https://github.com/jupyter-naas/abi/commit/5206d3800e2148ecbcc47779b2a9e7d07a3d4050))

### Performance Improvements

- **iam**: Bound repeated matching and scope restriction in grantable
  ([#2127](https://github.com/jupyter-naas/abi/pull/2127),
  [`5206d38`](https://github.com/jupyter-naas/abi/commit/5206d3800e2148ecbcc47779b2a9e7d07a3d4050))


## v7.4.1 (2026-12-19)

### Bug Fixes

- **source_control**: Make LocalGitAdapter checkout work on git 2.43
  ([#2093](https://github.com/jupyter-naas/abi/pull/2093),
  [`5018485`](https://github.com/jupyter-naas/abi/commit/5018485bc1bd608d0fe1d73ea576a8e3a23d1320))


## v7.4.0 (2026-12-19)

### Features

- **jobs**: A schedule that keeps failing pauses itself, and a probe resumes it
  ([#2110](https://github.com/jupyter-naas/abi/pull/2110),
  [`4b8f973`](https://github.com/jupyter-naas/abi/commit/4b8f973f582f86fb5fa1e5d09dfbc103b6df289a))


## v7.3.1 (2026-12-18)

### Bug Fixes

- **email**: Renew the Microsoft Graph token instead of caching it forever
  ([#2075](https://github.com/jupyter-naas/abi/pull/2075),
  [`5374eae`](https://github.com/jupyter-naas/abi/commit/5374eae48c6aefb6e530e31ede097b59c8c03b0f))


## v7.3.0 (2026-12-17)

### Features

- **nexus**: A third-party app signs a person in through the IdP and calls /api/v1 as them
  ([#2051](https://github.com/jupyter-naas/abi/pull/2051),
  [`d669e6e`](https://github.com/jupyter-naas/abi/commit/d669e6e9093f92d0c8714bfeb7b2b64694f64061))


## v7.2.0 (2026-12-17)

### Features

- **core**: Triple store snapshots to object storage, with restore
  ([#1738](https://github.com/jupyter-naas/abi/pull/1738),
  [`e7ab827`](https://github.com/jupyter-naas/abi/commit/e7ab827745e6088430155d66b67525648ea63fb8))

- **core**: Wire triple store snapshots into the engine and its jobs
  ([#1738](https://github.com/jupyter-naas/abi/pull/1738),
  [`be34c14`](https://github.com/jupyter-naas/abi/commit/be34c1434cc308441e852d2330459aef6a5c9a60))


## v7.1.2 (2026-12-17)

### Bug Fixes

- **engine**: Token sources drop held tokens that IAM refuses
  ([`94f4323`](https://github.com/jupyter-naas/abi/commit/94f43234c7acef9467d46a6f1736503f1d6249e5))

- **iam**: A Deny of a sub-policy's chain takes from what it grants
  ([`56e8d50`](https://github.com/jupyter-naas/abi/commit/56e8d5027954c04caf8797f60c03a8e8763be3cf))

- **iam**: Take a chain Deny's exact forms only, and search it after the overlap
  ([`c120c5f`](https://github.com/jupyter-naas/abi/commit/c120c5f6e1fb01330d9e92a015ed3b780a080f89))


## v7.1.1 (2026-12-16)

### Bug Fixes

- **core**: Annotate the subclass lists that mypy 2 asks for
  ([`172a840`](https://github.com/jupyter-naas/abi/commit/172a840d87f5722ac8ef4ee9e6a901e2d8836535))

- **core**: The activity log waits a random time after a write conflict
  ([`149c4c7`](https://github.com/jupyter-naas/abi/commit/149c4c76f12447e5f8f7767c8a4dee5981a171ff))


## v7.1.0 (2026-12-16)

### Features

- **nexus**: The OpenAI gateway reaches agents published by remote modules
  ([`a8a1f76`](https://github.com/jupyter-naas/abi/commit/a8a1f763777aeb9ecf1cc47c66020eeff1c0a1f7))


## v7.0.0 (2026-12-16)

### Documentation

- **core, sdk, marketplace**: Remove the engine invocation routes from the text
  ([`b022054`](https://github.com/jupyter-naas/abi/commit/b0220540ee2af3d9e50f1ed54e8d54f5b1d2eb57))

### Features

- **core, nexus**: Remove the engine invocation routes and ABI_API_KEY
  ([`c742e75`](https://github.com/jupyter-naas/abi/commit/c742e75321dff7da03c594da489cc8da6d19723f))

### Breaking Changes

- **core, nexus**: The engine routes /agents, /pipelines, /workflows and /tools are removed (404),
  and the engine ignores ABI_API_KEY (one warning at start). Replacements: for /agents, Nexus
  /api/v1/chat/completions with a personal key abi_pk_ (module:UseAgent in a workspace); for
  /workflows and /pipelines, Nexus /api/workflows (platform admins) or
  /api/workspaces/{id}/workflows (module:RunWorkflow, module:RunPipeline) with a personal key,
  through the workflow.<slug> / pipeline.<slug> bridge (NATS mode only); for /tools, none until the
  rework (follow-up proposal 259). Guarded module routes and /app-html/ accept only a registered
  validator (an abi_gk_ link and its cookie on /app-html/); the old key gets 401. /openapi.json is
  not mounted when the docs are off. Code that imports naas_abi_core.apps.api.abi_api_key_auth,
  oauth2_scheme, api_key_scheme or is_token_valid must change: app_html_auth has routed_path,
  extract_app_html_token, require_app_html_token, AppHtmlAuthMiddleware and
  register_app_html_token_validator.


## v6.15.1 (2026-12-15)

### Bug Fixes

- **iam**: Resolve_user over NATS, so the importers run beside a serving engine
  ([#2011](https://github.com/jupyter-naas/abi/pull/2011),
  [`5988a5d`](https://github.com/jupyter-naas/abi/commit/5988a5de91a6a3563652eb9990fb5704c59c2afb))


## v6.15.0 (2026-12-15)

### Bug Fixes

- **identity**: Identity:SignIn records real sign-ins only
  ([#1868](https://github.com/jupyter-naas/abi/pull/1868),
  [`e013e05`](https://github.com/jupyter-naas/abi/commit/e013e05b564d184ac0ebd5086de4d13a36ebc52a))

### Documentation

- Administration changes in the event log, S4 of the activity permissions bridge
  ([#1866](https://github.com/jupyter-naas/abi/pull/1866),
  [`4a590a3`](https://github.com/jupyter-naas/abi/commit/4a590a3eb4c43b9ee165178170a4e99c29e8e170))

### Features

- **core**: Abi:AdminChange types the other changes copied from an earlier release
  ([#1866](https://github.com/jupyter-naas/abi/pull/1866),
  [`765e89b`](https://github.com/jupyter-naas/abi/commit/765e89b0cc14c30c61585fdb1c2491b6bcfe1c5a))

- **core**: Event log append_many, and IAM's action event types
  ([#1865](https://github.com/jupyter-naas/abi/pull/1865),
  [`133d097`](https://github.com/jupyter-naas/abi/commit/133d0971abb8190ae193ec14cc0a11470d563dfb))

- **core**: Every IAM action an ontology process type, linked to its event types
  ([#1863](https://github.com/jupyter-naas/abi/pull/1863),
  [`595963d`](https://github.com/jupyter-naas/abi/commit/595963d46ff905ab5058862c5a278f5f44e9b99d))

- **core**: IAM's administration changes as event types realizing their actions
  ([#1866](https://github.com/jupyter-naas/abi/pull/1866),
  [`3b2cbf2`](https://github.com/jupyter-naas/abi/commit/3b2cbf2f32d5a19613897d072daa1994ce18b149))

- **core**: Trace_id and actor_id on every LogProcess, one correlation key
  ([#1864](https://github.com/jupyter-naas/abi/pull/1864),
  [`13405ea`](https://github.com/jupyter-naas/abi/commit/13405ea01cb1566918c7ddeb316945d25e468465))

- **dataset**: Domain events for dataset writes and maintenance
  ([#1868](https://github.com/jupyter-naas/abi/pull/1868),
  [`4483122`](https://github.com/jupyter-naas/abi/commit/4483122838b7195cdf6169013259eca651ec3809))

- **discovery**: Domain events for registrations, job runs and module runs
  ([#1868](https://github.com/jupyter-naas/abi/pull/1868),
  [`95130f4`](https://github.com/jupyter-naas/abi/commit/95130f48baa66fcbd4a7ae96e7d94c15c231bec9))

- **document**: Domain events for collections and documents, mirroring vector_store
  ([#1868](https://github.com/jupyter-naas/abi/pull/1868),
  [`6b1da18`](https://github.com/jupyter-naas/abi/commit/6b1da18850e554a41103ca7ffebfecf6ad0806c0))

- **iam**: Coverage gate between Permissions and Activity, with one exemption registry
  ([#1867](https://github.com/jupyter-naas/abi/pull/1867),
  [`f9b62d9`](https://github.com/jupyter-naas/abi/commit/f9b62d96f63ae52b7ff70e29662f5ed5f47c2b03))

- **iam**: IAM records the users it creates or links, token revocations and submitted manifests
  ([#1868](https://github.com/jupyter-naas/abi/pull/1868),
  [`8fa6157`](https://github.com/jupyter-naas/abi/commit/8fa6157897c5bf44112206ffb48785ff869416da))

- **iam**: Log actions at enforcement, load core ontologies at start
  ([#1865](https://github.com/jupyter-naas/abi/pull/1865),
  [`31cebaa`](https://github.com/jupyter-naas/abi/commit/31cebaa3f9032aa8fb37fe5c03f87c5324c87e44))

- **identity**: Identity:SignOut, named by identity:SignIn; EventService.stamp for batched events
  ([#1941](https://github.com/jupyter-naas/abi/pull/1941),
  [`a59cbcd`](https://github.com/jupyter-naas/abi/commit/a59cbcde3b70917726e7bc986385b46f7d1f28d6))

- **identity**: One identity:SignIn event per sign-in
  ([#1868](https://github.com/jupyter-naas/abi/pull/1868),
  [`1275514`](https://github.com/jupyter-naas/abi/commit/12755141f5b44d16239120f536a224d52fa536ac))

- **source_control,email**: Domain events for repositories, branches, commits, comments, git tokens
  and deleted emails ([#1868](https://github.com/jupyter-naas/abi/pull/1868),
  [`b34826d`](https://github.com/jupyter-naas/abi/commit/b34826de630d59c65286d3d262ad8fe4bf14213f))

- **triple_store**: A RemoveSchema action guards remove_schema, and SchemaRemoved realizes it
  ([#1868](https://github.com/jupyter-naas/abi/pull/1868),
  [`33a48a4`](https://github.com/jupyter-naas/abi/commit/33a48a4c95f21a2043c67fca8377ab76ff33ea31))

### Testing

- **discovery**: The integration test's modules send no ontologies
  ([#1868](https://github.com/jupyter-naas/abi/pull/1868),
  [`f1255fc`](https://github.com/jupyter-naas/abi/commit/f1255fc7db27b29fa9f92904ea27f5819d004c8b))


## v6.14.1 (2026-12-14)

### Bug Fixes

- **iam**: Grantable gives each action its own budget and skips what a broader held pattern embeds
  ([#1995](https://github.com/jupyter-naas/abi/pull/1995),
  [`6539aa7`](https://github.com/jupyter-naas/abi/commit/6539aa70b92e9ccbf6bedc2ddb3878ea7066e8a1))


## v6.14.0 (2026-12-11)

### Bug Fixes

- **core**: Rename the agent tool loop variables that shadowed the tool import (ruff F402)
  ([`0d155cc`](https://github.com/jupyter-naas/abi/commit/0d155cc9d387fd9d58ad03db42679a0e21b92140))

### Features

- **discovery**: GetModuleMaps action and maps digest checks
  ([`59a78d3`](https://github.com/jupyter-naas/abi/commit/59a78d3c62a29bb8210adec9b56348bb88d555cb))


## v6.13.0 (2026-12-09)

### Bug Fixes

- **core**: Query_across over NATS is one transfer session
  ([#1916](https://github.com/jupyter-naas/abi/pull/1916),
  [`30a1329`](https://github.com/jupyter-naas/abi/commit/30a13294e5d3d5625845b37616bb8b8d939718c2))

### Performance Improvements

- **core**: Read the activity log across actors by its time index
  ([#1916](https://github.com/jupyter-naas/abi/pull/1916),
  [`1d5712f`](https://github.com/jupyter-naas/abi/commit/1d5712f9245b135ef0128458c3aba25591cf8b03))


## v6.12.0 (2026-12-08)


## v6.11.1 (2026-12-08)

### Bug Fixes

- **nexus**: Coordination starts on the engine's bus and key-value store
  ([#1888](https://github.com/jupyter-naas/abi/pull/1888),
  [`35f207c`](https://github.com/jupyter-naas/abi/commit/35f207c88aff761a191bf2758465261db09c9a88))


## v6.11.0 (2026-12-08)

### Features

- **core**: A wrong embedding model of a filled collection can be corrected
  ([`931098a`](https://github.com/jupyter-naas/abi/commit/931098acf00e5f6ae42d2e0a5c2ae64820ab0e73))

- **document**: Put_batch, a list of writes in one transaction
  ([#1847](https://github.com/jupyter-naas/abi/pull/1847),
  [`65b3b56`](https://github.com/jupyter-naas/abi/commit/65b3b5675c635c3998ca5e0bc000447db708e871))

- **iam**: Group-membership reads cached in the service
  ([#1850](https://github.com/jupyter-naas/abi/pull/1850),
  [`b25bd5e`](https://github.com/jupyter-naas/abi/commit/b25bd5e43e0996da152164eb9b9228d588724a59))

### Performance Improvements

- **activity_log**: A batch stored in one put_batch, one call and one transaction
  ([#1847](https://github.com/jupyter-naas/abi/pull/1847),
  [`8bae665`](https://github.com/jupyter-naas/abi/commit/8bae6653114c731b3804da3e83ae5bc2372e93bd))

- **core**: SELECT bindings read back without from_n3 for the forms the engine sends
  ([#1849](https://github.com/jupyter-naas/abi/pull/1849),
  [`6ea6213`](https://github.com/jupyter-naas/abi/commit/6ea6213efab4017120602de5c956984bb6e77f3b))

### Testing

- **core**: The bus adapter's third raw send, publish_many (#1827), goes through claim_check like
  the other two
  ([`be67960`](https://github.com/jupyter-naas/abi/commit/be679606e2005600d1c182c09a9c598bff8a85d3))


## v6.10.1 (2026-12-07)

### Bug Fixes

- **bus**: JetStream publish_many flushes once per batch, not once per message
  ([#1827](https://github.com/jupyter-naas/abi/pull/1827),
  [`54d8e06`](https://github.com/jupyter-naas/abi/commit/54d8e06fde5f5aabe6acea74dbf80722926e7884))


## v6.10.0 (2026-12-04)

### Features

- **iam**: Read principals, group members and memberships in batches
  ([#1789](https://github.com/jupyter-naas/abi/pull/1789),
  [`ec555a7`](https://github.com/jupyter-naas/abi/commit/ec555a773543987ca7919b299c3f817c4fc9f437))


## v6.9.1 (2026-12-04)

### Bug Fixes

- **object-storage**: The FS adapter streams an upload outside its lock and leaves no temp file
  ([#1786](https://github.com/jupyter-naas/abi/pull/1786),
  [`d9ce192`](https://github.com/jupyter-naas/abi/commit/d9ce192bd4ca1a997ec8d5d4ef245859d4d7661b))


## v6.9.0 (2026-12-04)

### Documentation

- **ontology**: Add missing definitions and fix circular ones
  ([`bdf7351`](https://github.com/jupyter-naas/abi/commit/bdf73519e4fdc1e07ae16a99886f463b8b8b882d))

### Features

- **object-storage**: Recursive listing with sizes, bounded by the caller
  ([`d5e1172`](https://github.com/jupyter-naas/abi/commit/d5e117266137a65a0dd8b98606a4e5f15aa8429f))

### Testing

- **object-storage**: Keep the summaries test helper untyped, as its neighbours
  ([`7fd2e0f`](https://github.com/jupyter-naas/abi/commit/7fd2e0f762387eea05137bbac2d879687417a7b4))


## v6.8.0 (2026-12-03)

### Bug Fixes

- **core**: ServicesProxy.vector_store_available, the module's view of the engine's vector store
  ([#1721](https://github.com/jupyter-naas/abi/pull/1721),
  [`231bcbe`](https://github.com/jupyter-naas/abi/commit/231bcbe37bf04519a0ef5e04ed60bcb5b1d7c522))

- **vector-store**: Qdrant count_vectors is the exact point count
  ([`167f873`](https://github.com/jupyter-naas/abi/commit/167f8734a68acba5d773ce03da64a0b3cc48e983))

- **vector-store**: Qdrant gets collection metadata only when there is some
  ([`a93abae`](https://github.com/jupyter-naas/abi/commit/a93abae572625792168c047e3b12982ed4ecefce))

### Code Style

- **vector-store**: Format the collection model tests
  ([`9d034c9`](https://github.com/jupyter-naas/abi/commit/9d034c9a3c82e37388f137e245faf88176984738))

### Documentation

- An embedding model's query template, declared in the registry and read by Nexus through a port
  ([`d0e39a3`](https://github.com/jupyter-naas/abi/commit/d0e39a358a3e35a7b8b5d6d39ee51103ca163827))

- **vector-store**: ADR for the collection's embedding model held by the core
  ([`b5f6542`](https://github.com/jupyter-naas/abi/commit/b5f65424c2d06126a55e6ad566f38ebbe506474a))

### Features

- **core**: IVectorStorePort.search_text, keyword search over a collection's text fields
  ([#1748](https://github.com/jupyter-naas/abi/pull/1748),
  [`ede8d4e`](https://github.com/jupyter-naas/abi/commit/ede8d4e2be0369164701fd8b8d0ec7c10c91adea))

- **model-registry**: An embedding model declares how it expects a search query
  ([`044f83d`](https://github.com/jupyter-naas/abi/commit/044f83dc8df76411a4f9bef335e89a8371fd398c))

- **vector-store**: A collection's embedding model is an attribute of the collection
  ([`1c5c076`](https://github.com/jupyter-naas/abi/commit/1c5c0764178633a3e1a3f32cb70f7e10f582927a))

- **vector-store**: A first embedding model is declared on a filled collection
  ([`5071783`](https://github.com/jupyter-naas/abi/commit/5071783fcddce7ab06d192cfac5c90570472bb9d))

- **vector-store**: Backfill the collections' embedding model from their vectors
  ([`6ab4844`](https://github.com/jupyter-naas/abi/commit/6ab48444f271376842fa3411da248641d615303f))

- **vector-store**: Keyword search travels over NATS
  ([`a6811b7`](https://github.com/jupyter-naas/abi/commit/a6811b70b5223ed2ff1eb684a6d86b40d3f0b344))

- **vector_store**: One metadata, no nested payload; older points read back whole
  ([#1749](https://github.com/jupyter-naas/abi/pull/1749),
  [`cf4c8f7`](https://github.com/jupyter-naas/abi/commit/cf4c8f7db05ac89ce2b767e24650ce71e87a6608))

### Refactoring

- Callers write and read the vector's metadata, no nested payload
  ([#1749](https://github.com/jupyter-naas/abi/pull/1749),
  [`dd16631`](https://github.com/jupyter-naas/abi/commit/dd166314af21947869462279c09cb61ab57c943d))


## v6.7.0 (2026-12-02)

### Features

- **dataset**: Table history and stats (last change, size) in the port and the Nexus API
  ([#1687](https://github.com/jupyter-naas/abi/pull/1687),
  [`7812ae7`](https://github.com/jupyter-naas/abi/commit/7812ae7cc82695dde290d4a23c3e635f9e15b613))


## v6.6.0 (2026-12-01)

### Features

- **nexus**: Orchestrations in a workspace, by module scope
  ([#1669](https://github.com/jupyter-naas/abi/pull/1669),
  [`55a85f2`](https://github.com/jupyter-naas/abi/commit/55a85f2794314da3c75cc4f2e8b4a79d68b8b98c))


## v6.5.2 (2026-12-01)

### Performance Improvements

- **core**: The activity log reads an actor's newest event by key, not by scanning its events
  ([#1677](https://github.com/jupyter-naas/abi/pull/1677),
  [`1b23866`](https://github.com/jupyter-naas/abi/commit/1b23866dd1ee589da2e665cbd431c06d61a353e3))


## v6.5.1 (2026-11-30)

### Bug Fixes

- **iam**: Compare revocation floors with a sub-second issue instant
  ([#872](https://github.com/jupyter-naas/abi/pull/872),
  [`019f536`](https://github.com/jupyter-naas/abi/commit/019f536a154ea2fa8555adf49cafcd67076e5ddd))

### Documentation

- **iam**: Record the two-clock and mixed-version results of #872
  ([`e5934db`](https://github.com/jupyter-naas/abi/commit/e5934db7622ffa209987f7b0a5737684dc20a8a7))


## v6.5.0 (2026-11-27)

### Bug Fixes

- **api**: The landing page links the docs only when the API serves them
  ([`8477594`](https://github.com/jupyter-naas/abi/commit/84775949387f46bfdf79bf1409995b1c8879ef55))

- **iam**: An organization's people see it, and nothing it holds
  ([`a4b93eb`](https://github.com/jupyter-naas/abi/commit/a4b93eba8d7553aadb4a5955136991bc658a2d35))

### Features

- **iam**: A bound gives its container's people what it names outside it
  ([`3ceb2d8`](https://github.com/jupyter-naas/abi/commit/3ceb2d84abf39658df492e4eb9451c4f2bbdfadd))

- **nexus**: A workspace's offer names the chat models it uses, and its default
  ([`a1f6bc8`](https://github.com/jupyter-naas/abi/commit/a1f6bc8ff71aaadf52279654710092a6b6f77152))


## v6.4.3 (2026-11-27)

### Bug Fixes

- **idp**: The engine readies the built-in IdP at boot, no step after start
  ([`00303fb`](https://github.com/jupyter-naas/abi/commit/00303fb04d54916e2d0c8bed9e9695d6feb38bf0))

- **idp**: Warn when the engine cannot compute the built-in IdP's manifest
  ([`8b9ead2`](https://github.com/jupyter-naas/abi/commit/8b9ead2b960b7abf0b065df9b8a077d7093a1d18))


## v6.4.2 (2026-11-27)

### Bug Fixes

- **api**: The landing page links the docs only when the API serves them
  ([`24c2b09`](https://github.com/jupyter-naas/abi/commit/24c2b09d5b02a0ab2237fce12d06b7df82dd7400))

- **idp**: Send sign-in codes from the deployment's own mailbox
  ([`a636703`](https://github.com/jupyter-naas/abi/commit/a63670301009bfdd7d50c5f9b34b0f1327660654))


## v6.4.1 (2026-11-26)


## v6.4.0 (2026-11-25)

### Features

- **iam**: A group says what it is for (schema 9)
  ([`62e662e`](https://github.com/jupyter-naas/abi/commit/62e662eb75e985885d7334b2ea3c5edf3fd5f3d6))


## v6.3.0 (2026-11-25)

### Features

- **iam**: A group keeps when each member joined it
  ([`13af77c`](https://github.com/jupyter-naas/abi/commit/13af77c7ef044da1fa55628437519e0cf9119c8d))


## v6.2.1 (2026-11-23)

### Bug Fixes

- **iam**: Explain finds a user by the id Nexus names them
  ([`9cd9839`](https://github.com/jupyter-naas/abi/commit/9cd983992874266c5bbfe77a30e49ea6b1c80d27))


## v6.2.0 (2026-11-23)

### Bug Fixes

- **nexus-api**: Keep Settings cache authorization fresh (#1604)
  ([#1612](https://github.com/jupyter-naas/abi/pull/1612),
  [`d4dcbc3`](https://github.com/jupyter-naas/abi/commit/d4dcbc370900a6313d58ed65bc976dd4ef88f35d))

### Features

- **iam**: Membership bounds and the first tie
  ([#1585](https://github.com/jupyter-naas/abi/pull/1585),
  [`a178534`](https://github.com/jupyter-naas/abi/commit/a1785341e7ee59debb22711a5cb061894a8065a4))

- **iam**: Membership groups and the ${my workspaces} scope
  ([#1584](https://github.com/jupyter-naas/abi/pull/1584),
  [`ae12cc4`](https://github.com/jupyter-naas/abi/commit/ae12cc444fd44d2c67a3ca506846deee1ab9c97c))

- **iam**: No model through the platform policies, self grants, an agent's own model
  ([#1586](https://github.com/jupyter-naas/abi/pull/1586),
  [`d5fb788`](https://github.com/jupyter-naas/abi/commit/d5fb7884489e65bf80f7653808dac8850c56ca73))


## v6.1.0 (2026-11-20)

### Features

- **nexus**: Configured users are invited people of their provider
  ([#1570](https://github.com/jupyter-naas/abi/pull/1570),
  [`ed6a47d`](https://github.com/jupyter-naas/abi/commit/ed6a47db2f75ae30f918a880c0e45674b2ce5afc))


## v6.0.0 (2026-11-19)

### Features

- **files**: Views opened by IAM alone, workspace drive flags removed
  ([#1529](https://github.com/jupyter-naas/abi/pull/1529),
  [`fc44726`](https://github.com/jupyter-naas/abi/commit/fc44726a1f693c577a965d67b3c1377f10b4c672))

### Breaking Changes

- **files**: Access is reset. Whoever reached the platform drive through a workspace flag loses it
  until a platform admin grants Platform Files; workspace owners and admins lose the system drive.


## v5.1.0 (2026-11-19)

### Bug Fixes

- **core**: The DuckLake cleanup test passes between midnight and 1am UTC
  ([`7dedcb0`](https://github.com/jupyter-naas/abi/commit/7dedcb00c0adffe19d24621533a7347e421f741c))

- **iam**: The rewrite of the names merges a row held in both grammars
  ([`33d00b5`](https://github.com/jupyter-naas/abi/commit/33d00b57f8b4cb138a243e52a9f66b08ebe7f5d7))

### Code Style

- **core**: Ruff format the DuckLake adapter test
  ([`35d5bcc`](https://github.com/jupyter-naas/abi/commit/35d5bcc9e6669df43f03f0116a3598e831910f80))

### Features

- **api**: Make /docs, /redoc and /openapi.json a configuration choice
  ([`9a32daf`](https://github.com/jupyter-naas/abi/commit/9a32dafd8ee1e17ef3bc8047d808d5ec642eb73b))


## v5.0.0 (2026-11-19)

### Features

- **core, sdk, cli**: Module connections end on IAM changes, not every two minutes
  ([`2f55f6b`](https://github.com/jupyter-naas/abi/commit/2f55f6b01e56bdc9c74a9c4963d9aab70e5bfca0))

### Testing

- Generate the broker's system password in tests; the dokploy reference is no secret
  ([`f6186e7`](https://github.com/jupyter-naas/abi/commit/f6186e7b7142643855fdcd564982c8204be40454))


## v4.0.0 (2026-11-19)

### Features

- **marketplace**: X as a remote module, in-engine x removed (#1423, #1425-#1428)
  ([`113b1e9`](https://github.com/jupyter-naas/abi/commit/113b1e9d232e4fd35960e15c69e91278cef8ac25))

### Breaking Changes

- **marketplace**: Naas_abi_marketplace.applications.x is removed. Run the remote module with
  X_CONFIG_FILE (the old config: block, without bearer_token), and run reprocess_tweet_envelopes
  once with force: true to rebuild the dataset in the module's namespace.


## v3.6.6 (2026-11-18)

### Bug Fixes

- **iam**: A policy is held where it applies, not in every container
  ([`1ab4725`](https://github.com/jupyter-naas/abi/commit/1ab4725dc3cd0a018928b6783396f376405f0dc3))

- **invites**: An authorized invitation makes the account at the provider
  ([`dc1943b`](https://github.com/jupyter-naas/abi/commit/dc1943bb482d77c2b887c75916fd1032f6ca93f2))


## v3.6.5 (2026-11-18)

### Performance Improvements

- **iam**: Keep pattern expansions and subjects until the store changes
  ([`1a263f5`](https://github.com/jupyter-naas/abi/commit/1a263f59d3f78a0aad4b2786ad1189e97955a1e4))


## v3.6.4 (2026-11-18)

### Bug Fixes

- **api**: No auto-reload by default, uvicorn log level of its own
  ([`27b2f69`](https://github.com/jupyter-naas/abi/commit/27b2f69e5f53fed06a17f92e0f8316229025bb70))

- **dev**: Abi dev up keeps the API's auto-reload
  ([`d492a69`](https://github.com/jupyter-naas/abi/commit/d492a69b0c81eb3934e67ae4e6bb32cbf218d7d1))


## v3.6.3 (2026-11-18)

### Performance Improvements

- **iam**: Evaluate only the statements that name the action
  ([`6abca5e`](https://github.com/jupyter-naas/abi/commit/6abca5ebd0e572e8d018c07df9ba1293340b22de))


## v3.6.2 (2026-11-18)

### Bug Fixes

- **core**: Dataset catalog monitor reads specs from the metadata catalog
  ([`a479b1a`](https://github.com/jupyter-naas/abi/commit/a479b1a04c4fe49eebf7a9bacd2cbb57267a89d1))

- **core**: Dataset list reads specs from the metadata catalog
  ([`66a5e10`](https://github.com/jupyter-naas/abi/commit/66a5e10f33d1f5ec7bcdf95aac0beef3c97422ec))


## v3.6.1 (2026-11-17)

### Bug Fixes

- **core**: SQLite document adapter reuses its connections
  ([`1e69294`](https://github.com/jupyter-naas/abi/commit/1e69294dd0dbb7c8a7f54a4a2de85dba155b8e90))


## v3.6.0 (2026-11-17)

### Chores

- Maintenance across core, nexus, marketplace and deploy templates
  ([`232291c`](https://github.com/jupyter-naas/abi/commit/232291c110f3961bfeabc00fbcc3db6c1dc72537))

### Features

- **idp**: Mail the code to login_hint at once, so the address is typed once
  ([`11a41d2`](https://github.com/jupyter-naas/abi/commit/11a41d2a864cac600a9732f9c1b64c8c9e5d2385))


## v3.5.2 (2026-11-16)

### Bug Fixes

- **core**: The .env repair keeps the file's owner
  ([`8c789df`](https://github.com/jupyter-naas/abi/commit/8c789df2b52124bc9696863a594a8111fdb73d62))

- **core, cli**: Keep the engine's own secrets out of the compose .env
  ([`a62d8f7`](https://github.com/jupyter-naas/abi/commit/a62d8f7dea8189c67640650d86ec599b50b2d4bf))

- **core, cli**: Repair .env only where the adapter's config is known
  ([`467b301`](https://github.com/jupyter-naas/abi/commit/467b3014f4224d8dd0e024723930e4ef1057a221))


## v3.5.1 (2026-11-16)

### Bug Fixes

- **core**: Render templatable SPARQL query arguments so they cannot change the query
  ([`163b631`](https://github.com/jupyter-naas/abi/commit/163b631f0e6a01e5c54d159326df07308cd4b694))


## v3.5.0 (2026-11-16)

### Features

- **anthropic**: Add the Claude 5.5 generation models (Opus 5.5, Sonnet 5.5, Haiku 5.5, Fable 5.1)
  ([`9c4b22d`](https://github.com/jupyter-naas/abi/commit/9c4b22da0f55866add94eb764b73b7588310679e))


## v3.4.0 (2026-11-16)

### Features

- **discovery**: Remote agents carry display name, avatar and suggestions
  ([`d878002`](https://github.com/jupyter-naas/abi/commit/d87800209b387589148ef547ed101c9842d54090))

- **discovery**: Remote apps carry their tile image (avatar_url)
  ([`fe0947c`](https://github.com/jupyter-naas/abi/commit/fe0947c14e46ea9ab88dd5582f0823d7267f47c8))


## v3.3.3 (2026-11-11)


## v3.3.2 (2026-11-10)

### Bug Fixes

- **cli**: The git author labels terminal events and never bounds the engine's access
  ([`18eacf4`](https://github.com/jupyter-naas/abi/commit/18eacf479193ef2be464e39bd71e6aecf4e7b6bf))

- **event**: The terminal author guards, labels identity events, and its limits are recorded
  ([`67713af`](https://github.com/jupyter-naas/abi/commit/67713af455cf85c00f74dd30f4bfdfe0972f33e9))

- **event**: Type the terminal identity tokens for both a ContextVar and a call-context field
  ([`6d34455`](https://github.com/jupyter-naas/abi/commit/6d344552fb36c4c94f9be95a210558fd4921d373))

- **iam**: Platform grants survive a regeneration of the managed policies by any instance
  ([`6ba1e4a`](https://github.com/jupyter-naas/abi/commit/6ba1e4a23c0c5132f7cb6713fa1ec473683ae75b))


## v3.3.1 (2026-11-09)

### Bug Fixes

- **nexus**: Upgrade an install from before IAM in one start
  ([`8022ccb`](https://github.com/jupyter-naas/abi/commit/8022ccb15f6b3971ce13d88c077f34f2b0b33fa1))


## v3.3.0 (2026-11-07)

### Bug Fixes

- A host token names its host, and discovery accepts it from that host only
  ([`f557785`](https://github.com/jupyter-naas/abi/commit/f557785bb242b714fe39d9d724de580aff23e34e))

- A revoked user's cached delegation is made again; a key's binding is its own
  ([`c9accbf`](https://github.com/jupyter-naas/abi/commit/c9accbf06b26067fe900957bae2245739a2bdeac))

- Bound agent-built workflow tools by class; open apps of dotted module paths
  ([`32a0cf2`](https://github.com/jupyter-naas/abi/commit/32a0cf2ac0dd37e61fc26e2866cc6dc7cd3ac16b))

- Clients that carry users keep carrying them, tokens exchange only for who may, tests follow
  ([`7f57cb0`](https://github.com/jupyter-naas/abi/commit/7f57cb0a0baad708febec4975cb750957f8317ec))

- Creating a repository never hands over one that exists
  ([`f4fdb93`](https://github.com/jupyter-naas/abi/commit/f4fdb93269d3137c4afc3eab84a8fbcf1595cef1))

- Default manifests grant no admin action; repository ids are plain segments
  ([`c4e8b4f`](https://github.com/jupyter-naas/abi/commit/c4e8b4f72d8583d781adab95bcac902db35477c4))

- Final review round 2
  ([`0eb6cbc`](https://github.com/jupyter-naas/abi/commit/0eb6cbcda98886dc204581e4c91a779407c85f5f))

- Hosts never hold a caller's token; the secret endpoint is an allowlist; no key in logs
  ([`98cefb3`](https://github.com/jupyter-naas/abi/commit/98cefb3be5f00c9b85f90de18d211f0b535abe99))

- Identity on the engine's tokens; Nexus follows service-account subjects
  ([`6494051`](https://github.com/jupyter-naas/abi/commit/64940513972e08c7fdc2b4505435c6cf8f62563b))

- Invitations review round 1: owner invites, shared grants, rollbacks, bindings and sign-in claim
  ([`3f2116c`](https://github.com/jupyter-naas/abi/commit/3f2116ca915296bd8ab4b942b82fb069da66d2f4))

- Modules on service keys meet the caller checks and kernel catalogs
  ([`872a0d2`](https://github.com/jupyter-naas/abi/commit/872a0d2edd99b1a0dfc2bbae1b772ebd0a747280))

- Nexus signs its own NATS calls and follows the dev ports; docs for the built-in IdP
  ([`5a1b814`](https://github.com/jupyter-naas/abi/commit/5a1b81421d229ebb80e2043e8a3c38755583f872))

- Platform secrets, fail-closed seals, grants by action and short broker lifetimes
  ([`e5085d0`](https://github.com/jupyter-naas/abi/commit/e5085d09747193155c4b798e4cae5935503b80bf))

- Review round 1 of delegated tokens and API keys
  ([`8fa83a5`](https://github.com/jupyter-naas/abi/commit/8fa83a517556fd85a59ee074efb9a60fa6d5953f))

- The engine's invocation routes take the deployment key only; keys with a limit mint nothing
  ([`278038c`](https://github.com/jupyter-naas/abi/commit/278038c1e7278fc4deae560f079bb0046a2db57e))

- The mypy errors and Document Service tests that fail CI
  ([`072ed38`](https://github.com/jupyter-naas/abi/commit/072ed38dd7e2e6d4041e3af24a8d4a94eacae112))

- The permission scenario end to end in abi dev up
  ([`80146d4`](https://github.com/jupyter-naas/abi/commit/80146d44c8223ac98a9a1c84620276762eafd3ec))

- Work that runs for no caller gets an identity of its own
  ([`1f2c347`](https://github.com/jupyter-naas/abi/commit/1f2c3472c82f51ab743e8b8ac0333f7a4cb5a8cf))

- **abi**: A turn's copy of Abi names only the sub-agents it keeps
  ([`ecaea43`](https://github.com/jupyter-naas/abi/commit/ecaea439050282ac68b77cf6441bd158afe5fec1))

- **agent**: A turn's copy of an agent leaves out the sub-agents its caller may not use
  ([`3034534`](https://github.com/jupyter-naas/abi/commit/303453408fa15b4da7cf6deaea4842844c61279d))

- **agent**: PowerPointAgent's copy takes keep too; the sub-agent copy helper is public
  ([`5a6f7c0`](https://github.com/jupyter-naas/abi/commit/5a6f7c022a3ddae7cf9f3949ef765338ec19a56f))

- **core**: A run started for a user stays reachable to who acts for them
  ([`fb7075b`](https://github.com/jupyter-naas/abi/commit/fb7075b28c47403e93cd7573c08f71306f1d3718))

- **core**: Close IAM attachment escalations and a fail-open token scope
  ([`3714748`](https://github.com/jupyter-naas/abi/commit/371474864a149c906b943d6e4446efe9bf775f45))

- **core**: Document service tests give the listing a list
  ([`071dded`](https://github.com/jupyter-naas/abi/commit/071dded41252d1f7d45bf3b7f4ec2cfbf83713d0))

- **core**: Forge and Coder accounts are never handed to whoever asks first
  ([`a5d8f14`](https://github.com/jupyter-naas/abi/commit/a5d8f142b8eab46dc0d4c417d73a8b2a63edcf5d))

- **core**: IAM enforces scope confinement when it evaluates
  ([`09d4956`](https://github.com/jupyter-naas/abi/commit/09d49560feffd17a8982596fe05f8ad250342570))

- **core**: Make check is green: identity_at on the IdentityIAM Protocol, mypy and test guards for
  naas_abi_idp
  ([`c815326`](https://github.com/jupyter-naas/abi/commit/c81532608c17b93d038d0b02b1297b4f45b80912))

- **core**: Never log the rendered engine configuration
  ([`3d36a12`](https://github.com/jupyter-naas/abi/commit/3d36a12189c42cc7503872a1538d0a5495005b88))

- **core**: No transitional grant reaches another principal's agent run
  ([`608343a`](https://github.com/jupyter-naas/abi/commit/608343aabe175392bd12ef758bc5b2ce2832edfd))

- **core**: The call context copy carries the delegation check
  ([`8527c02`](https://github.com/jupyter-naas/abi/commit/8527c024b64d74bfbf624d5d7c4a4029533c47e8))

- **core**: Tighten who a call names as its user
  ([`ac64582`](https://github.com/jupyter-naas/abi/commit/ac64582355b0d07d8edeef6c2786b9c080b81c58))

- **core**: Type the transitional placement branch of the guard
  ([`435bb4d`](https://github.com/jupyter-naas/abi/commit/435bb4d2a4073642aba9e6d771f05ca58ac2faa0))

- **core**: Unscoped IAM attachments get a name no scope reaches
  ([`8c349d2`](https://github.com/jupyter-naas/abi/commit/8c349d20e1e1baf8ebead1ca1aa20b7f65bd5e21))

- **dataset**: Spool query_stream so a slow reader never holds the catalog
  ([`172816b`](https://github.com/jupyter-naas/abi/commit/172816b9296ce18c1f35c79e9cd3c49729cf21b5))

- **deps**: Install naas-abi-proto and naas-abi-sdk wherever they are imported
  ([`f7685c4`](https://github.com/jupyter-naas/abi/commit/f7685c44230cc7ec34bdbcdbdbb6374d91e4405f))

- **discovery**: A caller who may get a module sees its instances
  ([`cb378dc`](https://github.com/jupyter-naas/abi/commit/cb378dca9b7eac0926b2be5b0e00e9ab14b4cedb))

- **discovery**: End delivery at the broker before draining on stop
  ([`7b85c7d`](https://github.com/jupyter-naas/abi/commit/7b85c7d05e077833ced3016f3ce7a559158029aa))

- **discovery**: Keep a serving generation and check cycles per generation
  ([`c46ffeb`](https://github.com/jupyter-naas/abi/commit/c46ffeb59a6e13a830d9ab6381b763f89f842aeb))

- **discovery**: Let a rollout change jobs, agents and models
  ([`fdc0f15`](https://github.com/jupyter-naas/abi/commit/fdc0f15eb8ecb6d249864140ca5f9d3a70564505))

- **engine**: Answer the one-shot calls received before a handover
  ([`03ebd5a`](https://github.com/jupyter-naas/abi/commit/03ebd5ab76f5688517e974ffe8050c1e2bfbc0a3))

- **engine**: Client engines keep the upstream routes of their secret fanout
  ([`674addf`](https://github.com/jupyter-naas/abi/commit/674addffdbe7d6af9042174cb2729db9e10f6670))

- **engine**: Give long NATS calls their own deadline and run dataset maintenance on the owner
  ([`a9d3663`](https://github.com/jupyter-naas/abi/commit/a9d3663b6b41e0317b63d5ab589fdc68a56cf6f4))

- **engine**: Give up the lease and the kernel subjects when a start fails
  ([`7e17638`](https://github.com/jupyter-naas/abi/commit/7e17638daebb22f4273d06eae6d41d3dd10e0856))

- **engine**: Modules reach the identity service through the engine proxy
  ([`0a8b15b`](https://github.com/jupyter-naas/abi/commit/0a8b15b879a25d4fe2f9bbd34bb36bd5a1a02957))

- **engine**: Serve the local part of a mixed secret fanout again
  ([`2d4c017`](https://github.com/jupyter-naas/abi/commit/2d4c017d9538399f82e36326566aa588dc168d8f))

- **iam**: A bus topic is checked in the spelling the broker grants
  ([`c7ae66b`](https://github.com/jupyter-naas/abi/commit/c7ae66b70ef34b9e3ecb6aafd0000a969cc7ef2a))

- **iam**: A declared catalog never stops the engine; one module id, one project
  ([`d353560`](https://github.com/jupyter-naas/abi/commit/d3535603f08d6cc0eb9d81b66bae96299ba882fe))

- **iam**: A platform Deny is attached at a scope by the platform admin only
  ([`632fefd`](https://github.com/jupyter-naas/abi/commit/632fefd28a08f66e1a4618cbb92800346913036e))

- **iam**: A view counts what a policy above gives inside the container
  ([`e298ea3`](https://github.com/jupyter-naas/abi/commit/e298ea34b55f6767687e1441757123498f146a22))

- **iam**: An edit of a sub-policy is checked for what it adds; the allow-nothing sentinel is never
  checked
  ([`4199ecd`](https://github.com/jupyter-naas/abi/commit/4199ecd6796768f03ff2d3bf53fd2ca2b5d2f9f5))

- **iam**: An old-grammar owner holds only old-grammar scopes, by the old rules
  ([`1e1fbaf`](https://github.com/jupyter-naas/abi/commit/1e1fbaf4d8ba1cf1d42edb7d89fabfd97097d583))

- **iam**: Bus wildcards and org workspace assignment are checked
  ([`ea0d68f`](https://github.com/jupyter-naas/abi/commit/ea0d68f19e3c4834446fea65792e7649bb31d065))

- **iam**: Every bus topic needs cover, in the spelling the broker grants
  ([`659f8b1`](https://github.com/jupyter-naas/abi/commit/659f8b1f109ed3f20a93d719ba2473c19c2c28d7))

- **iam**: Final review round 1 fixes
  ([`234fbf1`](https://github.com/jupyter-naas/abi/commit/234fbf17830d50011b4b4c8d18e91169a70b8b18))

- **iam**: Grant only what you hold, review round 1
  ([`77b7bfd`](https://github.com/jupyter-naas/abi/commit/77b7bfda89f2b80d09abe2ea28515864c7266b65))

- **iam**: Keep the permission branch's grant checks where module scopes meet them
  ([`2d98530`](https://github.com/jupyter-naas/abi/commit/2d98530ccb7aa2c2c120f0795428d7d0f5c134b9))

- **iam**: Lifting a parent's Deny is checked below it
  ([`24919bd`](https://github.com/jupyter-naas/abi/commit/24919bdbed0336c1651db33a3c6d01780c9cc7fd))

- **iam**: Members trigger a module's workflows at the broker, never its plain jobs
  ([`db1f85d`](https://github.com/jupyter-naas/abi/commit/db1f85d83c960853bd3d24f400f639c8f11750b1))

- **iam**: No role widens on a stale catalog; old feature policies stay until moved
  ([`ebdefa5`](https://github.com/jupyter-naas/abi/commit/ebdefa5a1463d34d40e74a4d8a6425c31aa5be47))

- **iam**: Owned groups and the schema 2 upgrade keep to their org
  ([`e9073d8`](https://github.com/jupyter-naas/abi/commit/e9073d80fa304c67207e8613198c7a5885d1dcd0))

- **iam**: Past the search budget, a type still leaves out another type's patterns
  ([`c0d5552`](https://github.com/jupyter-naas/abi/commit/c0d555241df5d97b13575ab9ef844d90f4c6a4be))

- **iam**: Sets follow their org, seeds snapshot no module, migration may run again
  ([`1961b90`](https://github.com/jupyter-naas/abi/commit/1961b901c412c4ca4fa8c4408f6abc3104cad9a7))

- **iam**: Sub-policies, review round 1
  ([`056941b`](https://github.com/jupyter-naas/abi/commit/056941be4c6000732498650c95e572c76dc3afbf))

- **iam**: The attach list offers nothing the attach refuses the principal
  ([`c8f86b4`](https://github.com/jupyter-naas/abi/commit/c8f86b4e0cf57f38e3a1ddc83078e30f2eb804ed))

- **iam**: The builder's publishers skip patterns that cannot name a type
  ([`3f31923`](https://github.com/jupyter-naas/abi/commit/3f31923920c2564877f78becbe41ace72793cbec))

- **iam**: The chain check keeps a name the parent allows under the owner
  ([`b7341f1`](https://github.com/jupyter-naas/abi/commit/b7341f170c62a100265f55edf4ebba3f9b1c9225))

- **iam**: The codec reads PlatformAccess.self as an attribute
  ([`22b70c0`](https://github.com/jupyter-naas/abi/commit/22b70c0caf7dbcb0a280f2614ad20320b0e94b97))

- **iam**: The NATS client sends an empty parent as none
  ([`03f24f7`](https://github.com/jupyter-naas/abi/commit/03f24f71b1672472e52e204b0e77929d79b83eff))

- **iam**: The principal search folds the text and the columns alike on the server
  ([`bb09dec`](https://github.com/jupyter-naas/abi/commit/bb09dece318ee11d77ba65fe29ef178d06651e9f))

- **iam**: The principal search lower-cases every letter on SQLite too
  ([`11b93b4`](https://github.com/jupyter-naas/abi/commit/11b93b4460cf765c756776721bd3b0a2a9968de9))

- **iam**: Two processes registering one container at once both succeed
  ([`7721b10`](https://github.com/jupyter-naas/abi/commit/7721b10f30dd800955d1f510a6600bdd61f71de7))

- **iam, core**: Review round 1 of publishers and listing
  ([`8ff2900`](https://github.com/jupyter-naas/abi/commit/8ff29009763ff3cb894ab239972d1b63a35d3b4e))

- **iam, nexus**: A container lists another organisation's policies only where they are known
  ([`fdd9fda`](https://github.com/jupyter-naas/abi/commit/fdd9fdaef68183ee027ef9a47678ea938c43c8d2))

- **iam, nexus**: A module's pattern names no other module's items
  ([`ef2f076`](https://github.com/jupyter-naas/abi/commit/ef2f0765cff7944e14f76ead21ee3f6fb6b39a38))

- **iam, nexus**: An old companion follows its own role; manifests hash as before
  ([`8c451fe`](https://github.com/jupyter-naas/abi/commit/8c451fe3983986fa0b575b36764033366cb223f0))

- **iam, nexus**: Review round 1 of container paths
  ([`c4a58a5`](https://github.com/jupyter-naas/abi/commit/c4a58a57698605659a157130b248804ca3d0f602))

- **iam, nexus**: Review round 1 of the builder, IAM side
  ([`b1c86ef`](https://github.com/jupyter-naas/abi/commit/b1c86eff29b97e6cc6fd245c3c931d32f2e10696))

- **iam, nexus**: The attach list is IAM's, and whether a policy is known is one read
  ([`951a92d`](https://github.com/jupyter-naas/abi/commit/951a92d770d217f682663461fb57f4814a7662ab))

- **identity**: A code exchange and a refresh need Authenticate too
  ([`101350a`](https://github.com/jupyter-naas/abi/commit/101350a58007dee084b9f1bab4b53a815d61bd14))

- **identity**: A locked Zitadel user is unlocked, not reactivated
  ([`199212a`](https://github.com/jupyter-naas/abi/commit/199212a9893852253fed8497468d76198cdf97f8))

- **identity**: A Zitadel user never set up is locked to deactivate it
  ([`b875da3`](https://github.com/jupyter-naas/abi/commit/b875da3cbc0e4e6aab71a2d738c6b446c5fa7a9c))

- **identity**: The admin HTTP helper does not look like a raw NATS send to the broker-limit scan
  ([`94d119c`](https://github.com/jupyter-naas/abi/commit/94d119c9e9225423220f0b7f0e64fe8f8f0c7d4d))

- **idp**: Review round 1: cookie clearing, credentials changes, shared client addresses, relying
  parties of the route
  ([`309dc8e`](https://github.com/jupyter-naas/abi/commit/309dc8eaa7e7eb18cd47164ae65b5bb493bf6084))

- **idp**: The admin app administers for the engine's accounts only
  ([`7f2ad73`](https://github.com/jupyter-naas/abi/commit/7f2ad73763800ee498603b0222120651544ab1b1))

- **jobs**: A workflow started for a user runs for them, and a Deny on its job name holds
  ([`f4ee70a`](https://github.com/jupyter-naas/abi/commit/f4ee70a2a5910fc6ac74a164dc9727a342f82272))

- **jobs**: Keep a sync job's slot until its thread exits on a second cancel
  ([`087ac77`](https://github.com/jupyter-naas/abi/commit/087ac7780ffcb66ee06854ce1cdb78f7b2f32169))

- **log**: Name the module and the error in two skipped-import warnings
  ([`2f61c0d`](https://github.com/jupyter-naas/abi/commit/2f61c0d85b274eff4c9d453c105d26c1da2435c3))

- **nats**: Retry a transfer open through an engine handover
  ([`47e5e86`](https://github.com/jupyter-naas/abi/commit/47e5e86f2be01785e134a7acb9267b342fc75e69))

- **nexus**: Offer a sub-policy where IAM lets it be attached
  ([`7bf3dcf`](https://github.com/jupyter-naas/abi/commit/7bf3dcf20720caadbdc72d4e72c4dcb4409e0da6))

- **nexus**: The move of the sets keeps every decision in the review's cases
  ([`713f9ef`](https://github.com/jupyter-naas/abi/commit/713f9ef4787faab90d058e9503e7229ba5613c7a))

- **object_storage**: The object lister lists under a plain path only
  ([`ee979d7`](https://github.com/jupyter-naas/abi/commit/ee979d7f7e301532789d0f007b0013eb71d32702))

- **sdk**: Keep the instance id when a discovery lease is lost
  ([`db98a9d`](https://github.com/jupyter-naas/abi/commit/db98a9dd7230a1cdac7c859cac206ce4c0e7bc13))

- **triple-store**: The schema graph is written only through LoadSchema
  ([`3d21012`](https://github.com/jupyter-naas/abi/commit/3d2101264f74a5bcecd2f89369e0b121863e646a))

- **workflows**: A run for a user keeps its bookkeeping the module's own
  ([`2b73462`](https://github.com/jupyter-naas/abi/commit/2b73462fb3fae3eb65b1b061a0525e965c4b5392))

### Chores

- Leave the formatting of files this work touches as it was
  ([`f9222f7`](https://github.com/jupyter-naas/abi/commit/f9222f71f465bae2767990c6670218147d7f9079))

- Make check-core pass after the main merge
  ([`6ccdeb5`](https://github.com/jupyter-naas/abi/commit/6ccdeb51cc33e6a4ffd5995a1e9ef672c5e9e11e))

- **event**: Mark the PostgreSQL adapter's table names safe for bandit
  ([`da0b643`](https://github.com/jupyter-naas/abi/commit/da0b643bdc766a7ff7c6c3446f5e9326cac6acf7))

### Code Style

- Fix the 25 ruff findings that fail make check
  ([`ba278ad`](https://github.com/jupyter-naas/abi/commit/ba278ad305e093301c4b24c857a1c3cecaa6ebc8))

- Lint and format the review fixes
  ([`3dc3a7d`](https://github.com/jupyter-naas/abi/commit/3dc3a7dee21caed844af164c4f185e2c1d651c7b))

### Continuous Integration

- Run every broker suite and fail when nats-server is missing
  ([`31e2049`](https://github.com/jupyter-naas/abi/commit/31e2049b5e950cea4d7c3233edf436b9d22ab92f))

- Test the built-in IdP on Python 3.10 to 3.12 and in the identity workflow
  ([`75750d7`](https://github.com/jupyter-naas/abi/commit/75750d7e25d6871aeaa4866793bded05db2783ef))

### Documentation

- Caller identity in CallContext (RFC §10 as built, ADR, AGENTS)
  ([`3703ceb`](https://github.com/jupyter-naas/abi/commit/3703cebf44e32d21378eb14eac1adc10fb55d9af))

- Engine instance id, session drain and client engines
  ([`8deefc7`](https://github.com/jupyter-naas/abi/commit/8deefc7d75dc133f7d9875330bf736d64033353e))

- IAM service guide, Service Map row, transitional bootstrap ADR
  ([`eb1ce46`](https://github.com/jupyter-naas/abi/commit/eb1ce4612857f4452499d4f27b411682cbb5118c))

- Module scopes, declared catalogs and the upgrade note
  ([`d739301`](https://github.com/jupyter-naas/abi/commit/d73930148c9312a6624717408c80305fce3f0a20))

- Nexus has no login of its own: ADR, RFC, AGENTS, guides and the e2e sign-in
  ([`0799cd2`](https://github.com/jupyter-naas/abi/commit/0799cd21cf5d8d4a0b2aea37f42183a3031a62dc))

- One-shot calls at the engine handover
  ([`c1abae7`](https://github.com/jupyter-naas/abi/commit/c1abae78bed6bb27e3c0d34b913c140f23419c5a))

- Plugging in Okta, Entra, Zitadel and Keycloak; identity in CI
  ([`5c3b711`](https://github.com/jupyter-naas/abi/commit/5c3b711efbbd5f406c59f3b0f31e23a596295e05))

- Point workflow documentation at durable workflows and remote classes
  ([`029846a`](https://github.com/jupyter-naas/abi/commit/029846a2c7340f39e561be0de8e40d8b386f0021))

- Provisioning, pending grants and IdP group bindings; 502 when a provider cannot make the person
  ([`f59b482`](https://github.com/jupyter-naas/abi/commit/f59b482bce220000ca30e9eff3f4f67012d7d972))

- Say what things are, not which task built them: stale task numbers and
  ([`c815326`](https://github.com/jupyter-naas/abi/commit/c81532608c17b93d038d0b02b1297b4f45b80912))

- **iam**: Unusable declared catalogs and one project per module id
  ([`8bf4b0e`](https://github.com/jupyter-naas/abi/commit/8bf4b0ec3446c874ef1c294d5a197f3f4ac863ad))

- **iam, nexus, examples**: Access policies and default groups, refusals outside the parent, the
  #1413 journeys
  ([`5a738e1`](https://github.com/jupyter-naas/abi/commit/5a738e1476e9e965d35dfa1d404827414230b268))

- **iam, nexus, examples**: The specs say what the acceptance run changed
  ([`d33aece`](https://github.com/jupyter-naas/abi/commit/d33aece73e08d004349bc4763198106f138d1379))

### Features

- Discovery and the model registry check the caller's policy
  ([`636b1ac`](https://github.com/jupyter-naas/abi/commit/636b1ac463cde0a23fa06c1a424d2426d91153f3))

- Platform tools act for the user who is chatting
  ([`16d4000`](https://github.com/jupyter-naas/abi/commit/16d400049f597933717a085080050f2a685baa2f))

- The built-in IdP is served at /idp and read over NATS
  ([`f2f666a`](https://github.com/jupyter-naas/abi/commit/f2f666a6205c96f49b29af7fdb4384ab9fb4f793))

- **activity_log**: Copy the per-actor SQLite logs into documents as a job
  ([`1ac84c8`](https://github.com/jupyter-naas/abi/commit/1ac84c8cbc367d0e9ec813d5cbc3f97ccc08fcfa))

- **agent**: A module's workflow or pipeline, as a tool, runs within the caller's scopes
  ([`2ea4306`](https://github.com/jupyter-naas/abi/commit/2ea43062e4f9145ea858dc3ee739da9b2b5bcdd1))

- **agent**: Run the agent memory migration and pruning as engine jobs
  ([`2eafaf5`](https://github.com/jupyter-naas/abi/commit/2eafaf5a55225cdf41d5a640de8c23550cddbabb))

- **cli**: Abi dev up runs the engine on NATS by default
  ([`10e1b20`](https://github.com/jupyter-naas/abi/commit/10e1b20c0bfa8a2b61bc7e3af5c839062a45c6d2))

- **core**: Engine tokens, service keys, module manifests and broker confinement
  ([`5427041`](https://github.com/jupyter-naas/abi/commit/54270410aee2bcba731e258f8008492060e50140))

- **core**: Event and activity_log authorize every operation
  ([`cfe19d3`](https://github.com/jupyter-naas/abi/commit/cfe19d327e29e0126b848f9605e0b9346c470207))

- **core**: Every kernel call carries a verified CallContext
  ([`c58683b`](https://github.com/jupyter-naas/abi/commit/c58683bfb1e72d4f1c2f34709c33fb62432925ef))

- **core**: IAM over NATS and the SDK, configured and loaded first
  ([`bff3bf6`](https://github.com/jupyter-naas/abi/commit/bff3bf6c0dfc7458cdf6ee671d61f08c3b292a9e))

- **core**: IAM policy engine, stores and built-in roles
  ([`5b743f2`](https://github.com/jupyter-naas/abi/commit/5b743f210cee1b157f36e5573c7e51de83adb22d))

- **core**: IAMFactory composes the service; typing fixes
  ([`28a31f8`](https://github.com/jupyter-naas/abi/commit/28a31f8234a7938990e127636eeea409f47d98ef))

- **core**: Identity over NATS, in every engine, tested against Zitadel
  ([`33c1bca`](https://github.com/jupyter-naas/abi/commit/33c1bca64dc89807d5a50a8f798ecfbe012376d5))

- **core**: Identity service verifies OIDC providers' tokens
  ([`a973f51`](https://github.com/jupyter-naas/abi/commit/a973f51f97a4657221c420963c175e177e3353af))

- **core**: Service guard, runtime catalogs and the email checks
  ([`ee25d89`](https://github.com/jupyter-naas/abi/commit/ee25d89d88f392ab6a86b263051886adf0dcc29c))

- **core**: Source control and coding environments authorize; bug (b) fixed
  ([`0c57b78`](https://github.com/jupyter-naas/abi/commit/0c57b786e7c8cc47467358a58e59fba5b88c0ccc))

- **core**: The data services enforce IAM in their domain services
  ([`1de96d7`](https://github.com/jupyter-naas/abi/commit/1de96d776ab46fa45b4cb10f4ddf1dd96d0806a8))

- **core**: Token exchange, personal and link keys, and revoking a principal's tokens
  ([`d9c698e`](https://github.com/jupyter-naas/abi/commit/d9c698ece1efd46de4464726058a909d0916203e))

- **core, sdk**: Kernel services list their resources, remote modules serve listers
  ([`d1f60fa`](https://github.com/jupyter-naas/abi/commit/d1f60fa78b65fbdcd4e85f9bd33893f65fcc2b3d))

- **core, sdk, cli**: The container of the call in every kernel service
  ([`5f82765`](https://github.com/jupyter-naas/abi/commit/5f82765a103e9c08b1c01fa31d1b1445d28db369))

- **core,sdk**: A delegated token carries the user; the on-behalf-of header is gone
  ([`2826428`](https://github.com/jupyter-naas/abi/commit/282642841efbb4646e7815a45b7b3b462f64a073))

- **discovery**: Group commit for registry writes
  ([`8d11c75`](https://github.com/jupyter-naas/abi/commit/8d11c75a438d3404fab13495070b88d26b792427))

- **engine**: One instance id, sessions past the release, backend-free clients
  ([`ad5b741`](https://github.com/jupyter-naas/abi/commit/ad5b741b00471c7fb729f5fdac9917fa526d5295))

- **engine**: One serving engine per NATS account, shared event and activity storage
  ([`6416192`](https://github.com/jupyter-naas/abi/commit/6416192db46fdcf390928a8cbccb67562b134d5b))

- **iam**: A sub-policy naming what its parent allows nowhere is refused, not a silent no-op
  ([`f1a0c53`](https://github.com/jupyter-naas/abi/commit/f1a0c5302b4cb4d0dc2b34bf08c268b7b4fef7d5))

- **iam**: Authorize_declared, the SDK's declared catalogs and require_action
  ([`e967e72`](https://github.com/jupyter-naas/abi/commit/e967e72d025cded4377488de08099319eff47d45))

- **iam**: Catalogs flag what the roles leave out; core generates no feature policy
  ([`5665f0e`](https://github.com/jupyter-naas/abi/commit/5665f0ed164917404d9a0015e132c86c947769b7))

- **iam**: Grant only what you hold
  ([`5f39192`](https://github.com/jupyter-naas/abi/commit/5f3919264b2788f2f91c04d3b57c01d9af50f060))

- **iam**: Iam:ViewAs, and the person holds no more than the viewer
  ([`bf12555`](https://github.com/jupyter-naas/abi/commit/bf12555e7b416df7b95a97d6f56976da429debd3))

- **iam**: Link an identity provider's identity to a user of the built-in login
  ([`3f2241a`](https://github.com/jupyter-naas/abi/commit/3f2241acc1b773e68c46dfc328622a23ca3fa016))

- **iam**: Module scopes, and catalogs modules declare
  ([`cf8bb87`](https://github.com/jupyter-naas/abi/commit/cf8bb87d9eaa5271b15ef216385454920615e0d8))

- **iam**: Organisation and workspace sets bound users' module scopes and features
  ([`d162b0f`](https://github.com/jupyter-naas/abi/commit/d162b0fe50426c09856b6c76b6df8844902d3724))

- **iam**: Pending grants for invitees and IdP group bindings
  ([`c7cc263`](https://github.com/jupyter-naas/abi/commit/c7cc2630d96ac5e64d430686314f314092cd0879))

- **iam**: Policies and groups owned by an organisation or a workspace
  ([`c575aad`](https://github.com/jupyter-naas/abi/commit/c575aad2effaa1f31bebb55eafdf018558c23d4b))

- **iam**: Policies move to another owner; the editor of a sub-policy reads what it may hold within
  its parent
  ([`3209301`](https://github.com/jupyter-naas/abi/commit/320930185c0c99a7bc6b14440e0d9477a05b6277))

- **iam**: Resource names are container paths
  ([`bcce809`](https://github.com/jupyter-naas/abi/commit/bcce809bd35b037056e72456b42594d852c2b872))

- **iam**: Sets removed; no built-in role holds a module scope
  ([`84633ff`](https://github.com/jupyter-naas/abi/commit/84633ff9b12598155200da3286b50d89e9fcdbb8))

- **iam**: Sub-policies, a policy narrowed by its parent read live
  ([`ac30519`](https://github.com/jupyter-naas/abi/commit/ac30519d7cdd6ac3d6dfd2fa910155c191f2942d))

- **iam**: Workflow notices and process workflows in the broker grants and manifests
  ([`c7356cf`](https://github.com/jupyter-naas/abi/commit/c7356cf846941dc22a32638fa89c333d0013a18c))

- **iam, nexus**: What a sub-policy of a parent may grant
  ([`27e23ee`](https://github.com/jupyter-naas/abi/commit/27e23eecaf4a77302e4f5c4647bcf65f8a423905))

- **iam, sdk, proto**: A principal's groups, and a search for principals
  ([`5669096`](https://github.com/jupyter-naas/abi/commit/566909670c9fe3d4eca2ad94bfd636023f83eb50))

- **iam, sdk, proto**: Catalogs name their publisher, listing as the caller
  ([`12901ca`](https://github.com/jupyter-naas/abi/commit/12901cab9049c6e5203c0f13bb92c10ce9294772))

- **identity**: Change and delete a person at their identity provider
  ([`ce6acad`](https://github.com/jupyter-naas/abi/commit/ce6acadb8d6be20b15a2b7df7bd477c9370be4b3))

- **identity**: The provisioning port, with an adapter per provider setting
  ([`32a29e9`](https://github.com/jupyter-naas/abi/commit/32a29e99aed9cdb942c7be3e32fe20e695c67da9))

- **jobs**: A job or workflow started for a user runs for that user
  ([`7ec5df3`](https://github.com/jupyter-naas/abi/commit/7ec5df33e53c5816effac30cbc9db3d350c423b0))

- **nats**: Discovery and the SDK agent and model hosts answer calls side by side
  ([`079417d`](https://github.com/jupyter-naas/abi/commit/079417d9a6a89510737103bcdebd9607315e0c1d))

- **nats**: Discovery declares and authorizes module apps
  ([`51614e6`](https://github.com/jupyter-naas/abi/commit/51614e668540da621f386a1cc7d166c6c893173e))

- **nats**: Kernel services handle up to 64 calls at once
  ([`0cbe866`](https://github.com/jupyter-naas/abi/commit/0cbe866c0413d6b8d29e3b38b4ed92f6215dd2cd))

- **nats**: Stop the process when its NATS connection closes for good
  ([`0263240`](https://github.com/jupyter-naas/abi/commit/02632400cf9c7413730825735e3172869be6915a))

- **nexus**: A real API keys page; the engine exchanges an IdP token for a session
  ([`e6f7bce`](https://github.com/jupyter-naas/abi/commit/e6f7bce13cff55fcc623fa31c56f32aaa0db4f90))

- **nexus**: Every authorization decision goes through IAM
  ([`6eeb927`](https://github.com/jupyter-naas/abi/commit/6eeb9275d0748bf16f3837c081bfbc3ab5eb2804))

- **nexus**: Invitations through the identity providers, IdP group bindings
  ([`564683e`](https://github.com/jupyter-naas/abi/commit/564683e66c94e9ca8b74883f24f508cfd759cbbd))

- **nexus**: Publishers, resource listing, and nothing lists more than the caller may grant
  ([`71020a3`](https://github.com/jupyter-naas/abi/commit/71020a3422f86390ef6fc5528dcf3c2d31127f7e))

- **nexus**: The API takes sessions, keys and coding keys where each belongs; links are IAM grants
  ([`0803aba`](https://github.com/jupyter-naas/abi/commit/0803aba2f1aadb283420940e32b692f1b6c15249))

- **sdk**: Cut module rollouts over without dropping in-flight work
  ([`a9559d9`](https://github.com/jupyter-naas/abi/commit/a9559d9239a6fdff8261a16df0e52426c3b31d1f))

- **triple-store**: A module's ontology is loaded with triple_store:LoadSchema on its source
  ([`821918f`](https://github.com/jupyter-naas/abi/commit/821918f75b3ac1eae5617e48934d9dce35dc512b))

### Performance Improvements

- **agents**: Stop reading the whole registry for every agent poll
  ([`1755a62`](https://github.com/jupyter-naas/abi/commit/1755a623c805b37f59a1ca5d0cbdf8fb8f13e3fb))

### Refactoring

- Review minors for module scopes
  ([`750e738`](https://github.com/jupyter-naas/abi/commit/750e7389e526924896500b673e1dbdead050381c))

- **jobs**: One job identity per host, the broker request takes its call context
  ([`335df04`](https://github.com/jupyter-naas/abi/commit/335df046d7355cf2f372f1986336fffa2b6ea57f))

- **nats**: Size broker messages with one function
  ([`c5f1fe6`](https://github.com/jupyter-naas/abi/commit/c5f1fe6a811c4bffd22a83278fa4acdc4aa15863))

- **nexus**: Group a user's own runs by the action that reads them; type a test's tools
  ([`18ac381`](https://github.com/jupyter-naas/abi/commit/18ac38120fd153fab4f1886c804dcf144f1a1ab2))

### Testing

- Cover the document and vector store NATS codecs
  ([`73c03ec`](https://github.com/jupyter-naas/abi/commit/73c03ec49418158ffd2c23c1000bf0906c5d6413))

- The SDK demo reaches identity; client engines get its NATS facade
  ([`6719f48`](https://github.com/jupyter-naas/abi/commit/6719f4822d77543a35c4758e9852fc59466012fb))

- **core**: NATS adapter stubs take the vouched_email of ensure_user
  ([`631a087`](https://github.com/jupyter-naas/abi/commit/631a08717b32dee9ef2208875ea20b38ecda3a0f))

- **core**: Review the IAM change-event send against the broker limit
  ([`e0e6322`](https://github.com/jupyter-naas/abi/commit/e0e63222618a95ac7d06b5f2c4e1b64f6c061296))

- **discovery**: One with for the refused lookup
  ([`0f79d24`](https://github.com/jupyter-naas/abi/commit/0f79d2458e6b5bfcaee25796b9f8c39b90c9a14c))

- **iam**: A retired policy that is a parent is detached but kept
  ([`d60d5f0`](https://github.com/jupyter-naas/abi/commit/d60d5f061f6a9148bc336f23b696d98ff74c5357))

- **nats**: Drain the inbox tap before checking the error reply headers
  ([`69bc862`](https://github.com/jupyter-naas/abi/commit/69bc862b76306d8df08ae64720796ed646e2f917))


## v3.2.0 (2026-11-02)

### Features

- **module**: Load optional marketplace secrets without failing Engine.load
  ([`553749a`](https://github.com/jupyter-naas/abi/commit/553749a0b8e2cf6c0070b809bc5376a9d7470281))

### Refactoring

- **marketplace**: Hydrate optional secrets in module on_load
  ([`a1ed7df`](https://github.com/jupyter-naas/abi/commit/a1ed7dfe5113573112419b70b4e3b6a9707632f1))


## v3.1.0 (2026-10-26)

### Bug Fixes

- Review findings of the durable workflows task
  ([`f2d12d8`](https://github.com/jupyter-naas/abi/commit/f2d12d8a8e61352e4f06eea466a48ac643a24a3c))

- **core**: Bridge results, lazy loader creation and sync flow cancellation
  ([`3bf7f14`](https://github.com/jupyter-naas/abi/commit/3bf7f146989c275e77cc251fc94b57ac22c8ce3c))

- **remote-modules**: Close review findings on processes and ontologies
  ([`b5312b0`](https://github.com/jupyter-naas/abi/commit/b5312b0ea30719c8a1075c499b98f0ed3efe0548))

- **sdk**: Bound a process's deadline, and answer every describe and cancellation
  ([`e42d345`](https://github.com/jupyter-naas/abi/commit/e42d345f74e3b6b8ca8a206cd9a84f256f46c1b4))

- **triple-store**: A schema source never removes a triple another one asserts
  ([`a75fe2f`](https://github.com/jupyter-naas/abi/commit/a75fe2f93be0a5e3500468e33504d375c5d0c669))

- **triple-store**: Type the shared-triple check and the schema tests for mypy
  ([`691f81d`](https://github.com/jupyter-naas/abi/commit/691f81d6cdb4fba31c90b4ab4719d6d93170a34a))

- **workflows**: One result encoding for engine and SDK classes
  ([`118b159`](https://github.com/jupyter-naas/abi/commit/118b1590f7936312f80b7c550a8769c3e4566ffc))

### Documentation

- Decisions in AGENTS.md instead of the removed ADR tree
  ([`07369f6`](https://github.com/jupyter-naas/abi/commit/07369f6ade0083273ef6101c832e1b58bafb600f))

### Features

- **core**: Durable workflows for engine modules and the Workflow/Pipeline bridge
  ([`605fc99`](https://github.com/jupyter-naas/abi/commit/605fc99c2a777d6af291c23aef2e4e22705d62da))

- **discovery**: Declare and authorize remote workflows and pipelines
  ([`c695729`](https://github.com/jupyter-naas/abi/commit/c695729215aa1bc644c4d30bbeff687e796fbb17))

- **sdk**: Durable workflows on the jobs runtime
  ([`479b06b`](https://github.com/jupyter-naas/abi/commit/479b06b483a909124154e5a563592e8466bc3a80))

- **triple-store**: Load remote module ontologies into the schema graph
  ([`90b1795`](https://github.com/jupyter-naas/abi/commit/90b179511f642035796cc36a4aea3ef16bcc6466))

### Refactoring

- **workflows**: Core's sync workflows reuse the SDK's declaration
  ([`dcfd468`](https://github.com/jupyter-naas/abi/commit/dcfd4684a3e12ce6fa03c6b75973ae04410d2be7))

- **workspace-features**: Update agent feature access and registry
  ([`c898df7`](https://github.com/jupyter-naas/abi/commit/c898df7846fe43200d34aa8f8fb910f46df2092d))

### Testing

- **core**: The bridge encoding test uses no hard-coded tmp path
  ([`82a7c1a`](https://github.com/jupyter-naas/abi/commit/82a7c1a2398c3a78d0c1b57d7ca1a35bce9e2cb4))


## v3.0.1 (2026-10-21)

### Bug Fixes

- **cli**: Keep docs/reference; stop copying into docs/site
  ([#1380](https://github.com/jupyter-naas/abi/pull/1380),
  [`2a96b60`](https://github.com/jupyter-naas/abi/commit/2a96b603a9fde09b9a02b5a29dd154a7be3f19d2))

### Documentation

- Drop Zen naming from docs pointers ([#1380](https://github.com/jupyter-naas/abi/pull/1380),
  [`2a96b60`](https://github.com/jupyter-naas/abi/commit/2a96b603a9fde09b9a02b5a29dd154a7be3f19d2))

- Fix NATS deep link (no .md in docs.naas.ai URL)
  ([#1380](https://github.com/jupyter-naas/abi/pull/1380),
  [`2a96b60`](https://github.com/jupyter-naas/abi/commit/2a96b603a9fde09b9a02b5a29dd154a7be3f19d2))

- Remove narrative docs from ABI; point to docs.naas.ai
  ([#1380](https://github.com/jupyter-naas/abi/pull/1380),
  [`2a96b60`](https://github.com/jupyter-naas/abi/commit/2a96b603a9fde09b9a02b5a29dd154a7be3f19d2))

- Remove narrative docs; point to docs.naas.ai
  ([#1380](https://github.com/jupyter-naas/abi/pull/1380),
  [`2a96b60`](https://github.com/jupyter-naas/abi/commit/2a96b603a9fde09b9a02b5a29dd154a7be3f19d2))

- Retarget package README and CLI links to docs.naas.ai
  ([#1380](https://github.com/jupyter-naas/abi/pull/1380),
  [`2a96b60`](https://github.com/jupyter-naas/abi/commit/2a96b603a9fde09b9a02b5a29dd154a7be3f19d2))


## v3.0.0 (2026-10-20)


### Upgrade notes (3.0)

- **NATS mode.** A top-level `nats:` block runs the engine on a NATS broker:
  kernel services on `abi.svc.<service>.v1.*`, the JetStream bus, module jobs,
  discovery for remote modules, one serving engine per NATS account. Without
  the block the engine keeps its in-process wiring.
- **Dagster and RabbitMQ are legacy extras.** `naas-abi-core` no longer
  installs Dagster and `[all]` leaves out `dagster` and `rabbitmq`: a project
  without NATS adds `naas-abi-core[all,dagster,rabbitmq]`. Both are removed in
  the next major. `[all]` now includes `nats` and `otel`.
- **Agent memory and the activity log** move to the Document Service in NATS
  mode. Right after the switch, run `agent_memory_migrate` (`{}`, then
  `{"apply": true}`) and `activity_log_migrate` from the Nexus System app.
  `agent_memory_prune` runs daily.
- Custom adapters must implement the ports' new abstract methods.
- Upgrade `naas-abi-core`, `naas-abi` and `naas-abi-cli` together.
- Guide: [Migrate from 2.x to 3.0](https://docs.naas.ai/user-guide/upgrade/migrate-to-3).
  Every change: [Breaking changes in 3.0](https://docs.naas.ai/user-guide/upgrade/breaking-changes-3).

## v2.44.0 (2026-10-20)

### Bug Fixes

- **slides**: Satisfy CI lint checks
  ([`48c9102`](https://github.com/jupyter-naas/abi/commit/48c9102a3614a96edb8b0daafb030bc2299d8fa4))

### Features

- **slides**: Preserve semantic editor contributions
  ([`6f244f6`](https://github.com/jupyter-naas/abi/commit/6f244f6b5165e2fd98850b6c00f3b9cbd1a0057e))

## v2.43.0 (2026-10-14)

### Chores

- **nexus-map**: Commit staged changes and push
  ([`df724fe`](https://github.com/jupyter-naas/abi/commit/df724fe722b9bf76d6508ac88c6ae26b2aa3a29f))

### Features

- **maps**: Add new map icons and layer colors
  ([`36ab3d9`](https://github.com/jupyter-naas/abi/commit/36ab3d9544a495a2cf34983c4045b1a100c12807))


## v2.42.1 (2026-10-12)

### Bug Fixes

- Qa for testing files
  ([`6241eac`](https://github.com/jupyter-naas/abi/commit/6241eac59eafbfb08d7f742bf27f767bc1c7c7ee))


## v2.42.0 (2026-10-09)

### Bug Fixes

- **identity_graph**: Drop graph silently instead of clear
  ([`3353bef`](https://github.com/jupyter-naas/abi/commit/3353bef7ce404f9728aeb478c246627f5396b9b3))

- **triple_store**: Decode invalid UTF-8 error bodies in _raise_for_status
  ([`3353bef`](https://github.com/jupyter-naas/abi/commit/3353bef7ce404f9728aeb478c246627f5396b9b3))

### Features

- **identity_graph**: Retry sync on Fuseki dataset lock races
  ([`3353bef`](https://github.com/jupyter-naas/abi/commit/3353bef7ce404f9728aeb478c246627f5396b9b3))

### Testing

- **triple_store**: Add test for _raise_for_status decoding invalid UTF-8
  ([`3353bef`](https://github.com/jupyter-naas/abi/commit/3353bef7ce404f9728aeb478c246627f5396b9b3))


## v2.41.3 (2026-10-09)

### Bug Fixes

- **agent**: Add chat_source flag to ToolResponseEvent and support tool metadata opt-out
  ([`e197797`](https://github.com/jupyter-naas/abi/commit/e1977973d8d7c4809c2dd589553ecc7d51563825))

- **triple_store**: Decode RDF body as UTF-8 to handle missing charset
  ([`69f6574`](https://github.com/jupyter-naas/abi/commit/69f657450c054cbee47bbe3d75d7214703358699))

### Refactoring

- **people-intel**: Update multiple modules and scripts for improvements and fixes
  ([`ed96de9`](https://github.com/jupyter-naas/abi/commit/ed96de9d594768c4053bf24850114b88a122b52c))


## v2.41.2 (2026-10-06)

### Bug Fixes

- **api**: Keep oauth2_scheme as an alias of api_key_scheme
  ([`d7b36c2`](https://github.com/jupyter-naas/abi/commit/d7b36c2b11b5541804a448a6f6931a5de7a24180))


## v2.41.1 (2026-10-05)

### Bug Fixes

- Onto2py code generated
  ([`3d4283a`](https://github.com/jupyter-naas/abi/commit/3d4283a305bf04794270d4704c3975be63f76e35))

### Refactoring

- **ontologies**: Add action classes for geospatial and administrative regions
  ([`4dbffc8`](https://github.com/jupyter-naas/abi/commit/4dbffc8b5876b5e91593f8794ebef9d08ad196b4))

- **ontologies**: Add new ontology-related modules and tests
  ([`5e9ec6a`](https://github.com/jupyter-naas/abi/commit/5e9ec6a19162fe5263bf7bdcd203f22bb3eb33e4))

- **ontologies**: Improve module ontology consolidation and path resolution
  ([`7d3bc9a`](https://github.com/jupyter-naas/abi/commit/7d3bc9a3eb346e7f116e1f0fa5839c4c6011e64e))

- **ontology**: Add process slices endpoint and tests
  ([`d4ef150`](https://github.com/jupyter-naas/abi/commit/d4ef150dadf9489329134745d007e99c5f0c69b7))


## v2.41.0 (2026-10-01)


## v2.40.3 (2026-09-30)


## v2.40.2 (2026-09-24)

### Bug Fixes

- **auth**: Lock registration, guard Ollama routes, enforce sign-in rate limits
  ([`df2a296`](https://github.com/jupyter-naas/abi/commit/df2a296a88ca4d3da6a1846cc175b76d46525edb))


## v2.40.1 (2026-09-24)

### Bug Fixes

- **api**: Remove the /token endpoint that issued ABI_API_KEY
  ([`101085f`](https://github.com/jupyter-naas/abi/commit/101085f5dbcd209a7d8614b858f7a75fe9ff23cb))


## v2.40.0 (2026-09-23)

### Bug Fixes

- **api**: Render configured description and branding assets on landing page
  ([`c064c34`](https://github.com/jupyter-naas/abi/commit/c064c3402eb30d0951cf4763b3449aab30650f70))

### Features

- **api**: Configurable landing page theme colours
  ([`94b58f7`](https://github.com/jupyter-naas/abi/commit/94b58f799bf900c4ff35077d0fbaa20b47b0438f))


## v2.39.0 (2026-09-22)

### Features

- **nexus**: Native Sheets editor, formulas, resizing, and SheetsAgent
  ([#1297](https://github.com/jupyter-naas/abi/pull/1297),
  [`135967f`](https://github.com/jupyter-naas/abi/commit/135967f33be441c7afa9f4d82e7f1f40a4c7c465))


## v2.38.0 (2026-09-22)

### Bug Fixes

- **core**: Address document service review feedback
  ([`adc548c`](https://github.com/jupyter-naas/abi/commit/adc548cf122052e64ea79c3427a1e0d450e3093f))

- **core**: Address document store code review findings
  ([`840f142`](https://github.com/jupyter-naas/abi/commit/840f142b6eea3f1eebac5d1a4666e241b4347603))

- **core**: Align document numeric comparisons and bound optional indexes
  ([`92121af`](https://github.com/jupyter-naas/abi/commit/92121af7f013ad15a8b9870dbe20ce3ef1099978))

- **core**: Close 4 remaining document store review findings
  ([`6c5fc28`](https://github.com/jupyter-naas/abi/commit/6c5fc28e32d192403981b84362ac05b7b0a950d4))

- **core**: Harden document query and storage boundaries
  ([`c35bca5`](https://github.com/jupyter-naas/abi/commit/c35bca523909428ef28dfb045b8fbddabdb46e92))

- **core**: Keep expanded JSONB floats portable
  ([`9e3a409`](https://github.com/jupyter-naas/abi/commit/9e3a409e1df327afae62c45a67cbe25b55ad14a5))

- **core**: Surface malformed document SQL as DocumentAdapterError and split adapter factories
  ([`afb901a`](https://github.com/jupyter-naas/abi/commit/afb901a0fe9ef2d6999dcff0c738c0de30229532))

### Features

- **core**: Add portable document store service
  ([`db7df35`](https://github.com/jupyter-naas/abi/commit/db7df354346a5bf1ebeba60ba4f33651cad09c9d))


## v2.37.0 (2026-09-17)

### Features

- **bedrock**: Add GPT-5.6 Sol model support on Amazon Bedrock
  ([`42a9fdf`](https://github.com/jupyter-naas/abi/commit/42a9fdf21c40f8d7090583932a4ef33ffda1a689))

- **nexus-build-app**: Add role-based visibility for office agents
  ([`02276d4`](https://github.com/jupyter-naas/abi/commit/02276d49c4f37924f647eb3ca8101dd2155a2f18))


## v2.36.2 (2026-09-14)

### Bug Fixes

- **core,nexus**: Release sticky office turns that would leave empty bubbles
  ([`333e5d8`](https://github.com/jupyter-naas/abi/commit/333e5d8de15984905c21ad244462acc4485dfad7))


## v2.36.1 (2026-09-14)

### Bug Fixes

- **core**: Preserve IntentAgent subclass on duplicate
  ([`f701a27`](https://github.com/jupyter-naas/abi/commit/f701a27820f2b22985e386cfa2edb224018a73c8))


## v2.36.0 (2026-09-14)

### Features

- **nexus**: Add Documents office product
  ([`f917aa5`](https://github.com/jupyter-naas/abi/commit/f917aa5d475724075c94f87ddf99b90e92a93f4d))


## v2.35.1 (2026-09-11)

### Bug Fixes

- **lint**: Nosec quoted DuckLake identifiers in inlined_row_count
  ([`66c6899`](https://github.com/jupyter-naas/abi/commit/66c6899dfdb5cc10d52c9fb11c004e44d3c9f3a4))


## v2.35.0 (2026-09-10)

### Features

- **core**: Add dataset flushing, compaction, and catalog monitoring
  ([#1263](https://github.com/jupyter-naas/abi/pull/1263),
  [`a4009c7`](https://github.com/jupyter-naas/abi/commit/a4009c76f0cf342d0f17a81dd9273fcf97bb02a3))


## v2.34.1 (2026-09-10)

### Performance Improvements

- **core**: Reuse a shared connection for DuckLake dataset reads
  ([`c9beaea`](https://github.com/jupyter-naas/abi/commit/c9beaeaf49a2dbd10b9d65c7f7cff1ca89cc5337))


## v2.34.0 (2026-09-10)

### Bug Fixes

- Make check errors
  ([`b625142`](https://github.com/jupyter-naas/abi/commit/b625142be94d315fe6afe4cbc5e8180237079a9f))

### Features

- **slides**: Attribute commits to connected user
  ([`85cbd61`](https://github.com/jupyter-naas/abi/commit/85cbd61657cc77d01a074e86ac1fb4f9b419ade3))


## v2.33.0 (2026-09-08)

### Features

- **slides**: Composer, cover gallery, and pane-bound deck threads
  ([`30ffacd`](https://github.com/jupyter-naas/abi/commit/30ffacd04d923167df57ec0a01c204a0af37eab8))


## v2.32.0 (2026-09-07)

### Bug Fixes

- **agent**: Narrow the tool name so mypy can see it is a str
  ([`05285e3`](https://github.com/jupyter-naas/abi/commit/05285e3559fc27e55933387dd1fa07dbadd42fd6))

- **agent**: Preserve structured return-direct tool content
  ([`e8d5aaf`](https://github.com/jupyter-naas/abi/commit/e8d5aafbf23aa92dfa3e83ef4c3e163560a948da))

- **agent**: Surface every return_direct tool output in a turn
  ([`84ff2f7`](https://github.com/jupyter-naas/abi/commit/84ff2f7c9d9db25889d6034509ad111ff743a3b3))

- **slides**: Recognise a French deck request and keep the brief
  ([`5ca9942`](https://github.com/jupyter-naas/abi/commit/5ca994279f2934ccd095d1078b5c34a5365b37b5))

- **source-control**: List what is inside a directory, not the directory
  ([`61bf70c`](https://github.com/jupyter-naas/abi/commit/61bf70c8dc7e4972f820e6460cdd65bb28d73b23))

- **source-control**: Separate revision from path in LocalGitAdapter.list_commits
  ([`97b9fee`](https://github.com/jupyter-naas/abi/commit/97b9fee1ea223e54a51ec1d37343b2fc6fd26747))

### Features

- **nexus**: Research-first Slides agent with a template rail
  ([`dd20189`](https://github.com/jupyter-naas/abi/commit/dd201892839edd95fba6015eb27eb89873684b7f))

- **slides**: Let Abi create a deck from the main chat
  ([`ad90e57`](https://github.com/jupyter-naas/abi/commit/ad90e57f6632e8ec3ba72a03406eb9804bf8f866))

### Testing

- **agent**: Drive the stream loop for a two tool turn
  ([`70aea80`](https://github.com/jupyter-naas/abi/commit/70aea807423b2477fb9ba7917f927bb44abe084f))

- **agent**: Rename context_test to agent_context_test
  ([`931dacd`](https://github.com/jupyter-naas/abi/commit/931dacd2911d3032f670617d52ec5a2be087165a))


## v2.31.2 (2026-09-07)

### Bug Fixes

- **core,abi,marketplace**: Pass json_schema_extra instead of Field(example=)
  ([`ec8f6fd`](https://github.com/jupyter-naas/abi/commit/ec8f6fda79fa3e47cddfff0736f6590068a98fac))


## v2.31.1 (2026-09-07)

### Bug Fixes

- **agent**: Align loguru comment with #1157 to merge cleanly
  ([#1158](https://github.com/jupyter-naas/abi/pull/1158),
  [`9ea2efe`](https://github.com/jupyter-naas/abi/commit/9ea2efe52fab7f245aeb991483adb8c671a757ec))

- **agent**: Survive embedding-provider failures instead of hanging the chat
  ([#1158](https://github.com/jupyter-naas/abi/pull/1158),
  [`9ea2efe`](https://github.com/jupyter-naas/abi/commit/9ea2efe52fab7f245aeb991483adb8c671a757ec))


## v2.31.0 (2026-09-07)

### Code Style

- **object-storage**: Sort the new tests' imports as ruff expects
  ([#1244](https://github.com/jupyter-naas/abi/pull/1244),
  [`f0675f4`](https://github.com/jupyter-naas/abi/commit/f0675f4dfc8a508a9d8ff2f7b851efaa5f8c5a9f))

### Features

- **object-storage**: Add recursive listing to the port and adapters
  ([#1244](https://github.com/jupyter-naas/abi/pull/1244),
  [`f0675f4`](https://github.com/jupyter-naas/abi/commit/f0675f4dfc8a508a9d8ff2f7b851efaa5f8c5a9f))


## v2.30.0 (2026-09-03)

### Bug Fixes

- **dataset**: Address DuckLake review feedback
  ([#1241](https://github.com/jupyter-naas/abi/pull/1241),
  [`427e1ec`](https://github.com/jupyter-naas/abi/commit/427e1ec8f78f7032ac0f0c71d6a1bdc1c86c5c30))

- **dataset**: Isolate storage and supported schemes
  ([#1241](https://github.com/jupyter-naas/abi/pull/1241),
  [`427e1ec`](https://github.com/jupyter-naas/abi/commit/427e1ec8f78f7032ac0f0c71d6a1bdc1c86c5c30))

- **dataset**: Migrate DuckLake catalog on connect
  ([#1241](https://github.com/jupyter-naas/abi/pull/1241),
  [`427e1ec`](https://github.com/jupyter-naas/abi/commit/427e1ec8f78f7032ac0f0c71d6a1bdc1c86c5c30))

- **dataset**: Validate S3 endpoint transport
  ([#1241](https://github.com/jupyter-naas/abi/pull/1241),
  [`427e1ec`](https://github.com/jupyter-naas/abi/commit/427e1ec8f78f7032ac0f0c71d6a1bdc1c86c5c30))

### Documentation

- **dataset**: Document the object store data path, and type the factory
  ([#1241](https://github.com/jupyter-naas/abi/pull/1241),
  [`427e1ec`](https://github.com/jupyter-naas/abi/commit/427e1ec8f78f7032ac0f0c71d6a1bdc1c86c5c30))

### Features

- **dataset**: Adopt DuckLake backend ([#1241](https://github.com/jupyter-naas/abi/pull/1241),
  [`427e1ec`](https://github.com/jupyter-naas/abi/commit/427e1ec8f78f7032ac0f0c71d6a1bdc1c86c5c30))

- **dataset**: Let DuckLake write its data to an object store
  ([#1241](https://github.com/jupyter-naas/abi/pull/1241),
  [`427e1ec`](https://github.com/jupyter-naas/abi/commit/427e1ec8f78f7032ac0f0c71d6a1bdc1c86c5c30))


## v2.29.0 (2026-09-03)

### Features

- **code**: Add local git and sandbox runtime for Slides-parity dev
  ([#1242](https://github.com/jupyter-naas/abi/pull/1242),
  [`c9beaae`](https://github.com/jupyter-naas/abi/commit/c9beaae75563d8ac0e137ec8da81a48d4472bcaa))

- **code**: Local git + sandbox runtime (Slides-parity)
  ([#1242](https://github.com/jupyter-naas/abi/pull/1242),
  [`c9beaae`](https://github.com/jupyter-naas/abi/commit/c9beaae75563d8ac0e137ec8da81a48d4472bcaa))


## v2.28.3 (2026-09-02)

### Bug Fixes

- Update versions and platform markers in uv.lock and fix datetime usage in CacheService_test.py
  ([`5a116a2`](https://github.com/jupyter-naas/abi/commit/5a116a2f1b70fcdb65bd7e3fb15332f393a7aa1c))


## v2.28.2 (2026-09-01)

### Bug Fixes

- **cache**: Handle naive datetime in TTL cache expiry check
  ([`13bceb0`](https://github.com/jupyter-naas/abi/commit/13bceb07c20fdf06742692e0d36b18c9a373509f))


## v2.28.1 (2026-08-28)


## v2.28.0 (2026-08-28)

### Bug Fixes

- **agent**: Coerce empty-string keys from tool call args to avoid Bedrock validation errors
  ([`8cc30a6`](https://github.com/jupyter-naas/abi/commit/8cc30a6de4339706ef5b0e4f7d618c45e5526ea2))

- **triple_store**: Add noqa to exception handling
  ([`d7b7f07`](https://github.com/jupyter-naas/abi/commit/d7b7f07a9f770a22d16da39ee9e53641713426ac))

### Chores

- **deps**: Bump naas-abi and related packages versions
  ([`d7b7f07`](https://github.com/jupyter-naas/abi/commit/d7b7f07a9f770a22d16da39ee9e53641713426ac))

### Features

- Add DatasetService and Nexus Datasets UI ([#1213](https://github.com/jupyter-naas/abi/pull/1213),
  [`ab82d5c`](https://github.com/jupyter-naas/abi/commit/ab82d5c7feff1cb90ef6572f0da226d86bbdd5b8))

- **triple-store**: Add schema graph bootstrap check and insert
  ([`16d9dd9`](https://github.com/jupyter-naas/abi/commit/16d9dd95e8e32d62ae0b26e18e0496ca4e48c4e1))


## v2.27.2 (2026-08-20)

### Bug Fixes

- Ruff errors
  ([`7f992f4`](https://github.com/jupyter-naas/abi/commit/7f992f45eda9d1994840e7975c4010bffdf8f8ed))


## v2.27.1 (2026-08-20)

### Bug Fixes

- Resolve triplestore url in local
  ([`a078140`](https://github.com/jupyter-naas/abi/commit/a07814087ed6ce4415edbf38311076092398d36e))


## v2.27.0 (2026-08-20)

### Bug Fixes

- **api**: Satisfy mypy on process API mounts
  ([#1203](https://github.com/jupyter-naas/abi/pull/1203),
  [`19d538d`](https://github.com/jupyter-naas/abi/commit/19d538d7fec8b24d262c5f90b1416a6963c0a234))

### Features

- **api**: Mount module workflows, pipelines, and Expose tools
  ([#1203](https://github.com/jupyter-naas/abi/pull/1203),
  [`19d538d`](https://github.com/jupyter-naas/abi/commit/19d538d7fec8b24d262c5f90b1416a6963c0a234))


## v2.26.2 (2026-08-18)

### Bug Fixes

- **rabbitmq**: Add thread-safe locking to publish calls
  ([`005efa3`](https://github.com/jupyter-naas/abi/commit/005efa3e0f7659a258c02a441d872923a2499f7c))

- **triple_store**: Clarify and improve distributed write lock
  ([`005efa3`](https://github.com/jupyter-naas/abi/commit/005efa3e0f7659a258c02a441d872923a2499f7c))


## v2.26.1 (2026-08-17)

### Bug Fixes

- Make it possible to comment in yaml config and discard required secrets
  ([`9b38d61`](https://github.com/jupyter-naas/abi/commit/9b38d616e0518db381c97aeea64020b5e27ab79a))


## v2.26.0 (2026-08-17)

### Features

- **event**: Add cursor seeking and setting functionality for event consumers
  ([`37b424d`](https://github.com/jupyter-naas/abi/commit/37b424d69099114e57e3597656756ad0b20a70f6))


## v2.25.0 (2026-08-11)

### Chores

- Remove Zen product coupling from ABI
  ([`09a7d17`](https://github.com/jupyter-naas/abi/commit/09a7d1749feb7b7df1ba764eeb7bd5c088ff60cd))

### Features

- **app-html**: Add ABI API key and JWT auth for /app-html/ assets
  ([`1ec9534`](https://github.com/jupyter-naas/abi/commit/1ec953401d55525a7fa5f88c686beb070da080cf))


## v2.24.1 (2026-08-03)

### Bug Fixes

- **agent**: Stop loguru exc_info kwarg from masking provider errors
  ([#1157](https://github.com/jupyter-naas/abi/pull/1157),
  [`4aa8d05`](https://github.com/jupyter-naas/abi/commit/4aa8d05b49317a04a44cb51b6b07a2bcb772e30b))


## v2.24.0 (2026-08-03)

### Features

- **onboarding**: Default new projects to OpenRouter + Gemma 4
  ([#1156](https://github.com/jupyter-naas/abi/pull/1156),
  [`a89f9d0`](https://github.com/jupyter-naas/abi/commit/a89f9d0dd71b8e351b0a9f943f939ca40f225386))


## v2.23.0 (2026-08-03)

### Bug Fixes

- **cli**: Make generated code pass ruff format, and mypy match the real check
  ([#1154](https://github.com/jupyter-naas/abi/pull/1154),
  [`44dd1ab`](https://github.com/jupyter-naas/abi/commit/44dd1ab29114146d7578c1a77b7a51c492b7dbeb))

### Features

- **cli**: Ship onHumanMessage / onAImessage stubs in the new-agent scaffold
  ([#1154](https://github.com/jupyter-naas/abi/pull/1154),
  [`44dd1ab`](https://github.com/jupyter-naas/abi/commit/44dd1ab29114146d7578c1a77b7a51c492b7dbeb))

- **core**: Add onHumanMessage / onAImessage subclass hooks on Agent
  ([#1154](https://github.com/jupyter-naas/abi/pull/1154),
  [`44dd1ab`](https://github.com/jupyter-naas/abi/commit/44dd1ab29114146d7578c1a77b7a51c492b7dbeb))

- **core**: Agent message hooks + formatter-clean scaffolds
  ([#1154](https://github.com/jupyter-naas/abi/pull/1154),
  [`44dd1ab`](https://github.com/jupyter-naas/abi/commit/44dd1ab29114146d7578c1a77b7a51c492b7dbeb))


## v2.22.0 (2026-08-03)

### Features

- **dev**: Make abi dev up boot observable, and stop dagster duplicating the ontology bootstrap
  ([#1153](https://github.com/jupyter-naas/abi/pull/1153),
  [`89301fc`](https://github.com/jupyter-naas/abi/commit/89301fc2c06f31d0173eb605778196876b374b84))

- **dev**: Run api and dagster at LOG_LEVEL=DEBUG by default
  ([#1153](https://github.com/jupyter-naas/abi/pull/1153),
  [`89301fc`](https://github.com/jupyter-naas/abi/commit/89301fc2c06f31d0173eb605778196876b374b84))

### Performance Improvements

- **bus**: Batch triple-store publishes and stop logging every bus message
  ([#1152](https://github.com/jupyter-naas/abi/pull/1152),
  [`a653810`](https://github.com/jupyter-naas/abi/commit/a65381083176990e2ae9752702b16a6e9c3a58f4))

- **dev**: Let the api own the ontology bootstrap, not dagster too
  ([#1153](https://github.com/jupyter-naas/abi/pull/1153),
  [`89301fc`](https://github.com/jupyter-naas/abi/commit/89301fc2c06f31d0173eb605778196876b374b84))


## v2.21.1 (2026-08-02)

### Bug Fixes

- **dev**: Auto-seed ABI_API_KEY=abi for local abi dev up
  ([#1143](https://github.com/jupyter-naas/abi/pull/1143),
  [`9a26997`](https://github.com/jupyter-naas/abi/commit/9a269975c38e64e4a1403e1bad4d84d9c281ad23))


## v2.21.0 (2026-08-02)

### Features

- **ollama**: Default to Qwen2.5-Coder 3B for chat, keep general Qwen for agents
  ([`c9c22e5`](https://github.com/jupyter-naas/abi/commit/c9c22e5964a0c3bba6d9b9391feae479f11798c0))

- **onboarding**: Local-first defaults via new ollama marketplace module
  ([`a158893`](https://github.com/jupyter-naas/abi/commit/a15889302173e17888c169883d327cb80869e502))

### Refactoring

- **ollama**: Use Qwen2.5 3B as the default local model, drop Phi-3.5
  ([`3bfd7d9`](https://github.com/jupyter-naas/abi/commit/3bfd7d9de06c23292e20e6386d374123f438fb49))


## v2.20.0 (2026-08-01)

### Bug Fixes

- **ci**: Clear Ruff failures blocking check-core
  ([`87f8f65`](https://github.com/jupyter-naas/abi/commit/87f8f65b89e9bfda76b751aac8eaeafe7db73b06))

- **ci**: Satisfy mypy for start params and upsert_file stub
  ([`a31f6c1`](https://github.com/jupyter-naas/abi/commit/a31f6c18a34772eec404b56162ff837c87283f91))

- **core**: Accept SequencingSession in ForgejoAdapter test helper
  ([`69145c1`](https://github.com/jupyter-naas/abi/commit/69145c1839c20ed39ada0aa9c55ca70316b3b6cb))

- **slides**: Adopt existing Coder workspace on name conflict
  ([`043287e`](https://github.com/jupyter-naas/abi/commit/043287eda9dda7c96d074614fee5ecb9b8ac8293))

- **slides**: Retry Forgejo Contents upsert on PushRejected ref races
  ([`c877d88`](https://github.com/jupyter-naas/abi/commit/c877d8807976818e467e12bf535b5438969a7078))

### Features

- **nexus**: Add Slides MVP with Forgejo storage and Monaco editor
  ([`2ff611a`](https://github.com/jupyter-naas/abi/commit/2ff611ab7e8b0af5a7249d7e5c5a6ab77522162a))

- **nexus**: Footer Code workspace opens Coder; show Saved/Unsaved
  ([`2105309`](https://github.com/jupyter-naas/abi/commit/2105309806025447f9c32ff4645c32994ac4fe7d))

- **slides**: Bind Abi pane to open deck via Coder sidecar
  ([`b9436aa`](https://github.com/jupyter-naas/abi/commit/b9436aae97129c19718f8ca8ca052232fddc53c2))


## v2.19.5 (2026-07-29)

### Bug Fixes

- **onto2py**: Surface ruff failures and re-lint pre-existing class files
  ([`7d1c332`](https://github.com/jupyter-naas/abi/commit/7d1c332dd8c4f2fba1a736985a90b7136df68cf3))


## v2.19.4 (2026-07-24)

### Bug Fixes

- Make check errors
  ([`326fc5d`](https://github.com/jupyter-naas/abi/commit/326fc5d237a988a6ec37b9cdf39acb9d7d19024b))

- Ruff & mypy errors make check-core
  ([`82b73cb`](https://github.com/jupyter-naas/abi/commit/82b73cb922de295677bb177b6647a6487dc12d29))


## v2.19.3 (2026-07-23)

### Bug Fixes

- **agent**: Coerce non-object tool call args to {} before Bedrock Converse re-sends history
  ([`7ed8b69`](https://github.com/jupyter-naas/abi/commit/7ed8b693797555827aa7a75e919b32840c137a37))

- **agent**: Coerce tool input keys to JSON objects
  ([`7bc28d7`](https://github.com/jupyter-naas/abi/commit/7bc28d7edf601eb32d21cadfe4dad94d206729cd))

- **agent**: Improve tool argument coercion and normalize AI message tool inputs
  ([`0e37795`](https://github.com/jupyter-naas/abi/commit/0e3779541242395e8763c018fd6a06ea561d842c))

- **agent**: Update versions and fix type casting in Agent.py
  ([`1c913b1`](https://github.com/jupyter-naas/abi/commit/1c913b1cd6813b074bee2ab96a221678fbe4d452))


## Unreleased

### Bug Fixes

- **agent**: Coerce non-object tool call args to `{}` before Bedrock Converse
  re-sends history (fixes ValidationException on `toolUse.input` for models
  like `gpt-oss-120b` that emit `[]`/`""`/`{"": {}}` for zero-arg tools)


## v2.19.2 (2026-07-21)

### Bug Fixes

- **agent**: Handle tool call errors and improve model response interpretation
  ([`a2180c1`](https://github.com/jupyter-naas/abi/commit/a2180c102cc1668de84597dfad09dee73ad8e5bd))


## v2.19.1 (2026-07-21)

### Bug Fixes

- **agent**: Update call_model return type to include 'current_active_agent'
  ([`b56e4f9`](https://github.com/jupyter-naas/abi/commit/b56e4f9ad73c021cfe4344edbd1229fb0eaa82d4))


## v2.19.0 (2026-07-20)

### Features

- **agent**: Add opt-in sequential supervisor mode
  ([#1068](https://github.com/jupyter-naas/abi/pull/1068),
  [`929ba9a`](https://github.com/jupyter-naas/abi/commit/929ba9aeed7cbd3d7fb84b380f776ca41a8c233c))

### Refactoring

- **module**: Add include_models filter to selectively load models
  ([`9307856`](https://github.com/jupyter-naas/abi/commit/93078569d7c6e67718225e942a7a329edaab236e))


## v2.18.2 (2026-07-08)

### Bug Fixes

- **agent**: Strip orphan tool_use blocks in extended-thinking content
  ([`1a17024`](https://github.com/jupyter-naas/abi/commit/1a17024c14e2bbf9e0af7ca7e9192d6c6135dcf7))

### Refactoring

- Add support for resolved effective model IDs in agents
  ([`4d90115`](https://github.com/jupyter-naas/abi/commit/4d901152c84ba533f7eb4d857c3ea154105eeb3a))


## v2.18.1 (2026-07-07)

### Bug Fixes

- **triple-store**: Harden Fuseki/TDB2 against boot-time 500s
  ([#1057](https://github.com/jupyter-naas/abi/pull/1057),
  [`97c4371`](https://github.com/jupyter-naas/abi/commit/97c437193d01aaf0eb48d7d6a25804a7e384ef89))

- **triple-store**: Lower Fuseki healthcheck start_period to 20s
  ([#1057](https://github.com/jupyter-naas/abi/pull/1057),
  [`97c4371`](https://github.com/jupyter-naas/abi/commit/97c437193d01aaf0eb48d7d6a25804a7e384ef89))


## v2.18.0 (2026-07-07)

### Bug Fixes

- **coder**: Activate dormant users + strip internal app-proxy port
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coder**: Native-arch workspace agent + gate readiness on app health
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coder**: Raise admin token max lifetime so the Nexus admin token doesn't expire weekly
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coder**: Sanitize Coder username + map invalid/missing workspace id to not-found
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coder-adapter**: Unique per-mint token name so get_access is repeatable
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coder-template**: Clear /tmp/template before push so it can't ship stale content
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coder-template**: Ensure $HOME/project exists for code-server
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-env**: Disable built-in Chat; drop unworkable state.vscdb layout seed
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-env**: Hide deleting workspaces from the list
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-env**: Move VS Code's built-in Chat off the right bar so Continue shows
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-env**: Pin Continue to 1.3.40 so injected agents show
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-env**: Reliable workspace delete (keep shared image; recover stuck)
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-env**: Show Continue chat on the right by default in new workspaces
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **deploy**: Dagster also waits on coding-init
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **engine**: Wire coding_environment + source_control into engine.services
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **nexus/code**: Complete the empty-repo push instructions (commit + auth)
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **nexus/code**: Grant push access when generating a token (fixes 'repo not found')
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **openai-shim**: Carry chat id in the reply instead of hashing the first message
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **openai-shim**: Stable per-conversation thread id so chat has memory
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **platform**: Gate root (unscoped) datastore access to superadmins
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **source-control**: Populate PR diff patches from the raw .diff endpoint
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **source-control,nexus**: Address adversarial-review findings
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

### Chores

- **coder-prototype**: Don't ship a default admin password
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **stack**: Disable headscale (unused, crash-looping)
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

### Features

- In-app coding workspaces (Nexus IDE) — Phases 1–4
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **agent-core**: Only expose workspace tools when a workspace is bound
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **agents**: Add PlatformServicesAgent with access to platform data services
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **code-review**: Actions tab — CI workflow runs in the repo view
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **code-review**: GitHub-style file tree + full-width diffs in PR Files tab
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **code-review**: GitHub-style per-project pull-request UI
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coder-template**: Continue + branch-per-workspace in the workspace template (Phase 2)
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-env**: Auto-clone the monorepo on a chosen branch
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-env**: Auto-wire the workspace exec sidecar at provision time
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-env**: Clear clone credentials via a Clone dropdown
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-env**: Clone box copies a ready-to-paste git clone command
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-env**: Commits view, latest-commit bar, line numbers, slimmer tab headers
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-env**: Continue lists every registered agent, built at provision time
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-env**: In-workspace dev-server preview + Continue as the only AI chat
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-env**: List a user's coding workspaces in Nexus
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-env**: Make workspace tools generic + confirm tool-only turns
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-env**: Option B agent->workspace bridge (write_file slice)
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-env**: Phase 2 — run_terminal tool + auto-show Continue
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-env**: PR review UI — file diffs + publish reviews
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-env**: Scope the workspaces list per repo
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-env**: Stream provisioning + startup logs while a workspace prepares
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-env**: Suggest a random workspace name instead of always 'dev'
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-env**: Wire in-IDE agents — inject token + API base for Continue
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-environment**: Add coding environment core service + in-app IDE RFC
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **coding-environment**: Per-user environments API + Coder deployment (Phase 1)
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **core/source-control**: Add source_control hexagonal service (Phase 3)
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **deploy**: Add `abi deploy local --coding` for the coding-workspaces stack
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **deploy**: Auto-mint coding tokens via a coding-init one-shot
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **new**: Default embedding model to text-embedding-3-large (chatgpt module)
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **new**: Default the model registry to Opus 4.8 via OpenRouter
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **new**: Enable password login by default (no SMTP needed on first run)
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **new**: Enable the 'code' feature flag for workspace admins with --with-coding
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **new**: Thread --with-coding through `abi new project`
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **nexus**: Gate the coding workspaces behind a 'code' feature flag (off by default)
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **nexus/code**: GitHub-style repository UI (index, repo page, file browser)
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **nexus/code**: Multi-repository support + left-panel navigation
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **nexus/code**: Push panel — self-signed TLS skip + copyable tokenized remote
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **nexus/code**: Repo onboarding — empty repo + push instructions + team default
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **nexus/code**: Restore the shared top bar (API status, etc.) in Code
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **nexus/code**: Unify IDE + Review into one Code sub-app with branch management
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **nexus/code-review**: In-app review API + Forgejo deployment (Phase 3)
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **nexus/ide**: Coding workspace IDE page + sidebar nav (Phase 1 frontend)
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **nexus/openai-gateway**: OpenAI-compatible shim over abi agents (Phase 2)
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **nexus/review**: In-app code review UI page + nav (Phase 3 frontend)
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **nexus/verticals**: Vertical framework scaffold (Phase 4)
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **openai-shim**: Stream tool calls + results to the client
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **platform**: Add --root (whole-datastore) mode to storage API + CLI
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **platform**: Add the thin abi-platform workspace CLI
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **platform**: Serve + install the abi-platform CLI in workspaces
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **platform**: Streaming object-storage upload (put_object_stream)
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **platform**: Workspace-facing object-storage read API
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))

- **source-control**: Repo browsing API (contents, file, commits, metadata)
  ([#1039](https://github.com/jupyter-naas/abi/pull/1039),
  [`ed38d06`](https://github.com/jupyter-naas/abi/commit/ed38d063dcffb1eb4ccc5c64a65e3cebfb33c09c))


## v2.17.0 (2026-07-07)

### Features

- **anthropic**: Add new ClaudeSonnet5 and ClaudeOpus48 models
  ([`f270908`](https://github.com/jupyter-naas/abi/commit/f270908d9b6f7a56608263ed2f74de210a71d86f))


## v2.16.1 (2026-07-06)

### Bug Fixes

- **storage-utils**: Raise exceptions instead of returning file info on error
  ([`c56058a`](https://github.com/jupyter-naas/abi/commit/c56058a91e8f6708e2a8e8f0672829f77960f187))


## v2.16.0 (2026-07-02)

### Features

- **object-storage-r2**: Add Cloudflare R2 adapter for object storage
  ([`9d684ee`](https://github.com/jupyter-naas/abi/commit/9d684eeb69957eb0a2cbc5cab7d2cc33a8a7f45d))


## v2.15.0 (2026-07-02)

### Features

- **email**: Add support for cc_emails in email service and adapters
  ([`53096a8`](https://github.com/jupyter-naas/abi/commit/53096a8f9f1920ccf4afc9cce17deff30644da2d))

### Testing

- **engine**: Add cc_emails parameter to _DummyEmailAdapter.send_email
  ([`85ff225`](https://github.com/jupyter-naas/abi/commit/85ff22530c8882249468f32a63df3652d5f8d671))


## v2.14.0 (2026-07-02)

### Features

- **openrouter**: Expose OpenAI text-embedding-3-small and ada-002
  ([#1053](https://github.com/jupyter-naas/abi/pull/1053),
  [`5613ab6`](https://github.com/jupyter-naas/abi/commit/5613ab67fb99c5f3aaa852e1b8974b6c7976e9f0))


## v2.13.0 (2026-07-01)

### Features

- Capture Fuseki error bodies into events + server-side filtering for the admin event viewer
  ([#1050](https://github.com/jupyter-naas/abi/pull/1050),
  [`6f56260`](https://github.com/jupyter-naas/abi/commit/6f56260fd4577251d6edd96eabee115676cdaf48))

- **nexus**: Server-side filtering, search and paging for the admin event viewer
  ([#1050](https://github.com/jupyter-naas/abi/pull/1050),
  [`6f56260`](https://github.com/jupyter-naas/abi/commit/6f56260fd4577251d6edd96eabee115676cdaf48))

- **triple-store**: Capture Fuseki error body into TripleStoreError events
  ([#1050](https://github.com/jupyter-naas/abi/pull/1050),
  [`6f56260`](https://github.com/jupyter-naas/abi/commit/6f56260fd4577251d6edd96eabee115676cdaf48))


## v2.12.0 (2026-06-30)


## v2.11.0 (2026-06-30)

### Bug Fixes

- **event**: Harden consumer-path filtering (review follow-up)
  ([#1048](https://github.com/jupyter-naas/abi/pull/1048),
  [`5de3f81`](https://github.com/jupyter-naas/abi/commit/5de3f81d88ceb4784a8dc8e64e402d34350f2f6b))

### Features

- **event**: Add filtering support to event queries for consumers
  ([#1048](https://github.com/jupyter-naas/abi/pull/1048),
  [`5de3f81`](https://github.com/jupyter-naas/abi/commit/5de3f81d88ceb4784a8dc8e64e402d34350f2f6b))

- **event**: Add JSON filter support for event queries and cursor advance
  ([#1048](https://github.com/jupyter-naas/abi/pull/1048),
  [`5de3f81`](https://github.com/jupyter-naas/abi/commit/5de3f81d88ceb4784a8dc8e64e402d34350f2f6b))


## v2.10.0 (2026-06-30)

### Features

- **engine_configuration**: Support Jinja includes and CSV in config templates
  ([#1046](https://github.com/jupyter-naas/abi/pull/1046),
  [`f058fcf`](https://github.com/jupyter-naas/abi/commit/f058fcf53124086ccddadd08596775023dd18c46))


## v2.9.2 (2026-06-29)

### Bug Fixes

- **ontology**: Resolve local-external name collisions and add Nexus Agent class
  ([`ae20d94`](https://github.com/jupyter-naas/abi/commit/ae20d9410e72b269dedd6ce60cb11fa51adb95f8))


## v2.9.1 (2026-06-29)

### Bug Fixes

- **email**: Simplify attachment inline and cid handling
  ([`17bc48d`](https://github.com/jupyter-naas/abi/commit/17bc48dd744de843b35ee57facf43241c2b55f64))


## v2.9.0 (2026-06-29)

### Features

- **email**: Support inline attachments in email service and Microsoft Outlook adapter
  ([`743abe3`](https://github.com/jupyter-naas/abi/commit/743abe3db2f8a5d6d426d5dae5606d0518514314))


## v2.8.0 (2026-06-28)


## v2.7.1 (2026-06-26)

### Bug Fixes

- **onto2py**: Skip imports without generated python module
  ([`7dc5474`](https://github.com/jupyter-naas/abi/commit/7dc5474951b2dc78d2c55dd110ee2bf413dd58a9))

- **ontology**: Enhance superclass and property equivalence handling
  ([`d91b644`](https://github.com/jupyter-naas/abi/commit/d91b64470f8a4ef6a06b8e350c137e2a06338808))


## v2.7.0 (2026-06-23)

### Bug Fixes

- **engine**: Allow multiple email receivers in dummy email adapter
  ([#1036](https://github.com/jupyter-naas/abi/pull/1036),
  [`f877a55`](https://github.com/jupyter-naas/abi/commit/f877a55fde1b2c76be0fccf246a40b1c290e63ba))

### Features

- **email**: Support multiple recipients in email sending
  ([#1036](https://github.com/jupyter-naas/abi/pull/1036),
  [`f877a55`](https://github.com/jupyter-naas/abi/commit/f877a55fde1b2c76be0fccf246a40b1c290e63ba))

- **email-service**: Support multiple recipients in email sending
  ([#1036](https://github.com/jupyter-naas/abi/pull/1036),
  [`f877a55`](https://github.com/jupyter-naas/abi/commit/f877a55fde1b2c76be0fccf246a40b1c290e63ba))


## v2.6.0 (2026-06-23)

### Features

- **x**: Update recent tweets workflow and tests
  ([`58434a2`](https://github.com/jupyter-naas/abi/commit/58434a2c88368d2832b3ddc3150652d2e4b06fe9))


## v2.5.0 (2026-06-22)

### Features

- **email**: Add SendGrid email adapter
  ([`89aa5f3`](https://github.com/jupyter-naas/abi/commit/89aa5f329a7fe9c2d86c51f9c0c03e67d56c6e1a))

- **email**: Add support for email attachments
  ([`9de508e`](https://github.com/jupyter-naas/abi/commit/9de508e9519c8f918cf2d398645fe7865b30e26b))


## v2.4.0 (2026-06-17)

### Bug Fixes

- **nexus/api**: Sort imports in graph query service (ruff I001)
  ([#1025](https://github.com/jupyter-naas/abi/pull/1025),
  [`42f3f51`](https://github.com/jupyter-naas/abi/commit/42f3f515f22b9589b3a1c5d931890d26113e5f9e))

- **nexus/composer**: Restore folder hierarchy in the left-menu views submenu
  ([#1025](https://github.com/jupyter-naas/abi/pull/1025),
  [`42f3f51`](https://github.com/jupyter-naas/abi/commit/42f3f515f22b9589b3a1c5d931890d26113e5f9e))

### Code Style

- **nexus/composer**: Use workspace accent for column drop indicator + active filter
  ([#1025](https://github.com/jupyter-naas/abi/pull/1025),
  [`42f3f51`](https://github.com/jupyter-naas/abi/commit/42f3f515f22b9589b3a1c5d931890d26113e5f9e))

### Features

- **nexus**: Backend-driven Explore for the knowledge graph
  ([#1025](https://github.com/jupyter-naas/abi/pull/1025),
  [`42f3f51`](https://github.com/jupyter-naas/abi/commit/42f3f515f22b9589b3a1c5d931890d26113e5f9e))

- **nexus**: KG menu order + 'Views' label + composer reset clears active view
  ([#1025](https://github.com/jupyter-naas/abi/pull/1025),
  [`42f3f51`](https://github.com/jupyter-naas/abi/commit/42f3f515f22b9589b3a1c5d931890d26113e5f9e))

- **nexus**: Remove the top section-nav bar (app tabs + Import/Export buttons)
  ([#1025](https://github.com/jupyter-naas/abi/pull/1025),
  [`42f3f51`](https://github.com/jupyter-naas/abi/commit/42f3f515f22b9589b3a1c5d931890d26113e5f9e))

- **nexus**: Rework KG nav — app-link sidebar, global WIP banner, composer search + multi-graph
  ([#1025](https://github.com/jupyter-naas/abi/pull/1025),
  [`42f3f51`](https://github.com/jupyter-naas/abi/commit/42f3f515f22b9589b3a1c5d931890d26113e5f9e))

- **nexus/composer**: Double-click outside the inspect drawer closes it
  ([#1025](https://github.com/jupyter-naas/abi/pull/1025),
  [`42f3f51`](https://github.com/jupyter-naas/abi/commit/42f3f515f22b9589b3a1c5d931890d26113e5f9e))

- **nexus/composer**: Escape closes the inspect drawer
  ([#1025](https://github.com/jupyter-naas/abi/pull/1025),
  [`42f3f51`](https://github.com/jupyter-naas/abi/commit/42f3f515f22b9589b3a1c5d931890d26113e5f9e))

- **nexus/composer**: Inspect an individual from the results table (embedded drawer)
  ([#1025](https://github.com/jupyter-naas/abi/pull/1025),
  [`42f3f51`](https://github.com/jupyter-naas/abi/commit/42f3f515f22b9589b3a1c5d931890d26113e5f9e))

- **nexus/composer**: Inspect drawer pushes the table, is resizable, has a breadcrumb
  ([#1025](https://github.com/jupyter-naas/abi/pull/1025),
  [`42f3f51`](https://github.com/jupyter-naas/abi/commit/42f3f515f22b9589b3a1c5d931890d26113e5f9e))

- **nexus/composer**: Keyboard navigation in the search results
  ([#1025](https://github.com/jupyter-naas/abi/pull/1025),
  [`42f3f51`](https://github.com/jupyter-naas/abi/commit/42f3f515f22b9589b3a1c5d931890d26113e5f9e))

- **nexus/composer**: Move saved views into composer, surface active view + update-in-place
  ([#1025](https://github.com/jupyter-naas/abi/pull/1025),
  [`42f3f51`](https://github.com/jupyter-naas/abi/commit/42f3f515f22b9589b3a1c5d931890d26113e5f9e))

- **nexus/composer**: Multiple conditions per column (AND/OR)
  ([#1025](https://github.com/jupyter-naas/abi/pull/1025),
  [`42f3f51`](https://github.com/jupyter-naas/abi/commit/42f3f515f22b9589b3a1c5d931890d26113e5f9e))

- **nexus/composer**: Nicer table header + drag-to-reorder columns
  ([#1025](https://github.com/jupyter-naas/abi/pull/1025),
  [`42f3f51`](https://github.com/jupyter-naas/abi/commit/42f3f515f22b9589b3a1c5d931890d26113e5f9e))

- **nexus/composer**: Search over all string data props; A–Z class dropdown; Esc closes search
  ([#1025](https://github.com/jupyter-naas/abi/pull/1025),
  [`42f3f51`](https://github.com/jupyter-naas/abi/commit/42f3f515f22b9589b3a1c5d931890d26113e5f9e))

- **nexus/composer**: Wider default inspect drawer + double-click row to inspect
  ([#1025](https://github.com/jupyter-naas/abi/pull/1025),
  [`42f3f51`](https://github.com/jupyter-naas/abi/commit/42f3f515f22b9589b3a1c5d931890d26113e5f9e))

- **nexus/graph**: Add "Composer" nav tab to open the new Explore
  ([#1025](https://github.com/jupyter-naas/abi/pull/1025),
  [`42f3f51`](https://github.com/jupyter-naas/abi/commit/42f3f515f22b9589b3a1c5d931890d26113e5f9e))

- **nexus/graph**: Backend-driven Explore — query spec, compiler & drill UI
  ([#1025](https://github.com/jupyter-naas/abi/pull/1025),
  [`42f3f51`](https://github.com/jupyter-naas/abi/commit/42f3f515f22b9589b3a1c5d931890d26113e5f9e))

- **nexus/graph**: Discover incoming relations (grain as object)
  ([#1025](https://github.com/jupyter-naas/abi/pull/1025),
  [`42f3f51`](https://github.com/jupyter-naas/abi/commit/42f3f515f22b9589b3a1c5d931890d26113e5f9e))


## v2.3.0 (2026-06-16)

### Features

- **ai/openrouter**: Add new Mistral, Anthropic, OpenAI, Nvidia models and OpenRouter workflows
  ([`f20e3cf`](https://github.com/jupyter-naas/abi/commit/f20e3cf686a53466924bf955bbb4305d26024342))

- **module**: Add metadata fields to BaseModule
  ([`ea43e83`](https://github.com/jupyter-naas/abi/commit/ea43e83245cc8fec8a18f46320631c346ff02e74))

- **module-model-loader**: Recursively load and register ModelDefinition subclasses
  ([`729296d`](https://github.com/jupyter-naas/abi/commit/729296dd5a0b673ac028da663d4e3ee15e11d81d))


## v2.2.1 (2026-06-15)

### Bug Fixes

- Bedrock reasoning handling in agents
  ([`b77fda1`](https://github.com/jupyter-naas/abi/commit/b77fda1ea745ee63089e43945ddb1a8b9306d8c0))


## v2.2.0 (2026-06-08)

### Features

- **openrouter**: Introduce naas_abi_marketplace.ai.openrouter module with multi-provider model
  definitions
  ([`538bb6b`](https://github.com/jupyter-naas/abi/commit/538bb6b38e4d276594a24cbc6ecb276d0fcb7f30))


## v2.1.0 (2026-06-05)


## v2.0.0 (2026-06-04)

### Bug Fixes

- **test**: Refine _assert_routed_to function in XAgent_test.py
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

- **x**: Cd to project root from generate_tweet_dump.sh before delegating
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

- **x**: Update X application module and pipelines
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

### Chores

- Update lockfile ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

### Features

- **object_storage**: Add streaming get_object_stream to the port
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

- **twitter**: Add ontology and action classes for X (Twitter) entities
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

- **twitter-module**: Add read-only X (Twitter) v2 API integration with LangChain agent
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

- **twitter-module**: Add X (Twitter) API integration module, agent, and tests
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

- **utils**: Enhance ontology discovery and import resolution
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

- **x**: Add initial X orchestration and workflow implementations
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

- **x**: Add per-filter Dagster ingestion + ingested-tweets agent tools
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

- **x**: Add SPARQL query capabilities and tests for X agent
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

- **x**: Add XSearchRecentTweetsPipeline and tests
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

- **x**: Bash wrapper around generate_tweet_dump
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

- **x**: CLI to generate a tweet dump file from the search endpoint
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

- **x**: Event-driven auto-discovery of tweet dump files
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

- **x**: Integrate XIntegration.search_recent_tweets and enhance XSearchRecentTweetsPipeline
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

- **x**: Rename agent to "X", add logo, fix ingested-tweets drill-in
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

- **x**: Stream large tweet-dump files from object storage into the graph
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

- **x**: Tool to generate a tweet dump file from a search query
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

- **x**: Unwrap X v2 search_recent_tweets envelopes during file ingestion
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

- **x_search_recent_tweets**: Enhance recent tweets search with extended parameters
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

### Refactoring

- **x**: Leverage `abi run script` in generate_tweet_dump
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))

- **x**: Move generate_tweet_dump CLI under the X module
  ([#1004](https://github.com/jupyter-naas/abi/pull/1004),
  [`bf8e9b7`](https://github.com/jupyter-naas/abi/commit/bf8e9b71d5834c24f9d2658bd5c29e80399a273b))


## v1.53.1 (2026-06-03)


## v1.53.0 (2026-06-03)

### Documentation

- **agents**: Scaffold AGENTS.md across services, marketplace, and generated projects
  ([`ae73bc5`](https://github.com/jupyter-naas/abi/commit/ae73bc57c6299d8d828be6a77990c658176ba07d))

### Features

- **engine**: Auto-load model-providing modules so registry defaults resolve
  ([#1008](https://github.com/jupyter-naas/abi/pull/1008),
  [`213662a`](https://github.com/jupyter-naas/abi/commit/213662a060f9aa71cbf109c61cd32a2a00c7dff3))

### Refactoring

- **engine**: Simplify model-provider detection to presence of models/ + .py
  ([#1008](https://github.com/jupyter-naas/abi/pull/1008),
  [`213662a`](https://github.com/jupyter-naas/abi/commit/213662a060f9aa71cbf109c61cd32a2a00c7dff3))


## v1.52.2 (2026-06-02)

### Bug Fixes

- **model_registry**: Exempt ModelRegistryService from dependency checks and improve error messages
  ([#1006](https://github.com/jupyter-naas/abi/pull/1006),
  [`73d33a5`](https://github.com/jupyter-naas/abi/commit/73d33a5f21a4764d1daf975836e5b25e7e689e7f))

- **model_registry**: Fence get_default_model_registry until after Engine.load
  ([#1006](https://github.com/jupyter-naas/abi/pull/1006),
  [`73d33a5`](https://github.com/jupyter-naas/abi/commit/73d33a5f21a4764d1daf975836e5b25e7e689e7f))


## v1.52.1 (2026-06-01)

### Bug Fixes

- Remove unused agent functions from default_tools.py
  ([`2ac4f24`](https://github.com/jupyter-naas/abi/commit/2ac4f24c3921d3e151ed346b80b1321e1deeb2af))

### Documentation

- **model-registry**: Add service README
  ([`8fd4638`](https://github.com/jupyter-naas/abi/commit/8fd46382a11d5131b420ec4ae08908e23f317908))


## v1.52.0 (2026-05-29)

### Bug Fixes

- **abi**: Preserve template supervisor when duplicating in-process agent
  ([`a9bcad3`](https://github.com/jupyter-naas/abi/commit/a9bcad38c1641358ad9be7d1fc713b038743f2dd))

- **agent**: Strip inbound handoff artifacts from messages
  ([`b7c4187`](https://github.com/jupyter-naas/abi/commit/b7c41870d524b0a5966154a2b39d6bf0dd60b2c7))

### Features

- **agent**: Persist routing state across HTTP turns for agent delegation
  ([`f85cb62`](https://github.com/jupyter-naas/abi/commit/f85cb6256fdc4b88910093d7b9ba78458dc01ae3))


## v1.51.0 (2026-05-29)

### Features

- **models**: Add QWEN_3_6 to CanonicalModelId enum
  ([`60078f7`](https://github.com/jupyter-naas/abi/commit/60078f724c50162243e866661a4e0efb3e3b9091))


## v1.50.1 (2026-05-28)

### Bug Fixes

- **core**: Handle disabled soft deps and bedrock content
  ([`7ed3777`](https://github.com/jupyter-naas/abi/commit/7ed3777046e40b3636546f49f99c3acd75dd416f))


## v1.50.0 (2026-05-28)

### Features

- **core**: Add ModelRegistry and migrate AbiAgent + claude/chatgpt/bedrock to use it
  ([`7e8cf70`](https://github.com/jupyter-naas/abi/commit/7e8cf7066bc00b6c3390494fcb1fe67e92040f50))

- **core**: Full ModelRegistry adoption — context singleton, auto-discovery, no env-var bridges
  ([`b583ca2`](https://github.com/jupyter-naas/abi/commit/b583ca2506b0bcb033144e03f5bd59fe5431f273))

### Refactoring

- **core**: Drop default_provider, allow multi-register, add ModuleModelLoader + ModelDefinition
  ([`5b92b37`](https://github.com/jupyter-naas/abi/commit/5b92b37c179a5ede7255073ca2b2f57d4edb6b2a))


## v1.49.0 (2026-05-27)

### Features

- **agent**: Emit chat events to EventService + identity ContextVars
  ([`4e9bfae`](https://github.com/jupyter-naas/abi/commit/4e9bfae4bdac73f390031323faf8544a21923c34))

- **core**: Publish typed events from cache, bus, email, keyvalue, secret, triple_store,
  vector_store
  ([`ed97217`](https://github.com/jupyter-naas/abi/commit/ed972173c198f2d05b5a327231ed66045de7dc55))


## v1.48.0 (2026-05-27)

### Features

- **onto2py**: Resolve cross-package owl:imports via locator annotations
  ([`ee86802`](https://github.com/jupyter-naas/abi/commit/ee868028cc52f9edd3271f16550ba1f495cc8fe7))


## v1.47.0 (2026-05-26)

### Documentation

- **event**: Add README covering event creation, publish/subscribe, query, and filter DSL
  ([`64ad241`](https://github.com/jupyter-naas/abi/commit/64ad241d40b77114c7e70eefe52387ec30afe616))


## v1.46.0 (2026-05-26)

### Features

- **object-storage**: Emit ObjectPut/ObjectDeleted events via onto2py
  ([`08d999a`](https://github.com/jupyter-naas/abi/commit/08d999a18812bbeacfc6d6b47d0bfb88ac4826cf))

### Refactoring

- **bus**: Split into publish/subscribe + enqueue/dequeue
  ([`0ff1a66`](https://github.com/jupyter-naas/abi/commit/0ff1a66c67707a80f9181c831d849acc9c984dff))


## v1.45.0 (2026-05-26)

### Bug Fixes

- **core/event**: Satisfy ruff and mypy after benchmark addition
  ([`27aba61`](https://github.com/jupyter-naas/abi/commit/27aba61d114cb64c3f9a9467b785a40b2ca915fc))

- **email**: Satisfy mypy in SESAdapter_test.py + clean stash-leftover uv.lock conflict
  ([`f8dd1a7`](https://github.com/jupyter-naas/abi/commit/f8dd1a7a2ed663dbf3d724b01198c057b3bbeb57))

### Documentation

- **event**: Move benchmark results into the service folder
  ([`dfd7ebb`](https://github.com/jupyter-naas/abi/commit/dfd7ebba7e847d3ca35b2d9ce5c47d4aadad5520))

### Features

- **core**: Add EventService for durable, queryable events
  ([`4b9d1e9`](https://github.com/jupyter-naas/abi/commit/4b9d1e9a06ac13c7c0a6d0c7e12914a81e6a0c7e))

- **core/event**: Add limit parameter to streaming iterators
  ([`7e31828`](https://github.com/jupyter-naas/abi/commit/7e31828f8161fe58e54360db5dd1d980bed4b1c9))

- **core/event**: Add streaming iterators and seq-based pagination
  ([`eeadf9f`](https://github.com/jupyter-naas/abi/commit/eeadf9f854fa8f86937cdae2e7f97fb5cba843a4))

- **core/event**: Auto-populate created_at and surface storage metadata
  ([`76630e2`](https://github.com/jupyter-naas/abi/commit/76630e2423cb6d53c7f1b7357e453e35eedfa643))

- **core/event**: Wire EventService into EngineConfiguration
  ([`62db0d6`](https://github.com/jupyter-naas/abi/commit/62db0d6a3e07e8f0081456bc09cc42de2fcd64cf))

### Performance Improvements

- **core/event**: Add throughput benchmark and findings doc
  ([`ec8f10a`](https://github.com/jupyter-naas/abi/commit/ec8f10ae713d69952bb5a1bb4a82b0bda5c4d088))

- **core/event**: Switch storage codec to JSON, add filter= API
  ([`149b550`](https://github.com/jupyter-naas/abi/commit/149b55033c3ef66cad7a100276105f2489d11b79))

### Refactoring

- **core/event**: Move ontology under services/event/ontologies/ per convention
  ([`43faa34`](https://github.com/jupyter-naas/abi/commit/43faa34a03c8b1173739d5521b309b17c7085e68))


## v1.44.0 (2026-05-26)

### Features

- **email**: Add AWS SES secondary adapter
  ([`0bf4302`](https://github.com/jupyter-naas/abi/commit/0bf43023d352bd1e40a04d8ff4f3b3fd250f22fa))

### Refactoring

- **email**: Make SESAdapter iso with SMTP/Filesystem adapters
  ([`5359b64`](https://github.com/jupyter-naas/abi/commit/5359b64f9a4b9f27e6e6195f60856e3649492d04))


## v1.43.0 (2026-05-19)

### Bug Fixes

- **activity_log**: Expose service via EngineProxy
  ([`82bd72a`](https://github.com/jupyter-naas/abi/commit/82bd72ad150311598469aebccc513584661bc21b))

### Chores

- **api**: Add early boot timestamps to api module
  ([`4c57250`](https://github.com/jupyter-naas/abi/commit/4c57250d6254afc4eeee4134c450dcf0792fbcb8))

### Features

- **activity_log**: Per-actor SQLite activity ledger + Nexus HTTP middleware
  ([`fd7c558`](https://github.com/jupyter-naas/abi/commit/fd7c5585e8936967c66cdafc593ab4a036aac239))


## v1.42.0 (2026-05-18)


## v1.41.0 (2026-05-18)

### Bug Fixes

- **cors**: Share one ApiConfiguration across api + Nexus + Socket.IO
  ([`8d59cca`](https://github.com/jupyter-naas/abi/commit/8d59cca81d1369e4f943a7b91cb448c71007b362))

- **dev**: Accept GET /query and form-encoded /query|/update in oxigraph server
  ([`0777bc8`](https://github.com/jupyter-naas/abi/commit/0777bc8b22d89c11419787e6ce06d63f2708d1a8))

### Features

- **dev**: Bundled oxigraph HTTP server for concurrent triple-store access
  ([`e8a5d3d`](https://github.com/jupyter-naas/abi/commit/e8a5d3dc37c3c39cf571fd2b03e715ae32f264e8))

- **dev**: Dockerless dev mode via `abi dev` + SQLite Nexus
  ([`7f42bff`](https://github.com/jupyter-naas/abi/commit/7f42bffcf8dc2be1455e53c0d763389bdf72142a))

- **vector-store**: SQLite + sqlite-vec adapter for dev
  ([`eb6b571`](https://github.com/jupyter-naas/abi/commit/eb6b5716b6f041b7f97258efb6b1a63e5158985c))


## v1.40.2 (2026-05-18)

### Bug Fixes

- URL formatting in __refresh_credentials method
  ([`dc7f9f1`](https://github.com/jupyter-naas/abi/commit/dc7f9f18fffa7b82ccc5057a6158fdae4b87b506))


## v1.40.1 (2026-05-18)


## v1.40.0 (2026-05-18)


## v1.39.1 (2026-05-18)

### Bug Fixes

- **templatablesparqlquery**: Remove unused graph_names rendering in GenericWorkflow
  ([`425abda`](https://github.com/jupyter-naas/abi/commit/425abdad7d6423dda3f792ee5dcd77abcb00c360))

### Chores

- Update uv.lock version bumps
  ([`425abda`](https://github.com/jupyter-naas/abi/commit/425abdad7d6423dda3f792ee5dcd77abcb00c360))

### Refactoring

- **web**: Update types and imports in apps-section component
  ([`425abda`](https://github.com/jupyter-naas/abi/commit/425abdad7d6423dda3f792ee5dcd77abcb00c360))


## v1.39.0 (2026-05-18)

### Features

- **templatablesparqlquery**: Enhance query templating with graph names
  ([`1c5947d`](https://github.com/jupyter-naas/abi/commit/1c5947d166e8ba62fa374045cc02115a1efecb6a))


## v1.38.0 (2026-05-18)

### Features

- **TemplatableSparqlQueryLoader**: Add graph_name parameter to support custom graph querying
  ([`4b9db29`](https://github.com/jupyter-naas/abi/commit/4b9db29d39f1d1d33740d74924724729a6ab905f))


## v1.37.1 (2026-05-15)

### Bug Fixes

- **Agent**: Disable markdown_pretty_display by default
  ([`9bf481c`](https://github.com/jupyter-naas/abi/commit/9bf481c432727a3fba47779190850074ab1f7cb0))


## v1.37.0 (2026-05-13)

### Features

- **agent**: Improve markdown formatting and logging in Agent.py
  ([`e1d6c9d`](https://github.com/jupyter-naas/abi/commit/e1d6c9d00dd52641f9122dba54b77dfe17bd20d5))


## v1.36.2 (2026-05-12)

### Performance Improvements

- Cut API boot time from ~13.8s to ~9.9s
  ([`b9bd744`](https://github.com/jupyter-naas/abi/commit/b9bd7443a52e516bad240e9a33286d2381c0bac9))


## v1.36.1 (2026-05-12)

### Bug Fixes

- **agent**: Return non-empty response content early
  ([`6a40d0f`](https://github.com/jupyter-naas/abi/commit/6a40d0fa5311231a1c9131568f41d5e85c3657a5))


## v1.36.0 (2026-05-08)


## v1.35.1 (2026-05-07)

### Bug Fixes

- Update document module
  ([`dc94322`](https://github.com/jupyter-naas/abi/commit/dc94322fc3e299fbf99a94c539e6713e760881fa))


## v1.35.0 (2026-05-06)

### Features

- **agent**: Support multiple active agents by thread in AgentSharedState
  ([`7b021b4`](https://github.com/jupyter-naas/abi/commit/7b021b499740b09b229473f3a05fe27418c4f3e9))


## v1.34.3 (2026-05-04)

### Bug Fixes

- **agent**: Add error handling for model invocation failures
  ([`3ea70ec`](https://github.com/jupyter-naas/abi/commit/3ea70ec45659e725db8a65b4ecdcd4987e420ef8))


## v1.34.2 (2026-05-04)

### Bug Fixes

- Update onto2py
  ([`2102c79`](https://github.com/jupyter-naas/abi/commit/2102c79688a0af961218425e9ef6e5344ad7f99a))


## v1.34.1 (2026-04-30)

### Bug Fixes

- **agent**: Improve debug log for adding agents to graph
  ([`66f1dbc`](https://github.com/jupyter-naas/abi/commit/66f1dbc91830772e67ee136a0a7f652a90012e6e))

- **agent**: Update IntentAgent to return Command type instead of strings
  ([`1f779cc`](https://github.com/jupyter-naas/abi/commit/1f779cc85976305ac3c041002fab7c27b36a526d))

### Chores

- **agent**: Improve logging clarity and comment out debug logs
  ([`6a31f86`](https://github.com/jupyter-naas/abi/commit/6a31f86c65ab45a6b0ceb288d0a6392eff673506))


## v1.34.0 (2026-04-30)

### Bug Fixes

- **api**: Use full module path for public assets mount
  ([`13ee10c`](https://github.com/jupyter-naas/abi/commit/13ee10c5ca474ad68fc1703407cd087e062e5797))

### Features

- **config**: Expose public_api_host to modules via GlobalConfig
  ([`52fbea3`](https://github.com/jupyter-naas/abi/commit/52fbea3c528d0f7aa9834cdf2442b4cd7202b007))


## v1.33.0 (2026-04-29)

### Features

- **api**: Auto-serve module assets/public directories
  ([`b55db56`](https://github.com/jupyter-naas/abi/commit/b55db56c985695441d940dbb84194192eee829b6))


## v1.32.0 (2026-04-29)

### Features

- **email**: Add filesystem adapter for local development
  ([`b0982b3`](https://github.com/jupyter-naas/abi/commit/b0982b37c5c5c2a0691ce93b4d2dde8ada2ad649))


## v1.31.0 (2026-04-28)

### Bug Fixes

- **versionstore**: Look up F_FULLFSYNC via getattr for Linux mypy
  ([`8a1e65a`](https://github.com/jupyter-naas/abi/commit/8a1e65adf511fb0fa8a39e1748228d49f78372b0))

### Features

- **naas-abi-core**: Vendor versionstore with branching and durability hardening
  ([`74987e0`](https://github.com/jupyter-naas/abi/commit/74987e07955af388d0e8c31e8e79ec31cb60fae4))


## v1.30.0 (2026-04-28)

### Bug Fixes

- Add cache method to validate name
  ([`2926add`](https://github.com/jupyter-naas/abi/commit/2926add32c883753e6c142076e65e0f0d495f68f))

### Features

- Add workers poll
  ([`a6648f0`](https://github.com/jupyter-naas/abi/commit/a6648f0f14655903a12779fcb014c3567da955b5))

- **AbiAgent**: Enrich routing intents and prompt context
  ([`184f9d1`](https://github.com/jupyter-naas/abi/commit/184f9d122b53dec563bbb80818226fe70f9ccc42))


## v1.29.0 (2026-04-23)

### Bug Fixes

- **ci**: Resolve mypy and bandit failures in check-core
  ([`89712a2`](https://github.com/jupyter-naas/abi/commit/89712a26e633bdb68e10b728fbbb6157a1409ef7))

- **engine**: Expose cache service via ServicesProxy
  ([`6ba8c83`](https://github.com/jupyter-naas/abi/commit/6ba8c832a11234a1252fe32ccce70c1d42127692))

### Features

- **cache**: Default to Redis hot + object-storage cold; resilient read-through
  ([`bbdfbda`](https://github.com/jupyter-naas/abi/commit/bbdfbdab91756eba2969d551b6ded3e96010b6e5))

- **cache**: Multi-tier hot/cold cache with explicit tier targeting
  ([`3d1cf07`](https://github.com/jupyter-naas/abi/commit/3d1cf07f244eb44fe904107633c3ba8cae34191d))

- **cache**: Register CacheService in engine with configurable fs/redis/object_storage backends
  ([`f353ffc`](https://github.com/jupyter-naas/abi/commit/f353ffc7c09a91aef02ec9f4b2c5c5e1fef881a9))

- **chat**: Add My Drive file ingestion with RAG support
  ([`0d73b77`](https://github.com/jupyter-naas/abi/commit/0d73b77519948181632ecbae49576afc18717c60))


## v1.28.2 (2026-04-21)

### Bug Fixes

- Silent tool transfer
  ([`341ba01`](https://github.com/jupyter-naas/abi/commit/341ba01ab1f55f8908145f69d6cbe794e705ad2d))


## v1.28.1 (2026-04-21)

### Bug Fixes

- **bandit**: Nosec B108 on hardcoded /tmp path in config test
  ([`408c4c8`](https://github.com/jupyter-naas/abi/commit/408c4c81ad0a0177e17ba64284a5029f461148c3))

- **ci**: Resolve all PR check failures
  ([`5ba33bb`](https://github.com/jupyter-naas/abi/commit/5ba33bbf83483126546daef8815be32f119a45a3))

- **mypy**: Use list[Any] for SMTPAdapter_test messages to allow subscript
  ([`80f42cb`](https://github.com/jupyter-naas/abi/commit/80f42cbe969ac812dac61d8e300f1d81c365e4d8))


## v1.28.0 (2026-04-21)

### Bug Fixes

- **triple-store**: Harden ApacheJenaTDB2 adapter against Fuseki lock-contention 500s
  ([`5d6a3fd`](https://github.com/jupyter-naas/abi/commit/5d6a3fdae37e3177fcaffd179736b514eb7a0a13))

### Features

- **config**: Wire KeyValueService into ApacheJenaTDB2 via engine configuration
  ([`dacf894`](https://github.com/jupyter-naas/abi/commit/dacf89469d739426139b2d83aaaa843f5f8c91c0))

- **triple-store**: Add optional distributed write lock via KeyValueService
  ([`3e33396`](https://github.com/jupyter-naas/abi/commit/3e33396e4414ed1b3c5b277a8cc7b3b3745f52d2))


## v1.27.2 (2026-04-17)

### Bug Fixes

- Add default model if no openai key provided
  ([`caf4286`](https://github.com/jupyter-naas/abi/commit/caf4286105ed0d147277a28e7ce99565f20292f3))

- Add parameter to enable default tools
  ([`d7341b7`](https://github.com/jupyter-naas/abi/commit/d7341b738c1d8abe3722b59493c0eecec49d2a2a))

- Pass base chat model to intent mapper
  ([`cf73bd0`](https://github.com/jupyter-naas/abi/commit/cf73bd0b6b93bdc9347d31b66cd92451f68c88d9))


## v1.27.1 (2026-04-16)

### Bug Fixes

- Manage blank nodes in oxigraph embedded adapter
  ([`70e30c4`](https://github.com/jupyter-naas/abi/commit/70e30c4907a960e67669965e6dbbf5c1eca330e6))

- Ruff linting + errors
  ([`3fbfcae`](https://github.com/jupyter-naas/abi/commit/3fbfcaec129477375558316364d07db3baebb356))


## v1.27.0 (2026-04-15)

### Features

- Working on adding opencode agent
  ([`3f515d4`](https://github.com/jupyter-naas/abi/commit/3f515d48275f55c8ce8844942c4cdc4912698446))


## v1.26.0 (2026-04-15)


## v1.25.0 (2026-04-15)

### Features

- Add _raw_decode_json_object
  ([`465fb4c`](https://github.com/jupyter-naas/abi/commit/465fb4cd42caba19bbaf97b2599e32a28d6394ef))


## v1.24.0 (2026-04-14)


## v1.23.0 (2026-04-13)

### Bug Fixes

- Remove unused lib
  ([`d9ed7c1`](https://github.com/jupyter-naas/abi/commit/d9ed7c1eaf93ea6eae87aa43b7d310ea02c44093))

### Features

- Get object metadata
  ([`0c2d4a5`](https://github.com/jupyter-naas/abi/commit/0c2d4a5818bcbd480159a2efd2030e3ed1b99e0e))


## v1.22.0 (2026-04-07)

### Bug Fixes

- Import bfo in template sparql onto
  ([`c033a1c`](https://github.com/jupyter-naas/abi/commit/c033a1cb13b712f73b6f86b7ebe9f35143ea5cac))

- Load core modules
  ([`6eabc88`](https://github.com/jupyter-naas/abi/commit/6eabc888854a7fe3336a2668e34f55f20841a464))

- Rm onto2py files
  ([`60dae0c`](https://github.com/jupyter-naas/abi/commit/60dae0cc2e2ab0e4771e1d91613fc191701db9b9))

### Features

- Add defintion and examples
  ([`9814afb`](https://github.com/jupyter-naas/abi/commit/9814afba05b520105d10ba19f8700c2cf06611a8))

- Init bfo module
  ([`310e585`](https://github.com/jupyter-naas/abi/commit/310e585aeafb89bda4f6331236d46258c0e632c9))

- Init cco module
  ([`cad8a8e`](https://github.com/jupyter-naas/abi/commit/cad8a8e9b51c663cbbd95dbbe147d075ec482719))


## v1.21.6 (2026-04-02)

### Bug Fixes

- Add graph names to filters
  ([`e37cc97`](https://github.com/jupyter-naas/abi/commit/e37cc975d050c1dc03b952b308ac78eadaf87600))

- Exclude turtle files from sandbox folders
  ([`b62ee3d`](https://github.com/jupyter-naas/abi/commit/b62ee3d6eb35eef25eb9b73ebfc2171fa59e07f5))

- Onto2py infite loop on nexus
  ([`886577d`](https://github.com/jupyter-naas/abi/commit/886577dd29700f4a350c40b1e59bab97f4a4aef6))

- Remove insert metadata in graph (done in nexus)
  ([`89d3751`](https://github.com/jupyter-naas/abi/commit/89d3751651c1071dfd9efa41a438bc4f3edd7894))

### Chores

- Update .gitignore, enhance security checks in Makefile, and refine Python version setup in CI
  workflow
  ([`fbb7073`](https://github.com/jupyter-naas/abi/commit/fbb7073adf2ec04d71b013422122ae2321d96346))


## v1.21.5 (2026-03-27)

### Bug Fixes

- Add default intents handling in IntentAgent
  ([`04c06cc`](https://github.com/jupyter-naas/abi/commit/04c06cc2042abcf3cd007fc7164c5a3a0d196af9))

- Add type annotation for fresh_queue variable
  ([`830cf5f`](https://github.com/jupyter-naas/abi/commit/830cf5f9b59989e6d9616fd1165136e5fb7dde53))


## v1.21.4 (2026-03-23)


## v1.21.3 (2026-03-23)

### Bug Fixes

- Update stream completion agent duplication to have a fresh state
  ([`ab11e2e`](https://github.com/jupyter-naas/abi/commit/ab11e2ec76a6d794d1d87376a0acf87d2eb42571))


## v1.21.2 (2026-03-18)


## v1.21.1 (2026-03-18)


## v1.21.0 (2026-03-16)

### Features

- Make it possible to skip ontology loading
  ([`72bceae`](https://github.com/jupyter-naas/abi/commit/72bceaec4aeed2675b43f4042dde74e14d0a6ad4))


## v1.20.1 (2026-03-12)

### Bug Fixes

- / handling in object storage adapter
  ([`89c6b16`](https://github.com/jupyter-naas/abi/commit/89c6b164f91c46e93561e9d7abeda75c058339c7))

- Object storage adapter / handling
  ([`a6a0119`](https://github.com/jupyter-naas/abi/commit/a6a0119e68355a09a8011e05a78923f75e56a60e))


## v1.20.0 (2026-03-06)

### Features

- Make it possible to provide you own embedding model
  ([`ec0f5d1`](https://github.com/jupyter-naas/abi/commit/ec0f5d1c22de8f2ebd2cbdfb9c52e8c5739c8c09))


## v1.19.1 (2026-03-05)

### Bug Fixes

- Remove intents dev + duplicated function list available agents + cleanup agent & tool name from
  intents
  ([`6c7ac88`](https://github.com/jupyter-naas/abi/commit/6c7ac889379950fccd48e945049bc1a2fccd8220))

- Validate agent name on init
  ([`87605a9`](https://github.com/jupyter-naas/abi/commit/87605a9d14ade9d43b3aa247e3863d522271df0f))


## v1.19.0 (2026-03-05)

### Features

- Working on centralizing COES
  ([`5de2a36`](https://github.com/jupyter-naas/abi/commit/5de2a369f0b5908c2fb92f731708da8dc2cfe8bf))


## v1.18.3 (2026-03-05)

### Bug Fixes

- Make check
  ([`9557a48`](https://github.com/jupyter-naas/abi/commit/9557a48c5fef634f31817cd922567947c2309afe))


## v1.18.2 (2026-03-02)

### Bug Fixes

- Manage secondary adapter dotenv with mutex
  ([`ee76c11`](https://github.com/jupyter-naas/abi/commit/ee76c117e7b25f009c5313104fe30dc2d50599ac))


## v1.18.1 (2026-03-02)

### Bug Fixes

- Error rm schema
  ([`fb3739a`](https://github.com/jupyter-naas/abi/commit/fb3739a5f40b6d7cda8110e8ef5b650729a76275))


## v1.18.0 (2026-03-02)

### Bug Fixes

- Get subject graph
  ([`a2c4b9c`](https://github.com/jupyter-naas/abi/commit/a2c4b9c9d840e7d8d6013a01bf8d74697d7cf603))

### Refactoring

- Get subject graph
  ([`932b5e0`](https://github.com/jupyter-naas/abi/commit/932b5e04c631521c90834f758845795ad50cb66b))

- Update adapters
  ([`fbb9511`](https://github.com/jupyter-naas/abi/commit/fbb95114b5d960d36a1a41e4b28902820038edd4))


## v1.17.4 (2026-03-02)

### Bug Fixes

- Error ruff
  ([`5ef341a`](https://github.com/jupyter-naas/abi/commit/5ef341a036ee5fb09d0b0af2bc14a353030776bd))


## v1.17.3 (2026-02-25)

### Bug Fixes

- Improve api loading time
  ([`e6d6671`](https://github.com/jupyter-naas/abi/commit/e6d66711d065a89800f0fcec722cd68d05034e24))

- Make it possible to not have the api reload by default
  ([`308e4a9`](https://github.com/jupyter-naas/abi/commit/308e4a96eb6481d0171deb508e1f3fe45a8264cb))


## v1.17.2 (2026-02-19)

### Bug Fixes

- Postgres checkpointer overload
  ([`891749e`](https://github.com/jupyter-naas/abi/commit/891749e5d00dc4494f29b81944c1f09b48e4de8d))


## v1.17.1 (2026-02-19)

### Bug Fixes

- Make naas_abi having access to every modules
  ([`d932b80`](https://github.com/jupyter-naas/abi/commit/d932b80bf99875db053585d34152c9483d4071c4))

- Make naas_abi having access to everything
  ([`aa6f7c3`](https://github.com/jupyter-naas/abi/commit/aa6f7c3bf871205bd9f38d79cee3829a768b2ef4))


## v1.17.0 (2026-02-19)

### Features

- Create openrouter agent for all available models on init
  ([`7b58aca`](https://github.com/jupyter-naas/abi/commit/7b58aca8e9bcdb6683e7281d628f7fa11b2b53d4))


## v1.16.0 (2026-02-18)

### Features

- Improve schema duplication management and ingestion speed
  ([`f1f4e21`](https://github.com/jupyter-naas/abi/commit/f1f4e213650d5c1b45bbc090163a16a993a177e4))


## v1.15.0 (2026-02-18)

### Bug Fixes

- Working on multi env management
  ([`482e67c`](https://github.com/jupyter-naas/abi/commit/482e67c01a4446bbac7fbf9d29948d91851707f4))

### Features

- Handle different .env files
  ([`fe0f6ae`](https://github.com/jupyter-naas/abi/commit/fe0f6ae9865c5f2417f958f0db2e4d3d327703e8))


## v1.14.1 (2026-02-17)

### Bug Fixes

- Working on fixing nexus workspace access
  ([`d29b007`](https://github.com/jupyter-naas/abi/commit/d29b00775bbe631d978f5d1d0f687fa187282cd0))


## v1.14.0 (2026-02-16)

### Features

- Trigger release
  ([`cf5dfe9`](https://github.com/jupyter-naas/abi/commit/cf5dfe9691af94ff1d791de0bd0d6a53cb877a32))


## v1.13.3 (2026-02-16)

### Bug Fixes

- Make check-core
  ([`5fcd0cd`](https://github.com/jupyter-naas/abi/commit/5fcd0cd53fb3f02ab12e6f9e65613afc65a7ffbc))


## v1.13.2 (2026-02-16)

### Bug Fixes

- **deps**: Move greenlet to nexus-api package
  ([`0a381ae`](https://github.com/jupyter-naas/abi/commit/0a381ae7f92ad326afe18cae21aeceb544c1a597))


## v1.13.1 (2026-02-13)

### Bug Fixes

- Critical local development setup issues
  ([`b63d50e`](https://github.com/jupyter-naas/abi/commit/b63d50efa54e6c7e3a09bc3b3552084c1c9586b0))


## v1.13.0 (2026-02-13)

### Features

- Add named graph management
  ([`e4557e2`](https://github.com/jupyter-naas/abi/commit/e4557e2e5d55a43e062cc105368c254035329709))

- Add tests for Jena and Oxigrpah. Also implemented a generci test to be reuse. Improved portal
  ([`43ab798`](https://github.com/jupyter-naas/abi/commit/43ab798f1db273bb319cf952d5874d2729b743fa))

- Added apache Jena TB2 Fuseki adapter to the triple store service
  ([`620c466`](https://github.com/jupyter-naas/abi/commit/620c46608f2f74e845ed754e0332049da651aae4))


## v1.12.0 (2026-02-12)

### Features

- Working on wiring nexus to abi
  ([`db01f8b`](https://github.com/jupyter-naas/abi/commit/db01f8b624870b47d1be9a331546ad5313a4204a))


## v1.11.0 (2026-02-10)

### Bug Fixes

- Dependency dagster
  ([`69601cd`](https://github.com/jupyter-naas/abi/commit/69601cdc8c9760227591ebd04631b064d3d26c5b))

- Error query
  ([`c1fc341`](https://github.com/jupyter-naas/abi/commit/c1fc34160da6123ec81805be58e3f4bbf304b0ca))

- Improve timeout qdrant
  ([`391f803`](https://github.com/jupyter-naas/abi/commit/391f803baafdc62aa8800dfbfef6e997cd33e198))

- Load ontologies not working
  ([`10de7ab`](https://github.com/jupyter-naas/abi/commit/10de7abd351c36ed537f0d692485cd4d01dd1894))

- Manage default values for properties
  ([`f290794`](https://github.com/jupyter-naas/abi/commit/f290794454b6a3ee1176a63d995923f99137693c))

- New instances must be owl NamedIndividual
  ([`6e105d4`](https://github.com/jupyter-naas/abi/commit/6e105d49429c002838632de9cec86eba682336a3))

- Print sparql query performed
  ([`fd52035`](https://github.com/jupyter-naas/abi/commit/fd520355b27452d78ca1e626d6f33c7ecf2566d9))

- Remove debug
  ([`bfddde8`](https://github.com/jupyter-naas/abi/commit/bfddde813433a61076e5a5693e555be6ea3accee))

- Remove logger debug (duplicates)
  ([`3428387`](https://github.com/jupyter-naas/abi/commit/3428387e40252a3786ca3b6587fb331d45e1b1f5))

- Rename classes
  ([`c4932f7`](https://github.com/jupyter-naas/abi/commit/c4932f7033eaa2d2143ef0cd6bb7f37f850bffd4))

- Replace union of list by list of union + manage duplicates
  ([`2b11c8a`](https://github.com/jupyter-naas/abi/commit/2b11c8aa13ac55432047ba1e41518cf684134fd1))

- Right hand side values are not supported in TypedDict
  ([`774ca70`](https://github.com/jupyter-naas/abi/commit/774ca707db85c0cfffa5f6d80b7f291ba7198f99))

- Use restrictions, label for class and property names
  ([`ef6320e`](https://github.com/jupyter-naas/abi/commit/ef6320e47052f765504d3106e22e573f7ad298d4))

### Features

- Add method to save py file next to ttl
  ([`41f9cf1`](https://github.com/jupyter-naas/abi/commit/41f9cf136c311eafc4ece0d05f537e12e761b7e2))

- Add rdfs label, dcterms creator and created as default properties for class
  ([`4fc863f`](https://github.com/jupyter-naas/abi/commit/4fc863f1cab52c2325e4830a957850cf4e560350))

- Bind namespace to graph, add class label as prop, improve meta prop
  ([`f65cfdf`](https://github.com/jupyter-naas/abi/commit/f65cfdf90b767361a26bb29b1ea15fbb4b6e42d5))

- Create class from ttl in folder ontologies + test on linkedin
  ([`0c34ce2`](https://github.com/jupyter-naas/abi/commit/0c34ce23e9ab1a69af932f1b8337f9de74ea30e9))

### Refactoring

- Print trace back and logger debug
  ([`fd64d06`](https://github.com/jupyter-naas/abi/commit/fd64d06e8ad6b401343455021a0675a429f5aeb6))


## v1.10.0 (2026-02-09)

### Bug Fixes

- Working on make check
  ([`fa75fc6`](https://github.com/jupyter-naas/abi/commit/fa75fc6f21c0b0fe0158a861085a31844dbaf6d2))

- Working on make check
  ([`f90773c`](https://github.com/jupyter-naas/abi/commit/f90773c8ab6aac94712c9cb2aaf18a1e73aff89f))

### Features

- Working on deploy local cli
  ([`c3ffe6d`](https://github.com/jupyter-naas/abi/commit/c3ffe6db633f2ce7789de5460d8849f80490b699))

- Working on deploy local cli
  ([`798e02a`](https://github.com/jupyter-naas/abi/commit/798e02ad2576f86344a54068fcd00e8f717c977d))


## v1.9.1 (2026-02-09)

### Bug Fixes

- Rename keyvalue directory name
  ([`5834c55`](https://github.com/jupyter-naas/abi/commit/5834c55179737ff3ff80384a474653379de2c643))


## v1.9.0 (2026-02-09)

### Bug Fixes

- Add check
  ([`a991e7c`](https://github.com/jupyter-naas/abi/commit/a991e7c28ec2a6a4f87fe1297c4b90efff80ed0e))

- Add redis and rabbitmq to all optional group
  ([`eac0fa6`](https://github.com/jupyter-naas/abi/commit/eac0fa61962863123d581017b6840dd14d232628))

- Adding debug
  ([`6ed8edf`](https://github.com/jupyter-naas/abi/commit/6ed8edf8e7dfea3906f1b2e0bb8deb355b1157f4))

- Improve BusService configuration and add redis/rabbitmq to optional dependencies
  ([`451d242`](https://github.com/jupyter-naas/abi/commit/451d242505e40f20792322b6862364df44194df1))

- Remove undesired print
  ([`3beedd8`](https://github.com/jupyter-naas/abi/commit/3beedd8eda8a81a08bf9fa6c12822c2936dea1eb))

- Replace print with logger.debug in TripleStoreService and fix whitespace
  ([`da1e6d0`](https://github.com/jupyter-naas/abi/commit/da1e6d01c2a7d0468e572a3b2bbf5995e485b385))

- Update CLI and rename KVService
  ([`00e62d6`](https://github.com/jupyter-naas/abi/commit/00e62d61c51e36f792cbdc2540e527596df67097))

- Working on PR fixes
  ([`2421685`](https://github.com/jupyter-naas/abi/commit/24216859bc2c122ffdea8ad7a4e8086c11701067))

- Working on review
  ([`a85b4a9`](https://github.com/jupyter-naas/abi/commit/a85b4a9a10910ac16d52ee8be1032e5c8ec311f1))

### Features

- Working on addint BusService, KeyValueService and reworking Dagster orchestration
  ([`bc448a6`](https://github.com/jupyter-naas/abi/commit/bc448a6a22c9f1788bb204e0671e6efb0c1bb774))


## v1.8.0 (2026-02-03)

### Features

- Working on Dagster orchestration
  ([`b970d21`](https://github.com/jupyter-naas/abi/commit/b970d21e135ab32c344122be50f292c0b44ff039))


## v1.7.2 (2026-02-02)

### Bug Fixes

- How ABI Agent loads templatable sparql query
  ([`fa80a8c`](https://github.com/jupyter-naas/abi/commit/fa80a8c83f19e485b6d01abbb0573f58e214f517))


## v1.7.1 (2026-01-26)

### Bug Fixes

- CICD checks
  ([`1cc9a0d`](https://github.com/jupyter-naas/abi/commit/1cc9a0d8aa9e5b89c06269f11b8437d3a60d2c23))


## v1.7.0 (2026-01-24)


## v1.6.0 (2026-01-24)

### Features

- Working on improving project initialization
  ([`e7063bb`](https://github.com/jupyter-naas/abi/commit/e7063bb63a7d3b553f159861fb3e1c545e7d8849))


## v1.5.1 (2026-01-16)


## v1.5.0 (2026-01-15)


## v1.4.2 (2026-01-08)

### Bug Fixes

- Pandas-stubs lib version
  ([`343d981`](https://github.com/jupyter-naas/abi/commit/343d981689c044c87c89ce2bf3fc1d5065acde55))

- Tipo license
  ([`f639213`](https://github.com/jupyter-naas/abi/commit/f639213b6c680d211c9618737842f01b51a65f8d))

- Tipo license
  ([`0269100`](https://github.com/jupyter-naas/abi/commit/0269100ca7d2d338d1f68be0717be6e981cc8eac))


## v1.4.1 (2026-01-08)

### Bug Fixes

- Add project urls in pyproject.toml
  ([`c155efa`](https://github.com/jupyter-naas/abi/commit/c155efa2a794b44312eb90ae19ab1c0da402d3ef))

### Documentation

- Add README.md to naas-abi-core
  ([`dc42682`](https://github.com/jupyter-naas/abi/commit/dc4268204d14a396945b34ad5f3bac38fbf7a7cb))


## v1.4.0 (2026-01-02)

### Bug Fixes

- Add default logo api
  ([`0036796`](https://github.com/jupyter-naas/abi/commit/0036796586ac904879f4dd1fa4a40a400bd0e4ef))

- Error aws neptune
  ([`76ffc39`](https://github.com/jupyter-naas/abi/commit/76ffc39a0d9408a68d39bf704172c4ff5f5d98c3))

- Remove connections from api doc
  ([`4f629bf`](https://github.com/jupyter-naas/abi/commit/4f629bf0df5e3f3df30453f2531879301b05252d))

### Features

- Add boto3-stubs
  ([`47dccd1`](https://github.com/jupyter-naas/abi/commit/47dccd144ab4811c1c4e481287b39026d07bb7ec))

### Refactoring

- Move workflows ontology yaml to naas module
  ([`b4e8e9f`](https://github.com/jupyter-naas/abi/commit/b4e8e9fd738a338c462c9df2525e043cfdf5095d))


## v1.3.0 (2026-01-02)

### Bug Fixes

- Get env value from .env if not in env
  ([`b984252`](https://github.com/jupyter-naas/abi/commit/b98425297e596142ee39ece11f6542ed713e4d4e))

- Improve config first pass loading for secret service
  ([`f598e79`](https://github.com/jupyter-naas/abi/commit/f598e7995e7984a6bbe51e1a7e8a4a34de121968))

- Missing f string + display config file name in debug
  ([`17e4bac`](https://github.com/jupyter-naas/abi/commit/17e4bac2541642aa97fe5f59522c6cbc578c60fa))

- Remove duplicated logger
  ([`7e9ffb8`](https://github.com/jupyter-naas/abi/commit/7e9ffb81023126fe56c3150aba12e885260956a8))

- Update package management & add types-pyyaml
  ([`5a66600`](https://github.com/jupyter-naas/abi/commit/5a666002264744f571015ac45eef3e583b458f40))

### Documentation

- Add docstring
  ([`76766b9`](https://github.com/jupyter-naas/abi/commit/76766b9acafee1d0dc5b2ee32057b0c3e5a0ba75))

### Features

- Test adaptors dotenv & naas
  ([`d3b7204`](https://github.com/jupyter-naas/abi/commit/d3b7204f663f4ed969446db8475d97197227336b))


## v1.2.1 (2025-12-30)


## v1.2.0 (2025-12-19)

### Bug Fixes

- Inject naas_abi_core.modules.templatablesparqlquery by default
  ([`b6dc785`](https://github.com/jupyter-naas/abi/commit/b6dc78519e71afb46dd2ffc401539fab19fb865f))

- Review
  ([`6301a5f`](https://github.com/jupyter-naas/abi/commit/6301a5fcda63875b2748a625727903f236772966))

- Review
  ([`1ad319b`](https://github.com/jupyter-naas/abi/commit/1ad319ba2e47463ab84cabf7edbd2b721b053e3b))

### Chores

- Remove comments
  ([`05868ff`](https://github.com/jupyter-naas/abi/commit/05868ff0c60ccb3e7da46cdd8903d207622d5e8c))

- Remove duplicate logger
  ([`8438450`](https://github.com/jupyter-naas/abi/commit/84384505a88b9645e56628b39bfda8da054792cc))

### Features

- Workin on naas-abi-cli
  ([`16cd62d`](https://github.com/jupyter-naas/abi/commit/16cd62d77879d94c83fae9218bd451c1909554e4))


## v1.1.2 (2025-12-05)

### Bug Fixes

- Make it possible to define env secrets from config.yaml
  ([`d9903cf`](https://github.com/jupyter-naas/abi/commit/d9903cfecac03df40a6f3076c7ff44229c0c12cd))


## v1.1.1 (2025-12-05)


## v1.1.0 (2025-12-05)

### Features

- Make it possible to add env var using cli deploy
  ([`eb32c8d`](https://github.com/jupyter-naas/abi/commit/eb32c8d9613ecbddb3a891f25db0a5bc3498b258))


## v1.0.8 (2025-12-05)


## v1.0.7 (2025-12-03)

### Bug Fixes

- Working on embedding assets in the release
  ([`9737428`](https://github.com/jupyter-naas/abi/commit/97374285cb3c79ed03399859c58b8cac6373627d))

- **marketplace**: Convert applications.pubmed to a real module
  ([`b9ac395`](https://github.com/jupyter-naas/abi/commit/b9ac395c0e90980fb19379d40ae5017efcf06d1d))


## v1.0.6 (2025-12-02)

### Bug Fixes

- Working on abi cli
  ([`e1c11a1`](https://github.com/jupyter-naas/abi/commit/e1c11a15a80403fdb1992faa4dcb035fbaf9b5c0))


## v1.0.5 (2025-12-02)

### Bug Fixes

- Working on dependencies
  ([`cfb492f`](https://github.com/jupyter-naas/abi/commit/cfb492f5f1604d405ff0221d505e90101614d59e))


## v1.0.4 (2025-12-02)

### Bug Fixes

- Update release commit parser option
  ([`6eabfd8`](https://github.com/jupyter-naas/abi/commit/6eabfd8f61681240a1974affd377b983bd7885a9))
## v1.0.4-dev.2 (2025-12-02)


## v1.0.4-dev.1 (2025-12-02)

### Bug Fixes

- **naas_abi_core**: Working on dependencies
  ([`54ad989`](https://github.com/jupyter-naas/abi/commit/54ad9896794cf831e503aef22170a0b0485e9e31))


## v1.0.3-dev.1 (2025-12-01)
## v1.0.3 (2025-12-01)

### Bug Fixes

- Working on fixing mypy check for core and naas-abi-marketplace linkedin
  ([`fc11437`](https://github.com/jupyter-naas/abi/commit/fc11437fa5b655805327783016318416d17a0f1b))


## v1.0.2 (2025-12-01)

### Bug Fixes

- Working on fixing mcp-server
  ([`69ba291`](https://github.com/jupyter-naas/abi/commit/69ba291474a171da1652a8769493d35f3d2d3843))


## v1.0.1 (2025-12-01)

### Bug Fixes

- Working on api tests in CI/CD
  ([`5012a3b`](https://github.com/jupyter-naas/abi/commit/5012a3b4408f138d6e5c90a36c6f4d250f56af8a))


## v1.0.0 (2025-12-01)
## v1.0.0-dev.10 (2025-12-01)

### Bug Fixes

- Adding authors and removing uneeded configuration
  ([`c105454`](https://github.com/jupyter-naas/abi/commit/c105454bcb1ed1da88bda6ca23a05e9e3e9c1ed1))

- Configure release on main
  ([`fb32b93`](https://github.com/jupyter-naas/abi/commit/fb32b93ef0e3ce1b8bb291fda902a7a03c0f0646))


## v1.0.0-dev.9 (2025-11-30)

### Bug Fixes

- Working on api deployment
  ([`8a803ba`](https://github.com/jupyter-naas/abi/commit/8a803bad5db9ed9d020d18245b3b6fbafda6bb2c))


## v1.0.0-dev.8 (2025-11-30)


## v1.0.0-dev.7 (2025-11-30)


## v1.0.0-dev.6 (2025-11-30)


## v1.0.0-dev.5 (2025-11-30)

### Bug Fixes

- Working on ci/cd
  ([`d65250c`](https://github.com/jupyter-naas/abi/commit/d65250c10e433595a6ecd124c33aee9ca7e69535))


## v1.0.0-dev.4 (2025-11-30)

### Bug Fixes

- Working on ci
  ([`ba918da`](https://github.com/jupyter-naas/abi/commit/ba918da13147636ec732f2aba3e2978046b93970))


## v1.0.0-dev.3 (2025-11-30)

### Bug Fixes

- Uv install
  ([`c268208`](https://github.com/jupyter-naas/abi/commit/c268208bdcc69223fbb68114978211de7c161956))


## v1.0.0-dev.2 (2025-11-30)

### Bug Fixes

- Remove scoped prefix for semantic releases
  ([`c208c3f`](https://github.com/jupyter-naas/abi/commit/c208c3f12ad1cd2eb2264a166f0e683184efb2ca))


## v1.0.0-dev.1 (2025-11-30)

- Initial Release
