# CHANGELOG

## Next release: the stop of all agents

- **agent_session**: `stop_all_agents(reason)`, `allow_agents_again(reason)` and
  `agents_stop()`: a platform administrator stops every agent and lets none start,
  and a person allows them again. `list_live(workspace_id)`: the live sessions of
  every person in a workspace, for an administrator who may `cancel`, `stop` or
  `close` them. New refusals: `AGENTS_STOPPED` and `AGENTS_STOP_NOT_READ` (try
  again), on a start, a prompt, a resume and a takeover.
- **permissions**: a default manifest denies `agent_session:StopAllAgents` and
  `agent_session:EndSessions`. A module that uses `agent_session` submits a new
  version, which an administrator approves; the approved one stays in force until
  then, and the service refuses an account that acts for no person.

## Next release: a forge user's access ends

- **source_control**: `remove_collaborator`, `list_collaborators` (a `Collaborator`
  names the forge's teams that give the access) and `list_git_tokens` (the names of the
  tokens that ABI minted for the caller, never a token). `remove_collaborator` needs
  `source_control:AddCollaborator` too. On Forgejo it refuses a user whose access comes
  from a team of the forge. GitHub and GitLab name no teams: there it takes a direct
  access only, and an access through a team or a group stays without an error.
- **permissions**: a default manifest denies `source_control:RemoveCollaborator`, as
  `AddCollaborator`. A module that uses `source_control` submits a new version, which an
  administrator approves; the approved one stays in force until then.

## Next release: an agent stopped, a run that waits for a place

- **agent_session**: `stop(session_id)`: the agent stops and its place among the
  engine's live agents is free on return. The session is `stopped`: a prompt or a
  resume loads it again.
- **work**: a run has the status `waiting` while its agent waits for a free place,
  and `TaskRun.ahead`: how many starts are ahead of it.

## Next release: the waits another service takes

- **agent_session**: `RequestRef.taken`: the work service took the wait of that
  open request as it opened, and the session opened no "Needs you" item for it.

## Next release: terminal takeover of an agent session

- **agent_session**: `take_over`, `give_back` and `attach_terminal` (a
  `TerminalTab`: the TUI's output, `TerminalStatus`, `TerminalEnded`, input from
  the tab that has the keyboard, `resize`, `take_keyboard`, `give_back`). An
  `AgentSession` has its `lease`; a `ProfileView` says whether its program has a
  TUI (`terminal`). `take_over` and `give_back` wait 120 s
  (`TERMINAL_CALL_SECONDS`), more than the client's deadline.
- **transport**: `Transport.call(..., timeout=)` sets the deadline of one call
  (a long operation); the transport's own stays the default.

## Next release: WebSockets for module apps

- **apps**: An app's ASGI application can have WebSocket routes. The app host
  subscribes to the app's `.ws` subject, authorizes the caller through discovery
  and calls the app with a `websocket` scope (the same `abi` block as HTTP, and
  `subprotocols`). The frames move as pulled batches (`app_frames.py`), with flow
  control, keepalive and a lost-reply answer, and a socket stays open through a
  reconnect of the NATS connection. Limits: 256 sockets per process
  (`AppHost(max_sockets=)`), 1 MiB per message (`AppHost(max_message_bytes=)`,
  1009 past it). A drain closes the sockets with 1012, a close with 1001.
- **agent_session**: `add_file(session_id, name=, data=, content_type=)` writes a
  file into the session's sandbox and returns its ACP `resource_link` block. A
  prompt's content takes that block next to its text blocks: the agent reads the
  file with its own tools.

<!-- version list -->

## v0.17.1 (2026-12-27)

### Bug Fixes

