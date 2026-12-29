# CHANGELOG

<!-- version list -->

## v6.4.0 (2026-12-28)

### Features

- **model-registry**: Transcription and speech models, served to Nexus voice
  ([#1101](https://github.com/jupyter-naas/abi/pull/1101),
  [`730a3c1`](https://github.com/jupyter-naas/abi/commit/730a3c107724379b974fc6019c328ae078c47721))


## v6.3.3 (2026-12-27)

### Bug Fixes

- **chatgpt**: Make OpenAIIntegration's chat completion work by default
  ([`5bbfdc9`](https://github.com/jupyter-naas/abi/commit/5bbfdc9d3a238b7a780d429e7de88f80cb7620c4))

- **chatgpt**: Remove the GPT-5 models OpenAI shut down
  ([`9a76eb4`](https://github.com/jupyter-naas/abi/commit/9a76eb48886be3291b3436dbd04b6bbf25dea929))

- **chatgpt**: Remove the o3 and o4 models OpenAI shut down
  ([`012c958`](https://github.com/jupyter-naas/abi/commit/012c95884a0b961837250b203125094ebc1da01c))

### Documentation

- **chatgpt**: Name the replacement of the retired o3 and o4 models
  ([`d8b0765`](https://github.com/jupyter-naas/abi/commit/d8b0765450974fd4bc3d87d1077675e7559beb37))


## v6.3.2 (2026-12-26)

### Bug Fixes

- **chatgpt**: Add the GPT-6 replacements of the retired GPT-5 models
  ([`688d02d`](https://github.com/jupyter-naas/abi/commit/688d02d14faf780c4ba016888d5f522bc4a1230c))

- **sdk**: Read content blocks in the agents' entity check and Markdown pass
  ([`b241c5d`](https://github.com/jupyter-naas/abi/commit/b241c5d6e2db2fb420835b6647998ddc741e1b60))


## v6.3.1 (2026-12-23)

### Bug Fixes

- **core**: The moved head travels in error_detail; SDK conditional writes
  ([#2201](https://github.com/jupyter-naas/abi/pull/2201),
  [`fd22a52`](https://github.com/jupyter-naas/abi/commit/fd22a5201a2442e39a0b679e098698a226acef97))

### Chores

- Keep the lock files as they were ([#2201](https://github.com/jupyter-naas/abi/pull/2201),
  [`93ae3d1`](https://github.com/jupyter-naas/abi/commit/93ae3d1ea8bbebbdd22bc6a077209a0ea0b0f397))


## v6.3.0 (2026-12-22)

### Bug Fixes

- **marketplace**: Reuse main's DeepSeek and Qwen embedding canonical ids for Scaleway
  ([`ab118a3`](https://github.com/jupyter-naas/abi/commit/ab118a3af0cc8f4a4e39703927968d2d1f7d1b5f))


## v6.2.0 (2026-12-22)

### Features

- **openrouter**: Refresh models from the OpenRouter catalog, add qwen
  ([`5adec76`](https://github.com/jupyter-naas/abi/commit/5adec765f502b5e9e8a176e75f03f2f92b9dab2f))


## v6.1.1 (2026-12-16)

### Performance Improvements

- **people**: No request waits for the curation graph
  ([`6f09e79`](https://github.com/jupyter-naas/abi/commit/6f09e79ea3d924c3217f9e19cac3d237d1d86046))

- **people**: Search a directory in memory through a word index
  ([`e319efe`](https://github.com/jupyter-naas/abi/commit/e319efec0e49579d778be0ee28af3cf90b8fcac5))


## v6.1.0 (2026-12-16)

### Bug Fixes

- **people**: A chosen source name finds the person kept, and only them
  ([`3c41ddc`](https://github.com/jupyter-naas/abi/commit/3c41ddce41fb186a1c48510b7601ea5780962861))

### Features

- **people**: Keep LinkedIn names apart from edited labels, merge duplicates
  ([`62d9fdc`](https://github.com/jupyter-naas/abi/commit/62d9fdc6b0c3bc1f22f9d7b5d6cabfead330a3a1))


## v6.0.0 (2026-12-16)

### Documentation

- **core, sdk, marketplace**: Remove the engine invocation routes from the text
  ([`b022054`](https://github.com/jupyter-naas/abi/commit/b0220540ee2af3d9e50f1ed54e8d54f5b1d2eb57))

### Features

- **core, nexus**: Remove the engine invocation routes and ABI_API_KEY
  ([`c742e75`](https://github.com/jupyter-naas/abi/commit/c742e75321dff7da03c594da489cc8da6d19723f))

- **nexus, marketplace**: Stop reading and accepting ABI_API_KEY
  ([`df3e2e8`](https://github.com/jupyter-naas/abi/commit/df3e2e860535bff1f2f8176570e71055903c1d99))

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


## v5.2.0 (2026-12-09)

### Bug Fixes

- **people**: Guard chosen names, drops and renames against other graphs' datasets
  ([#1940](https://github.com/jupyter-naas/abi/pull/1940),
  [`6954d99`](https://github.com/jupyter-naas/abi/commit/6954d994142a32a9b697659e49566529e063f44c))

- **people**: Keep the registry's rows, re-run a failed switch, lower-case registry
  ([#1940](https://github.com/jupyter-naas/abi/pull/1940),
  [`2a3db9a`](https://github.com/jupyter-naas/abi/commit/2a3db9ad4bba3742cc8e5e3b7a5e615aa7eedb7f))

### Features

- **people**: Dataset names chosen by the instance, with a description
  ([#1940](https://github.com/jupyter-naas/abi/pull/1940),
  [`e650d75`](https://github.com/jupyter-naas/abi/commit/e650d759a6a568154ca7e8df44d740715fbe5b2e))

### Testing

- **people**: Neutral names in the registry resolver tests
  ([#1940](https://github.com/jupyter-naas/abi/pull/1940),
  [`e31e06a`](https://github.com/jupyter-naas/abi/commit/e31e06a9bf38680ad320969dbc98e350fa5b314f))


## v5.1.1 (2026-12-09)

### Bug Fixes

- **marketplace**: Give as_api overrides Expose's signature and load the document pipelines again
  ([#1930](https://github.com/jupyter-naas/abi/pull/1930),
  [`cd56fbe`](https://github.com/jupyter-naas/abi/commit/cd56fbec3c62bfdad067dae05045105267320503))

### Documentation

- **ontology**: Add missing definitions and fix circular ones
  ([`bdf7351`](https://github.com/jupyter-naas/abi/commit/bdf73519e4fdc1e07ae16a99886f463b8b8b882d))


## v5.1.0 (2026-12-03)

### Features

- **document**: The vector pipelines record their collection's embedding model
  ([`d4e4862`](https://github.com/jupyter-naas/abi/commit/d4e4862100c066809a259df7f2e2a3c52d132996))

### Refactoring

- Callers write and read the vector's metadata, no nested payload
  ([#1749](https://github.com/jupyter-naas/abi/pull/1749),
  [`dd16631`](https://github.com/jupyter-naas/abi/commit/dd166314af21947869462279c09cb61ab57c943d))


## v5.0.0 (2026-11-19)

### Bug Fixes

- **x**: Spend caps, ledger, app upgrade path and threads (audit of #1423)
  ([`ea62f98`](https://github.com/jupyter-naas/abi/commit/ea62f986e0a6dab35fe7179e1377bc2dfbf5898f))

### Chores

- Maintenance across core, nexus, marketplace and deploy templates
  ([`232291c`](https://github.com/jupyter-naas/abi/commit/232291c110f3961bfeabc00fbcc3db6c1dc72537))

### Features

- **marketplace**: X as a remote module, in-engine x removed (#1423, #1425-#1428)
  ([`113b1e9`](https://github.com/jupyter-naas/abi/commit/113b1e9d232e4fd35960e15c69e91278cef8ac25))

### Breaking Changes

- **marketplace**: Naas_abi_marketplace.applications.x is removed. Run the remote module with
  X_CONFIG_FILE (the old config: block, without bearer_token), and run reprocess_tweet_envelopes
  once with force: true to rebuild the dataset in the module's namespace.


## v4.0.0 (2026-11-16)

### Bug Fixes

- **marketplace**: Correct copy-pasted application dependencies
  ([`6d3354a`](https://github.com/jupyter-naas/abi/commit/6d3354a283f9300ac90f0b2f967b44e8f104771a))

- **marketplace**: Remote modules read their secrets under their module id
  ([`c9bb752`](https://github.com/jupyter-naas/abi/commit/c9bb7525fab81bb7e094060d3f485d924e66d6d0))

### Chores

- **marketplace**: Refresh uv.lock after the application extras cleanup
  ([`799693e`](https://github.com/jupyter-naas/abi/commit/799693e707f07aa8dca0e88b222840f7db9b0fd6))

### Documentation

- **marketplace**: Drop the removed application modules from the README and reference
  ([`e94a91d`](https://github.com/jupyter-naas/abi/commit/e94a91d77c1e0e3641d2ee93ac48dbbd2c4630c3))

- **marketplace**: Keep git in-engine, leave openrouter to ai.openrouter
  ([`b27fc8e`](https://github.com/jupyter-naas/abi/commit/b27fc8e0efec7ab9a28362306b7e3ed91812c145))

### Features

- **marketplace**: Port arxiv to a remote module
  ([`4dfdce1`](https://github.com/jupyter-naas/abi/commit/4dfdce1938fca719f6a2a7f1b94dcf0612f977ab))

- **marketplace**: Port github to a remote module
  ([`376cf5e`](https://github.com/jupyter-naas/abi/commit/376cf5eac171ded06cd9bee809042ded75407878))

- **marketplace**: Port google_search to a remote module
  ([`962f741`](https://github.com/jupyter-naas/abi/commit/962f741046db2367d4bca76b4671941b8d761550))

- **marketplace**: Port linkedin to a remote module; connections import moves to people
  ([`52fa1e4`](https://github.com/jupyter-naas/abi/commit/52fa1e4b1f6dba256a5f9b5adc85adc1c15bf042))

- **marketplace**: Port powerpoint to a remote module, with a bundled template
  ([`b00f529`](https://github.com/jupyter-naas/abi/commit/b00f52939f0fbea5a1e04ee3e4030a8c5d55d27b))

- **marketplace**: Port pubmed to a remote module
  ([`6108ada`](https://github.com/jupyter-naas/abi/commit/6108ada82a98fe3713a5e2cc37d8d5c95ed6fb1f))

- **marketplace**: Port sanax to a remote module
  ([`d87f5c1`](https://github.com/jupyter-naas/abi/commit/d87f5c186d7088658368ca5136cced5acab2c812))

- **marketplace**: Port the naas agent and integration to a remote module
  ([`9d13d20`](https://github.com/jupyter-naas/abi/commit/9d13d207f77430640aaa0a974ae17181dfe98972))

- **marketplace**: Port yahoofinance, postgres, sec_gov and nebari to remote modules
  ([`477ce6e`](https://github.com/jupyter-naas/abi/commit/477ce6ef3aa7cf2172a39707dfe8ffbb41b51762))

- **marketplace**: Remote application modules package with Pennylane pilot
  ([`1f6b35e`](https://github.com/jupyter-naas/abi/commit/1f6b35e3a795803e5d805fd6e87e4d845a281d93))

### Refactoring

- **marketplace**: Remove the 27 placeholder application agents
  ([`18f7c65`](https://github.com/jupyter-naas/abi/commit/18f7c6540775c0212607a758ba4d99547de0d20c))

- **marketplace**: Remove the in-engine applications that run as remote modules
  ([`575677b`](https://github.com/jupyter-naas/abi/commit/575677b498ac191b68fbd5b4538046ebbd2bbe17))

### Breaking Changes

- **marketplace**: A configuration that loads one of the removed modules fails at load. Remove the
  entry and run the remote module instead; credentials become engine secrets. See
  naas_abi_marketplace/applications/AGENTS.md.


## v3.66.0 (2026-11-16)

### Bug Fixes

- **anthropic**: Type the dummy engine passed to EngineProxy in on_load_test
  ([`423eaec`](https://github.com/jupyter-naas/abi/commit/423eaec3fc0ca2b040ed992789c254cecaca0b3b))

### Features

- **anthropic**: Add the Claude 5.5 generation models (Opus 5.5, Sonnet 5.5, Haiku 5.5, Fable 5.1)
  ([`9c4b22d`](https://github.com/jupyter-naas/abi/commit/9c4b22da0f55866add94eb764b73b7588310679e))

### Testing

- **x_proxy**: The first-request migration test registers containers, as main's IAM names them
  ([`8fd86cf`](https://github.com/jupyter-naas/abi/commit/8fd86cf9068b7f00a82ef65dd4d2547f9090e97f))


## v3.65.0 (2026-11-07)

### Bug Fixes

- **agent**: PowerPointAgent's copy takes keep too; the sub-agent copy helper is public
  ([`5a6f7c0`](https://github.com/jupyter-naas/abi/commit/5a6f7c022a3ddae7cf9f3949ef765338ec19a56f))

- **iam**: An old-grammar owner holds only old-grammar scopes, by the old rules
  ([`1e1fbaf`](https://github.com/jupyter-naas/abi/commit/1e1fbaf4d8ba1cf1d42edb7d89fabfd97097d583))

- **marketplace**: Dagster bodies and the matched-tweets backfill have an identity
  ([`c395a87`](https://github.com/jupyter-naas/abi/commit/c395a871f49728d32559fbbfd389490c55d54483))

### Documentation

- Module scopes, declared catalogs and the upgrade note
  ([`d739301`](https://github.com/jupyter-naas/abi/commit/d73930148c9312a6624717408c80305fce3f0a20))

### Features

- **core**: Engine tokens, service keys, module manifests and broker confinement
  ([`5427041`](https://github.com/jupyter-naas/abi/commit/54270410aee2bcba731e258f8008492060e50140))

- **core**: Identity service verifies OIDC providers' tokens
  ([`a973f51`](https://github.com/jupyter-naas/abi/commit/a973f51f97a4657221c420963c175e177e3353af))

- **core**: The data services enforce IAM in their domain services
  ([`1de96d7`](https://github.com/jupyter-naas/abi/commit/1de96d776ab46fa45b4cb10f4ddf1dd96d0806a8))

- **nexus**: Every authorization decision goes through IAM
  ([`6eeb927`](https://github.com/jupyter-naas/abi/commit/6eeb9275d0748bf16f3837c081bfbc3ab5eb2804))


## v3.64.1 (2026-11-05)

### Bug Fixes

- **marketplace**: Install CPU-only torch for docling
  ([`384aeab`](https://github.com/jupyter-naas/abi/commit/384aeab7b2189bd23246b0a874d926b210686327))

### Documentation

- Point workflow documentation at durable workflows and remote classes
  ([`029846a`](https://github.com/jupyter-naas/abi/commit/029846a2c7340f39e561be0de8e40d8b386f0021))


## v3.64.0 (2026-11-02)

### Bug Fixes

- **google_search**: Declare Secret so optional key hydration can boot
  ([`daeb1fd`](https://github.com/jupyter-naas/abi/commit/daeb1fd9c0a71781b66431a0b3de9bc2b7a3e655))

### Code Style

- **people**: Square corners on LinkedIn import toast
  ([`def1cb3`](https://github.com/jupyter-naas/abi/commit/def1cb38eee6f843f082c85a93ac6a3c12dd1402))

### Features

- **LinkedInImport**: Enhance user option display with email and me label
  ([`0abd74a`](https://github.com/jupyter-naas/abi/commit/0abd74a4cd5042c3fe5f6d6a2d626a113b41a321))

- **module**: Load optional marketplace secrets without failing Engine.load
  ([`553749a`](https://github.com/jupyter-naas/abi/commit/553749a0b8e2cf6c0070b809bc5376a9d7470281))

- **people/web**: Enhance results page and shell behavior
  ([`2353150`](https://github.com/jupyter-naas/abi/commit/2353150755c035c9fb9f74060915fab6305db055))

### Refactoring

- **marketplace**: Hydrate optional secrets in module on_load
  ([`a1ed7df`](https://github.com/jupyter-naas/abi/commit/a1ed7dfe5113573112419b70b4e3b6a9707632f1))

- **marketplace**: Rely on empty config defaults for optional keys
  ([`0d982cb`](https://github.com/jupyter-naas/abi/commit/0d982cb5b353a513df6b85fb343e5ffa702f8de5))


## v3.63.0 (2026-10-30)

### Features

- **auth,linkedin**: Add owner_linkedin_url support and profile links
  ([`cb75a36`](https://github.com/jupyter-naas/abi/commit/cb75a362bebc608b001214ced4faa265aaf51c30))

- **linkedin**: Add extensive LinkedIn ontology and related modules
  ([`497dd6a`](https://github.com/jupyter-naas/abi/commit/497dd6a65c8726ea26db48a4d165538a776eaec5))

- **linkedin**: Align act of connection with the 7 Buckets people vocabulary
  ([`5562fde`](https://github.com/jupyter-naas/abi/commit/5562fde650da82d04683ca32fd86b63707552f18))

- **people**: Add connections network API and graph payload
  ([`00a4d91`](https://github.com/jupyter-naas/abi/commit/00a4d91b94e53a068bc436fd5888675313d2f98c))

- **people**: Add sorting by connections count to people search and connections
  ([`ea7fe94`](https://github.com/jupyter-naas/abi/commit/ea7fe94affdfd64d9337d6d933af27cc15bcf337))

- **people**: Connections tab, list/network toggle and LinkedIn import button
  ([`a851fdf`](https://github.com/jupyter-naas/abi/commit/a851fdfffc5bf807b22dc4a8c3dbae98a8797bb9))

- **people**: Enhance graph layout and visualization options
  ([`44ecce2`](https://github.com/jupyter-naas/abi/commit/44ecce2cc9c3bd809b073a710e7aedc5acb3a052))

- **people**: Serve LinkedIn connections from the people datasets
  ([`af2eaa7`](https://github.com/jupyter-naas/abi/commit/af2eaa776127c02406a9fdf57baa852fc183b36d))

### Refactoring

- **linkedin**: Remove Naas integration references and related code
  ([`c695145`](https://github.com/jupyter-naas/abi/commit/c6951455d816eb222770691a2d15c4030b4a14f7))


## v3.62.0 (2026-10-26)

### Bug Fixes

- Review findings of the durable workflows task
  ([`f2d12d8`](https://github.com/jupyter-naas/abi/commit/f2d12d8a8e61352e4f06eea466a48ac643a24a3c))

- **x**: A failing stage no longer stops the rest of a search or reprocess run
  ([`00ad9f1`](https://github.com/jupyter-naas/abi/commit/00ad9f1cc237965f75e3cec4e3f4c96898118d57))

- **x**: Give a poller a spare slot so an overlapping tick skips instead of queueing
  ([`12088a6`](https://github.com/jupyter-naas/abi/commit/12088a60d798bf3ec2a4e80c3ee6b18d83fe8759))

### Documentation

- Decisions in AGENTS.md instead of the removed ADR tree
  ([`07369f6`](https://github.com/jupyter-naas/abi/commit/07369f6ade0083273ef6101c832e1b58bafb600f))

### Features

- **x**: Run the recent-tweets flow as durable NATS workflows and jobs
  ([`d63145c`](https://github.com/jupyter-naas/abi/commit/d63145cbfc49bdb374ca054c54e2968bdf347455))

### Refactoring

- Commit staged changes for various libs and apps
  ([`3c52466`](https://github.com/jupyter-naas/abi/commit/3c5246681dfe4a341e18c43897439f1e8989e676))

### Testing

- **x**: A skipped mapping run is awaited by the search run and not synced
  ([`3bdda86`](https://github.com/jupyter-naas/abi/commit/3bdda867a585ea32c021265e450fae8eef1c646d))


## v3.61.1 (2026-10-21)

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


## v3.61.0 (2026-10-20)

### Bug Fixes

- **cli**: Point the dokploy messages at the site, fix a cron example in the module template
  ([`1c7d986`](https://github.com/jupyter-naas/abi/commit/1c7d986ec06b3e9908714a5bac42947950077bdc))

### Build System

- **marketplace**: Type-check the Dagster orchestrations with the legacy extra
  ([`cfb15ac`](https://github.com/jupyter-naas/abi/commit/cfb15aca2a990b930c13327223a70bd1ba400a3a))

### Chores

- Project lockfiles follow the 2.x versions main released
  ([`db051c0`](https://github.com/jupyter-naas/abi/commit/db051c0bd348f9a411321ea59061bf28e5cbc694))

- **nexus-map**: Commit staged changes and push
  ([`df724fe`](https://github.com/jupyter-naas/abi/commit/df724fe722b9bf76d6508ac88c6ae26b2aa3a29f))


## v3.60.0 (2026-10-13)

### Features

- **people-app**: Add workspace_id support and enhance app navigation config
  ([`6ac1869`](https://github.com/jupyter-naas/abi/commit/6ac1869beabc89e40f9ee434f84343218dc64b88))


## v3.59.0 (2026-10-09)

### Features

- **people**: Add support for workspace_dataset backend
  ([`7172bf2`](https://github.com/jupyter-naas/abi/commit/7172bf2a4897177b72cbb61fd1595a6d3d6be28b))

- **people-intel**: Add support for include_suffixes in graph config and workspace manifest
  ([`ac6e604`](https://github.com/jupyter-naas/abi/commit/ac6e6042f0f2ed92ac97fa889d9a559443ea05ba))

### Refactoring

- **people**: Improve error handling and logging in people resolver and results page
  ([`723148c`](https://github.com/jupyter-naas/abi/commit/723148c14a68403ae320f4dd68fef9b3b8ba1ff5))

- **people-intel**: Enhance people API routes with authentication and context
  ([`9de46e2`](https://github.com/jupyter-naas/abi/commit/9de46e257b99d3f0fe16007e69359e0a018050d5))

- **people-intel**: Update multiple modules and scripts for improvements and fixes
  ([`ed96de9`](https://github.com/jupyter-naas/abi/commit/ed96de9d594768c4053bf24850114b88a122b52c))

- **people-intel**: Update README and CSS for theme chrome variables
  ([`473d488`](https://github.com/jupyter-naas/abi/commit/473d488dc721cf7c9c099d865f8aab1879f2ebe9))


## v3.58.0 (2026-10-07)

### Features

- **intel-processes**: Add organization and people logo pipelines and utilities
  ([`d39062b`](https://github.com/jupyter-naas/abi/commit/d39062ba961596f4661354af9a1a47922b1723b3))

- **people**: Add optional LinkedIn contact link in search results
  ([`c0d1cc1`](https://github.com/jupyter-naas/abi/commit/c0d1cc12224e98ffc3d1c49af22baf2a3d0b4b86))

- **people**: Add support for organization logos from graph
  ([`aa4d605`](https://github.com/jupyter-naas/abi/commit/aa4d6052b4c21646b9870ee55de1b665275cff1b))

- **people**: Enhance graph visualization with ring clustering and image scaling
  ([`e58d31a`](https://github.com/jupyter-naas/abi/commit/e58d31a7366f1c254a6bc48907fce8930e73d141))

- **people**: Update search views and network API
  ([`b8f3a2a`](https://github.com/jupyter-naas/abi/commit/b8f3a2a805921940ebca0aa0d57fdcba1eb08cdb))

- **search**: Add highlight toggle and improve search UI
  ([`41f5a62`](https://github.com/jupyter-naas/abi/commit/41f5a62214dedc9d55b26be1441bd8d0a4537c5c))


## v3.57.1 (2026-10-06)

### Bug Fixes

- **people**: Remove deprecated cco:ont00000562 type from Person individuals
  ([`8637f71`](https://github.com/jupyter-naas/abi/commit/8637f716b6f0f41918fc88000cc38f40b74739ac))


## v3.57.0 (2026-10-05)

### Features

- **people**: Add network search API and network graph data
  ([`ec50d40`](https://github.com/jupyter-naas/abi/commit/ec50d40d0fce92eb7dd6bddc7dcd26ac0341d375))


## v3.56.0 (2026-10-05)

### Chores

- Commit staged changes
  ([`50d907d`](https://github.com/jupyter-naas/abi/commit/50d907d0cb5df755ed38cc2565adf0150a535c8a))

- Update naas-abi version and improve people app API mount docs
  ([`2916982`](https://github.com/jupyter-naas/abi/commit/29169822869cdc4a5f48332c5cbfff70a1cd46a7))

### Features

- **people-web**: Add tab overflow handling for results page tabs
  ([`9d2b60b`](https://github.com/jupyter-naas/abi/commit/9d2b60ba0833e2cffa3fb24c5ad8fd1bf4c653ac))

### Refactoring

- Move wsr to a module
  ([`4093027`](https://github.com/jupyter-naas/abi/commit/4093027f1485ef58ffbd2e6e2497df8d50a2757f))

- **ontologies**: Improve module ontology consolidation and path resolution
  ([`7d3bc9a`](https://github.com/jupyter-naas/abi/commit/7d3bc9a3eb346e7f116e1f0fa5839c4c6011e64e))

- **ontologies**: Update and add DocumentContentEntity ontology modules and related classes
  ([`fa6df3c`](https://github.com/jupyter-naas/abi/commit/fa6df3c6605687d2e814aa92e4c856c31e8898c1))

- **ontologies**: Update and add multiple ontology classes and processes
  ([`41f436a`](https://github.com/jupyter-naas/abi/commit/41f436a71c5cd42eba37f84a1fbb499a341dc4ca))

- **ontologies**: Update multiple ontology and process modules
  ([`41a95b3`](https://github.com/jupyter-naas/abi/commit/41a95b31bf70d199fc568d22e9db03e990eb8e3e))

- **ontologies**: Update people and personnel ontologies and related scripts
  ([`121a6b9`](https://github.com/jupyter-naas/abi/commit/121a6b990367f1590eada4250d47e2d73810bb3c))

- **organizations**: Move intelligence ontologies to modules/organizations
  ([`2e9ec7d`](https://github.com/jupyter-naas/abi/commit/2e9ec7d8a1f67e1836c60d76d84f10d589d78941))

- **people**: Commit staged changes for intelligence people module
  ([`b7ff703`](https://github.com/jupyter-naas/abi/commit/b7ff7031725e0193eecf01f044cc0bdf3a2199af))

- **people**: Move personnel cockpit components and scripts to intelligence people module
  ([`990c1f3`](https://github.com/jupyter-naas/abi/commit/990c1f3260c7fc3143a5214cd5c6cf2ed7dee9a3))

- **people**: Update multiple scripts, pipelines, ontologies, and demos
  ([`3c49986`](https://github.com/jupyter-naas/abi/commit/3c49986a2e7820e9024183c20cb9d3a6a71ebd9f))

- **people/web/lib**: Update API base handling and avatar image URL
  ([`8b51270`](https://github.com/jupyter-naas/abi/commit/8b51270b9c827057f25317aa762883707fb7527b))


## v3.55.0 (2026-10-01)


## v3.54.0 (2026-09-30)

### Bug Fixes

- **scripts**: Minor cleanup in _engine_bootstrap.py and audit_envelope_bookkeeping.py
  ([`953755a`](https://github.com/jupyter-naas/abi/commit/953755a32c0a55250aea9eed5059e476f4f5980b))

- **x_proxy**: Add count buckets sync and fallback for timeseries
  ([`2a6bae4`](https://github.com/jupyter-naas/abi/commit/2a6bae43b2445e669853ad085d16f294e6015813))

- **x_proxy**: Dedupe users by username with correct rank order
  ([`e37530a`](https://github.com/jupyter-naas/abi/commit/e37530a32ebaabc6c98eb273c48f1945d0817121))

- **x_proxy**: Merge username case variants in facet values and related fixes
  ([`6e26a21`](https://github.com/jupyter-naas/abi/commit/6e26a21665b0bd70c89d52924c1b919e90a2fbe2))

- **x_proxy**: Rename variable for clarity in count_endpoint_timeseries usage
  ([`c1540df`](https://github.com/jupyter-naas/abi/commit/c1540df09fbe6d752b19cd5e9fb2e4dd48f59dd8))

### Documentation

- **x**: Update AGENTS.md with count buckets only usage
  ([`5623434`](https://github.com/jupyter-naas/abi/commit/56234348067352a50ce500827c32ecb7c0a13d8f))

### Features

- **x**: Add --count-envelopes-only and --skip-count-envelopes flags to backfill_x_datasets.py
  ([`5623434`](https://github.com/jupyter-naas/abi/commit/56234348067352a50ce500827c32ecb7c0a13d8f))

- **x/scripts**: Add engine bootstrap and improve backfill and bookkeeping scripts
  ([`76aa9ad`](https://github.com/jupyter-naas/abi/commit/76aa9adb2d9106cceff970192889bb0a1ced032d))

- **x_proxy**: Add dataset-backed X Proxy HTTP endpoints and compaction orchestration
  ([`1c319c5`](https://github.com/jupyter-naas/abi/commit/1c319c5db0079e04f9482f2b5fa1b0050b020c16))

- **x_proxy**: Add first_post_at to author stats and backfill
  ([`020ca95`](https://github.com/jupyter-naas/abi/commit/020ca95cc0d55a08ba550ca391f36ce67c07fb9a))

- **x_proxy**: Add robust hourly count bucket normalization and merging
  ([`f19d9d0`](https://github.com/jupyter-naas/abi/commit/f19d9d00eff9296b4c7dcca0e8e335a050993893))

- **x_proxy**: Enhance user and tweet search filtering and stats
  ([`d720a58`](https://github.com/jupyter-naas/abi/commit/d720a58d05f1f80a2f3d3cce9ec8ed913ed0e8b7))

### Testing

- **x_proxy**: Update tests for cache and routes with minor fixes
  ([`b65d5d4`](https://github.com/jupyter-naas/abi/commit/b65d5d45b4d591faeef0e0fb81b40243e5a925b3))


## v3.53.1 (2026-09-23)

### Bug Fixes

- **x/orchestrations**: Improve dataset sync and app publish logic in
  XSearchRecentTweetsEventOrchestration
  ([`9692ab0`](https://github.com/jupyter-naas/abi/commit/9692ab0c3c639927bb4afb6e38c33e0e585b95d6))


## v3.53.0 (2026-09-23)

### Features

- **x_proxy**: Add envelope_paths_in_dataset bulk lookup and recent tweets file filtering
  ([`b466ef4`](https://github.com/jupyter-naas/abi/commit/b466ef4fa3210cf66ff82d8118d54ba5050a6a0e))


## v3.52.0 (2026-09-22)

### Features

- **x_reprocess**: Add observability and progress logging to envelope reprocessing
  ([`b4f4998`](https://github.com/jupyter-naas/abi/commit/b4f49985cedeb3276d69c9b916a65b3692e1dde8))


## v3.51.0 (2026-09-22)

### Bug Fixes

- Ruff error
  ([`ec392bb`](https://github.com/jupyter-naas/abi/commit/ec392bb417000518a4cb75d3a827a73d39f81874))

- Ruff errors
  ([`5789a1e`](https://github.com/jupyter-naas/abi/commit/5789a1eb2b27053c2aed20dda1169976e00c0a9b))

- Ruff EXE001 flag
  ([`abe806f`](https://github.com/jupyter-naas/abi/commit/abe806f484482b03a0f1e66d1b9c6c43bddb5949))

- **canonical**: Dedupe authors in canonical dataset query
  ([`db60b19`](https://github.com/jupyter-naas/abi/commit/db60b1958827c97e0507848acc29aff1d66cd198))

- **dataset**: Add check and refresh for dataset-spec COMMENT in DuckLake tables
  ([`f7f6042`](https://github.com/jupyter-naas/abi/commit/f7f604290e553ede370ead8df194bb11aadc9eb3))

- **graph-explorer**: Update graph explorer and related services with enhancements and fixes
  ([`ba578e3`](https://github.com/jupyter-naas/abi/commit/ba578e32a07db36be1810ff62349e4b0fd86a4c2))

- **sync**: Reorder imports for clarity in dataset sync and test scripts
  ([`deab3a4`](https://github.com/jupyter-naas/abi/commit/deab3a4d4ef4536fb56aaa574780602b5063427c))

- **x**: Fix errors and add pending-from-audit option to backfill_x_datasets
  ([`442f6d7`](https://github.com/jupyter-naas/abi/commit/442f6d700c58353998b92c791b4b4d7288807627))

- **x/scripts**: Update docs and suppress LangChain deprecation warnings
  ([`de35b58`](https://github.com/jupyter-naas/abi/commit/de35b58614a99531749d5ffe79eeb0afc131c7a4))

- **x_proxy**: Apply staged changes including deletions and refactors
  ([`2dd0122`](https://github.com/jupyter-naas/abi/commit/2dd01222956e1ea267630a094fc3e2bf1a87eb9a))

- **x_proxy**: Deduplicate authors in dataset queries and add tests
  ([`b29f57b`](https://github.com/jupyter-naas/abi/commit/b29f57b648106966ef2bf512cbf238438669f474))

- **x_proxy**: Update imports and fix references in envelope bookkeeping and related scripts
  ([`f65f62f`](https://github.com/jupyter-naas/abi/commit/f65f62f2de834a2b85f5be8ea2cc77355a2bba38))

### Features

- **orchestrations**: Add default run configs for launchpad jobs
  ([`58d8a21`](https://github.com/jupyter-naas/abi/commit/58d8a216b7383bda7a0fb324067607ecdcb7714a))

- **x/orchestrations**: Add skip_graph_map option and improve file reprocessing logic
  ([`b0dabef`](https://github.com/jupyter-naas/abi/commit/b0dabef8171442c7e68e94e74de85aa05d9867d7))

- **x_proxy**: Add envelope bookkeeping audit and tests
  ([`c339afc`](https://github.com/jupyter-naas/abi/commit/c339afc026ba7612ff71066687f1925bea30f8ef))


## v3.50.0 (2026-09-21)

### Bug Fixes

- **x-proxy-dataset**: Apply various minor fixes and updates
  ([`6becfb5`](https://github.com/jupyter-naas/abi/commit/6becfb51527d799a4222f2c5243a690935d19386))

- **x-proxy-dataset-service**: Minor code cleanups and fixes
  ([`a7528e5`](https://github.com/jupyter-naas/abi/commit/a7528e5b1ec3ecd1356e59ad78cc0730de96c94f))

### Chores

- **scripts**: Remove shebang lines from x dataset scripts
  ([`82e237c`](https://github.com/jupyter-naas/abi/commit/82e237c5acb848de2d4d7b7a74cf780b2b1cc66e))


## v3.49.1 (2026-09-18)

### Bug Fixes

- **x_proxy**: Update script paths in build.sh
  ([`8b320e8`](https://github.com/jupyter-naas/abi/commit/8b320e8145003bf230eed2ecd47e5167c58046ef))


## v3.49.0 (2026-09-17)

### Features

- **bedrock**: Add GPT-5.6 Sol model support on Amazon Bedrock
  ([`42a9fdf`](https://github.com/jupyter-naas/abi/commit/42a9fdf21c40f8d7090583932a4ef33ffda1a689))

- **nexus-build-app**: Add role-based visibility for office agents
  ([`02276d4`](https://github.com/jupyter-naas/abi/commit/02276d49c4f37924f647eb3ca8101dd2155a2f18))

### Testing

- **x-agent**: Add hermetic fixtures and skip routing tests for XAgent
  ([`15636a1`](https://github.com/jupyter-naas/abi/commit/15636a16952bcc34536e875bc89907c0bcafa6ac))


## v3.48.1 (2026-09-14)

### Bug Fixes

- **x_proxy**: Update UserDetail component and config for improved feed handling
  ([`dc29d09`](https://github.com/jupyter-naas/abi/commit/dc29d09b52dde5da7325414606242bf1bda5e477))


## v3.48.0 (2026-09-13)

### Features

- **x/orchestrations**: Add signal-based timeout for file reprocessing
  ([`1c9a25e`](https://github.com/jupyter-naas/abi/commit/1c9a25e3bb9e3205abf1dff1d4bae0f273eceff7))


## v3.47.0 (2026-09-13)

### Features

- **x_proxy**: Enhance publish and search_users with cache release and memory optimization
  ([`95262f4`](https://github.com/jupyter-naas/abi/commit/95262f4c3c73b667e03f791bf722630ff80d4610))


## v3.46.0 (2026-09-13)

### Features

- **x_proxy**: Enhance warm_usernames to accept explicit posts and add test
  ([`e3fef22`](https://github.com/jupyter-naas/abi/commit/e3fef226f1d818922e6663af3a735d3fde63c449))


## v3.45.3 (2026-09-12)

### Bug Fixes

- **x_proxy**: Update search tweets publish and cache reader
  ([`4f16a55`](https://github.com/jupyter-naas/abi/commit/4f16a551cf19da2c5a1c166f55730a3f0dff5c3e))


## v3.45.2 (2026-09-12)

### Bug Fixes

- **x_proxy**: Add type checking and improve orchestration scheduling
  ([`74067df`](https://github.com/jupyter-naas/abi/commit/74067df90cfc589fb095475ceffbc3de6dbc35a0))


## v3.45.1 (2026-09-12)

### Bug Fixes

- **x_proxy**: Optimize post indexing and update schedule
  ([`94abc97`](https://github.com/jupyter-naas/abi/commit/94abc97bd439dd99d2b4b9e942fe904a32d1b2a9))


## v3.45.0 (2026-09-11)

### Features

- **x_proxy**: Add server-side tweet search with filtering and pagination
  ([`b05c5af`](https://github.com/jupyter-naas/abi/commit/b05c5af4ef03d17052534182338f59f9a6f07ec9))


## v3.44.0 (2026-09-11)

### Features

- **x-proxy**: Enhance tweet search UI and update dependencies
  ([`69e679c`](https://github.com/jupyter-naas/abi/commit/69e679c5c59c5f8e67412e94c20d8fa6d269e303))

- **x-proxy-app**: Commit staged changes for x-proxy app
  ([`03ffe4d`](https://github.com/jupyter-naas/abi/commit/03ffe4d4c92e6812b86f39a0f01a313ce19b9c16))


## v3.43.2 (2026-09-10)

### Bug Fixes

- **x-pipelines**: Improve TweetLanguage individual linking in graph builder
  ([`1a21d63`](https://github.com/jupyter-naas/abi/commit/1a21d632005891587eb9bfb88ab6454d6ba497b3))


## v3.43.1 (2026-09-10)

### Bug Fixes

- Make check errors
  ([`b625142`](https://github.com/jupyter-naas/abi/commit/b625142be94d315fe6afe4cbc5e8180237079a9f))


## v3.43.0 (2026-09-08)

### Bug Fixes

- Update various files including pyproject.toml, manifest.json, CSS, and TSX components
  ([`2dab230`](https://github.com/jupyter-naas/abi/commit/2dab23059560b1155210787bfc09d855acbd4dd2))

### Documentation

- **x**: Update search queries documentations
  ([`3b3dedd`](https://github.com/jupyter-naas/abi/commit/3b3deddfc2082f0d85ed93a3875cfd440b1777bf))

### Features

- **x_proxy**: Add warm_usernames function to refresh search_users shards
  ([`c5eaf5b`](https://github.com/jupyter-naas/abi/commit/c5eaf5bb2e95e7aecdbfda49dee89bb55261f952))


## v3.42.1 (2026-09-07)

### Bug Fixes

- **x**: Update search queries from 'drone' to 'openai' and 'anthropic'
  ([`e9c4ffc`](https://github.com/jupyter-naas/abi/commit/e9c4ffc83928601f331a57d21a0fc3f6939c82cb))


## v3.42.0 (2026-09-07)


## v3.41.1 (2026-09-07)

### Bug Fixes

- **core,abi,marketplace**: Pass json_schema_extra instead of Field(example=)
  ([`ec8f6fd`](https://github.com/jupyter-naas/abi/commit/ec8f6fda79fa3e47cddfff0736f6590068a98fac))


## v3.41.0 (2026-09-03)

### Features

- **code**: Add local git and sandbox runtime for Slides-parity dev
  ([#1242](https://github.com/jupyter-naas/abi/pull/1242),
  [`c9beaae`](https://github.com/jupyter-naas/abi/commit/c9beaae75563d8ac0e137ec8da81a48d4472bcaa))

- **code**: Local git + sandbox runtime (Slides-parity)
  ([#1242](https://github.com/jupyter-naas/abi/pull/1242),
  [`c9beaae`](https://github.com/jupyter-naas/abi/commit/c9beaae75563d8ac0e137ec8da81a48d4472bcaa))

### Testing

- **x_build_app_x_proxy**: Add test for runtime ABIModule resolution in build cycle
  ([`0509911`](https://github.com/jupyter-naas/abi/commit/050991114d7c90ff64c463fe13d28a7ad9ccddde))


## v3.40.0 (2026-09-02)

### Bug Fixes

- Update versions and platform markers in uv.lock and fix datetime usage in CacheService_test.py
  ([`5a116a2`](https://github.com/jupyter-naas/abi/commit/5a116a2f1b70fcdb65bd7e3fb15332f393a7aa1c))

- **x-orchestrations**: Update versions and import order in orchestration
  ([`bf70a40`](https://github.com/jupyter-naas/abi/commit/bf70a404e8aad3bd7b45a39e63cba0fd13b4aa41))

### Features

- **x-orchestrations**: Update default trigger status to RUNNING
  ([`0d88489`](https://github.com/jupyter-naas/abi/commit/0d884891270ebfd8fe52a8d4daf905f349c14d9c))


## v3.39.0 (2026-08-28)

### Features

- **proxy-app**: Add 'all time' scenario window and adjust aggregations accordingly
  ([`a34c437`](https://github.com/jupyter-naas/abi/commit/a34c4376ee593f9f91bc85d6f97541eb19d36eea))


## v3.38.0 (2026-08-28)

### Bug Fixes

- **x_proxy**: Rename x_build_app to x_build_app_x_proxy and update related orchestration and routes
  ([`703325d`](https://github.com/jupyter-naas/abi/commit/703325d937483dbbfffbc1c415f74762e5f90583))

### Features

- **x_proxy**: Add build.sh and update manifest for rebuild hook
  ([`c4536f5`](https://github.com/jupyter-naas/abi/commit/c4536f547e31521844a95862c1c44a6928c5b2dc))


## v3.37.2 (2026-08-28)

### Bug Fixes

- Rename orchestations x
  ([`16ed753`](https://github.com/jupyter-naas/abi/commit/16ed7535b0052740a62896e952a2c77846b6fabe))


## v3.37.1 (2026-08-28)

### Chores

- Update GitAgent tools and bump versions in uv.lock
  ([`4dfc106`](https://github.com/jupyter-naas/abi/commit/4dfc1065591e4c40b72bbd2b0eb7592dd60f6af3))


## v3.37.0 (2026-08-28)

### Bug Fixes

- **agent**: Coerce empty-string keys from tool call args to avoid Bedrock validation errors
  ([`8cc30a6`](https://github.com/jupyter-naas/abi/commit/8cc30a6de4339706ef5b0e4f7d618c45e5526ea2))

### Features

- Add DatasetService and Nexus Datasets UI ([#1213](https://github.com/jupyter-naas/abi/pull/1213),
  [`ab82d5c`](https://github.com/jupyter-naas/abi/commit/ab82d5c7feff1cb90ef6572f0da226d86bbdd5b8))


## v3.36.4 (2026-08-20)


## v3.36.3 (2026-08-19)


## v3.36.2 (2026-08-19)

### Bug Fixes

- **sanax**: Restore LinkedIn profile URL construction after lint cleanup.
  ([`00cd7ca`](https://github.com/jupyter-naas/abi/commit/00cd7cab03ae51af4fc2a73fbb322f83367942c2))


## v3.36.1 (2026-08-18)

### Bug Fixes

- Bump uv.lock libs
  ([`ef92f2c`](https://github.com/jupyter-naas/abi/commit/ef92f2c380878e8525ad7edb2f6009abd71dbd6f))


## v3.36.0 (2026-08-17)

### Features

- **x**: Add support for scheduled files-reprocessing triggers with cron
  ([`0f625fe`](https://github.com/jupyter-naas/abi/commit/0f625fe39f22fe239c1348dc57919e4a38092fe2))


## v3.35.2 (2026-08-17)

### Bug Fixes

- **naas_abi_marketplace**: Remove unused import field_validator from pydantic
  ([`fb2c548`](https://github.com/jupyter-naas/abi/commit/fb2c548dcff47b6bcddf686ef0be2c51bd618972))


## v3.35.1 (2026-08-17)

### Bug Fixes

- Remove orchestration count recents tweets not used
  ([`fdd7fc4`](https://github.com/jupyter-naas/abi/commit/fdd7fc471500d5a2be971ed43553d2ff05ff1506))


## v3.35.0 (2026-08-17)

### Chores

- **x/orchestrations**: Update orchestration config schema
  ([`c7da479`](https://github.com/jupyter-naas/abi/commit/c7da4797ab310bc48d8b45d6871641eb03d8f142))

### Features

- **x/cache**: Improve watermark handling and batch processing
  ([`c7da479`](https://github.com/jupyter-naas/abi/commit/c7da4797ab310bc48d8b45d6871641eb03d8f142))

### Testing

- **x/cache**: Add tests for Redis watermark fallback and manifest rebuild
  ([`c7da479`](https://github.com/jupyter-naas/abi/commit/c7da4797ab310bc48d8b45d6871641eb03d8f142))


## v3.34.6 (2026-08-14)

### Bug Fixes

- Refactor posts search page
  ([`86fe1f6`](https://github.com/jupyter-naas/abi/commit/86fe1f6162a74dcb389d9760633b6b19d152a9bb))

- Ruff errors
  ([`c816229`](https://github.com/jupyter-naas/abi/commit/c816229ad4c8274d2f5034d4e959b897659e1b02))

### Refactoring

- X user page & posts
  ([`5f2f2c2`](https://github.com/jupyter-naas/abi/commit/5f2f2c265d2241fb67f89534d7a1073f76790f26))


## v3.34.5 (2026-08-14)


## v3.34.4 (2026-08-14)

### Bug Fixes

- Search username on x app
  ([`1739501`](https://github.com/jupyter-naas/abi/commit/1739501c5fbdf427e3c09efeb7e9252a7fee92ff))


## v3.34.3 (2026-08-14)


## v3.34.2 (2026-08-14)

### Bug Fixes

- Display referenced tweets in author page
  ([`87f84be`](https://github.com/jupyter-naas/abi/commit/87f84beaf838f28d7ebef072268d0e8ac913fc39))


## v3.34.1 (2026-08-14)

### Bug Fixes

- Rename x app
  ([`686cba0`](https://github.com/jupyter-naas/abi/commit/686cba08d7fa5278aec9f12fe49754cc5fd3b026))


## v3.34.0 (2026-08-14)

### Bug Fixes

- **cache**: Update import paths for x app cache modules
  ([`8534b01`](https://github.com/jupyter-naas/abi/commit/8534b01cffbd42a638ff1a35adb703eb93148546))

- **x-app**: Update cache handling and schema version
  ([`65d54b0`](https://github.com/jupyter-naas/abi/commit/65d54b0f6947962c3a6e65f3fdddd24ca7dcc540))

### Features

- **x**: Add banded aggregates for efficient scenario window queries
  ([`34a66e6`](https://github.com/jupyter-naas/abi/commit/34a66e64506f957e5c4d4fe7fe54537c09fd284d))

- **x**: Add Parquet projection cache for X app ingest envelopes
  ([`c025c07`](https://github.com/jupyter-naas/abi/commit/c025c07676fba2c1592df7c9034d3b0f0d9920d9))

- **x-app**: Add projection routing for query caching
  ([`cdde220`](https://github.com/jupyter-naas/abi/commit/cdde220bc36936741988e103ab707faef4a3a0a3))


## v3.33.6 (2026-08-10)

### Bug Fixes

- Add media in table
  ([`84e98ce`](https://github.com/jupyter-naas/abi/commit/84e98ce4fad942dab5d9f43936dc249949c4dc3f))


## v3.33.5 (2026-08-04)


## v3.33.4 (2026-08-04)


## v3.33.3 (2026-08-04)


## v3.33.2 (2026-08-04)


## v3.33.1 (2026-08-04)


## v3.33.0 (2026-08-04)

### Bug Fixes

- Bump uv lock
  ([`0a82147`](https://github.com/jupyter-naas/abi/commit/0a82147b04ab30fbc98f5011ed6d25cf30b40887))

- Count page remove barchart
  ([`4d7917e`](https://github.com/jupyter-naas/abi/commit/4d7917e9ee25a1cb3ecc9b77486fd63d7e843f2d))

- Display media in table
  ([`ce0d341`](https://github.com/jupyter-naas/abi/commit/ce0d3419c930a9b93afd34e6653999aa06853476))

- Rename app + add favicon + users
  ([`77ccc93`](https://github.com/jupyter-naas/abi/commit/77ccc938bdee29ca4c2971e0f85fca4daedd0a71))

- **workflows**: Improve configuration initialization in XCountRecentTweetsWorkflow tests
  ([`c8295ef`](https://github.com/jupyter-naas/abi/commit/c8295ef5ae1c80686a77ec0cd65783798f7dcd78))

### Features

- Create user page
  ([`e6ddd21`](https://github.com/jupyter-naas/abi/commit/e6ddd212c98ce68ad5278f30e12bdde92fca3548))

- **x**: Add configurable scheduling for recent tweets workflows
  ([`6ebdf58`](https://github.com/jupyter-naas/abi/commit/6ebdf58819d462292bed86e2a802d8080095049b))

- **x**: Add scheduled orchestration to rebuild X app dashboard hourly
  ([`e9bec96`](https://github.com/jupyter-naas/abi/commit/e9bec967bf5d9e2a5795a033410f1c738b120a7a))

- **x-app**: Add live tweet search with column filters
  ([`e0d6407`](https://github.com/jupyter-naas/abi/commit/e0d6407da63343a72920f0fd9ef4327daed6d9e5))

- **x-app**: Add support for extrapolating in-progress hour counts with J-1 pro-rated estimates
  ([`e5ddc7f`](https://github.com/jupyter-naas/abi/commit/e5ddc7fb92b34e2143c61d2b71bada8f1df64570))

### Refactoring

- Search user
  ([`d0e8868`](https://github.com/jupyter-naas/abi/commit/d0e88684f64e7ddb67483b22feb86ed73a21469c))


## v3.32.0 (2026-08-03)

### Bug Fixes

- Remove adjust entries
  ([`e3f1d42`](https://github.com/jupyter-naas/abi/commit/e3f1d428a01cc4d96ad09f15d4d8a39b4ac7f598))

- Remove refs
  ([`ca9d679`](https://github.com/jupyter-naas/abi/commit/ca9d679c1d71724d5b7bd331b1e9795c50edca17))

- Treasury section pages
  ([`c146948`](https://github.com/jupyter-naas/abi/commit/c146948c1dabd4eff373742e8ccc4c740a385c3e))

- **auth**: Update root password naming and session role
  ([`532bbf8`](https://github.com/jupyter-naas/abi/commit/532bbf8f27f57751aeeed187b5117366255ff2b9))

### Chores

- Update lockfile and wrangler.toml auth secret comment
  ([`49ade07`](https://github.com/jupyter-naas/abi/commit/49ade07f9c8621af848f1e9dd15dcb8c758df205))

### Features

- Add accounting pages
  ([`6183fd6`](https://github.com/jupyter-naas/abi/commit/6183fd616a0516a06f118c09d7fe29c736664171))

- Admin section pages
  ([`dedc701`](https://github.com/jupyter-naas/abi/commit/dedc701f35ba748a61c46d392c752dba6b34980a))

- Pages operations
  ([`afbffce`](https://github.com/jupyter-naas/abi/commit/afbffce4bef4fb0c4d987ea36127dabf4189934c))

- Update financial cockpit app with English translations and new dashboard section
  ([`5f4b42f`](https://github.com/jupyter-naas/abi/commit/5f4b42f855684ddf4d00d9ecf922b5a44d258ef6))

- **balance-sheet**: Add balance sheet demo dataset and UI components
  ([`ed3d5e0`](https://github.com/jupyter-naas/abi/commit/ed3d5e071df9db16c85eea4d6cb71e2215d8f014))

- **financial-cockpit**: Add cash flow and financial ratios pages
  ([`759e4f5`](https://github.com/jupyter-naas/abi/commit/759e4f5265a9a151ec1bb475a32e403adc0adc08))

- **financial-cockpit**: Add new demo data generators and dashboard sections
  ([`8daf268`](https://github.com/jupyter-naas/abi/commit/8daf2684cbab1d7b1ee6b51c97503ec4966eb23c))

- **financial-cockpit**: Add revenue and COGS breakdown tables and KPIs
  ([`45a5693`](https://github.com/jupyter-naas/abi/commit/45a5693a32513e63f9624f3359967f6f4640c82e))

### Refactoring

- Code structure
  ([`0a83fb5`](https://github.com/jupyter-naas/abi/commit/0a83fb59f5cabe8107bd87af8ae9c26f4dd5ef93))

- Scripts structure
  ([`08d8103`](https://github.com/jupyter-naas/abi/commit/08d8103eb85161d709ea5f1d95b193941d1ee717))


## v3.31.0 (2026-08-03)

### Features

- **onboarding**: Default new projects to OpenRouter + Gemma 4
  ([#1156](https://github.com/jupyter-naas/abi/pull/1156),
  [`a89f9d0`](https://github.com/jupyter-naas/abi/commit/a89f9d0dd71b8e351b0a9f943f939ca40f225386))


## v3.30.0 (2026-08-03)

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


## v3.29.0 (2026-08-02)

### Bug Fixes

- **ollama**: Honour the advertised context, the agent's tool claim, and container reachability
  ([`b1e9cab`](https://github.com/jupyter-naas/abi/commit/b1e9cab6b4a7e8e613d6325688dd2762da9b884d))

- **ollama**: Make the Nexus API use the module's endpoint and default model
  ([`ac25c97`](https://github.com/jupyter-naas/abi/commit/ac25c97f30d143523021954c1a544681361d325c))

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


## v3.28.1 (2026-07-28)


## v3.28.0 (2026-07-27)

### Features

- Financial cockpit v0
  ([`60a7e07`](https://github.com/jupyter-naas/abi/commit/60a7e073e954e8bbf768969050e3500c2b1939d0))

- **financial-cockpit**: Update brand identity and metadata handling
  ([`ee7ed6d`](https://github.com/jupyter-naas/abi/commit/ee7ed6dc19033de63b76b01d488c7a867c32b640))


## v3.27.0 (2026-07-27)

### Bug Fixes

- Publish app on orchestration refresh
  ([`64c6220`](https://github.com/jupyter-naas/abi/commit/64c6220f24ad4d84465eacef39e6f9efd1514d40))

### Features

- **x-app**: Add Next.js web UI for X Recent Tweets dashboard
  ([`4b6707d`](https://github.com/jupyter-naas/abi/commit/4b6707d07e3c8dff61e0a276295bbe6e097faedd))

- **x-app**: Add X Recent Tweets app with SPARQL snapshots and dashboard
  ([`1b267d7`](https://github.com/jupyter-naas/abi/commit/1b267d78992b20a2957899a07793f7fced7b98dc))


## v3.26.1 (2026-07-24)

### Bug Fixes

- **x**: Improve tweet fetching logic in XSearchRecentTweetsWorkflow
  ([`0f0d594`](https://github.com/jupyter-naas/abi/commit/0f0d594407a1fe3fc11349cfd93d5650de7f3771))


## v3.26.0 (2026-07-24)


## v3.25.1 (2026-07-23)

### Performance Improvements

- **engine**: Do not run ontology codegen on every engine load
  ([#1085](https://github.com/jupyter-naas/abi/pull/1085),
  [`d821755`](https://github.com/jupyter-naas/abi/commit/d82175503470c14c57ada6ac0a266221b5075b40))


## v3.25.0 (2026-07-23)

### Bug Fixes

- **x**: Optimize tweet count calculation in XSearchRecentTweetsWorkflow
  ([`32f03af`](https://github.com/jupyter-naas/abi/commit/32f03affc2a2efff73e77a08c8e4e2043c9a833e))

### Features

- **x**: Add incremental batching and envelope flushing to XSearchRecentTweetsWorkflow
  ([`fea389b`](https://github.com/jupyter-naas/abi/commit/fea389b19251c74fe8d43ee077fa28500fb0eecc))


## v3.24.0 (2026-07-23)

### Bug Fixes

- **agent**: Update versions and fix type casting in Agent.py
  ([`1c913b1`](https://github.com/jupyter-naas/abi/commit/1c913b1cd6813b074bee2ab96a221678fbe4d452))

### Features

- **x**: Add max_concurrent_runs to control concurrent Dagster runs
  ([`f08afa7`](https://github.com/jupyter-naas/abi/commit/f08afa7e8ab481e81d4148d81141563875241c76))


## v3.23.0 (2026-07-21)

### Bug Fixes

- **anthropic**: Increase max_tokens to 8192 for Claude models
  ([`4665096`](https://github.com/jupyter-naas/abi/commit/466509618a44e369a0b9bd184c77630dbc7bd664))

- **chat-interface**: Handle settled unparseable skill drafts with error message
  ([`4665096`](https://github.com/jupyter-naas/abi/commit/466509618a44e369a0b9bd184c77630dbc7bd664))

- **chat-primary-adapter**: Use build_abi_injection_preamble instead of build_user_context_addendum
  ([`4665096`](https://github.com/jupyter-naas/abi/commit/466509618a44e369a0b9bd184c77630dbc7bd664))

### Chores

- Bump naas-abi-marketplace version to 3.22.4
  ([`4665096`](https://github.com/jupyter-naas/abi/commit/466509618a44e369a0b9bd184c77630dbc7bd664))

### Features

- **chat-service**: Add build_abi_injection_preamble for ABI agents
  ([`4665096`](https://github.com/jupyter-naas/abi/commit/466509618a44e369a0b9bd184c77630dbc7bd664))

- **chat-service**: Support injection_preamble in complete_chat and complete_with_abi
  ([`4665096`](https://github.com/jupyter-naas/abi/commit/466509618a44e369a0b9bd184c77630dbc7bd664))


## v3.22.4 (2026-07-21)

### Bug Fixes

- **naas-abi-marketplace**: Update versions in uv.lock for naas-abi and related packages
  ([`2afbab5`](https://github.com/jupyter-naas/abi/commit/2afbab502cba1ef409c3bfe5b91220bcea0e29bc))


## v3.22.3 (2026-07-21)

### Bug Fixes

- **agent**: Update call_model return type to include 'current_active_agent'
  ([`b56e4f9`](https://github.com/jupyter-naas/abi/commit/b56e4f9ad73c021cfe4344edbd1229fb0eaa82d4))


## v3.22.2 (2026-07-15)

### Bug Fixes

- **x/integrations**: Correct conditional logic for search_count_fields parameter
  ([`47b8c71`](https://github.com/jupyter-naas/abi/commit/47b8c715e42d0118951663e107d6f12a7bf88d31))


## v3.22.1 (2026-07-09)

### Bug Fixes

- **agent**: Update OpenRouterAgent and primary adapter for chat model and URL scheme
  ([`c7ce1d8`](https://github.com/jupyter-naas/abi/commit/c7ce1d861c2dd1f1eec9eff4541603213adc6f6c))

### Refactoring

- **module**: Add include_models filter to selectively load models
  ([`9307856`](https://github.com/jupyter-naas/abi/commit/93078569d7c6e67718225e942a7a329edaab236e))


## v3.22.0 (2026-07-08)

### Features

- **openrouter**: Prefer registered canonical model or fallback to full model id
  ([`9225a52`](https://github.com/jupyter-naas/abi/commit/9225a528970f2db28e493dc346d3812e7652043e))


## v3.21.2 (2026-07-08)

### Bug Fixes

- Update model references to latest canonical model IDs
  ([`4612bca`](https://github.com/jupyter-naas/abi/commit/4612bcaf67309083758345d999fe9780a0807743))

### Chores

- Update lockfile
  ([`33b6ef6`](https://github.com/jupyter-naas/abi/commit/33b6ef65ad15e074efd5a784e98e443eae08c4ff))

### Refactoring

- **models**: Rename model display names for clarity and consistency
  ([`e058f7d`](https://github.com/jupyter-naas/abi/commit/e058f7d8fcc67eff7776f1da0954c1bd8773e376))


## v3.21.1 (2026-07-08)

### Bug Fixes

- **ci**: Simplify API deployment version check and extend timeout
  ([`b150164`](https://github.com/jupyter-naas/abi/commit/b15016466b2f5a3c2b808ee724e0bbef6e1f1f6a))


## v3.21.0 (2026-07-08)

### Features

- **api**: Reconcile workspace agents with code class registry
  ([`2c8c282`](https://github.com/jupyter-naas/abi/commit/2c8c282a671789a3c5bcad9f0eec3272d02a2369))

- **openrouter**: Add create_agents config to control agent creation
  ([`2c8c282`](https://github.com/jupyter-naas/abi/commit/2c8c282a671789a3c5bcad9f0eec3272d02a2369))

- **web**: Sync agents store with backend reconciliation on first fetch
  ([`2c8c282`](https://github.com/jupyter-naas/abi/commit/2c8c282a671789a3c5bcad9f0eec3272d02a2369))


## v3.20.1 (2026-07-08)

### Bug Fixes

- **git**: Update GitAgent.py to improve commit and add functionality
  ([`719647b`](https://github.com/jupyter-naas/abi/commit/719647b1f709628587c39fc549aaa3f89ba840e7))

- **git/agents**: Improve PullRequestDescriptionAgent to require non-empty description argument
  ([`f7e5e63`](https://github.com/jupyter-naas/abi/commit/f7e5e63b208853a208b86e24dee90f6ebc3358a9))


## v3.20.0 (2026-07-07)

### Features

- **x_integration**: Add count_recent_tweets method for tweet counts
  ([`5fd9e96`](https://github.com/jupyter-naas/abi/commit/5fd9e96db7f5c2dd6a8cdf8ee709b439f2dd314c))

### Refactoring

- Add support for resolved effective model IDs in agents
  ([`4d90115`](https://github.com/jupyter-naas/abi/commit/4d901152c84ba533f7eb4d857c3ea154105eeb3a))

- **chatbar**: Improve agent selector and update ontology models
  ([`c8fde3c`](https://github.com/jupyter-naas/abi/commit/c8fde3cc62274b3928a74a6f53c89a58291177cb))


## v3.19.0 (2026-07-07)


## v3.18.0 (2026-07-07)

### Features

- **anthropic**: Add new ClaudeSonnet5 and ClaudeOpus48 models
  ([`f270908`](https://github.com/jupyter-naas/abi/commit/f270908d9b6f7a56608263ed2f74de210a71d86f))


## v3.17.0 (2026-07-02)

### Features

- **openrouter**: Expose OpenAI text-embedding-3-small and ada-002
  ([#1053](https://github.com/jupyter-naas/abi/pull/1053),
  [`5613ab6`](https://github.com/jupyter-naas/abi/commit/5613ab67fb99c5f3aaa852e1b8974b6c7976e9f0))


## v3.16.0 (2026-06-30)

### Features

- **x**: Add scheduled files-reprocessing sensors for search_recent_tweets_files
  ([`aea27f6`](https://github.com/jupyter-naas/abi/commit/aea27f6b482011b1bb5f9bb487bfd9b8b3415729))


## v3.15.0 (2026-06-30)


## v3.14.0 (2026-06-30)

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


## v3.13.0 (2026-06-30)

### Features

- **x**: Add event-driven ingestion sensors for search_recent_tweets
  ([`3daeeeb`](https://github.com/jupyter-naas/abi/commit/3daeeeb3a204c7d22f8e50692fafb64b5d0271c1))


## v3.12.0 (2026-06-30)

### Features

- **x/orchestrations**: Add launchpad override support and enhance orchestration ops
  ([`ff9fa58`](https://github.com/jupyter-naas/abi/commit/ff9fa58c474ada9e8c7fabd8daa763eabf348fc5))


## v3.11.0 (2026-06-29)

### Bug Fixes

- **email**: Simplify attachment inline and cid handling
  ([`17bc48d`](https://github.com/jupyter-naas/abi/commit/17bc48dd744de843b35ee57facf43241c2b55f64))


## v3.10.0 (2026-06-28)


## v3.9.1 (2026-06-26)

### Bug Fixes

- **ontologies**: Add source sha256 and metadata to XOntology
  ([`d526ed8`](https://github.com/jupyter-naas/abi/commit/d526ed8ce02abcb37e934b021d26c4c986b8f761))

### Chores

- Update naas-abi-core, naas-abi, and naas-abi-cli package versions in lockfiles
  ([`d526ed8`](https://github.com/jupyter-naas/abi/commit/d526ed8ce02abcb37e934b021d26c4c986b8f761))

### Refactoring

- **x**: Remove XTweetFileIngestionConfiguration and related pipeline batch size doc
  ([`d0b9d5a`](https://github.com/jupyter-naas/abi/commit/d0b9d5ae444eda63baed7b99331447689c0e4cb0))


## v3.9.0 (2026-06-23)

### Features

- **x**: Add spend guard for X recent tweets search workflow
  ([`7a4ef1c`](https://github.com/jupyter-naas/abi/commit/7a4ef1cfad9232b0575e817b4a47281f5231573b))

- **x**: Update recent tweets workflow and tests
  ([`58434a2`](https://github.com/jupyter-naas/abi/commit/58434a2c88368d2832b3ddc3150652d2e4b06fe9))


## v3.8.0 (2026-06-22)

### Features

- **sendgrid**: Add support for attachments in SendGrid email integration
  ([`1375b18`](https://github.com/jupyter-naas/abi/commit/1375b18879dc113e952541cd4c1fef35bb020a25))


## v3.7.0 (2026-06-19)

### Features

- **bedrock-models**: Add GPT-5.4 and GPT-5.5 Bedrock models
  ([`a6f171b`](https://github.com/jupyter-naas/abi/commit/a6f171b037694b617f1a0e406571b0b081e153e1))


## v3.6.0 (2026-06-18)

### Features

- **x_integration**: Add retry with Fibonacci backoff for transient HTTP errors
  ([`29250fb`](https://github.com/jupyter-naas/abi/commit/29250fb405175bacb067afc01598d63d144977cb))


## v3.5.0 (2026-06-18)

### Features

- **x**: Add full_text and url properties to Tweet entity
  ([`662a66c`](https://github.com/jupyter-naas/abi/commit/662a66c3ac6ae80b308bed7f29b353b9f898d253))


## v3.4.1 (2026-06-18)


## v3.4.0 (2026-06-18)

### Features

- **x**: Add record_count property to TweetFileImport
  ([`cd218a5`](https://github.com/jupyter-naas/abi/commit/cd218a5d297e70f2dfa63b55c8b5e2e545832afa))


## v3.3.5 (2026-06-17)


## v3.3.4 (2026-06-17)


## v3.3.3 (2026-06-17)

### Bug Fixes

- Rename search_recent_tweets_workflow
  ([`8c65e7d`](https://github.com/jupyter-naas/abi/commit/8c65e7d961d1d193ab9c71c551c730cfebb15adf))

- **orchestration**: Update workflow config references in XOrchestration
  ([`2b3dbb6`](https://github.com/jupyter-naas/abi/commit/2b3dbb68bf7b82827bf1493ce279ddcadc0b7209))


## v3.3.2 (2026-06-17)

### Bug Fixes

- Force start time to 1 hour ago
  ([`5d5c4ae`](https://github.com/jupyter-naas/abi/commit/5d5c4ae22e68b143bd6549dd4fc37ce8efb7cd58))

### Refactoring

- **x**: Rename pipeline attributes for clarity
  ([`a35f795`](https://github.com/jupyter-naas/abi/commit/a35f79553fa763c5d94c690cf4ab1557ef2207a7))


## v3.3.1 (2026-06-17)

### Bug Fixes

- Update init x
  ([`c35900e`](https://github.com/jupyter-naas/abi/commit/c35900ee0ec36e781b97d641910c8922b84627f1))


## v3.3.0 (2026-06-17)

### Bug Fixes

- **x**: Update queries in XSearchRecentTweetsWorkflow.py for FIFA World Cup relevancy
  ([`5ea37da`](https://github.com/jupyter-naas/abi/commit/5ea37da196703ec02b824c11107b0785794efc78))

- **x-graph-pipelines**: Improve XIntegration search_recent_tweets envelope handling
  ([`f8a4265`](https://github.com/jupyter-naas/abi/commit/f8a42659f3b1abb9e46d4c6ce15882105d079ed3))

- **x-graph-pipelines**: Update default value for options in XSearchRecentTweetsPipelineParameters
  ([`20bcf7f`](https://github.com/jupyter-naas/abi/commit/20bcf7fe061289fe3a265c72170f365e58677d6f))

### Features

- **x**: Add retrieval relations and properties for recent tweet search process
  ([`e3ac095`](https://github.com/jupyter-naas/abi/commit/e3ac0959bbb0c1bda2b6ed991651a74434570d7c))

- **x**: Add tweet search and file ingestion pipelines configuration
  ([`76d940c`](https://github.com/jupyter-naas/abi/commit/76d940ca7911c1b32dea8289f176ecf0d78fbd93))

- **x**: Rename and extend tweet ingestion to tweet search workflow
  ([`3fe95be`](https://github.com/jupyter-naas/abi/commit/3fe95bee5b743960fc0fd5320fc5313c9288f938))

- **x**: Update XOrchestration and XFileIngestionPipeline for search workflow and event-driven
  ingestion
  ([`fd9090f`](https://github.com/jupyter-naas/abi/commit/fd9090fab8180b73ae3767f59f8907cebd2ac0ee))

- **x-graph**: Enhance XSearchRecentTweetsPipeline and Workflow for concurrent query processing and
  graph persistence
  ([`bb1d983`](https://github.com/jupyter-naas/abi/commit/bb1d983c8aaac16bbfd9d84fc1e2a93d2e866baa))

### Refactoring

- **x_search_recent_tweets_workflow**: Simplify workflow and remove pipeline mapping
  ([`4cbd4ec`](https://github.com/jupyter-naas/abi/commit/4cbd4ec9fddbb9c0d556a58148014922283d96e9))


## v3.2.0 (2026-06-16)

### Bug Fixes

- **openrouter**: Correct return type of list_providers to List
  ([`e1b79de`](https://github.com/jupyter-naas/abi/commit/e1b79de0f04515f06656bf97b6e8d9bb25305f54))

### Features

- **ai**: Add metadata and descriptions for multiple AI modules
  ([`f9ca45d`](https://github.com/jupyter-naas/abi/commit/f9ca45d54a909c28b0d0c211f65bcfdb8257d250))

- **ai**: Add new AI modules for Amazon Bedrock, Anthropic, Azure, Cloudflare, Mistral, Nvidia, and
  OpenAI
  ([`cc217c6`](https://github.com/jupyter-naas/abi/commit/cc217c61e7b156944423523aa739b0ac625f37f7))

- **ai-models**: Add new OpenRouter AI models for Anthropic, Deepseek, Google, Mistral, NVIDIA,
  OpenAI, Perplexity, and XAI providers
  ([`4a3a7b4`](https://github.com/jupyter-naas/abi/commit/4a3a7b4682ac8ac0d5a695a4510f5ebba4ce7c41))

- **ai/openrouter**: Add new Mistral, Anthropic, OpenAI, Nvidia models and OpenRouter workflows
  ([`f20e3cf`](https://github.com/jupyter-naas/abi/commit/f20e3cf686a53466924bf955bbb4305d26024342))

- **openrouter**: Add ModelRegistryService to module dependencies
  ([`647af9f`](https://github.com/jupyter-naas/abi/commit/647af9f5130cf9d36f19c068b98f0d8a0893e694))

- **openrouter**: Add OpenRouter API integration with models, providers, and credits management
  ([`23e284b`](https://github.com/jupyter-naas/abi/commit/23e284bea358ae9d55425add0895162910026d43))

### Refactoring

- Replace Claude AI module with Anthropic AI module
  ([`6f6d66e`](https://github.com/jupyter-naas/abi/commit/6f6d66ec466bea5a92d9fe16f6cf3ec30bac2987))

- **ai**: Rename claude module to anthropic and update related imports
  ([`9f69dcf`](https://github.com/jupyter-naas/abi/commit/9f69dcf65a40e251d98a5d617d84b0ff59272cac))


## v3.1.1 (2026-06-10)

### Bug Fixes

- Enable pipeline by default
  ([`bafeaa2`](https://github.com/jupyter-naas/abi/commit/bafeaa2eba9b417752b0bb9b19f743b02638b4c2))

- **x-agent**: Comment out active ingestion filters in XAgent
  ([`f1a8182`](https://github.com/jupyter-naas/abi/commit/f1a81829c705deba70bd665fdc024c67abf39269))

- **x-integration**: Align graph URI, make bearer_token optional, add agent suggestions
  ([`74838fb`](https://github.com/jupyter-naas/abi/commit/74838fb509c7c4cfb908b11e7dc89ed4137337b4))

- **x-integration**: Comment out unused imports and code in XAgent
  ([`5008612`](https://github.com/jupyter-naas/abi/commit/5008612860208ea15d858df06ef222b5a8754165))


## v3.1.0 (2026-06-08)

### Features

- **openrouter**: Introduce naas_abi_marketplace.ai.openrouter module with multi-provider model
  definitions
  ([`538bb6b`](https://github.com/jupyter-naas/abi/commit/538bb6b38e4d276594a24cbc6ecb276d0fcb7f30))

### Refactoring

- **agents**: Migrate model instantiation to ModelRegistryService
  ([`27af5cf`](https://github.com/jupyter-naas/abi/commit/27af5cfbde0c5510bb464b934f1fa4a83b8aeca4))


## v3.0.0 (2026-06-05)


## v2.1.0 (2026-06-04)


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


## v1.29.0 (2026-06-03)

### Bug Fixes

- Remove model registry service
  ([`e9db317`](https://github.com/jupyter-naas/abi/commit/e9db317c7b730aa192c2c1fee60e712e495a70be))

- Update import path for ABIModule in qwen_3_6.py
  ([`b9890a6`](https://github.com/jupyter-naas/abi/commit/b9890a66c61c15f09d4f5be6f7b46ae6446d0ac3))

- **bodo-agent**: Remove trailing whitespace and clean imports
  ([`337d342`](https://github.com/jupyter-naas/abi/commit/337d34280f002eafb1e9b3d3511b60c4436ffd38))

### Documentation

- **agents**: Scaffold AGENTS.md across services, marketplace, and generated projects
  ([`ae73bc5`](https://github.com/jupyter-naas/abi/commit/ae73bc57c6299d8d828be6a77990c658176ba07d))

### Features

- **zettafox**: Add new AI agent and model integration
  ([`f2a0825`](https://github.com/jupyter-naas/abi/commit/f2a08258178f678ce537de8483df49c1c4104d51))

### Refactoring

- **models**: Use default chat & embedding model in application agents modules
  ([`4d789de`](https://github.com/jupyter-naas/abi/commit/4d789de275168c2851acb7fa64e645ded68130c0))

- **pubmed**: Simplify tools list construction in PubMedAgent
  ([`bc89f57`](https://github.com/jupyter-naas/abi/commit/bc89f57fe75cd8287a54352c271abd2c4f74e72c))


## v1.28.0 (2026-05-28)

### Features

- **core**: Add ModelRegistry and migrate AbiAgent + claude/chatgpt/bedrock to use it
  ([`7e8cf70`](https://github.com/jupyter-naas/abi/commit/7e8cf7066bc00b6c3390494fcb1fe67e92040f50))

- **core**: Full ModelRegistry adoption — context singleton, auto-discovery, no env-var bridges
  ([`b583ca2`](https://github.com/jupyter-naas/abi/commit/b583ca2506b0bcb033144e03f5bd59fe5431f273))

### Refactoring

- **core**: Drop default_provider, allow multi-register, add ModuleModelLoader + ModelDefinition
  ([`5b92b37`](https://github.com/jupyter-naas/abi/commit/5b92b37c179a5ede7255073ca2b2f57d4edb6b2a))


## v1.27.0 (2026-05-28)

### Features

- Add new models and change bedrock default
  ([`2c4082b`](https://github.com/jupyter-naas/abi/commit/2c4082b840cc59bf16f5b27168b70762adfbc4ad))


## v1.26.0 (2026-05-27)

### Features

- **core**: Publish typed events from cache, bus, email, keyvalue, secret, triple_store,
  vector_store
  ([`ed97217`](https://github.com/jupyter-naas/abi/commit/ed972173c198f2d05b5a327231ed66045de7dc55))


## v1.25.0 (2026-05-26)


## v1.24.0 (2026-05-26)

### Chores

- **marketplace/bedrock**: Remove unused ontology
  ([`f9c0051`](https://github.com/jupyter-naas/abi/commit/f9c0051370c13aa3eb3a97f5eabb4ca928a156bd))

### Features

- **marketplace**: Add Amazon Bedrock AI module
  ([`69e1fa8`](https://github.com/jupyter-naas/abi/commit/69e1fa82afed5b12c41ebf126f01f61ec26930fd))


## v1.23.1 (2026-05-22)

### Bug Fixes

- Ensure git pull before committing staged changes
  ([`d99236e`](https://github.com/jupyter-naas/abi/commit/d99236e102160c13237e830b1283aba0746fbc93))


## v1.23.0 (2026-05-21)

### Bug Fixes

- Suppress commit hooks for GitAgent commit
  ([`8eb5eae`](https://github.com/jupyter-naas/abi/commit/8eb5eaeb6955d0a39e6463e2a2456a6b742c884b))

- Update naas-abi package versions in uv.lock
  ([`8eb5eae`](https://github.com/jupyter-naas/abi/commit/8eb5eaeb6955d0a39e6463e2a2456a6b742c884b))

- Update timeout and retry settings in docker-compose healthcheck
  ([`8eb5eae`](https://github.com/jupyter-naas/abi/commit/8eb5eaeb6955d0a39e6463e2a2456a6b742c884b))

### Features

- Add category fields to app manifests in the marketplace
  ([`8eb5eae`](https://github.com/jupyter-naas/abi/commit/8eb5eaeb6955d0a39e6463e2a2456a6b742c884b))

### Refactoring

- **apps**: Change app catalog discovery to use loaded modules
  ([`8eb5eae`](https://github.com/jupyter-naas/abi/commit/8eb5eaeb6955d0a39e6463e2a2456a6b742c884b))


## v1.22.1 (2026-05-21)

### Bug Fixes

- **git**: Enhance git_push to pull before pushing if remote branch exists
  ([`46125c5`](https://github.com/jupyter-naas/abi/commit/46125c56faf87987e23506bf18ed83a2faab9498))

### Refactoring

- Move app files in dashboard folder and create manifest.json
  ([`a315d38`](https://github.com/jupyter-naas/abi/commit/a315d38e47c6ffc2f1a997c46d0a27d91d3a701d))


## v1.22.0 (2026-05-18)

### Bug Fixes

- Update dependencies versions in uv.lock files
  ([`c0cc78c`](https://github.com/jupyter-naas/abi/commit/c0cc78c80dcddf7d3a4f0ec1e1c816b7388a0a0a))

### Chores

- Bump versions in uv.lock files for naas-abi and naas-abi-core to 1.53.1 and 1.40.0 respectively
  ([`24fb100`](https://github.com/jupyter-naas/abi/commit/24fb100f3659f285e4d1d7aec02eddbfa93073f7))

### Features

- **storage-utils**: Add HTML and PDF file handling methods
  ([`d8702a0`](https://github.com/jupyter-naas/abi/commit/d8702a0748aa476fe636c46c68e1ecd7e3472eba))

### Refactoring

- **string-utils**: Improve normalize function
  ([`d8702a0`](https://github.com/jupyter-naas/abi/commit/d8702a0748aa476fe636c46c68e1ecd7e3472eba))


## v1.21.0 (2026-05-18)

### Features

- **workspace/[workspaceId]/graph**: Add export progress log UI
  ([`7e30caf`](https://github.com/jupyter-naas/abi/commit/7e30cafe067c386f56b4aea49911f1b6f86f40e5))


## v1.20.0 (2026-05-16)

### Chores

- **wsr**: Remove Cesium vendor assets from git
  ([`a2db948`](https://github.com/jupyter-naas/abi/commit/a2db9488dbe223de5197e20451041b641994465e))

### Documentation

- Add comprehensive WSR Agent
  ([`8cc09a1`](https://github.com/jupyter-naas/abi/commit/8cc09a1cd1c59390bdf84639d732708a1f55f340))

### Features

- Add initial documentation and frontend setup for WSR/worldview project
  ([`5662047`](https://github.com/jupyter-naas/abi/commit/5662047c419adfc8c415cb40be4c255bd4b1fac3))

- **nexus**: Add Apps launcher page with embedded iframe and demo access
  ([`4bed913`](https://github.com/jupyter-naas/abi/commit/4bed913bce370f5fcc211eddeb4ff1f85f69b0df))

- **wsr**: Restructure module, add app URL and demo credentials
  ([`54199f1`](https://github.com/jupyter-naas/abi/commit/54199f1b29606282995af9485836a9211d7e0247))

### Refactoring

- Remove outdated architecture and API files, add new WSR architecture documentation
  ([`e3d2b35`](https://github.com/jupyter-naas/abi/commit/e3d2b350deea3a21232b38350478892df361bcd0))

- **wsr**: Make WSR a proper ABI module
  ([`f26aed6`](https://github.com/jupyter-naas/abi/commit/f26aed6b16c9fae773832b4637471e8713d8bbc5))


## v1.19.2 (2026-05-15)

### Bug Fixes

- **agents**: Update model and provider declarations for AbiAgent, CodingAgent,
  OntologyEngineerAgent
  ([`bcc3288`](https://github.com/jupyter-naas/abi/commit/bcc3288fcf3969ad923f754b9cbbde6540e7901f))

- **lockfiles**: Bump versions in uv.lock for naas-abi packages
  ([`bcc3288`](https://github.com/jupyter-naas/abi/commit/bcc3288fcf3969ad923f754b9cbbde6540e7901f))


## v1.19.1 (2026-05-15)

### Bug Fixes

- **marketplace**: Replace dead Clearbit logo URLs with working alternatives
  ([`a471479`](https://github.com/jupyter-naas/abi/commit/a471479ad00335eb221e432c12eb37a1a4717097))


## v1.19.0 (2026-05-13)

### Features

- **document**: Add HtmlToVectorPipeline + vision-LLM image captioning
  ([`7f1cb29`](https://github.com/jupyter-naas/abi/commit/7f1cb29894be8fe28efbd138b2e93dfbe7d6d625))

### Refactoring

- **graph**: Update default settings and add flexible bucket grid layout
  ([`3e4cf9b`](https://github.com/jupyter-naas/abi/commit/3e4cf9ba207de55ec90bc99bdd91fdbef7cf9a00))


## v1.18.0 (2026-05-12)


## v1.17.4 (2026-05-12)

### Performance Improvements

- Cut API boot time from ~13.8s to ~9.9s
  ([`b9bd744`](https://github.com/jupyter-naas/abi/commit/b9bd7443a52e516bad240e9a33286d2381c0bac9))


## v1.17.3 (2026-05-12)

### Bug Fixes

- **git-agent**: Update commit message for lockfile handling
  ([`ca05cf3`](https://github.com/jupyter-naas/abi/commit/ca05cf3c5386b8b1a08d2018dccdb9138a66d54f))

- **naas_abi_marketplace**: Update GitAgent.py logic in decision rules
  ([`a06cbcb`](https://github.com/jupyter-naas/abi/commit/a06cbcb72e8fc38f4bbbd41742f3a20c26e47828))


## v1.17.2 (2026-05-08)

### Bug Fixes

- **nexus**: Improve vis-network graph layout by pre-spreading nodes
  ([`fcb887e`](https://github.com/jupyter-naas/abi/commit/fcb887e682cc143310e8c1646d1c8f84d82b823f))


## v1.17.1 (2026-05-07)


## v1.17.0 (2026-05-07)

### Features

- **document**: Add DocumentAgent configuration with required api_key
  ([`6a7a6ff`](https://github.com/jupyter-naas/abi/commit/6a7a6ff69b6c5792e7b67dd7429e7b270b1015a6))

- **document**: Skip sensor runs when job is already in progress
  ([`e636b7e`](https://github.com/jupyter-naas/abi/commit/e636b7e00d61b0b993d5be2a2f01a7d964741686))


## v1.16.3 (2026-05-06)


## v1.16.2 (2026-05-06)

### Bug Fixes

- **document**: Skip sensor runs when no work is pending
  ([`8863912`](https://github.com/jupyter-naas/abi/commit/8863912cc5f6074d7d3aa3a801e2f4dfc8c0be13))


## v1.16.1 (2026-05-06)

### Bug Fixes

- Document module
  ([`4a79f15`](https://github.com/jupyter-naas/abi/commit/4a79f15553f18585a0fe95712e942b49f06b4621))


## v1.16.0 (2026-05-06)


## v1.15.0 (2026-05-06)

### Features

- **naas_abi_marketplace.domains.document**: Add default values to document module
  ([`3cb5c13`](https://github.com/jupyter-naas/abi/commit/3cb5c137aa9c10feeb4176144da8fa5cd4d5a21e))


## v1.14.0 (2026-05-06)

### Features

- **document**: Add MarkdownToVector pipeline and DocumentAgent
  ([`cbd1af8`](https://github.com/jupyter-naas/abi/commit/cbd1af8441a3b5df15de13b5d958dd4dd075ff68))


## v1.13.2 (2026-05-04)

### Bug Fixes

- **deps**: Update versions in uv.lock files
  ([`abeb223`](https://github.com/jupyter-naas/abi/commit/abeb2235da34298ba26602452a8658b1f93a1d20))


## v1.13.1 (2026-05-01)

### Bug Fixes

- Update decision rules for PR and commit workflows in GitAgent
  ([`fb50104`](https://github.com/jupyter-naas/abi/commit/fb5010476aef934d24ddd830ddc7b2d1b7a00fc4))


## v1.13.0 (2026-05-01)

### Chores

- Comment out ensure_seed_data function in seed.py
  ([`40f17d7`](https://github.com/jupyter-naas/abi/commit/40f17d7e3f8517e66c090ab9b0b45eafba3a3b64))

### Features

- **support**: Enhance SupportAgent with richer GitHub issue handling capabilities
  ([`547823f`](https://github.com/jupyter-naas/abi/commit/547823fe772b530d4ba442fde999c859b40012a8))


## v1.12.0 (2026-04-30)

### Bug Fixes

- **git-agent**: Update commit and PR agent description and decision rules
  ([`6ec66da`](https://github.com/jupyter-naas/abi/commit/6ec66da6cab06950bfbf5e851f9fa04e29681bbb))

### Chores

- **git-agent**: Enhance PR creation workflow
  ([`7b3afd8`](https://github.com/jupyter-naas/abi/commit/7b3afd8a6a319c6fa5bed7369e0879905f803f0b))

### Features

- **git**: Add GitCommitAndPullRequestAgent to automate git commit and PR creation
  ([`e344843`](https://github.com/jupyter-naas/abi/commit/e344843f39f17103c2702c56d4d425b267094fff))

### Refactoring

- **git-agent**: Rename GitCommitAndPullRequestAgent to GitAgent
  ([`4aa22dd`](https://github.com/jupyter-naas/abi/commit/4aa22ddead7f06c2836e33611864c729692bd50f))


## v1.11.0 (2026-04-28)

### Bug Fixes

- Add logo deepseek and mistralai
  ([`af8be6d`](https://github.com/jupyter-naas/abi/commit/af8be6dc7a7ede2736d701dc0c1659a41c4aeb19))

### Chores

- **release**: Update naas-abi to version 1.24.0 and naas-abi-core to version 1.29.0
  ([`d196d91`](https://github.com/jupyter-naas/abi/commit/d196d91e3faf84d900d70c1603baaec72a44f017))

### Features

- Add logos to public assets
  ([`6334f62`](https://github.com/jupyter-naas/abi/commit/6334f627cee46be6e517e467120bdc1a5e6a0564))

- Add logos to public assets
  ([`9468a21`](https://github.com/jupyter-naas/abi/commit/9468a214361c1248845ab60aca4738e16a00f63a))

- **agents-assets**: Add public agent logos
  ([`01362a6`](https://github.com/jupyter-naas/abi/commit/01362a623641ddac27f361e57b0668878c3ff9d9))


## v1.10.2 (2026-04-21)

### Bug Fixes

- Remove agent with no tool calling abilities
  ([`fcc3f4d`](https://github.com/jupyter-naas/abi/commit/fcc3f4d895545a89d15b2eb5fb17d2b9f96c7dd2))


## v1.10.1 (2026-04-21)

### Bug Fixes

- **ci**: Resolve all PR check failures
  ([`5ba33bb`](https://github.com/jupyter-naas/abi/commit/5ba33bbf83483126546daef8815be32f119a45a3))


## v1.10.0 (2026-04-14)

### Bug Fixes

- Bump versions
  ([`9096426`](https://github.com/jupyter-naas/abi/commit/90964266834d48b55770bccd536f26536bde9aec))

- Dot location
  ([`14ce581`](https://github.com/jupyter-naas/abi/commit/14ce581f96a977d0b989a747ac528bc5a79300b3))

- Make the timetamp suffixed and not prefixed
  ([`f04860b`](https://github.com/jupyter-naas/abi/commit/f04860b5675e2c82cdfc03ad320aedd5bf80e0cd))

- Remove file from input dir
  ([`0665cd0`](https://github.com/jupyter-naas/abi/commit/0665cd00721e54461274284e35e42200924da7a4))

### Features

- Add output dir to save sha256 and files
  ([`6a68ab1`](https://github.com/jupyter-naas/abi/commit/6a68ab18b1dae2d97274c8ba2e10241517acab06))

- Init document ontology
  ([`f347d34`](https://github.com/jupyter-naas/abi/commit/f347d349b22efe563ee7e052283b34f02abb6234))

- Init module document
  ([`16442a4`](https://github.com/jupyter-naas/abi/commit/16442a4013d8089115974288d3bf9f899fffdceb))

- Init pipeline
  ([`7486b97`](https://github.com/jupyter-naas/abi/commit/7486b97ce228dc90f597e76de08fda2ac50deb8a))

- Working on document module
  ([`9b4a87a`](https://github.com/jupyter-naas/abi/commit/9b4a87a1dcb4539c18366886b398993081102718))

- Working on ingestiong pipeline
  ([`8efe02d`](https://github.com/jupyter-naas/abi/commit/8efe02daec122e08e6a99c6c9bfb2f624d3aac4f))

### Refactoring

- Remove data properties not used
  ([`a496f3d`](https://github.com/jupyter-naas/abi/commit/a496f3d1e4102b6cd6858fb101b8952da32b6df3))

- Rename pipeline
  ([`cf40fdc`](https://github.com/jupyter-naas/abi/commit/cf40fdc578be10e61f4592f52fa7e9e7fa2486e5))


## v1.9.0 (2026-04-07)

### Bug Fixes

- Add logo to agent + rm cache
  ([`26d5f28`](https://github.com/jupyter-naas/abi/commit/26d5f28b1ef317409f946bf76c9a7664113ef23a))

- Init sec gov module + create integration with company tickers
  ([`d9d0547`](https://github.com/jupyter-naas/abi/commit/d9d0547fb3de06c0b547c104f7a70912f2ed27fe))

### Features

- Add routes submissions, tickers with exchange to integration
  ([`64fe976`](https://github.com/jupyter-naas/abi/commit/64fe976538b8aa4e101e52eb74bf06f6d0f94d93))

- Init organization module with ontology
  ([`47e0550`](https://github.com/jupyter-naas/abi/commit/47e0550c93ee90437528cd0e244524acfcb422cb))


## v1.8.2 (2026-04-07)

### Bug Fixes

- Add static method in agents + update pipeline
  ([`5a8aafc`](https://github.com/jupyter-naas/abi/commit/5a8aafcb84d51182e283ea251cb2aba98de0c0de))


## v1.8.1 (2026-04-02)

### Bug Fixes

- Add tools and intents
  ([`7676d70`](https://github.com/jupyter-naas/abi/commit/7676d70dd18d0776359b15e9b54a03f08e4ef88b))

- Error make check
  ([`028b516`](https://github.com/jupyter-naas/abi/commit/028b516808c30931db03afbfdbe6dd0b48a6fb11))

- Support agent
  ([`71ade48`](https://github.com/jupyter-naas/abi/commit/71ade48497cdd490ca14591071615a41f2b1284b))

### Chores

- Update .gitignore, enhance security checks in Makefile, and refine Python version setup in CI
  workflow
  ([`fbb7073`](https://github.com/jupyter-naas/abi/commit/fbb7073adf2ec04d71b013422122ae2321d96346))


## v1.8.0 (2026-03-06)

### Features

- Make it possible to provide you own embedding model
  ([`ec0f5d1`](https://github.com/jupyter-naas/abi/commit/ec0f5d1c22de8f2ebd2cbdfb9c52e8c5739c8c09))


## v1.7.3 (2026-03-05)

### Bug Fixes

- Create default module path
  ([`a906c76`](https://github.com/jupyter-naas/abi/commit/a906c7668a2a7ed008143b79c7619ccd059f06e7))

- Improve href display in chat interface
  ([`56b9c1b`](https://github.com/jupyter-naas/abi/commit/56b9c1b68d62f45e8d8cabe6d79f48fe074b30da))


## v1.7.2 (2026-03-03)

### Bug Fixes

- Filter out agents with no names
  ([`c53d5cc`](https://github.com/jupyter-naas/abi/commit/c53d5cccf24ffd59bebe26601ce82bb96bf3a484))


## v1.7.1 (2026-03-02)


## v1.7.0 (2026-03-02)

### Bug Fixes

- Add name and description to agent
  ([`5d8d437`](https://github.com/jupyter-naas/abi/commit/5d8d437225de4c42dfb3473ea11c0645ecd86184))

- Add parameters to filter agents
  ([`cba9e91`](https://github.com/jupyter-naas/abi/commit/cba9e915865aa607b748928e323450d4a7380bb1))

### Features

- Add parameters to include agents by id
  ([`c018a89`](https://github.com/jupyter-naas/abi/commit/c018a89953c6c73384e62bd2fff085233a4127fa))


## v1.6.1 (2026-02-19)

### Bug Fixes

- Update cache ttl + filter out not tools supported
  ([`831be2f`](https://github.com/jupyter-naas/abi/commit/831be2f80f6ed805cc045dfde9ae06ffa7501c4e))


## v1.6.0 (2026-02-19)

### Bug Fixes

- Module integration config
  ([`681c25c`](https://github.com/jupyter-naas/abi/commit/681c25c7995029c2aeb21c57adab76056537220f))

- Side effect remove OpenRouter from naas_abi_core models
  ([`1d7b185`](https://github.com/jupyter-naas/abi/commit/1d7b1850e83e4ed7e1cf9ee53ee9eea0c26e7e0f))

### Features

- Create openrouter agent for all available models on init
  ([`7b58aca`](https://github.com/jupyter-naas/abi/commit/7b58aca8e9bcdb6683e7281d628f7fa11b2b53d4))


## v1.5.0 (2026-02-10)

### Bug Fixes

- Act of connection update + create ontology on workspace
  ([`96950c0`](https://github.com/jupyter-naas/abi/commit/96950c0bd146779f1ad95fc1eaf89eda2a672b36))

- Add default module to chat with agent
  ([`d93e3ff`](https://github.com/jupyter-naas/abi/commit/d93e3ff149e9e75644cfd97e7b94fcb6d501f924))

- Add logger warning
  ([`c837202`](https://github.com/jupyter-naas/abi/commit/c83720215789dd95a8d1cf1aad842a222b951038))

- Add missing imports to ontology
  ([`f7fe0ed`](https://github.com/jupyter-naas/abi/commit/f7fe0ed61e6fd44e11dc1a48ed66a22770172a22))

- Add parameter to display classes for individuals
  ([`dd4a217`](https://github.com/jupyter-naas/abi/commit/dd4a217835ff19d6ecb5ffcfac015358ee2df990))

- Add timeout and max retry on openai models
  ([`8e0a436`](https://github.com/jupyter-naas/abi/commit/8e0a436c9e26f7e3e3ad3d49ff2ebd94a240c709))

- Dependencies gmail
  ([`ff6e898`](https://github.com/jupyter-naas/abi/commit/ff6e89834fbd5aa8578640f7c4efafd2c2b11445))

- Dependency dagster
  ([`69601cd`](https://github.com/jupyter-naas/abi/commit/69601cdc8c9760227591ebd04631b064d3d26c5b))

- Embed datatype properties
  ([`63c0e9e`](https://github.com/jupyter-naas/abi/commit/63c0e9e033098089c68d72f54a3dd4e2f33d1403))

- Error workspace id in integration, fix init and add test
  ([`bb6d361`](https://github.com/jupyter-naas/abi/commit/bb6d3619c08e923bdc638c921f0a66a45f163254))

- Exclude templatable sparql queries
  ([`8946c1f`](https://github.com/jupyter-naas/abi/commit/8946c1f9409e7ca0fb765daeb823b3cfa91b45bb))

- Generate onto2py
  ([`a4b7070`](https://github.com/jupyter-naas/abi/commit/a4b70700395481ac2c0e53ee7c041c1e34922f95))

- Load onto2py with ontologies/modules only
  ([`aeb98a4`](https://github.com/jupyter-naas/abi/commit/aeb98a491cb22f8d0a13afcdc10f6e6c922190e9))

- Material entity participates in process + has member part material entity
  ([`5b3bdeb`](https://github.com/jupyter-naas/abi/commit/5b3bdeb7f6a470fcb46fc04776dfb1fbc5a47dd3))

- Mypy errors
  ([`37fbdd9`](https://github.com/jupyter-naas/abi/commit/37fbdd9bce0b13ca08b4d98156ac6309bf5482ff))

- Process occurs in site
  ([`79be074`](https://github.com/jupyter-naas/abi/commit/79be074546dfd839bb12a37daa73b06059e05ff5))

- Remove duplicated code
  ([`a61d901`](https://github.com/jupyter-naas/abi/commit/a61d901b4c268e67aedbb6e6f97dc65f0542877e))

- Rename pipeline + use data type prop
  ([`bd998eb`](https://github.com/jupyter-naas/abi/commit/bd998ebf8ae08ba75906ba4c81268dc992772857))

- Restrictions and creating new subproperty of
  ([`882fe0a`](https://github.com/jupyter-naas/abi/commit/882fe0ac379c829ef54720c3cf0dfcc785e30ab5))

- Rm job queries
  ([`3036fa1`](https://github.com/jupyter-naas/abi/commit/3036fa1eeac8476b49705bd804646389b75040c7))

- Rm onto2py
  ([`1ab2cb1`](https://github.com/jupyter-naas/abi/commit/1ab2cb1c57fd732b76e8f2e9e67eada7bf4aec35))

- Save ontology and test agent
  ([`a4d63bd`](https://github.com/jupyter-naas/abi/commit/a4d63bda81ab0e5d30589df3b1b73a21e60516b9))

- Split ontologies folder with modules and imports
  ([`a80639b`](https://github.com/jupyter-naas/abi/commit/a80639bdb97fcd09b9d57f34980c2cd0e65dce55))

- Test import
  ([`4d17d1e`](https://github.com/jupyter-naas/abi/commit/4d17d1e5e56bef6ac3e38824239de83caa7dc27b))

- Update 7 buckets ttl
  ([`0289d75`](https://github.com/jupyter-naas/abi/commit/0289d75f5871177c0b736ccd15029140d5fb3b13))

- Update method name
  ([`aa35c95`](https://github.com/jupyter-naas/abi/commit/aa35c9515e02de0414c527a61809e6b52e23f51f))

### Features

- Add data type prop to onto
  ([`e71eb19`](https://github.com/jupyter-naas/abi/commit/e71eb19204a117beb962ff4e43ce4edead47ab89))

- Add multi workers thread
  ([`fd983bb`](https://github.com/jupyter-naas/abi/commit/fd983bb1823e037969c1c564ba7a93ca7b5bd2da))

- Add ontologies classes .py
  ([`77e83a3`](https://github.com/jupyter-naas/abi/commit/77e83a35190718fe8896c1acaf7f4925d8eaf0f6))

- Add owl:hasKey to 7 buckets onto
  ([`b7db624`](https://github.com/jupyter-naas/abi/commit/b7db624049b8e53ea43c76f2ce5abca0e7beb943))

- Add owl:hasKey to 7 buckets onto
  ([`3fdfa76`](https://github.com/jupyter-naas/abi/commit/3fdfa7664a66baa4bd03d7b7e78c235b1ea1e984))

- Add services vector + secret & embed classes on init
  ([`e975142`](https://github.com/jupyter-naas/abi/commit/e9751427580145f227bdff7de892055918b29ba2))

- Add twilio dependencies
  ([`341614e`](https://github.com/jupyter-naas/abi/commit/341614e2991770b7bb1c84320fce8aa4f4481229))

- Add workflow to convert ontology to yaml
  ([`a805f86`](https://github.com/jupyter-naas/abi/commit/a805f86a4ba3b18b0a6e8315b6f5c423dad5bad8))

- Create class from ttl in folder ontologies + test on linkedin
  ([`0c34ce2`](https://github.com/jupyter-naas/abi/commit/0c34ce23e9ab1a69af932f1b8337f9de74ea30e9))

- Create entity resolution pipeline + merge individuals to graph
  ([`93f0b7a`](https://github.com/jupyter-naas/abi/commit/93f0b7ab1e938ef74cb88d29d2e9497955e0e68e))

- Create linkedin kg agent
  ([`9d2c0a3`](https://github.com/jupyter-naas/abi/commit/9d2c0a3c90d9a18bba04f7130e1a1f1877d75b1a))

- Create linkedin ontology
  ([`7e57ea4`](https://github.com/jupyter-naas/abi/commit/7e57ea4c2efabff303d5879982fbbe37aaa2f3c1))

- Generate onto2py and fix missing labels
  ([`81062c0`](https://github.com/jupyter-naas/abi/commit/81062c0748620ba2ab3500a17a1b127a990e4850))

- Install lib thefuzz for entity resolution
  ([`b8fec09`](https://github.com/jupyter-naas/abi/commit/b8fec09be83f9e1b86125fd6681111466c9140b9))

- Ontology engineer module
  ([`d8b342f`](https://github.com/jupyter-naas/abi/commit/d8b342fc5cc6a76eb51a57656b5372dad525814c))

- Ontology engineer with 7buckets knowledge
  ([`da787a3`](https://github.com/jupyter-naas/abi/commit/da787a3151a2cc63e7195f03819bb083299a3863))

- Pipeline to create act of connections from csv + queries + update agent
  ([`6b54449`](https://github.com/jupyter-naas/abi/commit/6b5444988500806f32db93fe3efb4c72a894d72c))

- Use onto2py on init
  ([`74c898f`](https://github.com/jupyter-naas/abi/commit/74c898fa571cd914924f13b27468fba1a35d9401))

- Use worker thread to merge duplicates
  ([`6699ebb`](https://github.com/jupyter-naas/abi/commit/6699ebbe450f6006492f335a22993c79e840a39d))

### Refactoring

- Rename agent file
  ([`1fc3ef8`](https://github.com/jupyter-naas/abi/commit/1fc3ef8e58b26c40de4a34ffd2214bd12fb32c11))

- Rename classes
  ([`a7046b0`](https://github.com/jupyter-naas/abi/commit/a7046b00292d2587f96ea6492b95d91b75d77c1e))


## v1.4.0 (2026-01-15)


## v1.3.5 (2026-01-08)

### Bug Fixes

- Tipo license
  ([`f639213`](https://github.com/jupyter-naas/abi/commit/f639213b6c680d211c9618737842f01b51a65f8d))

- Tipo license
  ([`0269100`](https://github.com/jupyter-naas/abi/commit/0269100ca7d2d338d1f68be0717be6e981cc8eac))


## v1.3.4 (2026-01-08)

### Bug Fixes

- Add project urls in pyproject.toml
  ([`c155efa`](https://github.com/jupyter-naas/abi/commit/c155efa2a794b44312eb90ae19ab1c0da402d3ef))

- Warning errors field pydantic
  ([`385e4a5`](https://github.com/jupyter-naas/abi/commit/385e4a55a5b8f3208e8eea55fad92c87672b4569))

### Documentation

- Add README.md to naas-abi-marketplace
  ([`8556b8f`](https://github.com/jupyter-naas/abi/commit/8556b8f328f173ae854479311894047d12f91471))


## v1.3.3 (2026-01-02)

### Bug Fixes

- Add dagster dep
  ([`6d54b7c`](https://github.com/jupyter-naas/abi/commit/6d54b7ce3a3a593ea6141935ea03ecadb6dcda72))

- Error import secret from naas_abi
  ([`9d0dcd4`](https://github.com/jupyter-naas/abi/commit/9d0dcd4ea02baea3ad2a4d6a2c75c9d8c709d091))

- Error mypy marketplace & ai modules
  ([`890b76e`](https://github.com/jupyter-naas/abi/commit/890b76e1072b445b9af52c8e7504099b39386638))

- Error mypy marketplace & ai modules
  ([`710bb73`](https://github.com/jupyter-naas/abi/commit/710bb739a6affca3df764481b8521ce36a58e59b))

- Github default model
  ([`a97ebd1`](https://github.com/jupyter-naas/abi/commit/a97ebd19724754d0d023b3e77fa0c41877b65194))

- Move export graph workflow to naas module
  ([`8537e0b`](https://github.com/jupyter-naas/abi/commit/8537e0b75ed9a606c31f15473946e844f1c076e5))

- Naas_api
  ([`5e23740`](https://github.com/jupyter-naas/abi/commit/5e23740f2da6572a0a6e38ec8f5e21672315d0d6))

- Pennylane agent
  ([`973124a`](https://github.com/jupyter-naas/abi/commit/973124a077c0caacee16d150a9b40fb38c161ebc))

- Templatable sparql query
  ([`bc73926`](https://github.com/jupyter-naas/abi/commit/bc73926a2dca407da84ce674446d02e3e4285ba7))

### Refactoring

- Lint file
  ([`ee26b8d`](https://github.com/jupyter-naas/abi/commit/ee26b8d6b2102ca66b52100ae5f2a7e34838dfcc))

- Move workflows ontology yaml to naas module
  ([`2ef60a6`](https://github.com/jupyter-naas/abi/commit/2ef60a6f8b4ac398d4b33bf8ee18c3904d26707e))


## v1.3.2 (2026-01-02)

### Bug Fixes

- Make pr description git
  ([`94490ae`](https://github.com/jupyter-naas/abi/commit/94490ae6095e30c12a8990c7a7893b34e30a3834))


## v1.3.1 (2025-12-30)

### Bug Fixes

- Remove unused lib
  ([`2915153`](https://github.com/jupyter-naas/abi/commit/29151531fe660c4f942cbf54047830995b75167c))


## v1.3.0 (2025-12-30)

### Bug Fixes

- Error import pycogs2
  ([`721d986`](https://github.com/jupyter-naas/abi/commit/721d986bd7ed93e98fc76711d0291c01d555cf05))

- Missing object storage
  ([`019eddc`](https://github.com/jupyter-naas/abi/commit/019eddcfdd68b5bdf80ecdcf662f8d58afd2a036))

### Refactoring

- Init file ai modules local
  ([`c32d564`](https://github.com/jupyter-naas/abi/commit/c32d56405e8da57958926abe9860369cea948913))


## v1.2.0 (2025-12-19)

### Features

- Workin on naas-abi-cli
  ([`16cd62d`](https://github.com/jupyter-naas/abi/commit/16cd62d77879d94c83fae9218bd451c1909554e4))


## v1.1.0 (2025-12-08)


## v1.1.0-dev.3 (2025-12-08)


## v1.1.0-dev.2 (2025-12-04)


## v1.1.0-dev.1 (2025-12-04)


## v1.0.4-dev.4 (2025-12-04)


## v1.0.4-dev.3 (2025-12-03)

### Bug Fixes

- Use field from database to get engine config
  ([`0bd63ba`](https://github.com/jupyter-naas/abi/commit/0bd63ba245d75d6da351b80b05f2b89183ac68df))


## v1.0.4-dev.2 (2025-12-02)

### Bug Fixes

- Github and support module
  ([`8f113ea`](https://github.com/jupyter-naas/abi/commit/8f113ea071126a4ebd44e2aa22b26f55aa22bee3))
## v1.0.7 (2025-12-03)

### Bug Fixes

- **marketplace**: Convert applications.pubmed to a real module
  ([`ac36df3`](https://github.com/jupyter-naas/abi/commit/ac36df34157bd1b77f7c166dd08231b324e2fc92))


## v1.0.6 (2025-12-02)

### Bug Fixes

- Working on dependencies
  ([`cfb492f`](https://github.com/jupyter-naas/abi/commit/cfb492f5f1604d405ff0221d505e90101614d59e))


## v1.0.5 (2025-12-02)

### Bug Fixes

- Update release commit parser option
  ([`6eabfd8`](https://github.com/jupyter-naas/abi/commit/6eabfd8f61681240a1974affd377b983bd7885a9))


## v1.0.4-dev.1 (2025-12-01)
## v1.0.4 (2025-12-01)


## v1.0.3-dev.1 (2025-12-01)
## v1.0.3 (2025-12-01)

### Bug Fixes

- Working on fixing mypy check for core and naas-abi-marketplace linkedin
  ([`fc11437`](https://github.com/jupyter-naas/abi/commit/fc11437fa5b655805327783016318416d17a0f1b))

### Refactoring

- Update linkedin and google search modules
  ([`c1514b6`](https://github.com/jupyter-naas/abi/commit/c1514b6e49f56994e814814834574e4bb3357727))


## v1.0.2 (2025-12-01)

### Bug Fixes

- Working on streamlit and mcp-server deployment
  ([`54dcb99`](https://github.com/jupyter-naas/abi/commit/54dcb9941a582e1d2c7229acfce7e0f5da80e39f))


## v1.0.1 (2025-12-01)


## v1.0.0 (2025-12-01)
## v1.0.0-dev.10 (2025-12-01)


## v1.0.0-dev.9 (2025-12-01)

### Bug Fixes

- Adding authors and removing uneeded configuration
  ([`c105454`](https://github.com/jupyter-naas/abi/commit/c105454bcb1ed1da88bda6ca23a05e9e3e9c1ed1))

- Configure release on main
  ([`fb32b93`](https://github.com/jupyter-naas/abi/commit/fb32b93ef0e3ce1b8bb291fda902a7a03c0f0646))

### Bug Fixes

- Working on api deployment
  ([`8a803ba`](https://github.com/jupyter-naas/abi/commit/8a803bad5db9ed9d020d18245b3b6fbafda6bb2c))


## v1.0.0-dev.7 (2025-11-30)


## v1.0.0-dev.6 (2025-11-30)

### Bug Fixes

- Trigger release
  ([`9100e73`](https://github.com/jupyter-naas/abi/commit/9100e73607e9f3b05146283b4b43070f0fc21353))


## v1.0.0-dev.5 (2025-11-30)


## v1.0.0-dev.4 (2025-11-30)

### Bug Fixes

- Trigger release
  ([`92f107e`](https://github.com/jupyter-naas/abi/commit/92f107ebf3f0a850fed34a18140ce1976fa39b07))


## v1.0.0-dev.3 (2025-11-30)

### Bug Fixes

- Uv install
  ([`c268208`](https://github.com/jupyter-naas/abi/commit/c268208bdcc69223fbb68114978211de7c161956))

- Working on ci
  ([`ba918da`](https://github.com/jupyter-naas/abi/commit/ba918da13147636ec732f2aba3e2978046b93970))

- Working on ci
  ([`15fc2f5`](https://github.com/jupyter-naas/abi/commit/15fc2f5c4ce0a92e017fe25ec91db4fac4f58ae8))


## v1.0.0-dev.2 (2025-11-30)

### Bug Fixes

- Remove scoped prefix for semantic releases
  ([`c208c3f`](https://github.com/jupyter-naas/abi/commit/c208c3f12ad1cd2eb2264a166f0e683184efb2ca))


## v1.0.0-dev.1 (2025-11-30)

- Initial Release
