# CHANGELOG

<!-- version list -->

## v7.1.0 (2026-12-28)

### Features

- **model-registry**: Defaults with their provider and backups
  ([#1101](https://github.com/jupyter-naas/abi/pull/1101),
  [`87b059a`](https://github.com/jupyter-naas/abi/commit/87b059a6182c12019840d90a2f34712e0c33ca68))

- **model-registry**: Transcription and speech models, served to Nexus voice
  ([#1101](https://github.com/jupyter-naas/abi/pull/1101),
  [`730a3c1`](https://github.com/jupyter-naas/abi/commit/730a3c107724379b974fc6019c328ae078c47721))


## v7.0.1 (2026-12-27)

### Bug Fixes

- **cli**: Keep the config overlay when r restarts abi dev up
  ([`12cd724`](https://github.com/jupyter-naas/abi/commit/12cd724a6a0f618c23d618b47f2d417b4401608e))

- **cli**: Leave nothing running when abi dev up quits during a restart
  ([`4121ba9`](https://github.com/jupyter-naas/abi/commit/4121ba9ad275d64180214b2385dce4006fbd7eb2))

- **cli**: Restart abi dev up the way it started
  ([`b86f96b`](https://github.com/jupyter-naas/abi/commit/b86f96b8101c0883ce74f596e6a3099f21aa4e42))


## v7.0.0 (2026-12-27)

### Bug Fixes

- **cli**: Say on a Dokploy deploy without NATS that nothing schedules work
  ([#1335](https://github.com/jupyter-naas/abi/pull/1335),
  [`08774ff`](https://github.com/jupyter-naas/abi/commit/08774ffdd754ccbfb9d85fd192c504f2164fef6e))

### Documentation

- **core**: The CLI and its stacks no longer start the Dagster app
  ([#1335](https://github.com/jupyter-naas/abi/pull/1335),
  [`6006b77`](https://github.com/jupyter-naas/abi/commit/6006b770400e90ff65d307e65efdf4794a27e141))

### Features

- **cli**: Remove Dagster from the dev CLI, the deploy stacks and the scaffolds
  ([`0e41f60`](https://github.com/jupyter-naas/abi/commit/0e41f60f54b13ded7c44d40cb076d96f37ec89b8))

### Refactoring

- **cli**: Drop the leftovers of the Dagster service
  ([#1335](https://github.com/jupyter-naas/abi/pull/1335),
  [`f58c02a`](https://github.com/jupyter-naas/abi/commit/f58c02ae89a1d27a58833eac9ce0d90f7f1bff16))

### Breaking Changes

- **cli**: A project without a `nats:` block no longer has anything that runs its Dagster
  orchestrations or dataset maintenance. Move it to NATS, or run `dagster dev -m
  naas_abi_core.apps.dagster.dagster` yourself.


## v6.6.1 (2026-12-26)

### Bug Fixes

- **chatgpt**: Add the GPT-6 replacements of the retired GPT-5 models
  ([`688d02d`](https://github.com/jupyter-naas/abi/commit/688d02d14faf780c4ba016888d5f522bc4a1230c))


## v6.6.0 (2026-12-26)

### Features

- **nexus**: A deployment chooses the features a new workspace starts with
  ([#1936](https://github.com/jupyter-naas/abi/pull/1936),
  [`8e04e80`](https://github.com/jupyter-naas/abi/commit/8e04e8095362c975de4864c28028a53e11ed8711))

- **nexus**: An organization chooses the features its new workspaces start with
  ([#1936](https://github.com/jupyter-naas/abi/pull/1936),
  [`12a37ff`](https://github.com/jupyter-naas/abi/commit/12a37ffe60b5c3ba0e792f0bfda0d738d8163721))


## v6.5.0 (2026-12-25)

### Features

- **nexus**: A manifest says how its app opens, and /login.html is for portals alone
  ([#2297](https://github.com/jupyter-naas/abi/pull/2297),
  [`493ab49`](https://github.com/jupyter-naas/abi/commit/493ab49b333559232fa84eb593d295bbabbb86fb))


## v6.4.0 (2026-12-25)

### Bug Fixes

- **nexus**: Allow chroot in the seccomp profile when the container drops CAP_SYS_CHROOT
  ([#2281](https://github.com/jupyter-naas/abi/pull/2281),
  [`b1585b2`](https://github.com/jupyter-naas/abi/commit/b1585b2ef8f26eeedcbb7a0505703fecfb7ca249))

### Refactoring

- **nexus**: Ship the seccomp profile with the CLI's deploy templates
  ([#2281](https://github.com/jupyter-naas/abi/pull/2281),
  [`0a123d9`](https://github.com/jupyter-naas/abi/commit/0a123d9cc321e86206d6189d0c957bd4f663025f))


## v6.3.0 (2026-12-23)

### Bug Fixes

- **cli**: Find Playwright's headless shell under either of its names
  ([#2201](https://github.com/jupyter-naas/abi/pull/2201),
  [`1cdd637`](https://github.com/jupyter-naas/abi/commit/1cdd63775080c8353d289beb7eda10093fca4a39))

- **cli**: Import the Chromium helpers by name, so mypy keeps the cli package's commands
  ([`25ead52`](https://github.com/jupyter-naas/abi/commit/25ead5231e9e5b54a2332eabba6088b49c254492))

- **core**: The moved head travels in error_detail; SDK conditional writes
  ([#2201](https://github.com/jupyter-naas/abi/pull/2201),
  [`fd22a52`](https://github.com/jupyter-naas/abi/commit/fd22a5201a2442e39a0b679e098698a226acef97))

- **nexus**: A non-root API without user namespaces renders without the sandbox, logged
  ([`b390475`](https://github.com/jupyter-naas/abi/commit/b390475d5391b5d27de0065c5db2fa7e76578f45))

- **nexus**: Chromium in the repository's two API images
  ([#2201](https://github.com/jupyter-naas/abi/pull/2201),
  [`e9fc6f1`](https://github.com/jupyter-naas/abi/commit/e9fc6f14f5cdfcfa5131ba64fe52607c55848e6f))

### Build System

- Lock pyshacl, the new dependency of naas-abi, in its own and the CLI's locks
  ([#2202](https://github.com/jupyter-naas/abi/pull/2202),
  [`93d9f62`](https://github.com/jupyter-naas/abi/commit/93d9f6214240d223f0a15c9c7325e7bce9d100f9))

### Chores

- Keep the lock files as they were ([#2201](https://github.com/jupyter-naas/abi/pull/2201),
  [`93ae3d1`](https://github.com/jupyter-naas/abi/commit/93ae3d1ea8bbebbdd22bc6a077209a0ea0b0f397))

- **deps**: Lock playwright for naas-abi-cli, which installs naas-abi
  ([#2205](https://github.com/jupyter-naas/abi/pull/2205),
  [`1e908b4`](https://github.com/jupyter-naas/abi/commit/1e908b40de16da070daa04241f5f1c9f3567613b))

### Features

- **cli**: Chromium for the Slides render check in the project and deploy templates
  ([`2d2d764`](https://github.com/jupyter-naas/abi/commit/2d2d7646e8d193ed310c2b0bb9de36f46f740c02))

- **nexus**: Native PPTX of a slides deck on a themed master, its PDF and the parity gate
  ([#2208](https://github.com/jupyter-naas/abi/pull/2208),
  [`54385b4`](https://github.com/jupyter-naas/abi/commit/54385b42fcf143c2bf650c3db2613bc75a34520d))

### Refactoring

- **nexus**: Retire the Coder sidecar from Slides
  ([`3f9164a`](https://github.com/jupyter-naas/abi/commit/3f9164a97c9981deaf5dc462f90c2a63127f87d2))


## v6.2.1 (2026-12-21)

### Bug Fixes

- **nexus**: Convert an organization's older access into an allow-list at start
  ([#2141](https://github.com/jupyter-naas/abi/pull/2141),
  [`b35ad15`](https://github.com/jupyter-naas/abi/commit/b35ad15e06db526b884ba9ea4bf39bffddaf4b84))


## v6.2.0 (2026-12-17)

### Features

- **nexus**: The platform has a domain; the ontology namespace follows it
  ([#1715](https://github.com/jupyter-naas/abi/pull/1715),
  [`0d4bd53`](https://github.com/jupyter-naas/abi/commit/0d4bd537ec39c746037395530fe8def3164339c6))


## v6.1.0 (2026-12-17)

### Bug Fixes

- **cli**: Abi dev keeps Jaeger traces on disk for 7 days
  ([`72ebe89`](https://github.com/jupyter-naas/abi/commit/72ebe891b1b038cdbe3f3f1bd392ffdcce53ebe4))

- **cli**: Keep Jaeger store paths readable outside the BMP
  ([`a2dac6d`](https://github.com/jupyter-naas/abi/commit/a2dac6deda2baf866b408a84440b1270498df145))

- **stack**: Keep Jaeger on a network of its own, check ui_url on Dokploy
  ([`fe3f35e`](https://github.com/jupyter-naas/abi/commit/fe3f35e6d183408f3207078ec0aa4847ee26e7ab))

- **stack**: Put Dagster on the tracing network
  ([`49f7bb9`](https://github.com/jupyter-naas/abi/commit/49f7bb9c5dbef18fe63e27b14add53dc81b9968b))

### Features

- **stack**: Jaeger service with traces on disk in the Docker stacks
  ([`80a8bf4`](https://github.com/jupyter-naas/abi/commit/80a8bf4e3be90a83b53b065f08853802b4f346cd))


## v6.0.0 (2026-12-16)

### Features

- **cli**: Stop generating ABI_API_KEY and remove it from configs and CI
  ([`2c74b1b`](https://github.com/jupyter-naas/abi/commit/2c74b1b5e60b779d76700d87e73b175aa87841bb))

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


## v5.3.0 (2026-12-14)

### Features

- **sdk**: Read the workspace drives decision Nexus sends with an app request
  ([`95be30d`](https://github.com/jupyter-naas/abi/commit/95be30d0657a850546eaa05d5bdaa3a3082286a7))


## v5.2.2 (2026-11-27)

### Bug Fixes

- **idp**: The engine readies the built-in IdP at boot, no step after start
  ([`00303fb`](https://github.com/jupyter-naas/abi/commit/00303fb04d54916e2d0c8bed9e9695d6feb38bf0))


## v5.2.1 (2026-11-27)

### Bug Fixes

- **cli**: Give the generated abi service its public API_URL
  ([`b3b3f33`](https://github.com/jupyter-naas/abi/commit/b3b3f33b6e321306c628fc8e5326d2260d87c6c4))


## v5.2.0 (2026-11-23)

### Features

- **nexus**: Move per-person attachments to the groups model at start
  ([#1587](https://github.com/jupyter-naas/abi/pull/1587),
  [`d04e52f`](https://github.com/jupyter-naas/abi/commit/d04e52f634b2d0c9404d27bd413491fc7fab56de))

- **nexus**: The access move applies at start and reports after
  ([`109d384`](https://github.com/jupyter-naas/abi/commit/109d38497dbfdf072e2ebdd543c69f17b0e97d35))

- **nexus-api**: People flows give a level and groups at the platform, org and workspace
  ([#1589](https://github.com/jupyter-naas/abi/pull/1589),
  [`48da1d2`](https://github.com/jupyter-naas/abi/commit/48da1d27c18f90a76098a0dc2fb0c67abed515ac))


## v5.1.0 (2026-11-20)

### Bug Fixes

- **tools,cli**: Agent admin invite tools and the CLI on the people routes
  ([`ed60399`](https://github.com/jupyter-naas/abi/commit/ed60399ef1810a5662999922243ca2ec2f460032))

### Features

- **nexus**: Configured users are invited people of their provider
  ([#1570](https://github.com/jupyter-naas/abi/pull/1570),
  [`ed6a47d`](https://github.com/jupyter-naas/abi/commit/ed6a47db2f75ae30f918a880c0e45674b2ce5afc))

- **nexus**: Pending invitations become invited users
  ([#1570](https://github.com/jupyter-naas/abi/pull/1570),
  [`6ec2bd5`](https://github.com/jupyter-naas/abi/commit/6ec2bd50163bbb4f55784577c234072d4ba864de))


## v5.0.1 (2026-11-19)

### Bug Fixes

- **cli**: Abi dev up --with-nats runs the built-in IdP without a nats: block
  ([`f130377`](https://github.com/jupyter-naas/abi/commit/f1303778f1bd298383822cffc40a03adb523caa1))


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


## v3.3.4 (2026-11-18)

### Bug Fixes

- **api**: No auto-reload by default, uvicorn log level of its own
  ([`27b2f69`](https://github.com/jupyter-naas/abi/commit/27b2f69e5f53fed06a17f92e0f8316229025bb70))

- **dev**: Abi dev up keeps the API's auto-reload
  ([`d492a69`](https://github.com/jupyter-naas/abi/commit/d492a69b0c81eb3934e67ae4e6bb32cbf218d7d1))

### Chores

- Maintenance across core, nexus, marketplace and deploy templates
  ([`232291c`](https://github.com/jupyter-naas/abi/commit/232291c110f3961bfeabc00fbcc3db6c1dc72537))


## v3.3.3 (2026-11-16)

### Bug Fixes

- **core, cli**: Keep the engine's own secrets out of the compose .env
  ([`a62d8f7`](https://github.com/jupyter-naas/abi/commit/a62d8f7dea8189c67640650d86ec599b50b2d4bf))

- **core, cli**: Repair .env only where the adapter's config is known
  ([`467b301`](https://github.com/jupyter-naas/abi/commit/467b3014f4224d8dd0e024723930e4ef1057a221))


## v3.3.2 (2026-11-16)

### Bug Fixes

- **cli**: Abi deploy local builds Fuseki 5.6.0 instead of pulling 5.1.0
  ([`b8956be`](https://github.com/jupyter-naas/abi/commit/b8956be1d79a64e886e4174966c67de22acdc085))


## v3.3.1 (2026-11-10)

### Bug Fixes

- **cli**: The git author labels terminal events and never bounds the engine's access
  ([`18eacf4`](https://github.com/jupyter-naas/abi/commit/18eacf479193ef2be464e39bd71e6aecf4e7b6bf))

### Testing

- **cli**: Local operator tests no longer depend on the machine's git identity
  ([`31bb132`](https://github.com/jupyter-naas/abi/commit/31bb1325fb32a09227997984214b795731588dd5))


## v3.3.0 (2026-11-07)

### Bug Fixes

- Hosts never hold a caller's token; the secret endpoint is an allowlist; no key in logs
  ([`98cefb3`](https://github.com/jupyter-naas/abi/commit/98cefb3be5f00c9b85f90de18d211f0b535abe99))

- Invitations review round 1: owner invites, shared grants, rollbacks, bindings and sign-in claim
  ([`3f2116c`](https://github.com/jupyter-naas/abi/commit/3f2116ca915296bd8ab4b942b82fb069da66d2f4))

- Nexus signs its own NATS calls and follows the dev ports; docs for the built-in IdP
  ([`5a1b814`](https://github.com/jupyter-naas/abi/commit/5a1b81421d229ebb80e2043e8a3c38755583f872))

- **cli**: A new project mails the sign-in code to a file in dev
  ([`9f20844`](https://github.com/jupyter-naas/abi/commit/9f20844af54b3c8534e9b37011e51fc4588d2943))

- **cli**: Abi dev up no longer hangs telling a broker nobody listens on
  ([`9dd5663`](https://github.com/jupyter-naas/abi/commit/9dd56630de6fb982aa412538f80359d639499d9d))

- **deps**: Install naas-abi-proto and naas-abi-sdk wherever they are imported
  ([`f7685c4`](https://github.com/jupyter-naas/abi/commit/f7685c44230cc7ec34bdbcdbdbb6374d91e4405f))

- **idp**: Review round 1: cookie clearing, credentials changes, shared client addresses, relying
  parties of the route
  ([`309dc8e`](https://github.com/jupyter-naas/abi/commit/309dc8eaa7e7eb18cd47164ae65b5bb493bf6084))

- **nexus**: Remote module apps run sandboxed, under a grant
  ([`2e773d6`](https://github.com/jupyter-naas/abi/commit/2e773d635ba9940604815a14c90812b7adfc16c8))

### Chores

- Make check-core pass after the main merge
  ([`6ccdeb5`](https://github.com/jupyter-naas/abi/commit/6ccdeb51cc33e6a4ffd5995a1e9ef672c5e9e11e))

- **config**: The project templates and root configs drop role_baseline
  ([`3479ae5`](https://github.com/jupyter-naas/abi/commit/3479ae540d6fedecf6f57bb8d56247a716810da4))

### Code Style

- Fix the 25 ruff findings that fail make check
  ([`ba278ad`](https://github.com/jupyter-naas/abi/commit/ba278ad305e093301c4b24c857a1c3cecaa6ebc8))

### Documentation

- NATS is the default for new projects and modules
  ([`2b5a9f6`](https://github.com/jupyter-naas/abi/commit/2b5a9f6fe971d60fcd201b780d8405b96776fdb3))

- Point workflow documentation at durable workflows and remote classes
  ([`029846a`](https://github.com/jupyter-naas/abi/commit/029846a2c7340f39e561be0de8e40d8b386f0021))

### Features

- Discovery and the model registry check the caller's policy
  ([`636b1ac`](https://github.com/jupyter-naas/abi/commit/636b1ac463cde0a23fa06c1a424d2426d91153f3))

- Invite UI, pending invitations, IdP group bindings and abi iam invite
  ([`031e619`](https://github.com/jupyter-naas/abi/commit/031e61946eec043434bea8d7bae03b20ec2203ad))

- **agent**: Run the agent memory migration and pruning as engine jobs
  ([`2eafaf5`](https://github.com/jupyter-naas/abi/commit/2eafaf5a55225cdf41d5a640de8c23550cddbabb))

- **cli**: Abi dev up and the Docker templates run the built-in IdP
  ([`e56eaa5`](https://github.com/jupyter-naas/abi/commit/e56eaa53be5ff9b27acd083dc5e85b948aab7ae0))

- **cli**: Abi dev up runs the engine on NATS by default
  ([`10e1b20`](https://github.com/jupyter-naas/abi/commit/10e1b20c0bfa8a2b61bc7e3af5c839062a45c6d2))

- **cli**: Abi iam, keys for dev modules, brokers behind the auth callout
  ([`db5e1bb`](https://github.com/jupyter-naas/abi/commit/db5e1bb733e315ea8e65d74ac11968537f8794d2))

- **cli**: Abi new module creates a remote (SDK) module by default
  ([`43d2cf3`](https://github.com/jupyter-naas/abi/commit/43d2cf361b31f38c37e83aecc5aa6863a120e7e3))

- **cli**: Abi new project creates a NATS project by default
  ([`1e31a80`](https://github.com/jupyter-naas/abi/commit/1e31a805fa436618fc8bd951a7a8589c95d32530))

- **cli**: Abi user migrate moves the old logins to the built-in provider
  ([`524a262`](https://github.com/jupyter-naas/abi/commit/524a26221db1d59f62adcf01a41dea3e3ee624de))

- **cli**: No admin password: dev up, new project and deploy local seed the identity provider
  ([`fa81963`](https://github.com/jupyter-naas/abi/commit/fa81963486d3f101a0241a6fdcedf1d0798c46ea))

- **cli**: Remote module apps are served through Nexus
  ([`e4b8c0d`](https://github.com/jupyter-naas/abi/commit/e4b8c0d18ca3858c936ddc964fb75602fd69a117))

- **cli**: Remote modules log READY once discovery confirms them
  ([`71a4786`](https://github.com/jupyter-naas/abi/commit/71a47869a1adbb608884a7a6c520ade5f9fb8d7c))

- **core**: IAM over NATS and the SDK, configured and loaded first
  ([`bff3bf6`](https://github.com/jupyter-naas/abi/commit/bff3bf6c0dfc7458cdf6ee671d61f08c3b292a9e))

- **core**: Identity service verifies OIDC providers' tokens
  ([`a973f51`](https://github.com/jupyter-naas/abi/commit/a973f51f97a4657221c420963c175e177e3353af))

- **core**: The data services enforce IAM in their domain services
  ([`1de96d7`](https://github.com/jupyter-naas/abi/commit/1de96d776ab46fa45b4cb10f4ddf1dd96d0806a8))

- **core, sdk, cli**: The container of the call in every kernel service
  ([`5f82765`](https://github.com/jupyter-naas/abi/commit/5f82765a103e9c08b1c01fa31d1b1445d28db369))

- **engine**: One serving engine per NATS account, shared event and activity storage
  ([`6416192`](https://github.com/jupyter-naas/abi/commit/6416192db46fdcf390928a8cbccb67562b134d5b))

- **examples**: The permission scenario runs end to end, the upgrade included
  ([`78e32f7`](https://github.com/jupyter-naas/abi/commit/78e32f7cdd61186a5de0cc91cddb56225c1f69cb))

- **iam**: Grant only what you hold
  ([`5f39192`](https://github.com/jupyter-naas/abi/commit/5f3919264b2788f2f91c04d3b57c01d9af50f060))

- **iam**: Policies and groups owned by an organisation or a workspace
  ([`c575aad`](https://github.com/jupyter-naas/abi/commit/c575aad2effaa1f31bebb55eafdf018558c23d4b))

- **nats**: Abi dev's broker admits only clients with a password too
  ([`ceec0f9`](https://github.com/jupyter-naas/abi/commit/ceec0f9333f38ecbe851aeeb7a6c6bad73b33b84))

- **nats**: The broker admits only clients with a password
  ([`8c808be`](https://github.com/jupyter-naas/abi/commit/8c808be0b301d5c951e986ccdfdbc176c47e7eb3))

- **nexus**: Stream uploads to remote apps and their answers back
  ([`b733b56`](https://github.com/jupyter-naas/abi/commit/b733b56a5a027115a1da1aaf17d9f3d3476be898))

### Testing

- **cli**: A project without NATS has no built-in identity provider
  ([`22e18f9`](https://github.com/jupyter-naas/abi/commit/22e18f93e9af8e3608af8b33c00bf7402e1647cd))


## v3.2.0 (2026-10-26)


## v3.1.0 (2026-10-26)

### Bug Fixes

- **cli**: Keep rdflib out of the remote module template's own test
  ([`ada1ac6`](https://github.com/jupyter-naas/abi/commit/ada1ac6c1bbc04ec9debb7291095ffd7f23ab601))

- **core**: Bridge results, lazy loader creation and sync flow cancellation
  ([`3bf7f14`](https://github.com/jupyter-naas/abi/commit/3bf7f146989c275e77cc251fc94b57ac22c8ce3c))

- **remote-modules**: Close review findings on processes and ontologies
  ([`b5312b0`](https://github.com/jupyter-naas/abi/commit/b5312b0ea30719c8a1075c499b98f0ed3efe0548))

### Documentation

- **sdk**: Record remote workflows, pipelines and ontologies, and smoke them
  ([`c4816c4`](https://github.com/jupyter-naas/abi/commit/c4816c486390102ed118dffab3c3c97b0144ef6a))

### Features

- **cli**: SDK workflow, pipeline and integration scaffolds in remote modules
  ([`f970c2e`](https://github.com/jupyter-naas/abi/commit/f970c2e9331d6691953d37d4bed8e0ae2048e9e6))

- **cli**: Workflow example in the remote module template
  ([`0de301b`](https://github.com/jupyter-naas/abi/commit/0de301b5455106ca54554a731beee0deb6e87940))

- **core**: Durable workflows for engine modules and the Workflow/Pipeline bridge
  ([`605fc99`](https://github.com/jupyter-naas/abi/commit/605fc99c2a777d6af291c23aef2e4e22705d62da))

- **sdk**: Build_processes() so an agent built in on_initialized gets workflow and pipeline tools
  ([`01c8d74`](https://github.com/jupyter-naas/abi/commit/01c8d744b6b2c04e96fec8c290755b945233747e))

- **triple-store**: Load remote module ontologies into the schema graph
  ([`90b1795`](https://github.com/jupyter-naas/abi/commit/90b179511f642035796cc36a4aea3ef16bcc6466))

### Testing

- **cli**: The scaffold test's discovery stand-in has a task
  ([`954fd4b`](https://github.com/jupyter-naas/abi/commit/954fd4bbb03c6a74aa60e9b2c4d28fad08a92d0c))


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

### Bug Fixes

- Map layers reach the chat context, a forced catalog load refetches, short remote app grants renew
  in time, dokploy --regenerate keeps hosts and own values, bounded kg_sparql_query count, GDACS
  pins take turns
  ([`d695d85`](https://github.com/jupyter-naas/abi/commit/d695d8511431e8d4ddd5bd5b2a464ac815a5ee71))

- **cli**: `uv run pytest` runs a generated project's module tests
  ([`a3e856e`](https://github.com/jupyter-naas/abi/commit/a3e856eb349854eb6572dd21d3262b94079f5bfa))

- **cli**: A config that does not load ends `abi new project` with a message
  ([`4fe22d6`](https://github.com/jupyter-naas/abi/commit/4fe22d6934cc631a7879b171573f5edb25113cfb))

- **cli**: A new project keeps its secrets out of git and out of the image
  ([`85ade46`](https://github.com/jupyter-naas/abi/commit/85ade46edd41866333b7731520450218439a4341))

- **cli**: A new remote module joins the discovery project of the Docker config
  ([`8b0fb3b`](https://github.com/jupyter-naas/abi/commit/8b0fb3b7d63e52ac0bc8ef7a18bc275fd893252c))

- **cli**: Abi stack start does not hold a terminal on a host without a display
  ([`e2acba4`](https://github.com/jupyter-naas/abi/commit/e2acba4742ca18fad97dee13dfcd60f00d0be287))

- **cli**: Commands that load the engine reach the broker abi dev up runs
  ([`dd23e1a`](https://github.com/jupyter-naas/abi/commit/dd23e1afeeba3470e3ab0449d2f177ffab8432fd))

- **cli**: Generated images and workflow run Python 3.12, which the project requires
  ([`10098be`](https://github.com/jupyter-naas/abi/commit/10098befec76af2f398d9a8db703270e6362fdf9))

- **cli**: Give the engine five minutes to boot before the stack calls it unhealthy
  ([`250e03a`](https://github.com/jupyter-naas/abi/commit/250e03ab6273d9957874b22a383cacbff18c114d))

- **cli**: Point the dokploy messages at the site, fix a cron example in the module template
  ([`1c7d986`](https://github.com/jupyter-naas/abi/commit/1c7d986ec06b3e9908714a5bac42947950077bdc))

- **cli**: The deploy backup and the snapshots ignore themselves in git
  ([`1faf1cc`](https://github.com/jupyter-naas/abi/commit/1faf1cc7b16b6ad46c61675104ed2f373c117e6f))

- **cli**: The Dokploy stack compacts Fuseki
  ([`8481d7d`](https://github.com/jupyter-naas/abi/commit/8481d7dce505d2edf3ff5c3810c8a470bf271f3f))

- **cli**: The Dokploy stack pulls the MinIO and NATS images the local stack does
  ([`171b783`](https://github.com/jupyter-naas/abi/commit/171b7839cc3ac890c55ba966443f599f55c9a034))

- **core**: Find the config before its .env exists
  ([`e271a19`](https://github.com/jupyter-naas/abi/commit/e271a19db160248635b37fa25ebe6b3837425ff3))

### Chores

- Project lockfiles follow the 2.x versions main released
  ([`db051c0`](https://github.com/jupyter-naas/abi/commit/db051c0bd348f9a411321ea59061bf28e5cbc694))

### Continuous Integration

- **cli**: End-to-end smoke test of the CLI on every PR into main
  ([`63bd065`](https://github.com/jupyter-naas/abi/commit/63bd065fdd0807b336cb1a012d916d9aa43363c9))

### Documentation

- Split the site into a User guide and a Developer guide
  ([`7af3a58`](https://github.com/jupyter-naas/abi/commit/7af3a581fbcd480599735f0cbc199361873da1ad))

- **cli**: `abi new project --abi-source` and its non-interactive validate
  ([`9f79f1d`](https://github.com/jupyter-naas/abi/commit/9f79f1db05ae089e6f07a0d142a665e2f4a6aa72))

- **cli**: Document every command and option, and test it
  ([`e6fd17c`](https://github.com/jupyter-naas/abi/commit/e6fd17ca962eabc4cf6c769b3922424b623f6b2a))

- **cli**: Say where proto and the SDK come from without claiming they are unpublished
  ([`29097a5`](https://github.com/jupyter-naas/abi/commit/29097a5ab341b1a6fd2b21aa22d5cc3059d48f70))

### Features

- **cli**: `abi new project --abi-source` clones .abi from a local checkout
  ([`2db6199`](https://github.com/jupyter-naas/abi/commit/2db6199599979eb8e3ba43fe28fe2772d32e6e3e))

- **repo**: Run the ABI repository on NATS by default
  ([`72fd2f2`](https://github.com/jupyter-naas/abi/commit/72fd2f2131e555e6ac60cb75ffaa3f7eed62f447))

### Testing

- **cli**: Abi dev tests run outside the repository
  ([`1e128c0`](https://github.com/jupyter-naas/abi/commit/1e128c0859683a159e0dae6bb63fa4508722d84c))

- **cli**: Type the command lists the new project tests collect
  ([`d9e7449`](https://github.com/jupyter-naas/abi/commit/d9e74491947ce8f91b471f40bd79e51dae541c32))


### Upgrade notes (3.0)

- `abi new project` creates NATS projects (`--without-nats` for the classic
  one), and `abi new module` creates remote modules in them (`--in-engine` for
  a module the engine loads).
- `abi dev up` runs `nats-server` (2.14 or later), the engine with discovery
  and the `dev.modules` remote modules in a NATS project; `--with-tracing`
  adds Jaeger. Dagster is left out in NATS mode.
- `abi deploy local` writes the NATS stack for a project with a `nats:` block;
  for one without, it keeps the classic stack and adds the legacy
  `naas-abi-core[dagster,rabbitmq]` extras to `pyproject.toml` (`uv add`).
- New commands: `abi module key`, `abi agent migrate-memory`,
  `abi agent prune-memory`.
- Guide: [Migrate from 2.x to 3.0](https://docs.naas.ai/user-guide/upgrade/migrate-to-3).
  Every change: [Breaking changes in 3.0](https://docs.naas.ai/user-guide/upgrade/breaking-changes-3).

## v2.28.0 (2026-10-15)


## v2.27.1 (2026-10-14)

### Bug Fixes

- **maps**: Update feed and geojson debug handling
  ([`f1cad6c`](https://github.com/jupyter-naas/abi/commit/f1cad6c1bbff5792716049a4c5f971138f3eae3a))

### Refactoring

- **files**: Reorganize file drives and add platform drive
  ([`ad0eed4`](https://github.com/jupyter-naas/abi/commit/ad0eed46afa5d61217b7ab07f63cf35ba1502d72))


## v2.27.0 (2026-10-07)

### Features

- **intel-processes**: Add organization and people logo pipelines and utilities
  ([`d39062b`](https://github.com/jupyter-naas/abi/commit/d39062ba961596f4661354af9a1a47922b1723b3))


## v2.26.5 (2026-10-05)

### Bug Fixes

- Onto2py code generated
  ([`3d4283a`](https://github.com/jupyter-naas/abi/commit/3d4283a305bf04794270d4704c3975be63f76e35))

### Chores

- Commit staged changes
  ([`50d907d`](https://github.com/jupyter-naas/abi/commit/50d907d0cb5df755ed38cc2565adf0150a535c8a))

- Update naas-abi version and improve people app API mount docs
  ([`2916982`](https://github.com/jupyter-naas/abi/commit/29169822869cdc4a5f48332c5cbfff70a1cd46a7))

### Refactoring

- **search-topics**: Update topic queries and schema
  ([`1ec21f8`](https://github.com/jupyter-naas/abi/commit/1ec21f802702ac85fdbc4402d915e8a9a390351c))


## v2.26.4 (2026-09-30)


## v2.26.3 (2026-09-24)

### Bug Fixes

- **auth**: Lock registration, guard Ollama routes, enforce sign-in rate limits
  ([`df2a296`](https://github.com/jupyter-naas/abi/commit/df2a296a88ca4d3da6a1846cc175b76d46525edb))


## v2.26.2 (2026-09-24)

### Bug Fixes

- **auth**: Remove default admin passwords and API key
  ([`731802c`](https://github.com/jupyter-naas/abi/commit/731802cce3fe0aaf3367331ee8216df78a2cbbf9))


## v2.26.1 (2026-09-24)

### Bug Fixes

- **api**: Remove the /token endpoint that issued ABI_API_KEY
  ([`101085f`](https://github.com/jupyter-naas/abi/commit/101085f5dbcd209a7d8614b858f7a75fe9ff23cb))


## v2.26.0 (2026-09-22)

### Features

- **nexus**: Native Sheets editor, formulas, resizing, and SheetsAgent
  ([#1297](https://github.com/jupyter-naas/abi/pull/1297),
  [`135967f`](https://github.com/jupyter-naas/abi/commit/135967f33be441c7afa9f4d82e7f1f40a4c7c465))


## v2.25.0 (2026-09-22)

### Bug Fixes

- **core**: Address document service review feedback
  ([`adc548c`](https://github.com/jupyter-naas/abi/commit/adc548cf122052e64ea79c3427a1e0d450e3093f))

### Features

- **core**: Add portable document store service
  ([`db7df35`](https://github.com/jupyter-naas/abi/commit/db7df354346a5bf1ebeba60ba4f33651cad09c9d))


## v2.24.1 (2026-09-21)

### Bug Fixes

- **x-proxy-dataset**: Apply various minor fixes and updates
  ([`6becfb5`](https://github.com/jupyter-naas/abi/commit/6becfb51527d799a4222f2c5243a690935d19386))


## v2.24.0 (2026-09-17)

### Features

- **nexus-build-app**: Add role-based visibility for office agents
  ([`02276d4`](https://github.com/jupyter-naas/abi/commit/02276d49c4f37924f647eb3ca8101dd2155a2f18))


## v2.23.0 (2026-09-14)

### Chores

- Drop documents CLI and template ADR from integration
  ([`21e04ad`](https://github.com/jupyter-naas/abi/commit/21e04ad2b4abc6fe2d6fdb8d7d1508b015b9035b))

### Features

- **nexus**: Add Documents office product
  ([`f917aa5`](https://github.com/jupyter-naas/abi/commit/f917aa5d475724075c94f87ddf99b90e92a93f4d))


## v2.22.2 (2026-09-12)

### Bug Fixes

- **docker-compose**: Update MinIO image source to quay.io
  ([`2c7bcdc`](https://github.com/jupyter-naas/abi/commit/2c7bcdcef3e964165bb8cd73581c9bf8ba2c9dcd))


## v2.22.1 (2026-09-12)

### Bug Fixes

- **x_proxy**: Add type checking and improve orchestration scheduling
  ([`74067df`](https://github.com/jupyter-naas/abi/commit/74067df90cfc589fb095475ceffbc3de6dbc35a0))


## v2.22.0 (2026-09-11)

### Features

- **x-proxy**: Enhance tweet search UI and update dependencies
  ([`69e679c`](https://github.com/jupyter-naas/abi/commit/69e679c5c59c5f8e67412e94c20d8fa6d269e303))


## v2.21.5 (2026-09-10)

### Bug Fixes

- Make check errors
  ([`b625142`](https://github.com/jupyter-naas/abi/commit/b625142be94d315fe6afe4cbc5e8180237079a9f))


## v2.21.4 (2026-09-08)

### Bug Fixes

- Update various files including pyproject.toml, manifest.json, CSS, and TSX components
  ([`2dab230`](https://github.com/jupyter-naas/abi/commit/2dab23059560b1155210787bfc09d855acbd4dd2))


## v2.21.3 (2026-09-07)

### Bug Fixes

- **deps**: Lock ddgs into the CLI workspace
  ([`5b86e49`](https://github.com/jupyter-naas/abi/commit/5b86e493829fa0c23e66d3e572abf15f955cecd3))


## v2.21.2 (2026-09-07)


## v2.21.1 (2026-09-07)

### Bug Fixes

- **cli**: Snapshot storage/ via the root helper to fix root-owned files on Linux
  ([`0b3d358`](https://github.com/jupyter-naas/abi/commit/0b3d358275e8ef816d93266845ce4bd6ab76b55f))


## v2.21.0 (2026-09-03)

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


## v2.20.0 (2026-09-02)

### Bug Fixes

- Update versions and platform markers in uv.lock and fix datetime usage in CacheService_test.py
  ([`5a116a2`](https://github.com/jupyter-naas/abi/commit/5a116a2f1b70fcdb65bd7e3fb15332f393a7aa1c))

- **x-orchestrations**: Update versions and import order in orchestration
  ([`bf70a40`](https://github.com/jupyter-naas/abi/commit/bf70a404e8aad3bd7b45a39e63cba0fd13b4aa41))

### Features

- **x-orchestrations**: Update default trigger status to RUNNING
  ([`0d88489`](https://github.com/jupyter-naas/abi/commit/0d884891270ebfd8fe52a8d4daf905f349c14d9c))


## v2.19.0 (2026-08-28)

### Features

- Add DatasetService and Nexus Datasets UI ([#1213](https://github.com/jupyter-naas/abi/pull/1213),
  [`ab82d5c`](https://github.com/jupyter-naas/abi/commit/ab82d5c7feff1cb90ef6572f0da226d86bbdd5b8))


## v2.18.1 (2026-08-25)

### Bug Fixes

- **nexus**: Point module asset URLs at the live API port
  ([`e47fc0d`](https://github.com/jupyter-naas/abi/commit/e47fc0d7a2543950a9b985bd40b1ea422c95254e))

- **nexus**: Resolve module asset URLs from the live API port
  ([`d3b02f2`](https://github.com/jupyter-naas/abi/commit/d3b02f2f5555907a482555a2df3e54c9191cf131))


## v2.18.0 (2026-08-20)

### Bug Fixes

- **api**: Satisfy mypy on process API mounts
  ([#1203](https://github.com/jupyter-naas/abi/pull/1203),
  [`19d538d`](https://github.com/jupyter-naas/abi/commit/19d538d7fec8b24d262c5f90b1416a6963c0a234))

### Features

- **api**: Mount module workflows, pipelines, and Expose tools
  ([#1203](https://github.com/jupyter-naas/abi/pull/1203),
  [`19d538d`](https://github.com/jupyter-naas/abi/commit/19d538d7fec8b24d262c5f90b1416a6963c0a234))


## v2.17.2 (2026-08-18)

### Bug Fixes

- Bump uv.lock libs
  ([`ef92f2c`](https://github.com/jupyter-naas/abi/commit/ef92f2c380878e8525ad7edb2f6009abd71dbd6f))


## v2.17.1 (2026-08-14)


## v2.17.0 (2026-08-11)

### Features

- **app-html**: Add ABI API key and JWT auth for /app-html/ assets
  ([`1ec9534`](https://github.com/jupyter-naas/abi/commit/1ec953401d55525a7fa5f88c686beb070da080cf))


## v2.16.3 (2026-08-10)

### Bug Fixes

- Improv loading time -n
  ([`cd8d456`](https://github.com/jupyter-naas/abi/commit/cd8d456cfddb05fd9910323a2b9936d20f7fcbef))


## v2.16.2 (2026-08-07)

### Bug Fixes

- Bump uv lock cli
  ([`9a64a4a`](https://github.com/jupyter-naas/abi/commit/9a64a4a7ffc0cc6b9ee342d64feca4e96c82a3ef))


## v2.16.1 (2026-08-04)

### Bug Fixes

- **workflows**: Improve configuration initialization in XCountRecentTweetsWorkflow tests
  ([`c8295ef`](https://github.com/jupyter-naas/abi/commit/c8295ef5ae1c80686a77ec0cd65783798f7dcd78))

### Chores

- Bump versions in uv.lock files
  ([`7d2aa69`](https://github.com/jupyter-naas/abi/commit/7d2aa693179263e6ba77113c92aac51796ec8e1d))


## v2.16.0 (2026-08-03)

### Bug Fixes

- **cli**: Print `abi dev up`, not `uv run abi dev up`
  ([#1162](https://github.com/jupyter-naas/abi/pull/1162),
  [`8fc275c`](https://github.com/jupyter-naas/abi/commit/8fc275c4aca05ec5d18f84b288a1dddcbfac96ea))

### Chores

- Remove Zen product coupling from ABI
  ([`09a7d17`](https://github.com/jupyter-naas/abi/commit/09a7d1749feb7b7df1ba764eeb7bd5c088ff60cd))

### Features

- **cli**: Make scaffolded default admin a superadmin
  ([#1164](https://github.com/jupyter-naas/abi/pull/1164),
  [`8bd3eb3`](https://github.com/jupyter-naas/abi/commit/8bd3eb3adc976a67a05d4260a95d7b12b407a8b5))

- **cli**: Make the scaffolded default admin a superadmin
  ([#1164](https://github.com/jupyter-naas/abi/pull/1164),
  [`8bd3eb3`](https://github.com/jupyter-naas/abi/commit/8bd3eb3adc976a67a05d4260a95d7b12b407a8b5))

- **cli**: Report where `abi new project` landed and how to start it
  ([#1162](https://github.com/jupyter-naas/abi/pull/1162),
  [`8fc275c`](https://github.com/jupyter-naas/abi/commit/8fc275c4aca05ec5d18f84b288a1dddcbfac96ea))

### Testing

- **cli**: Assert the scaffolded admin is a superadmin
  ([#1164](https://github.com/jupyter-naas/abi/pull/1164),
  [`8bd3eb3`](https://github.com/jupyter-naas/abi/commit/8bd3eb3adc976a67a05d4260a95d7b12b407a8b5))


## v2.15.1 (2026-08-03)

### Bug Fixes

- **cli**: Ignore .dagster in generated project .gitignore
  ([#1160](https://github.com/jupyter-naas/abi/pull/1160),
  [`dc04e16`](https://github.com/jupyter-naas/abi/commit/dc04e1646944bddd2034dfe0dc68c8737535ecb0))


## v2.15.0 (2026-08-03)

### Features

- **onboarding**: Default new projects to OpenRouter + Gemma 4
  ([#1156](https://github.com/jupyter-naas/abi/pull/1156),
  [`a89f9d0`](https://github.com/jupyter-naas/abi/commit/a89f9d0dd71b8e351b0a9f943f939ca40f225386))


## v2.14.0 (2026-08-03)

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


## v2.13.0 (2026-08-03)

### Features

- **new**: Resolve the framework from the .abi submodule instead of PyPI
  ([#1155](https://github.com/jupyter-naas/abi/pull/1155),
  [`8c6a3eb`](https://github.com/jupyter-naas/abi/commit/8c6a3ebb85ff78e3e861ab823ab8fb75a9046506))


## v2.12.0 (2026-08-03)

### Documentation

- Expose the onto2py executable from the abi CLI install
  ([#1149](https://github.com/jupyter-naas/abi/pull/1149),
  [`1b70067`](https://github.com/jupyter-naas/abi/commit/1b700675898cdf75332539311d0a28e0f58a5b68))

### Features

- **dev**: Make abi dev up boot observable, and stop dagster duplicating the ontology bootstrap
  ([#1153](https://github.com/jupyter-naas/abi/pull/1153),
  [`89301fc`](https://github.com/jupyter-naas/abi/commit/89301fc2c06f31d0173eb605778196876b374b84))

- **dev**: Run api and dagster at LOG_LEVEL=DEBUG by default
  ([#1153](https://github.com/jupyter-naas/abi/pull/1153),
  [`89301fc`](https://github.com/jupyter-naas/abi/commit/89301fc2c06f31d0173eb605778196876b374b84))

### Performance Improvements

- **dev**: Let the api own the ontology bootstrap, not dagster too
  ([#1153](https://github.com/jupyter-naas/abi/pull/1153),
  [`89301fc`](https://github.com/jupyter-naas/abi/commit/89301fc2c06f31d0173eb605778196876b374b84))


## v2.11.1 (2026-08-02)

### Bug Fixes

- **dev**: Auto-seed ABI_API_KEY=abi for local abi dev up
  ([#1143](https://github.com/jupyter-naas/abi/pull/1143),
  [`9a26997`](https://github.com/jupyter-naas/abi/commit/9a269975c38e64e4a1403e1bad4d84d9c281ad23))


## v2.11.0 (2026-08-02)

### Bug Fixes

- **ollama**: Honour the advertised context, the agent's tool claim, and container reachability
  ([`b1e9cab`](https://github.com/jupyter-naas/abi/commit/b1e9cab6b4a7e8e613d6325688dd2762da9b884d))

### Documentation

- **ollama**: Record agent-level limits of the local default
  ([`afe8743`](https://github.com/jupyter-naas/abi/commit/afe8743cca4c6043f57a340b0e4e618b388651d3))

- **ollama**: Record multi-tool routing results, correct the 1.5B claim
  ([`9951d5b`](https://github.com/jupyter-naas/abi/commit/9951d5bd331e8f7c290324f4713c3532e1a0c88c))

### Features

- **ollama**: Default to Qwen2.5-Coder 3B for chat, keep general Qwen for agents
  ([`c9c22e5`](https://github.com/jupyter-naas/abi/commit/c9c22e5964a0c3bba6d9b9391feae479f11798c0))

- **onboarding**: Local-first defaults via new ollama marketplace module
  ([`a158893`](https://github.com/jupyter-naas/abi/commit/a15889302173e17888c169883d327cb80869e502))

### Refactoring

- **ollama**: Use Qwen2.5 3B as the default local model, drop Phi-3.5
  ([`3bfd7d9`](https://github.com/jupyter-naas/abi/commit/3bfd7d9de06c23292e20e6386d374123f438fb49))


## v2.10.1 (2026-08-02)

### Bug Fixes

- Improved message for checking module namespace #1112
  ([`e453e47`](https://github.com/jupyter-naas/abi/commit/e453e4745622541e675096e58562c8a5ad7418b7))

- Prompt for new module CLI #1112
  ([`00f26d5`](https://github.com/jupyter-naas/abi/commit/00f26d57764221d50623d374899a6bdba4cd5abd))

- **cli**: Repair syntax error in `abi new module` config hint
  ([`5a69be5`](https://github.com/jupyter-naas/abi/commit/5a69be501c05852356c3fac1b819d095cbadc85e))


## v2.10.0 (2026-08-01)

### Bug Fixes

- **ci**: Clear Ruff failures blocking check-core
  ([`87f8f65`](https://github.com/jupyter-naas/abi/commit/87f8f65b89e9bfda76b751aac8eaeafe7db73b06))

- **ci**: Nosec B310 on Nexus CLI urllib urlopen calls
  ([`da6616e`](https://github.com/jupyter-naas/abi/commit/da6616e428c4ae34222f242c3d1f973d7a0f3bc7))

- **cli**: Defer Nexus auth for user invite --dry-run
  ([`4ad4c2d`](https://github.com/jupyter-naas/abi/commit/4ad4c2dd11ebaee427a09365df39ab9abf335257))

- **coding-init**: Seed Forgejo org abi and Coder template
  ([`7f76388`](https://github.com/jupyter-naas/abi/commit/7f7638815763a2a305d2a68389b33481e1b1443d))

### Chores

- **deploy**: Move coder_prototype under .deploy/docker
  ([`428e6e5`](https://github.com/jupyter-naas/abi/commit/428e6e5238896f8e0200a9015638b40fd5d74cc6))

### Features

- **cli**: Workspace and user admin commands
  ([`9c11eb9`](https://github.com/jupyter-naas/abi/commit/9c11eb94c7f8ee8603f1df8935746c2abd5e9bb6))

- **nexus**: Create-on-invite for org and workspace members
  ([`2c524c6`](https://github.com/jupyter-naas/abi/commit/2c524c6c6d6d0df08b55cf1d19190aa3a013d10b))


## v2.9.8 (2026-07-24)

### Bug Fixes

- Ruff & mypy errors make check-core
  ([`82b73cb`](https://github.com/jupyter-naas/abi/commit/82b73cb922de295677bb177b6647a6487dc12d29))


## v2.9.7 (2026-07-23)

### Bug Fixes

- **cli**: Resolve ServiceSpec statically in dev_test
  ([#1086](https://github.com/jupyter-naas/abi/pull/1086),
  [`c94200f`](https://github.com/jupyter-naas/abi/commit/c94200f754385ab0a25afb8a244c763a415a0ef3))

- **cli**: Silence bandit B104 on the bind-host tests
  ([#1086](https://github.com/jupyter-naas/abi/pull/1086),
  [`c94200f`](https://github.com/jupyter-naas/abi/commit/c94200f754385ab0a25afb8a244c763a415a0ef3))

- **cli**: Silence bandit B104 on the PROBE_HOST wildcard check
  ([#1086](https://github.com/jupyter-naas/abi/pull/1086),
  [`c94200f`](https://github.com/jupyter-naas/abi/commit/c94200f754385ab0a25afb8a244c763a415a0ef3))


## v2.9.6 (2026-07-23)

### Bug Fixes

- **dev**: Serve browser-facing URLs on localhost so WSL can reach them
  ([#1081](https://github.com/jupyter-naas/abi/pull/1081),
  [`d047851`](https://github.com/jupyter-naas/abi/commit/d047851ed66ed3abecf6f8e3685d28fc296af59b))


## v2.9.5 (2026-07-23)

### Bug Fixes

- **agent**: Update versions and fix type casting in Agent.py
  ([`1c913b1`](https://github.com/jupyter-naas/abi/commit/1c913b1cd6813b074bee2ab96a221678fbe4d452))


## v2.9.4 (2026-07-21)

### Bug Fixes

- **agent**: Update call_model return type to include 'current_active_agent'
  ([`b56e4f9`](https://github.com/jupyter-naas/abi/commit/b56e4f9ad73c021cfe4344edbd1229fb0eaa82d4))


## v2.9.3 (2026-07-09)

### Bug Fixes

- **agent**: Update OpenRouterAgent and primary adapter for chat model and URL scheme
  ([`c7ce1d8`](https://github.com/jupyter-naas/abi/commit/c7ce1d861c2dd1f1eec9eff4541603213adc6f6c))


## v2.9.2 (2026-07-07)

### Performance Improvements

- **cli**: Archive snapshot volumes with multi-threaded zstd in one container
  ([#1061](https://github.com/jupyter-naas/abi/pull/1061),
  [`dd5d58a`](https://github.com/jupyter-naas/abi/commit/dd5d58a441c0e1b2f8107b256715ad7808e49a1c))

### Refactoring

- **chatbar**: Improve agent selector and update ontology models
  ([`c8fde3c`](https://github.com/jupyter-naas/abi/commit/c8fde3cc62274b3928a74a6f53c89a58291177cb))


## v2.9.1 (2026-07-07)

### Bug Fixes

- **triple-store**: Harden Fuseki/TDB2 against boot-time 500s
  ([#1057](https://github.com/jupyter-naas/abi/pull/1057),
  [`97c4371`](https://github.com/jupyter-naas/abi/commit/97c437193d01aaf0eb48d7d6a25804a7e384ef89))

- **triple-store**: Lower Fuseki healthcheck start_period to 20s
  ([#1057](https://github.com/jupyter-naas/abi/pull/1057),
  [`97c4371`](https://github.com/jupyter-naas/abi/commit/97c437193d01aaf0eb48d7d6a25804a7e384ef89))


## v2.9.0 (2026-07-07)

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


## v2.8.0 (2026-07-07)

### Features

- **cli**: Add periodic Fuseki TDB2 compaction sidecar to local stack
  ([#1058](https://github.com/jupyter-naas/abi/pull/1058),
  [`b14a5fe`](https://github.com/jupyter-naas/abi/commit/b14a5fe7e97e7ec6f9e4db5c11ca03bdc08b0084))


## v2.7.0 (2026-07-02)

### Features

- **cli**: Add 'abi stack snapshot' for stack snapshot/rollback/migrate
  ([#1052](https://github.com/jupyter-naas/abi/pull/1052),
  [`c9aa7ee`](https://github.com/jupyter-naas/abi/commit/c9aa7ee6a6d63ab1715569b65c7007d5d118dd8e))


## v2.6.1 (2026-07-01)

### Bug Fixes

- Do not enforce chatgpt module on abi new module
  ([`9f6f3ff`](https://github.com/jupyter-naas/abi/commit/9f6f3ff3bc4bb4cd4b19b588fda9223466b91289))


## v2.6.0 (2026-06-30)

### Features

- **x**: Add scheduled files-reprocessing sensors for search_recent_tweets_files
  ([`aea27f6`](https://github.com/jupyter-naas/abi/commit/aea27f6b482011b1bb5f9bb487bfd9b8b3415729))


## v2.5.1 (2026-06-29)

### Bug Fixes

- **email**: Simplify attachment inline and cid handling
  ([`17bc48d`](https://github.com/jupyter-naas/abi/commit/17bc48dd744de843b35ee57facf43241c2b55f64))


## v2.5.0 (2026-06-28)


## v2.4.1 (2026-06-25)

### Bug Fixes

- **dev**: Use os.path.relpath for symlink target in _ensure_nexus_web_sources
  ([`342c92e`](https://github.com/jupyter-naas/abi/commit/342c92ee82430d27263cc8e922330920c596ba17))


## v2.4.0 (2026-06-23)

### Features

- **x**: Update recent tweets workflow and tests
  ([`58434a2`](https://github.com/jupyter-naas/abi/commit/58434a2c88368d2832b3ddc3150652d2e4b06fe9))


## v2.3.1 (2026-06-17)


## v2.3.0 (2026-06-16)

### Features

- **app-html**: Add support for serving bundled Nexus app HTML via /app-html/ proxy
  ([`047090a`](https://github.com/jupyter-naas/abi/commit/047090a0f0ac065aa692df99d1aa8eb864e13a19))


## v2.2.0 (2026-06-11)

### Chores

- Update lockfiles
  ([`ddbb3cb`](https://github.com/jupyter-naas/abi/commit/ddbb3cb169c80e5f0092833a1db4ee2c4483845f))

### Features

- **naas-abi-cli**: Add `new app` command and app scaffolding templates
  ([`cd2bbb0`](https://github.com/jupyter-naas/abi/commit/cd2bbb09b5ff1ce4a1ed554c4b5f0ed3fffb7b1b))

- **naas-abi-cli**: Modernise agent template scaffold
  ([`0cc6df5`](https://github.com/jupyter-naas/abi/commit/0cc6df5ff195c983e0dd46594ff996315bb64782))


## v2.1.1 (2026-06-08)

### Bug Fixes

- **uv.lock**: Update naas-abi package version to 2.21.0
  ([`877a861`](https://github.com/jupyter-naas/abi/commit/877a861c829ccf8b82e04d072c9e061df8a37da1))


## v2.1.0 (2026-06-05)

### Features

- **graph**: Improve graph discovery adapter and export formatting
  ([`97448a7`](https://github.com/jupyter-naas/abi/commit/97448a7c3d9239a1e4148ca4aac23a9079a82df4))

- **graph-discovery**: Update graph discovery page and bump versions
  ([`3f653c8`](https://github.com/jupyter-naas/abi/commit/3f653c898a015a7d6c7a5966147a3b5871057e62))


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


## v1.43.2 (2026-06-04)

### Bug Fixes

- **api**: Clean up analytics primary adapter code formatting and imports
  ([`e83b4e5`](https://github.com/jupyter-naas/abi/commit/e83b4e52ce91ade2cdb9e813bd041d06ea2995d0))

### Chores

- Update naas-abi and related package versions in uv.lock
  ([`e83b4e5`](https://github.com/jupyter-naas/abi/commit/e83b4e52ce91ade2cdb9e813bd041d06ea2995d0))

### Documentation

- **agents**: Scaffold AGENTS.md across services, marketplace, and generated projects
  ([`ae73bc5`](https://github.com/jupyter-naas/abi/commit/ae73bc57c6299d8d828be6a77990c658176ba07d))


## v1.43.1 (2026-05-28)

### Bug Fixes

- **dev**: Use dynamic nexus url for magic links
  ([`af984c1`](https://github.com/jupyter-naas/abi/commit/af984c1978aa946736555390c6abdb9e956c18bd))


## v1.43.0 (2026-05-28)

### Features

- Add new models and change bedrock default
  ([`2c4082b`](https://github.com/jupyter-naas/abi/commit/2c4082b840cc59bf16f5b27168b70762adfbc4ad))


## v1.42.2 (2026-05-26)

### Bug Fixes

- **core/event**: Satisfy ruff and mypy after benchmark addition
  ([`27aba61`](https://github.com/jupyter-naas/abi/commit/27aba61d114cb64c3f9a9467b785a40b2ca915fc))


## v1.42.1 (2026-05-26)


## v1.42.0 (2026-05-21)

### Features

- **settings**: Add sidebar and layout for workspace settings
  ([`cdeb381`](https://github.com/jupyter-naas/abi/commit/cdeb381289dbf7c2d8499662c29ee49ac3f5365a))

- **system-drive**: Add support for system drive access in workspaces
  ([`0061150`](https://github.com/jupyter-naas/abi/commit/006115008f4ac3aff1898552665f40a8786a4434))


## v1.41.0 (2026-05-19)

### Features

- **nexus**: Split feature flags per sidebar section
  ([`29c1a29`](https://github.com/jupyter-naas/abi/commit/29c1a299ea641ec456081dcc25c00453f26ce6e2))


## v1.40.0 (2026-05-18)

### Features

- **cli**: Add --modules flag to `abi config validate`
  ([`8633114`](https://github.com/jupyter-naas/abi/commit/86331146e210343d6eb33198b6a4d168f28af518))


## v1.39.1 (2026-05-18)

### Bug Fixes

- **cli**: Install libgl1 and libglib2.0-0 in deploy templates
  ([`46307dc`](https://github.com/jupyter-naas/abi/commit/46307dce10979f400241d347677e284885322a0c))


## v1.39.0 (2026-05-18)


## v1.38.0 (2026-05-18)

### Bug Fixes

- **cors**: Share one ApiConfiguration across api + Nexus + Socket.IO
  ([`8d59cca`](https://github.com/jupyter-naas/abi/commit/8d59cca81d1369e4f943a7b91cb448c71007b362))

### Chores

- Bump versions in uv.lock files for naas-abi and naas-abi-core to 1.53.1 and 1.40.0 respectively
  ([`24fb100`](https://github.com/jupyter-naas/abi/commit/24fb100f3659f285e4d1d7aec02eddbfa93073f7))

- **deps**: Refresh naas-abi-cli uv.lock for aiosqlite
  ([`0fc7c91`](https://github.com/jupyter-naas/abi/commit/0fc7c9113e6580f80e6103b5940f2cf97a0d67fb))

### Features

- **dev**: `r` hotkey to restart the stack without leaving `abi dev up`
  ([`f7ff5ba`](https://github.com/jupyter-naas/abi/commit/f7ff5ba170926322008deec5436f046e84de9659))

- **dev**: Bundled oxigraph HTTP server for concurrent triple-store access
  ([`e8a5d3d`](https://github.com/jupyter-naas/abi/commit/e8a5d3dc37c3c39cf571fd2b03e715ae32f264e8))

- **dev**: Dockerless dev mode via `abi dev` + SQLite Nexus
  ([`7f42bff`](https://github.com/jupyter-naas/abi/commit/7f42bffcf8dc2be1455e53c0d763389bdf72142a))

- **dev**: Seed a default admin user in the dockerless config
  ([`f7eeb3b`](https://github.com/jupyter-naas/abi/commit/f7eeb3bdb28f4f29274dee8556e5c5073bb13e6d))

- **vector-store**: SQLite + sqlite-vec adapter for dev
  ([`eb6b571`](https://github.com/jupyter-naas/abi/commit/eb6b5716b6f041b7f97258efb6b1a63e5158985c))


## v1.37.0 (2026-05-18)

### Features

- **workspace/[workspaceId]/graph**: Add export progress log UI
  ([`7e30caf`](https://github.com/jupyter-naas/abi/commit/7e30cafe067c386f56b4aea49911f1b6f86f40e5))


## v1.36.1 (2026-05-16)

### Bug Fixes

- **config**: Replace Jinja2-evaluated secret.X comments with backtick syntax
  ([`68540b9`](https://github.com/jupyter-naas/abi/commit/68540b9c958e5204105f0d316facc27b6bebc25d))


## v1.36.0 (2026-05-15)

### Bug Fixes

- Update naas-abi and naas-abi-marketplace package versions in uv.lock
  ([`500a752`](https://github.com/jupyter-naas/abi/commit/500a7526b012a8d58ac42a1e1a6279de0b4ea7fe))

### Features

- **nexus**: Enhance NexusPlatformPipeline with AIModel and Capabilities support
  ([`49c4a94`](https://github.com/jupyter-naas/abi/commit/49c4a9458f6b052a6593393f3486e4838c11cfe9))


## v1.35.0 (2026-05-15)

### Bug Fixes

- **Agent**: Disable markdown_pretty_display by default
  ([`9bf481c`](https://github.com/jupyter-naas/abi/commit/9bf481c432727a3fba47779190850074ab1f7cb0))

### Features

- **chat**: Add message metadata update and export functionality
  ([`1fc2d25`](https://github.com/jupyter-naas/abi/commit/1fc2d25ee000d6f4fe62bc2a416570a211a906eb))


## v1.34.1 (2026-05-14)

### Bug Fixes

- **suggestions**: Restore rich fields after rebase, swap disabled states, rename App to Apps
  ([`9395da1`](https://github.com/jupyter-naas/abi/commit/9395da1c14f11451e8996c3393604189633f7f9f))


## v1.34.0 (2026-05-14)

### Bug Fixes

- **cli**: Align deploy templates + drop dead .env.example
  ([`58b6b4a`](https://github.com/jupyter-naas/abi/commit/58b6b4ad9c9f861b60ac1eb746f9581a97f2122e))

### Chores

- Remove unused matrix/element services and stale comment refs
  ([`2acbbb0`](https://github.com/jupyter-naas/abi/commit/2acbbb0725a736fa9d01fc23f9f6e1e76daa33da))

### Features

- **cli**: Open Nexus web app on stack start instead of service portal
  ([`9eae875`](https://github.com/jupyter-naas/abi/commit/9eae875c531fb014c8f543b089161cf57221fa13))

- **ux**: Pre-fill login email from NEXUS_USER_ADMIN_EMAIL on local stack start
  ([`92d1fb9`](https://github.com/jupyter-naas/abi/commit/92d1fb90bb4240739a24d777855d67764d315a4d))


## v1.33.0 (2026-05-13)

### Features

- **document**: Add HtmlToVectorPipeline + vision-LLM image captioning
  ([`7f1cb29`](https://github.com/jupyter-naas/abi/commit/7f1cb29894be8fe28efbd138b2e93dfbe7d6d625))


## v1.32.0 (2026-05-13)

### Features

- **nexus-web**: Drive-aware breadcrumb and portalised status popover
  ([`28963e2`](https://github.com/jupyter-naas/abi/commit/28963e2d7df7fdb562b4d608272c74cf5f1d8f65))


## v1.31.0 (2026-05-13)


## v1.30.0 (2026-05-12)


## v1.29.0 (2026-05-11)

### Bug Fixes

- **cli**: Unblock new project on macOS py3.12 and disable matrix/element by default
  ([`394c7fa`](https://github.com/jupyter-naas/abi/commit/394c7fa0964f4d2975606746040d95617dfeb87e))

### Features

- **cli**: Seed local config with filesystem email and default ABI workspace
  ([`e638132`](https://github.com/jupyter-naas/abi/commit/e638132c2fcddb13f341f7b56a48dff06213c44f))


## v1.28.3 (2026-05-08)

### Bug Fixes

- **nexus**: Improve vis-network graph layout by pre-spreading nodes
  ([`fcb887e`](https://github.com/jupyter-naas/abi/commit/fcb887e682cc143310e8c1646d1c8f84d82b823f))


## v1.28.2 (2026-05-07)

### Bug Fixes

- Bump
  ([`c884f71`](https://github.com/jupyter-naas/abi/commit/c884f71e48a45d4a2f7bf284bc8e00e4f15a8226))

### Chores

- Commit uv.lock from libs
  ([`dbb210a`](https://github.com/jupyter-naas/abi/commit/dbb210ac9587035922ffd823d92e724d09e1afc0))

- Uv.lock
  ([`4241536`](https://github.com/jupyter-naas/abi/commit/424153634dcdaa9184d803a4a0d70801f5adcb39))


## v1.28.1 (2026-05-04)

### Bug Fixes

- **deps**: Update versions in uv.lock files
  ([`abeb223`](https://github.com/jupyter-naas/abi/commit/abeb2235da34298ba26602452a8658b1f93a1d20))

### Chores

- Update lockfile version hashes
  ([`3ddb806`](https://github.com/jupyter-naas/abi/commit/3ddb806f6da905f33c448e2112a0bb8944ca4b7c))


## v1.28.0 (2026-05-04)

### Chores

- Comment out ensure_seed_data function in seed.py
  ([`40f17d7`](https://github.com/jupyter-naas/abi/commit/40f17d7e3f8517e66c090ab9b0b45eafba3a3b64))

- **agent**: Improve logging clarity and comment out debug logs
  ([`6a31f86`](https://github.com/jupyter-naas/abi/commit/6a31f86c65ab45a6b0ceb288d0a6392eff673506))

### Features

- Add graph-explorer to the stack
  ([`b8819a9`](https://github.com/jupyter-naas/abi/commit/b8819a9fa65f77557806fcaa4e6c07f856d7be9f))


## v1.27.0 (2026-04-30)

### Features

- **config**: Expose public_api_host to modules via GlobalConfig
  ([`52fbea3`](https://github.com/jupyter-naas/abi/commit/52fbea3c528d0f7aa9834cdf2442b4cd7202b007))


## v1.26.0 (2026-04-28)

### Chores

- **docs**: Rename web → site and add specs/ folder for engineering artifacts
  ([`3192ca4`](https://github.com/jupyter-naas/abi/commit/3192ca483f2890e0e0e6d763d4a400b6c7e8b4ca))

- **release**: Update naas-abi to version 1.24.0 and naas-abi-core to version 1.29.0
  ([`d196d91`](https://github.com/jupyter-naas/abi/commit/d196d91e3faf84d900d70c1603baaec72a44f017))

### Features

- **openrouter**: Enable web search tool when supported
  ([`2f2f808`](https://github.com/jupyter-naas/abi/commit/2f2f808f863fdf718fdce532145908b7eda6c36a))


## v1.25.2 (2026-04-21)


## v1.25.1 (2026-04-21)

### Bug Fixes

- **ci**: Resolve all PR check failures
  ([`5ba33bb`](https://github.com/jupyter-naas/abi/commit/5ba33bbf83483126546daef8815be32f119a45a3))

- **mypy**: Suppress attr-defined on agent_class.New() in chat CLI
  ([`247a959`](https://github.com/jupyter-naas/abi/commit/247a9591e78f77f4ab5224b5189c34bbb88f1eff))

### Chores

- **cli**: Add distributed Fuseki write lock to new project template
  ([`265105e`](https://github.com/jupyter-naas/abi/commit/265105e19f956604c85d34dd8835f946042a6d82))


## v1.25.0 (2026-04-15)

### Features

- Update CLI based on new changes
  ([`ff68d7c`](https://github.com/jupyter-naas/abi/commit/ff68d7cecbeae42519448a500c6bef5e624a37b7))


## v1.24.2 (2026-04-14)

### Bug Fixes

- Bump versions
  ([`9096426`](https://github.com/jupyter-naas/abi/commit/90964266834d48b55770bccd536f26536bde9aec))


## v1.24.1 (2026-04-07)

### Bug Fixes

- Update uv.lock
  ([`14e2af0`](https://github.com/jupyter-naas/abi/commit/14e2af0181a4c3f3fb10143c882a4b36ddd07a2f))

- Update uv.lock
  ([`5064ad7`](https://github.com/jupyter-naas/abi/commit/5064ad70649dc9e116f5b169224bb5879c82e97d))

### Chores

- Update .gitignore, enhance security checks in Makefile, and refine Python version setup in CI
  workflow
  ([`fbb7073`](https://github.com/jupyter-naas/abi/commit/fbb7073adf2ec04d71b013422122ae2321d96346))


## v1.24.0 (2026-03-30)

### Features

- **service-portal**: Enhance index.html.template with improved layout and styling
  ([`14cccf5`](https://github.com/jupyter-naas/abi/commit/14cccf5a4e7333946d4655a83d706e5a73102f27))


## v1.23.1 (2026-03-28)

### Bug Fixes

- Abi cli bootstrap
  ([`a8c5b4a`](https://github.com/jupyter-naas/abi/commit/a8c5b4a7af6722a7634715fb278a72bfcb79bc5a))


## v1.23.0 (2026-03-13)


## v1.22.0 (2026-03-12)

### Features

- Improve service portal
  ([`d207ce4`](https://github.com/jupyter-naas/abi/commit/d207ce459e0bb8a0700b8fed4f566a30261f6a04))


## v1.21.1 (2026-03-10)

### Bug Fixes

- Update the cli to display when it executes sub abi cli
  ([`526eac3`](https://github.com/jupyter-naas/abi/commit/526eac3843cdc92b681ea7debe2c6d9454d057f3))


## v1.21.0 (2026-03-09)

### Features

- Abi cli rerun
  ([`a3a1a2b`](https://github.com/jupyter-naas/abi/commit/a3a1a2b69ed24bce413f514bfab169ebde194369))


## v1.20.0 (2026-03-05)

### Documentation

- Working on documentation
  ([`725631e`](https://github.com/jupyter-naas/abi/commit/725631e61c03183656bd3ac4082a0c444003f353))

### Features

- Working on centralizing CORS usage
  ([`08caa0d`](https://github.com/jupyter-naas/abi/commit/08caa0d2896f03a0c88e25d38ed0f2a076ec73ef))


## v1.19.5 (2026-03-04)


## v1.19.4 (2026-03-04)


## v1.19.3 (2026-03-04)

### Bug Fixes

- Headscale setup
  ([`d3ea48c`](https://github.com/jupyter-naas/abi/commit/d3ea48c6318b3e1fec4b8c03cdb942796e0001f7))


## v1.19.2 (2026-03-04)

### Bug Fixes

- Headscale setup
  ([`dbee594`](https://github.com/jupyter-naas/abi/commit/dbee59421b83c98434b9e2053dc2b345540b9186))


## v1.19.1 (2026-03-03)

### Bug Fixes

- Remove cli rerun
  ([`e590251`](https://github.com/jupyter-naas/abi/commit/e5902510f8e00740508fa1de8610340981351557))


## v1.19.0 (2026-03-03)

### Features

- Add api example in new abi module creation
  ([`735931e`](https://github.com/jupyter-naas/abi/commit/735931ee331b57fec791dbede5949e5d019654b3))


## v1.18.1 (2026-02-25)


## v1.18.0 (2026-02-24)

### Features

- Working on adding headscale to the default deployment
  ([`253c40f`](https://github.com/jupyter-naas/abi/commit/253c40f750e5c9a8930fbebdff69bbb4379e05c8))


## v1.17.3 (2026-02-19)

### Bug Fixes

- Sort modules & agents ascending on abi agent list
  ([`bcf1534`](https://github.com/jupyter-naas/abi/commit/bcf15345d076c257048ca8cf3b90791dae94bd58))


## v1.17.2 (2026-02-18)

### Bug Fixes

- Cors
  ([`b8c5fd5`](https://github.com/jupyter-naas/abi/commit/b8c5fd5a2f65f936d7015267067b72a4c1321b33))

- Working on abi start
  ([`570ddf3`](https://github.com/jupyter-naas/abi/commit/570ddf312799e2cecae09d8aae2bc80d48f20b79))


## v1.17.1 (2026-02-18)

### Bug Fixes

- Overall
  ([`8874852`](https://github.com/jupyter-naas/abi/commit/88748528ad867109f84db8f9f8e71eac5be774b6))


## v1.17.0 (2026-02-18)


## v1.16.0 (2026-02-18)

### Features

- Working on fixing multienv
  ([`ba7d7d0`](https://github.com/jupyter-naas/abi/commit/ba7d7d0396b46ba81e0458a872dabd29b7ac32ae))


## v1.15.7 (2026-02-17)

### Bug Fixes

- Update the local docker compose template
  ([`08f4c1f`](https://github.com/jupyter-naas/abi/commit/08f4c1ff374dcfe66732f9a3d48e57ad367a460c))


## v1.15.6 (2026-02-17)

### Bug Fixes

- Working on fixing nexus workspace access
  ([`d29b007`](https://github.com/jupyter-naas/abi/commit/d29b00775bbe631d978f5d1d0f687fa187282cd0))


## v1.15.5 (2026-02-17)

### Bug Fixes

- Add missing data in naas_abi release
  ([`4aa9316`](https://github.com/jupyter-naas/abi/commit/4aa9316facc963b4ef4f1653f41b594ea7ae5479))


## v1.15.4 (2026-02-17)

### Bug Fixes

- Add migrations to release
  ([`b928c24`](https://github.com/jupyter-naas/abi/commit/b928c24bc1c0034029192b80d1b7cbc06083dd81))


## v1.15.3 (2026-02-17)


## v1.15.2 (2026-02-17)


## v1.15.1 (2026-02-17)

### Bug Fixes

- Generate config.yaml on new project
  ([`cfdc888`](https://github.com/jupyter-naas/abi/commit/cfdc88819326cc52cdf608257c84cb5d03859de1))


## v1.15.0 (2026-02-16)

### Features

- Trigger release
  ([`cf5dfe9`](https://github.com/jupyter-naas/abi/commit/cf5dfe9691af94ff1d791de0bd0d6a53cb877a32))


## v1.14.0 (2026-02-16)

### Features

- Working on abi new project setup and stack management
  ([`2fa9392`](https://github.com/jupyter-naas/abi/commit/2fa939201d32c065cc9284e3e876aac953d66c1b))

- Working on nexus container release to ghcr
  ([`7f6f441`](https://github.com/jupyter-naas/abi/commit/7f6f441f07c409337e4082ea721a7b71080b49a8))

- Working on tui
  ([`01165ef`](https://github.com/jupyter-naas/abi/commit/01165ef2ac49966d0d343d6fe6381b659f32ef93))


## v1.13.4 (2026-02-16)

### Bug Fixes

- **infra**: Rollback unstable weekend runtime wiring
  ([`aac4a33`](https://github.com/jupyter-naas/abi/commit/aac4a33f2309ebff4a5889f72e45d13192955dd4))


## v1.13.3 (2026-02-13)

### Bug Fixes

- **infra**: Resolve CORS/500 errors and optimize Docker startup
  ([`661f2cd`](https://github.com/jupyter-naas/abi/commit/661f2cde9390eb34c914e856644b1355d6b4907f))


## v1.13.2 (2026-02-13)

### Bug Fixes

- Make the generation default to Jena
  ([`470cdce`](https://github.com/jupyter-naas/abi/commit/470cdce3e4e3e970b043c21131ae39a8d4ad1622))


## v1.13.1 (2026-02-12)

### Bug Fixes

- Working on new project setup
  ([`cd2a5cc`](https://github.com/jupyter-naas/abi/commit/cd2a5ccb156fe540759561e6eeb91abdeb1d4924))


## v1.13.0 (2026-02-11)

### Features

- Migrate assets from root to nexus app
  ([`acea3c8`](https://github.com/jupyter-naas/abi/commit/acea3c88affcbeaf636b953ed04cdfb8e450117d))


## v1.12.0 (2026-02-10)


## v1.11.4 (2026-02-10)


## v1.11.3 (2026-02-10)

### Bug Fixes

- Add missing element-config.json
  ([`37c8b76`](https://github.com/jupyter-naas/abi/commit/37c8b76da2d9124e48b5f2548dd7d2bf296af959))


## v1.11.2 (2026-02-10)


## v1.11.1 (2026-02-10)

### Bug Fixes

- Add template .env
  ([`194421b`](https://github.com/jupyter-naas/abi/commit/194421b7828713606e30144f77a2fcd6c3c32b81))

- Add template .env
  ([`b5fbe73`](https://github.com/jupyter-naas/abi/commit/b5fbe731c7bd37bb12348fc0ddbe75b5c5a8aa78))

- Add template .env
  ([`8c9d43d`](https://github.com/jupyter-naas/abi/commit/8c9d43dda47f569b342d44f7d4789b853d6e72d1))


## v1.11.0 (2026-02-09)

### Bug Fixes

- Working on make check
  ([`32b09fa`](https://github.com/jupyter-naas/abi/commit/32b09fa17ff2eecd17208f5b2800f418062676af))

- Working on make check
  ([`64dc00f`](https://github.com/jupyter-naas/abi/commit/64dc00fd8ce415de7d4d977a8d83d834a67a5aa6))

- Working on make check
  ([`2b9972d`](https://github.com/jupyter-naas/abi/commit/2b9972d9602036e6a926ed0a7b469e1dc1b9bb2f))

- Working on make check
  ([`da6c160`](https://github.com/jupyter-naas/abi/commit/da6c160ab55d1ec4c56cdbe3dc3ddef67144d043))

### Features

- Working on deploy local cli
  ([`c3ffe6d`](https://github.com/jupyter-naas/abi/commit/c3ffe6db633f2ce7789de5460d8849f80490b699))

- Working on deploy local cli
  ([`798e02a`](https://github.com/jupyter-naas/abi/commit/798e02ad2576f86344a54068fcd00e8f717c977d))


## v1.10.2 (2026-02-09)

### Bug Fixes

- Agent templating
  ([`e199010`](https://github.com/jupyter-naas/abi/commit/e199010ceea5d4024e6c24337a36a2413eed8659))


## v1.10.1 (2026-02-09)

### Bug Fixes

- Update CLI and rename KVService
  ([`00e62d6`](https://github.com/jupyter-naas/abi/commit/00e62d61c51e36f792cbdc2540e527596df67097))


## v1.10.0 (2026-02-03)

### Features

- Working on Dagster orchestration
  ([`b970d21`](https://github.com/jupyter-naas/abi/commit/b970d21e135ab32c344122be50f292c0b44ff039))


## v1.9.1 (2026-01-26)

### Bug Fixes

- CICD checks
  ([`1cc9a0d`](https://github.com/jupyter-naas/abi/commit/1cc9a0d8aa9e5b89c06269f11b8437d3a60d2c23))


## v1.9.0 (2026-01-25)


## v1.8.1 (2026-01-25)


## v1.8.0 (2026-01-25)


## v1.7.0 (2026-01-25)


## v1.6.1 (2026-01-24)


## v1.6.0 (2026-01-24)


## v1.5.0 (2026-01-24)

### Bug Fixes

- Naas-abi-cli release
  ([`25e669f`](https://github.com/jupyter-naas/abi/commit/25e669f95dc64f689f1d134d89845bad055333b6))

### Features

- Working on improving project initialization
  ([`e7063bb`](https://github.com/jupyter-naas/abi/commit/e7063bb63a7d3b553f159861fb3e1c545e7d8849))


## v1.4.4 (2026-01-15)


## v1.4.3 (2026-01-15)

### Bug Fixes

- Handle payment required for space creation
  ([`265fa48`](https://github.com/jupyter-naas/abi/commit/265fa48e71976465843f4a0676fe7571f06dab8f))


## v1.4.2 (2026-01-08)

### Bug Fixes

- Tipo license
  ([`f639213`](https://github.com/jupyter-naas/abi/commit/f639213b6c680d211c9618737842f01b51a65f8d))

- Tipo license
  ([`0269100`](https://github.com/jupyter-naas/abi/commit/0269100ca7d2d338d1f68be0717be6e981cc8eac))


## v1.4.1 (2026-01-08)

### Bug Fixes

- Add project urls in pyproject.toml
  ([`c155efa`](https://github.com/jupyter-naas/abi/commit/c155efa2a794b44312eb90ae19ab1c0da402d3ef))


## v1.4.0 (2026-01-08)


## v1.3.0 (2026-01-08)

### Features

- Add README.md to cli
  ([`00c4b50`](https://github.com/jupyter-naas/abi/commit/00c4b50f7eeef7170a52fa9a91c025befde13299))


## v1.2.0 (2026-01-07)


## v1.1.0 (2026-01-07)


## v1.0.3 (2026-01-07)

### Bug Fixes

- Add Dockerfile to new project generation
  ([`3cc8ecd`](https://github.com/jupyter-naas/abi/commit/3cc8ecddd80e247b10c7273862f5cfffb33969c5))

- Update config.yaml template on new project generation
  ([`72a174e`](https://github.com/jupyter-naas/abi/commit/72a174efdc779374f4035b3c91ba2aaf035ff6ce))


## v1.0.2 (2025-12-19)


## v1.0.1 (2025-12-19)

### Bug Fixes

- Add missing config in template
  ([`d4df148`](https://github.com/jupyter-naas/abi/commit/d4df148450f356a94ab53b46580db20bbba325b1))


## v1.0.0 (2025-12-19)

- Initial Release