- **core**: Close the gaps found in review ([#2340](https://github.com/jupyter-naas/abi/pull/2340),
  [`1ef3a08`](https://github.com/jupyter-naas/abi/commit/1ef3a0824b88af12ff074530d46332388edd682f))

- **core**: Say why a model provider refused a call
  ([#2340](https://github.com/jupyter-naas/abi/pull/2340),
  [`a73bbfe`](https://github.com/jupyter-naas/abi/commit/a73bbfe510bc77c8d7b30559209fb218ffec2389))

### Refactoring

- **core**: One place for the model error sentences
  ([#2340](https://github.com/jupyter-naas/abi/pull/2340),
  [`4d3c677`](https://github.com/jupyter-naas/abi/commit/4d3c67768afe9a8be8436d00f1865ad65fbdfa7c))


## v0.17.0 (2026-12-27)


## v0.16.2 (2026-12-26)

### Bug Fixes

- **sdk**: Read content blocks in the agents' entity check and Markdown pass
  ([`b241c5d`](https://github.com/jupyter-naas/abi/commit/b241c5d6e2db2fb420835b6647998ddc741e1b60))

### Testing

- **sdk**: Skip the content block tests without the agent extra
  ([`ab83b33`](https://github.com/jupyter-naas/abi/commit/ab83b3355a353fb00497e4e0fc58c3e6b62ab427))


## v0.16.1 (2026-12-23)

### Bug Fixes

- **core**: The moved head travels in error_detail; SDK conditional writes
  ([#2201](https://github.com/jupyter-naas/abi/pull/2201),
  [`fd22a52`](https://github.com/jupyter-naas/abi/commit/fd22a5201a2442e39a0b679e098698a226acef97))

- **sdk**: A module-served chat model keeps the caller's timeout on the caller side
  ([`d393121`](https://github.com/jupyter-naas/abi/commit/d393121c513dfc4ef7fd0ea3dd64755b8777e5ce))


## v0.16.0 (2026-12-19)

### Documentation

- **core, sdk, marketplace**: Remove the engine invocation routes from the text
  ([`b022054`](https://github.com/jupyter-naas/abi/commit/b0220540ee2af3d9e50f1ed54e8d54f5b1d2eb57))

### Features

- **jobs**: A schedule that keeps failing pauses itself, and a probe resumes it
  ([#2110](https://github.com/jupyter-naas/abi/pull/2110),
  [`4b8f973`](https://github.com/jupyter-naas/abi/commit/4b8f973f582f86fb5fa1e5d09dfbc103b6df289a))


## v0.15.1 (2026-12-15)

### Bug Fixes

- **iam**: Resolve_user over NATS, so the importers run beside a serving engine
  ([#2011](https://github.com/jupyter-naas/abi/pull/2011),
  [`5988a5d`](https://github.com/jupyter-naas/abi/commit/5988a5de91a6a3563652eb9990fb5704c59c2afb))


## v0.15.0 (2026-12-15)

### Features

- **core**: Event log append_many, and IAM's action event types
  ([#1865](https://github.com/jupyter-naas/abi/pull/1865),
  [`133d097`](https://github.com/jupyter-naas/abi/commit/133d0971abb8190ae193ec14cc0a11470d563dfb))


## v0.14.1 (2026-12-14)

### Bug Fixes

- **sdk**: The app host keeps Nexus's drive decision from its delegation for the user
  ([#2000](https://github.com/jupyter-naas/abi/pull/2000),
  [`65248fb`](https://github.com/jupyter-naas/abi/commit/65248fb4940a3c0eb90761bad63b86a9485e2f51))


## v0.14.0 (2026-12-14)

### Features

- **sdk**: Read the workspace drives decision Nexus sends with an app request
  ([`95be30d`](https://github.com/jupyter-naas/abi/commit/95be30d0657a850546eaa05d5bdaa3a3082286a7))


## v0.13.0 (2026-12-11)

### Features

- **sdk**: Serve a module's artifacts/maps manifests
  ([`379bbbb`](https://github.com/jupyter-naas/abi/commit/379bbbb29c83e7f135c04390c6c71541dd508573))


## v0.12.0 (2026-12-08)

### Features

- **core**: Record_many, a batch in one call with one authorization per actor
  ([#1817](https://github.com/jupyter-naas/abi/pull/1817),
  [`add6ea0`](https://github.com/jupyter-naas/abi/commit/add6ea0d5d14fec41c90f8dc13dedc1d5d9603b5))

- **document**: Put_batch, a list of writes in one transaction
  ([#1847](https://github.com/jupyter-naas/abi/pull/1847),
  [`65b3b56`](https://github.com/jupyter-naas/abi/commit/65b3b5675c635c3998ca5e0bc000447db708e871))


## v0.11.0 (2026-12-03)

### Features

- **sdk**: A vector collection's embedding model for modules
  ([`c3d53a8`](https://github.com/jupyter-naas/abi/commit/c3d53a8437ecc469bf72d846db12f9e1135362a5))

- **sdk**: Vector documents and hits carry metadata only
  ([#1749](https://github.com/jupyter-naas/abi/pull/1749),
  [`2337b9f`](https://github.com/jupyter-naas/abi/commit/2337b9fad9538a6523846fffc9f48039d2ea9401))

- **vector-store**: A first embedding model is declared on a filled collection
  ([`5071783`](https://github.com/jupyter-naas/abi/commit/5071783fcddce7ab06d192cfac5c90570472bb9d))

- **vector-store**: Keyword search travels over NATS
  ([`a6811b7`](https://github.com/jupyter-naas/abi/commit/a6811b70b5223ed2ff1eb684a6d86b40d3f0b344))


## v0.10.0 (2026-12-02)

### Features

- **dataset**: Table history and stats (last change, size) in the port and the Nexus API
  ([#1687](https://github.com/jupyter-naas/abi/pull/1687),
  [`7812ae7`](https://github.com/jupyter-naas/abi/commit/7812ae7cc82695dde290d4a23c3e635f9e15b613))


## v0.9.0 (2026-12-01)

### Features

- **nexus**: Pause an automation's schedules, from Orchestrations
  ([#1667](https://github.com/jupyter-naas/abi/pull/1667),
  [`e4bb24c`](https://github.com/jupyter-naas/abi/commit/e4bb24ca395649755054a3aa654912f22a8c058d))


## v0.8.2 (2026-11-30)

### Bug Fixes

- **iam**: Compare revocation floors with a sub-second issue instant
  ([#872](https://github.com/jupyter-naas/abi/pull/872),
  [`019f536`](https://github.com/jupyter-naas/abi/commit/019f536a154ea2fa8555adf49cafcd67076e5ddd))


## v0.8.1 (2026-11-27)

### Bug Fixes

- **idp**: Send sign-in codes from the deployment's own mailbox
  ([`a636703`](https://github.com/jupyter-naas/abi/commit/a63670301009bfdd7d50c5f9b34b0f1327660654))


## v0.8.0 (2026-11-23)

### Features

- **iam**: Membership groups and the ${my workspaces} scope
  ([#1584](https://github.com/jupyter-naas/abi/pull/1584),
  [`ae12cc4`](https://github.com/jupyter-naas/abi/commit/ae12cc444fd44d2c67a3ca506846deee1ab9c97c))


## v0.7.0 (2026-11-19)

### Features

- **core, sdk, cli**: Module connections end on IAM changes, not every two minutes
  ([`2f55f6b`](https://github.com/jupyter-naas/abi/commit/2f55f6b01e56bdc9c74a9c4963d9aab70e5bfca0))


## v0.6.0 (2026-11-19)

### Bug Fixes

- **sdk**: Skip_if_running claims the run's input; x bodies get their own threads
  ([`bbaffa6`](https://github.com/jupyter-naas/abi/commit/bbaffa63ff91c9ddc3e8f840b86341bed2835fab))

### Features

- **marketplace**: X as a remote module, in-engine x removed (#1423, #1425-#1428)
  ([`113b1e9`](https://github.com/jupyter-naas/abi/commit/113b1e9d232e4fd35960e15c69e91278cef8ac25))

### Breaking Changes

- **marketplace**: Naas_abi_marketplace.applications.x is removed. Run the remote module with
  X_CONFIG_FILE (the old config: block, without bearer_token), and run reprocess_tweet_envelopes
  once with force: true to rebuild the dataset in the module's namespace.


## v0.5.1 (2026-11-18)

### Bug Fixes

- **sdk**: Reconnects, renewals and job fetches back off with jitter
  ([`f1752b5`](https://github.com/jupyter-naas/abi/commit/f1752b5632f90177432bedb6989277cb0d81e8d2))

### Chores

- Maintenance across core, nexus, marketplace and deploy templates
  ([`232291c`](https://github.com/jupyter-naas/abi/commit/232291c110f3961bfeabc00fbcc3db6c1dc72537))


## v0.5.0 (2026-11-16)

### Features

- **anthropic**: Add the Claude 5.5 generation models (Opus 5.5, Sonnet 5.5, Haiku 5.5, Fable 5.1)
  ([`9c4b22d`](https://github.com/jupyter-naas/abi/commit/9c4b22da0f55866add94eb764b73b7588310679e))


## v0.4.0 (2026-11-16)

### Features

- **discovery**: Remote agents carry display name, avatar and suggestions
  ([`d878002`](https://github.com/jupyter-naas/abi/commit/d87800209b387589148ef547ed101c9842d54090))

- **discovery**: Remote apps carry their tile image (avatar_url)
  ([`fe0947c`](https://github.com/jupyter-naas/abi/commit/fe0947c14e46ea9ab88dd5582f0823d7267f47c8))


## v0.3.0 (2026-11-07)

### Bug Fixes

- A host token names its host, and discovery accepts it from that host only
  ([`f557785`](https://github.com/jupyter-naas/abi/commit/f557785bb242b714fe39d9d724de580aff23e34e))

- Creating a repository never hands over one that exists
  ([`f4fdb93`](https://github.com/jupyter-naas/abi/commit/f4fdb93269d3137c4afc3eab84a8fbcf1595cef1))

- Default manifests grant no admin action; repository ids are plain segments
  ([`c4e8b4f`](https://github.com/jupyter-naas/abi/commit/c4e8b4f72d8583d781adab95bcac902db35477c4))

- Final review round 2
  ([`0eb6cbc`](https://github.com/jupyter-naas/abi/commit/0eb6cbcda98886dc204581e4c91a779407c85f5f))

- Hosts never hold a caller's token; the secret endpoint is an allowlist; no key in logs
  ([`98cefb3`](https://github.com/jupyter-naas/abi/commit/98cefb3be5f00c9b85f90de18d211f0b535abe99))

- Modules on service keys meet the caller checks and kernel catalogs
  ([`872a0d2`](https://github.com/jupyter-naas/abi/commit/872a0d2edd99b1a0dfc2bbae1b772ebd0a747280))

- Platform secrets, fail-closed seals, grants by action and short broker lifetimes
  ([`e5085d0`](https://github.com/jupyter-naas/abi/commit/e5085d09747193155c4b798e4cae5935503b80bf))

- Review round 1 of delegated tokens and API keys
  ([`8fa83a5`](https://github.com/jupyter-naas/abi/commit/8fa83a517556fd85a59ee074efb9a60fa6d5953f))

- The permission scenario end to end in abi dev up
  ([`80146d4`](https://github.com/jupyter-naas/abi/commit/80146d44c8223ac98a9a1c84620276762eafd3ec))

- **core**: Close IAM attachment escalations and a fail-open token scope
  ([`3714748`](https://github.com/jupyter-naas/abi/commit/371474864a149c906b943d6e4446efe9bf775f45))

- **core**: Make check is green: identity_at on the IdentityIAM Protocol, mypy and test guards for
  naas_abi_idp
  ([`c815326`](https://github.com/jupyter-naas/abi/commit/c81532608c17b93d038d0b02b1297b4f45b80912))

- **core**: The call context copy carries the delegation check
  ([`8527c02`](https://github.com/jupyter-naas/abi/commit/8527c024b64d74bfbf624d5d7c4a4029533c47e8))

- **deps**: Install naas-abi-proto and naas-abi-sdk wherever they are imported
  ([`f7685c4`](https://github.com/jupyter-naas/abi/commit/f7685c44230cc7ec34bdbcdbdbb6374d91e4405f))

- **discovery**: Let a rollout change jobs, agents and models
  ([`fdc0f15`](https://github.com/jupyter-naas/abi/commit/fdc0f15eb8ecb6d249864140ca5f9d3a70564505))

- **iam**: Grant only what you hold, review round 1
  ([`77b7bfd`](https://github.com/jupyter-naas/abi/commit/77b7bfda89f2b80d09abe2ea28515864c7266b65))

- **iam**: Keep the permission branch's grant checks where module scopes meet them
  ([`2d98530`](https://github.com/jupyter-naas/abi/commit/2d98530ccb7aa2c2c120f0795428d7d0f5c134b9))

- **iam, core**: Review round 1 of publishers and listing
  ([`8ff2900`](https://github.com/jupyter-naas/abi/commit/8ff29009763ff3cb894ab239972d1b63a35d3b4e))

- **iam, nexus**: Review round 1 of the builder, IAM side
  ([`b1c86ef`](https://github.com/jupyter-naas/abi/commit/b1c86eff29b97e6cc6fd245c3c931d32f2e10696))

- **iam, nexus**: The attach list is IAM's, and whether a policy is known is one read
  ([`951a92d`](https://github.com/jupyter-naas/abi/commit/951a92d770d217f682663461fb57f4814a7662ab))

- **idp**: The admin app administers for the engine's accounts only
  ([`7f2ad73`](https://github.com/jupyter-naas/abi/commit/7f2ad73763800ee498603b0222120651544ab1b1))

- **jobs**: A trigger refused on a retry keeps its run's history and tells waiters
  ([`e84d8a9`](https://github.com/jupyter-naas/abi/commit/e84d8a975f8cf1ef37648cfca9dc28021979d227))

- **jobs**: Keep schedules across restarts and finish runs nothing will retry
  ([`a431fe3`](https://github.com/jupyter-naas/abi/commit/a431fe3cb24a18aee0239eabb081621e3cbe37d5))

- **nats**: End the no-responders retry before the caller's deadline
  ([`32e1099`](https://github.com/jupyter-naas/abi/commit/32e1099ba923fc49e857f5f1957a386bfde8225a))

- **nats**: Retry a transfer open through an engine handover
  ([`47e5e86`](https://github.com/jupyter-naas/abi/commit/47e5e86f2be01785e134a7acb9267b342fc75e69))

- **nexus**: Remote app grants stay narrow, short and out of the logs
  ([`c6064b9`](https://github.com/jupyter-naas/abi/commit/c6064b9721489c157d8f122f6bf37a79f220aceb))

- **nexus**: Remote module apps run sandboxed, under a grant
  ([`2e773d6`](https://github.com/jupyter-naas/abi/commit/2e773d635ba9940604815a14c90812b7adfc16c8))

- **sdk**: Keep the instance id when a discovery lease is lost
  ([`db98a9d`](https://github.com/jupyter-naas/abi/commit/db98a9dd7230a1cdac7c859cac206ce4c0e7bc13))

- **sdk**: Keep triggers for a rollout's new jobs until its host starts
  ([`280068e`](https://github.com/jupyter-naas/abi/commit/280068ee61bf570066d44c3c33d2754b5db0a910))

- **sdk**: Let the deadline bound unstreamed agent runs
  ([`e7428d1`](https://github.com/jupyter-naas/abi/commit/e7428d1cd20f4ba88d0fc0172d76b95782494288))

- **workflows**: A run for a user keeps its bookkeeping the module's own
  ([`2b73462`](https://github.com/jupyter-naas/abi/commit/2b73462fb3fae3eb65b1b061a0525e965c4b5392))

### Build System

- **release**: Release naas-abi-proto and naas-abi-sdk with the other packages
  ([`81b8de1`](https://github.com/jupyter-naas/abi/commit/81b8de17475907d0141f8a81915bf8925b706d45))

### Chores

- Leave the formatting of files this work touches as it was
  ([`f9222f7`](https://github.com/jupyter-naas/abi/commit/f9222f71f465bae2767990c6670218147d7f9079))

### Continuous Integration

- Run every broker suite and fail when nats-server is missing
  ([`31e2049`](https://github.com/jupyter-naas/abi/commit/31e2049b5e950cea4d7c3233edf436b9d22ab92f))

### Documentation

- Caller identity in CallContext (RFC §10 as built, ADR, AGENTS)
  ([`3703ceb`](https://github.com/jupyter-naas/abi/commit/3703cebf44e32d21378eb14eac1adc10fb55d9af))

- IAM service guide, Service Map row, transitional bootstrap ADR
  ([`eb1ce46`](https://github.com/jupyter-naas/abi/commit/eb1ce4612857f4452499d4f27b411682cbb5118c))

- Module scopes, declared catalogs and the upgrade note
  ([`d739301`](https://github.com/jupyter-naas/abi/commit/d73930148c9312a6624717408c80305fce3f0a20))

- Say what things are, not which task built them: stale task numbers and
  ([`c815326`](https://github.com/jupyter-naas/abi/commit/c81532608c17b93d038d0b02b1297b4f45b80912))

### Features

- Discovery and the model registry check the caller's policy
  ([`636b1ac`](https://github.com/jupyter-naas/abi/commit/636b1ac463cde0a23fa06c1a424d2426d91153f3))

- The built-in IdP is served at /idp and read over NATS
  ([`f2f666a`](https://github.com/jupyter-naas/abi/commit/f2f666a6205c96f49b29af7fdb4384ab9fb4f793))

- **cli**: Remote module apps are served through Nexus
  ([`e4b8c0d`](https://github.com/jupyter-naas/abi/commit/e4b8c0d18ca3858c936ddc964fb75602fd69a117))

- **core**: Every kernel call carries a verified CallContext
  ([`c58683b`](https://github.com/jupyter-naas/abi/commit/c58683bfb1e72d4f1c2f34709c33fb62432925ef))

- **core**: IAM over NATS and the SDK, configured and loaded first
  ([`bff3bf6`](https://github.com/jupyter-naas/abi/commit/bff3bf6c0dfc7458cdf6ee671d61f08c3b292a9e))

- **core**: Identity over NATS, in every engine, tested against Zitadel
  ([`33c1bca`](https://github.com/jupyter-naas/abi/commit/33c1bca64dc89807d5a50a8f798ecfbe012376d5))

- **core**: Token exchange, personal and link keys, and revoking a principal's tokens
  ([`d9c698e`](https://github.com/jupyter-naas/abi/commit/d9c698ece1efd46de4464726058a909d0916203e))

- **core, sdk**: Kernel services list their resources, remote modules serve listers
  ([`d1f60fa`](https://github.com/jupyter-naas/abi/commit/d1f60fa78b65fbdcd4e85f9bd33893f65fcc2b3d))

- **core, sdk, cli**: The container of the call in every kernel service
  ([`5f82765`](https://github.com/jupyter-naas/abi/commit/5f82765a103e9c08b1c01fa31d1b1445d28db369))

- **core,sdk**: A delegated token carries the user; the on-behalf-of header is gone
  ([`2826428`](https://github.com/jupyter-naas/abi/commit/282642841efbb4646e7815a45b7b3b462f64a073))

- **engine**: One serving engine per NATS account, shared event and activity storage
  ([`6416192`](https://github.com/jupyter-naas/abi/commit/6416192db46fdcf390928a8cbccb67562b134d5b))

- **iam**: Authorize_declared, the SDK's declared catalogs and require_action
  ([`e967e72`](https://github.com/jupyter-naas/abi/commit/e967e72d025cded4377488de08099319eff47d45))

- **iam**: Grant only what you hold
  ([`5f39192`](https://github.com/jupyter-naas/abi/commit/5f3919264b2788f2f91c04d3b57c01d9af50f060))

- **iam**: Organisation and workspace sets bound users' module scopes and features
  ([`d162b0f`](https://github.com/jupyter-naas/abi/commit/d162b0fe50426c09856b6c76b6df8844902d3724))

- **iam**: Pending grants for invitees and IdP group bindings
  ([`c7cc263`](https://github.com/jupyter-naas/abi/commit/c7cc2630d96ac5e64d430686314f314092cd0879))

- **iam**: Policies and groups owned by an organisation or a workspace
  ([`c575aad`](https://github.com/jupyter-naas/abi/commit/c575aad2effaa1f31bebb55eafdf018558c23d4b))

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

- **nats**: Stop the process when its NATS connection closes for good
  ([`0263240`](https://github.com/jupyter-naas/abi/commit/02632400cf9c7413730825735e3172869be6915a))

- **nexus**: A real API keys page; the engine exchanges an IdP token for a session
  ([`e6f7bce`](https://github.com/jupyter-naas/abi/commit/e6f7bce13cff55fcc623fa31c56f32aaa0db4f90))

- **nexus**: List and serve the apps of remote modules
  ([`c781461`](https://github.com/jupyter-naas/abi/commit/c7814613443767e5bfee96d31ccc88a891b2a679))

- **nexus**: Publishers, resource listing, and nothing lists more than the caller may grant
  ([`71020a3`](https://github.com/jupyter-naas/abi/commit/71020a3422f86390ef6fc5528dcf3c2d31127f7e))

- **nexus**: The API takes sessions, keys and coding keys where each belongs; links are IAM grants
  ([`0803aba`](https://github.com/jupyter-naas/abi/commit/0803aba2f1aadb283420940e32b692f1b6c15249))

- **sdk**: App bodies stream between Nexus and the module
  ([`fadf80f`](https://github.com/jupyter-naas/abi/commit/fadf80fcfd8ef5ed0597fb7716d1dcb22f6cd662))

- **sdk**: Cut module rollouts over without dropping in-flight work
  ([`a9559d9`](https://github.com/jupyter-naas/abi/commit/a9559d9239a6fdff8261a16df0e52426c3b31d1f))

- **sdk**: Modules run on service keys, behind the broker's confinement
  ([`b527fe0`](https://github.com/jupyter-naas/abi/commit/b527fe0fea33adcdabebf67e77f2d7e4cfeda7f5))

- **sdk**: Modules serve web apps over NATS
  ([`4bb50ee`](https://github.com/jupyter-naas/abi/commit/4bb50ee890df443a37bc186f13bf85e0485f0bba))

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

### Testing

- Cover the document and vector store NATS codecs
  ([`73c03ec`](https://github.com/jupyter-naas/abi/commit/73c03ec49418158ffd2c23c1000bf0906c5d6413))


## v0.2.0 (2026-10-26)

### Bug Fixes

- Review findings of the durable workflows task
  ([`f2d12d8`](https://github.com/jupyter-naas/abi/commit/f2d12d8a8e61352e4f06eea466a48ac643a24a3c))

- **remote-modules**: Close review findings on processes and ontologies
  ([`b5312b0`](https://github.com/jupyter-naas/abi/commit/b5312b0ea30719c8a1075c499b98f0ed3efe0548))

- **sdk**: Bound a process's deadline, and answer every describe and cancellation
  ([`e42d345`](https://github.com/jupyter-naas/abi/commit/e42d345f74e3b6b8ca8a206cd9a84f256f46c1b4))

- **sdk**: Type the Workflow/Pipeline bridge's class arguments
  ([`83bf949`](https://github.com/jupyter-naas/abi/commit/83bf9494d08fd3a5777dbfae379be5138a81a46f))

- **sdk**: Workflow review fixes
  ([`9e876b1`](https://github.com/jupyter-naas/abi/commit/9e876b168e63af7cc9457b91b3564335cb6df1e1))

- **workflows**: A parent that times out or fails for good cancels its children
  ([`f4e2cfc`](https://github.com/jupyter-naas/abi/commit/f4e2cfcbd02054f88abec4e242e74e4d826b9138))

- **workflows**: One result encoding for engine and SDK classes
  ([`118b159`](https://github.com/jupyter-naas/abi/commit/118b1590f7936312f80b7c550a8769c3e4566ffc))

### Build System

- **sdk**: Add the workflows extra to uv.lock
  ([`7edd21d`](https://github.com/jupyter-naas/abi/commit/7edd21d8399b23951ed69f7eddd32b88984c9c2c))

### Documentation

- Decisions in AGENTS.md instead of the removed ADR tree
  ([`07369f6`](https://github.com/jupyter-naas/abi/commit/07369f6ade0083273ef6101c832e1b58bafb600f))

- **sdk**: Record remote workflows, pipelines and ontologies, and smoke them
  ([`c4816c4`](https://github.com/jupyter-naas/abi/commit/c4816c486390102ed118dffab3c3c97b0144ef6a))

### Features

- **cli**: SDK workflow, pipeline and integration scaffolds in remote modules
  ([`f970c2e`](https://github.com/jupyter-naas/abi/commit/f970c2e9331d6691953d37d4bed8e0ae2048e9e6))

- **sdk**: Build_processes() so an agent built in on_initialized gets workflow and pipeline tools
  ([`01c8d74`](https://github.com/jupyter-naas/abi/commit/01c8d744b6b2c04e96fec8c290755b945233747e))

- **sdk**: Durable workflows on the jobs runtime
  ([`479b06b`](https://github.com/jupyter-naas/abi/commit/479b06b483a909124154e5a563592e8466bc3a80))

- **sdk**: Run remote workflows and pipelines as jobs
  ([`290dc66`](https://github.com/jupyter-naas/abi/commit/290dc66602b1f303c5cd3fc051f04b9572235d29))

- **sdk**: Serve remote workflows and pipelines over NATS
  ([`bed4846`](https://github.com/jupyter-naas/abi/commit/bed48466bfb474023976c8f644cbe7bc2b1d5c59))

- **sdk**: Workflows, pipelines and integrations in remote modules
  ([`e3b6602`](https://github.com/jupyter-naas/abi/commit/e3b6602dc40f191894f2185755b9bcb39c60a50b))

- **triple-store**: Load remote module ontologies into the schema graph
  ([`90b1795`](https://github.com/jupyter-naas/abi/commit/90b179511f642035796cc36a4aea3ef16bcc6466))

### Refactoring

- Commit staged changes for various libs and apps
  ([`3c52466`](https://github.com/jupyter-naas/abi/commit/3c5246681dfe4a341e18c43897439f1e8989e676))

- **workflows**: Core's sync workflows reuse the SDK's declaration
  ([`dcfd468`](https://github.com/jupyter-naas/abi/commit/dcfd4684a3e12ce6fa03c6b75973ae04410d2be7))

### Testing

- **sdk**: Workflow-class tests skip where the workflows extra is missing
  ([`7d9a313`](https://github.com/jupyter-naas/abi/commit/7d9a313bb4833561cf96cb66568f39d5b8bc5648))


## v0.1.1 (2026-10-21)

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


## v0.1.0 (2026-10-20)

- Initial Release
