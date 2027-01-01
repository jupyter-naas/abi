# CHANGELOG

## Next release: the stop of all agents

- **agent_session**: `StopAllAgentsRequest`/`Response`,
  `AllowAgentsAgainRequest`/`Response`, `AgentsStopRequest`/`Response`,
  `ListLiveRequest`/`Response` and `AgentsStop`. New messages only: no field number
  changes, and `contract_major` stays 1.

## Next release: a task read without its page

- **work**: `GetTaskRequest.card_only` (field 3): the task alone, for a caller that
  checks it before a change. An older server gives the whole page. A new field only:
  no field number changes, and `contract_major` stays 1.

## Next release: a project says that its branches are protected

- **work**: `Project.protected` (field 15): the forge protects each branch the
  project's tasks land on, by its last answer. False with no `unprotected`: not known
  yet. A new field only: no field number changes, and `contract_major` stays 1.

## Next release: the engine revokes the git token of a person who left

- **source_control**: `RevokeGitTokenRequest.holder` (field 3): the principal whose
  token it is, for the engine's own account alone. A new field only: no field number
  changes, and `contract_major` stays 1. An older owner ignores it, and answers that
  the caller has no forge user: nothing is revoked, and the engine tries again.

## Next release: an agent stopped, a run that waits for a place

- **agent_session**: `StopRequest`/`Response` on `abi.svc.agent_session.v1.stop`.
- **work**: `TaskRun.ahead` (field 11), set while `status` is `waiting`: how many
  starts are ahead of this one. New messages and a new field only: no field number
  changes, and `contract_major` stays 1.

## Next release: the waits another service takes

- **agent_session**: `RequestRef.taken` (field 3): the work service took the
  wait of that open request as it opened, and the session opened no "Needs you"
  item for it. A new field only: no field number changes, and `contract_major`
  stays 1.

## Next release: terminal takeover of an agent session

- **agent_session**: `TakeOverRequest`/`Response`, `GiveBackRequest`/`Response`
  and `AttachTerminalRequest`/`Response` on `abi.svc.agent_session.v1.take_over`,
  `give_back` and `attach_terminal`. A terminal tab's frames are app.v1
  `WebSocketFrame` on stream inboxes, with JSON control messages in text frames.
  `TerminalLease` and `AgentSession.lease` (field 24); `ProfileView.terminal`
  (field 4). New messages and fields only: no field number changes, and
  `contract_major` stays 1.

## Next release: WebSockets for module apps

- **app**: `WebSocketOpen` and `WebSocketAccepted` open a WebSocket to a remote
  module's app, on `abi.mod.<project>.<sa>.<instance_id>.app.<name>.ws` (request and
  reply). `WebSocketFrame`, `FramePull` and `FrameBatch` move its frames as pulled
  batches in the two directions. New messages only: no field number changes, and
  `contract_major` stays 1.
- **document**: `IndexSpec` (`equal`, `sort`) and `CollectionSpec.indexes` (field 5)
  declare compound indexes: equality fields, then one sort field. A new message and
  a new repeated field only: no field number changes, and `contract_major` stays 1.
- **agent_session**: `ContentBlock` takes a `resource_link` (`uri` 3, `name` 4,
  `mime_type` 5, `size` 6): a prompt links to a file of the session. The new
  `AddFile` message is the metadata of the "add_file" transfer, an upload that
  writes a person's file into the session's sandbox. New fields and a new message
  only: no field number changes, and `contract_major` stays 1.

<!-- version list -->

## v0.16.0 (2026-12-27)

### Features

- **core**: Figures computed in the store for documents and the activity log
  ([#2312](https://github.com/jupyter-naas/abi/pull/2312),
  [`0fdf7e1`](https://github.com/jupyter-naas/abi/commit/0fdf7e1b17ed502fbb8bb2caf953b67aaf9c7744))

### Refactoring

- **core**: One definition of the index an aggregate names
  ([#2312](https://github.com/jupyter-naas/abi/pull/2312),
  [`012ff2c`](https://github.com/jupyter-naas/abi/commit/012ff2cb27a48c5819c3c97dee55efa2e0d0557d))


## v0.15.0 (2026-12-23)

### Bug Fixes

- **core**: The moved head travels in error_detail; SDK conditional writes
  ([#2201](https://github.com/jupyter-naas/abi/pull/2201),
  [`fd22a52`](https://github.com/jupyter-naas/abi/commit/fd22a5201a2442e39a0b679e098698a226acef97))

### Features

- **core**: Source control writes conditional on the branch head
  ([#2201](https://github.com/jupyter-naas/abi/pull/2201),
  [`2a8f28c`](https://github.com/jupyter-naas/abi/commit/2a8f28cf91817056b1d97ba0604a76f5e4c3ae6a))


## v0.14.0 (2026-12-17)

### Features

- **nexus**: A third-party app signs a person in through the IdP and calls /api/v1 as them
  ([#2051](https://github.com/jupyter-naas/abi/pull/2051),
  [`d669e6e`](https://github.com/jupyter-naas/abi/commit/d669e6e9093f92d0c8714bfeb7b2b64694f64061))


## v0.13.1 (2026-12-15)

### Bug Fixes

- **iam**: Resolve_user over NATS, so the importers run beside a serving engine
  ([#2011](https://github.com/jupyter-naas/abi/pull/2011),
  [`5988a5d`](https://github.com/jupyter-naas/abi/commit/5988a5de91a6a3563652eb9990fb5704c59c2afb))


## v0.13.0 (2026-12-15)

### Features

- **core**: Event log append_many, and IAM's action event types
  ([#1865](https://github.com/jupyter-naas/abi/pull/1865),
  [`133d097`](https://github.com/jupyter-naas/abi/commit/133d0971abb8190ae193ec14cc0a11470d563dfb))

- **core**: Every IAM action an ontology process type, linked to its event types
  ([#1863](https://github.com/jupyter-naas/abi/pull/1863),
  [`595963d`](https://github.com/jupyter-naas/abi/commit/595963d46ff905ab5058862c5a278f5f44e9b99d))

- **iam**: Log actions at enforcement, load core ontologies at start
  ([#1865](https://github.com/jupyter-naas/abi/pull/1865),
  [`31cebaa`](https://github.com/jupyter-naas/abi/commit/31cebaa3f9032aa8fb37fe5c03f87c5324c87e44))


## v0.12.0 (2026-12-14)

### Features

- **proto**: Carry Nexus's drives decision with app requests
  ([`93f908f`](https://github.com/jupyter-naas/abi/commit/93f908f0c919a3ccdfaf00b37873efff19ca63ff))


## v0.11.0 (2026-12-11)

### Features

- **proto**: Maps digest in ModuleDescriptor, MapsManifests request
  ([`19609bb`](https://github.com/jupyter-naas/abi/commit/19609bbd86aeac8a15dac824c944c95cb933e8b7))


## v0.10.1 (2026-12-09)

### Bug Fixes

- **core**: Query_across over NATS is one transfer session
  ([#1916](https://github.com/jupyter-naas/abi/pull/1916),
  [`30a1329`](https://github.com/jupyter-naas/abi/commit/30a13294e5d3d5625845b37616bb8b8d939718c2))


## v0.10.0 (2026-12-08)

### Features

- **core**: A wrong embedding model of a filled collection can be corrected
  ([`931098a`](https://github.com/jupyter-naas/abi/commit/931098acf00e5f6ae42d2e0a5c2ae64820ab0e73))

- **core**: Record_many, a batch in one call with one authorization per actor
  ([#1817](https://github.com/jupyter-naas/abi/pull/1817),
  [`add6ea0`](https://github.com/jupyter-naas/abi/commit/add6ea0d5d14fec41c90f8dc13dedc1d5d9603b5))

- **document**: Put_batch, a list of writes in one transaction
  ([#1847](https://github.com/jupyter-naas/abi/pull/1847),
  [`65b3b56`](https://github.com/jupyter-naas/abi/commit/65b3b5675c635c3998ca5e0bc000447db708e871))


## v0.9.0 (2026-12-04)

### Features

- **proto**: List objects recursively with sizes and limits
  ([`199c76b`](https://github.com/jupyter-naas/abi/commit/199c76b55ee0a3aab6bd67f4e28a06b279be77a2))


## v0.8.0 (2026-12-03)

### Code Style

- **vector-store**: Format the collection model tests
  ([`9d034c9`](https://github.com/jupyter-naas/abi/commit/9d034c9a3c82e37388f137e245faf88176984738))

### Features

- **vector-store**: A collection's embedding model is an attribute of the collection
  ([`1c5c076`](https://github.com/jupyter-naas/abi/commit/1c5c0764178633a3e1a3f32cb70f7e10f582927a))

- **vector-store**: A first embedding model is declared on a filled collection
  ([`5071783`](https://github.com/jupyter-naas/abi/commit/5071783fcddce7ab06d192cfac5c90570472bb9d))

- **vector-store**: Keyword search travels over NATS
  ([`a6811b7`](https://github.com/jupyter-naas/abi/commit/a6811b70b5223ed2ff1eb684a6d86b40d3f0b344))

- **vector_store**: One metadata, no nested payload; older points read back whole
  ([#1749](https://github.com/jupyter-naas/abi/pull/1749),
  [`cf4c8f7`](https://github.com/jupyter-naas/abi/commit/cf4c8f7db05ac89ce2b767e24650ce71e87a6608))


## v0.7.0 (2026-12-02)

### Features

- **dataset**: Table history and stats (last change, size) in the port and the Nexus API
  ([#1687](https://github.com/jupyter-naas/abi/pull/1687),
  [`7812ae7`](https://github.com/jupyter-naas/abi/commit/7812ae7cc82695dde290d4a23c3e635f9e15b613))


## v0.6.1 (2026-11-27)

### Bug Fixes

- **iam**: An organization's people see it, and nothing it holds
  ([`a4b93eb`](https://github.com/jupyter-naas/abi/commit/a4b93eba8d7553aadb4a5955136991bc658a2d35))


## v0.6.0 (2026-11-25)

### Features

- **proto**: A group's description
  ([`b4d8162`](https://github.com/jupyter-naas/abi/commit/b4d816218e470b806d6dd7ac052f66993f26adac))


## v0.5.0 (2026-11-23)

### Chores

- Maintenance across core, nexus, marketplace and deploy templates
  ([`232291c`](https://github.com/jupyter-naas/abi/commit/232291c110f3961bfeabc00fbcc3db6c1dc72537))

### Features

- **iam**: Membership groups and the ${my workspaces} scope
  ([#1584](https://github.com/jupyter-naas/abi/pull/1584),
  [`ae12cc4`](https://github.com/jupyter-naas/abi/commit/ae12cc444fd44d2c67a3ca506846deee1ab9c97c))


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

- Hosts never hold a caller's token; the secret endpoint is an allowlist; no key in logs
  ([`98cefb3`](https://github.com/jupyter-naas/abi/commit/98cefb3be5f00c9b85f90de18d211f0b535abe99))

- Invitations review round 1: owner invites, shared grants, rollbacks, bindings and sign-in claim
  ([`3f2116c`](https://github.com/jupyter-naas/abi/commit/3f2116ca915296bd8ab4b942b82fb069da66d2f4))

- **iam**: Keep the permission branch's grant checks where module scopes meet them
  ([`2d98530`](https://github.com/jupyter-naas/abi/commit/2d98530ccb7aa2c2c120f0795428d7d0f5c134b9))

- **iam**: No role widens on a stale catalog; old feature policies stay until moved
  ([`ebdefa5`](https://github.com/jupyter-naas/abi/commit/ebdefa5a1463d34d40e74a4d8a6425c31aa5be47))

- **iam, nexus**: Review round 1 of the builder, IAM side
  ([`b1c86ef`](https://github.com/jupyter-naas/abi/commit/b1c86eff29b97e6cc6fd245c3c931d32f2e10696))

- **iam, nexus**: The attach list is IAM's, and whether a policy is known is one read
  ([`951a92d`](https://github.com/jupyter-naas/abi/commit/951a92d770d217f682663461fb57f4814a7662ab))

- **idp**: The admin app administers for the engine's accounts only
  ([`7f2ad73`](https://github.com/jupyter-naas/abi/commit/7f2ad73763800ee498603b0222120651544ab1b1))

### Build System

- **release**: Release naas-abi-proto and naas-abi-sdk with the other packages
  ([`81b8de1`](https://github.com/jupyter-naas/abi/commit/81b8de17475907d0141f8a81915bf8925b706d45))

### Documentation

- Caller identity in CallContext (RFC §10 as built, ADR, AGENTS)
  ([`3703ceb`](https://github.com/jupyter-naas/abi/commit/3703cebf44e32d21378eb14eac1adc10fb55d9af))

### Features

- Discovery and the model registry check the caller's policy
  ([`636b1ac`](https://github.com/jupyter-naas/abi/commit/636b1ac463cde0a23fa06c1a424d2426d91153f3))

- **core**: Engine tokens, service keys, module manifests and broker confinement
  ([`5427041`](https://github.com/jupyter-naas/abi/commit/54270410aee2bcba731e258f8008492060e50140))

- **core**: IAM over NATS and the SDK, configured and loaded first
  ([`bff3bf6`](https://github.com/jupyter-naas/abi/commit/bff3bf6c0dfc7458cdf6ee671d61f08c3b292a9e))

- **core**: Identity over NATS, in every engine, tested against Zitadel
  ([`33c1bca`](https://github.com/jupyter-naas/abi/commit/33c1bca64dc89807d5a50a8f798ecfbe012376d5))

- **core**: Source control and coding environments authorize; bug (b) fixed
  ([`0c57b78`](https://github.com/jupyter-naas/abi/commit/0c57b786e7c8cc47467358a58e59fba5b88c0ccc))

- **core**: Token exchange, personal and link keys, and revoking a principal's tokens
  ([`d9c698e`](https://github.com/jupyter-naas/abi/commit/d9c698ece1efd46de4464726058a909d0916203e))

- **core,sdk**: A delegated token carries the user; the on-behalf-of header is gone
  ([`2826428`](https://github.com/jupyter-naas/abi/commit/282642841efbb4646e7815a45b7b3b462f64a073))

- **iam**: Authorize_declared, the SDK's declared catalogs and require_action
  ([`e967e72`](https://github.com/jupyter-naas/abi/commit/e967e72d025cded4377488de08099319eff47d45))

- **iam**: Catalogs flag what the roles leave out; core generates no feature policy
  ([`5665f0e`](https://github.com/jupyter-naas/abi/commit/5665f0ed164917404d9a0015e132c86c947769b7))

- **iam**: Grant only what you hold
  ([`5f39192`](https://github.com/jupyter-naas/abi/commit/5f3919264b2788f2f91c04d3b57c01d9af50f060))

- **iam**: Module scopes, and catalogs modules declare
  ([`cf8bb87`](https://github.com/jupyter-naas/abi/commit/cf8bb87d9eaa5271b15ef216385454920615e0d8))

- **iam**: Organisation and workspace sets bound users' module scopes and features
  ([`d162b0f`](https://github.com/jupyter-naas/abi/commit/d162b0fe50426c09856b6c76b6df8844902d3724))

- **iam**: Pending grants for invitees and IdP group bindings
  ([`c7cc263`](https://github.com/jupyter-naas/abi/commit/c7cc2630d96ac5e64d430686314f314092cd0879))

- **iam**: Policies and groups owned by an organisation or a workspace
  ([`c575aad`](https://github.com/jupyter-naas/abi/commit/c575aad2effaa1f31bebb55eafdf018558c23d4b))

- **iam**: Resource names are container paths
  ([`bcce809`](https://github.com/jupyter-naas/abi/commit/bcce809bd35b037056e72456b42594d852c2b872))

- **iam**: Sets removed; no built-in role holds a module scope
  ([`84633ff`](https://github.com/jupyter-naas/abi/commit/84633ff9b12598155200da3286b50d89e9fcdbb8))

- **iam**: Sub-policies, a policy narrowed by its parent read live
  ([`ac30519`](https://github.com/jupyter-naas/abi/commit/ac30519d7cdd6ac3d6dfd2fa910155c191f2942d))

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

- **nats**: Discovery declares and authorizes module apps
  ([`51614e6`](https://github.com/jupyter-naas/abi/commit/51614e668540da621f386a1cc7d166c6c893173e))

- **sdk**: App bodies stream between Nexus and the module
  ([`fadf80f`](https://github.com/jupyter-naas/abi/commit/fadf80fcfd8ef5ed0597fb7716d1dcb22f6cd662))

- **sdk**: Cut module rollouts over without dropping in-flight work
  ([`a9559d9`](https://github.com/jupyter-naas/abi/commit/a9559d9239a6fdff8261a16df0e52426c3b31d1f))


## v0.2.0 (2026-10-26)

### Features

- **discovery**: Declare and authorize remote workflows and pipelines
  ([`c695729`](https://github.com/jupyter-naas/abi/commit/c695729215aa1bc644c4d30bbeff687e796fbb17))

- **proto**: Job kind, schemas and trigger input in discovery descriptors
  ([`a2bd861`](https://github.com/jupyter-naas/abi/commit/a2bd8616501174f8f7fadf42f71e560c88585209))

- **triple-store**: Load remote module ontologies into the schema graph
  ([`90b1795`](https://github.com/jupyter-naas/abi/commit/90b179511f642035796cc36a4aea3ef16bcc6466))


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
