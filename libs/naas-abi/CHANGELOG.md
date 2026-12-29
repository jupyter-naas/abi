# CHANGELOG

## Upgrade notes (next release): one people directory

- **Pending invitations become invited users.** Nexus creates a user for every person
  from the moment they are invited: status `invited`, and `active` after their first
  sign-in. At the first start after the upgrade, Nexus moves each pending invitation
  into such a user, in the background:
  - the user has the same roles and policies the invitation held;
  - the invitation's pending grants are withdrawn;
  - the invitation is marked `migrated`.

  The person shows as an Invited member in Org settings › Users and in Workspace ›
  Members, where it can be resent or removed like any member. The pending-invitations
  list empties.

  If an identity provider does not answer during the start, its invitations stay
  pending and keep working; the next start moves them. You can also move them by hand:
  run `abi user migrate-invitations` for a dry run, then add `--apply`.

  Revoked and accepted invitations are not changed. ADR:
  `docs/adr/20261119_platform_user_directory.md`.
- **Adding someone to a workspace no longer makes them an organization member.**
  - Before, adding someone who had an account to a workspace also gave them the
    organization `member` role, with the organization's drive and its "members" group.
    Now they get only the workspace role and the policies the workspace admin picks.
  - They are still listed in the organization's users as "Workspace access only".
  - **People who got the organization `member` role that way keep it.** Remove it in
    Org settings › Users if it was not meant.
- **Workspace › Members › Add searches the organization's people** by name or email.
  "Create user" makes a new person, or links the platform account that the email
  already has. It never makes a duplicate. Linking someone from another organization
  shows their name and email to your organization's admins.
- **Configured users (`users:` in the configuration, `config.users.yaml`) are invited
  users of their identity provider.**
  - Each one signs in through the provider named by `provider:` (new, optional), else
    the default provider, else the built-in one.
  - At start, Nexus creates their account at that provider when it can (`builtin`,
    `zitadel`, `keycloak`).
  - Their first sign-in there, with the email verified, opens their account and keeps
    the configured roles.
  - This also works through Zitadel or Keycloak. Before, a configured user who signed
    in through them was refused ("email already in use").
- **API changes** (for scripts and integrations calling Nexus):
  - `POST /api/workspaces/{id}/members/invite` and `POST /api/organizations/{id}/members/invite`
    now answer the person added, the same way whether their account was created or linked:
    `{status: "added", user: {id, email, name, status}, member, provider, sign_in_email_sent,
    warning}`. They no longer answer an invitation. `sign_in_email_sent` is true only when a
    mail was sent.
  - Inviting someone who already holds a role there answers **409**. It used to resend
    their invitation: use `POST .../members/{user_id}/resend` instead.
  - **New routes:**
    - `GET /api/workspaces/{id}/members/candidates?q=` (the organization's people,
      at least 2 characters, at most 10 results);
    - `POST /api/workspaces/{id}/members` (add someone who exists);
    - `POST /api/workspaces/{id}/members/{user_id}/resend` and its organization
      counterpart;
    - `DELETE /api/organizations/{id}/members/{user_id}/access` (remove someone
      with workspace access only, from every workspace of the organization).
  - Linking an existing account writes their organization profile (job title, bio, ...)
    only with an organization role granted in the same call. A workspace grant alone
    leaves it as it is.
  - **Organization settings › Analytics** count the organization's people as its
    directory lists them, including people with a role in one of its workspaces only.

## Upgrade notes (next release): Nexus Analytics in settings

- **The Analytics app is removed.** Analytics are read in Organization settings ›
  Analytics (its owners and admins, `ReadOrganizationAnalytics`) and Workspace settings ›
  Analytics (its admins, `ReadWorkspaceAnalytics`), each limited to its own members and
  workspaces, for Today, Yesterday, This week or This month in the organization's time
  zone (Organization settings › General › Timezone, `UTC` by default). The app leaves
  the Apps catalog, and `/analytics` leads to the current organization's section.
- The platform-wide `GET /api/analytics/*` routes (and `POST /api/analytics/rebuild`)
  are gone. `POST /api/analytics/events` stays, open to every signed-in user. It now
  answers 422 to an event whose `timestamp` is not an ISO-8601 date within the last 45
  days and at most one day ahead of the server's clock (a client whose clock is off by
  more than a day is not recorded), and it removes control characters (NUL included)
  from every string of the event.
- A conversation's messages in the analytics need `ReadAnalyticsConversation`, which no
  role holds: grant it with a policy.
- `ReadAnalytics` and `WriteAnalytics` are deprecated and authorize nothing; policies
  that name them can drop them.
- The chat's like and dislike are saved through
  `PATCH /api/chat/conversations/{id}/messages/{id}/feedback`, by the conversation's
  owner (members and up), instead of the platform admin's analytics route.
- On first start, **every** legacy event under `naas_abi/nexus/analytics/events/` in
  object storage, whatever its age, is replayed into the new SQL rollups (kept forever;
  only events of the last 45 days also get a raw row), with the event log's last 45
  days. Thirty minutes later the legacy events are replayed again (idempotent, so what
  old processes of a rolling deploy wrote meanwhile is counted), then the old aggregates
  and each replayed event file are deleted. A file that cannot be replayed (unreadable,
  not an event) is never deleted: it is moved to `naas_abi/nexus/analytics/unreadable/`
  and logged. Nothing is deleted if the storage or the database cannot be read. See
  `docs/adr/20261119_analytics_scoped_rollups.md`.
- The migrations no longer re-run an `ALTER TABLE ... ADD COLUMN` whose columns all
  exist: a start no longer takes an exclusive lock on those tables (`messages`
  included), so it never waits behind a long transaction on them.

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

<!-- version list -->

## v8.43.0 (2026-12-29)

### Bug Fixes

- **graph**: Keep an individual of several classes in Timeline's network, and count a graph once per
  version ([#2028](https://github.com/jupyter-naas/abi/pull/2028),
  [`6c7dbd5`](https://github.com/jupyter-naas/abi/commit/6c7dbd50db57380094b4cd4939962338713ea47d))

- **graph**: Timeline says that its dates could not be read, the graph's figures there or not
  ([#2028](https://github.com/jupyter-naas/abi/pull/2028),
  [`0b1abf2`](https://github.com/jupyter-naas/abi/commit/0b1abf2938955cd86786c8e913117ae50edfa84e))

### Features

- **graph**: Read the dates graphs carry, and individuals in time
  ([#2028](https://github.com/jupyter-naas/abi/pull/2028),
  [`e6d00f5`](https://github.com/jupyter-naas/abi/commit/e6d00f564ae8b47ecb6b5d560d7675365099b8db))

- **graph**: Timeline leads with the BFO temporal regions, other dates on demand
  ([#2028](https://github.com/jupyter-naas/abi/pull/2028),
  [`0d1fd21`](https://github.com/jupyter-naas/abi/commit/0d1fd2140074a999cd113f8618ce0fb9cfdd1894))

- **graph**: Timeline places the individuals of a graph in time
  ([#2028](https://github.com/jupyter-naas/abi/pull/2028),
  [`88e646b`](https://github.com/jupyter-naas/abi/commit/88e646bdea47632cdcbcc5c64fc8e21a4bbe030d))

- **graph**: Timeline shows recorded dates on demand, for the undated only
  ([#2028](https://github.com/jupyter-naas/abi/pull/2028),
  [`779301b`](https://github.com/jupyter-naas/abi/commit/779301b0caa13ecd65ecc153b35c6aef3c2f74ee))

### Performance Improvements

- **graph**: Shorter timeline queries, and class names from the catalog
  ([#2028](https://github.com/jupyter-naas/abi/pull/2028),
  [`f9ad20a`](https://github.com/jupyter-naas/abi/commit/f9ad20a230337350c6c189ca9f0a8e1705e343d2))

### Refactoring

- **graph**: One rule for the dates Timeline shows, and a faster first page
  ([#2028](https://github.com/jupyter-naas/abi/pull/2028),
  [`b8ea033`](https://github.com/jupyter-naas/abi/commit/b8ea0331f1239ed32d0130a819f3ec1b60f7df11))

- **graph**: One selected-instance panel, simpler Timeline reads, whole tabs on narrow pages
  ([#2028](https://github.com/jupyter-naas/abi/pull/2028),
  [`1794b57`](https://github.com/jupyter-naas/abi/commit/1794b577d68a3ba5b39c5421b81ba624b7b0433c))


## v8.42.0 (2026-12-29)


## v8.41.0 (2026-12-29)

### Bug Fixes

- **nexus**: Announcements are recorded, and reach who works in one workspace
  ([#2366](https://github.com/jupyter-naas/abi/pull/2366),
  [`a0c065b`](https://github.com/jupyter-naas/abi/commit/a0c065ba1b80707fc2481f466884d04a1c97191d))

- **nexus**: Announcements ask IAM only when one is on, and the dialog shows its error
  ([#2366](https://github.com/jupyter-naas/abi/pull/2366),
  [`032cb42`](https://github.com/jupyter-naas/abi/commit/032cb4227f5c2fd09a52b3880e4b8e23148b47a6))

- **nexus**: List the announcement tables in Platform Settings
  ([#2366](https://github.com/jupyter-naas/abi/pull/2366),
  [`1a09e98`](https://github.com/jupyter-naas/abi/commit/1a09e9869f7d9b301341cd46440c1d845052dc8c))

- **nexus-web**: One class keeps fixed panels below the banners
  ([#2366](https://github.com/jupyter-naas/abi/pull/2366),
  [`db3ae6f`](https://github.com/jupyter-naas/abi/commit/db3ae6f1c8bb21d1084a46c7faa0550be9648102))

### Features

- **nexus**: Announcements of a platform, an organization or a workspace
  ([#2366](https://github.com/jupyter-naas/abi/pull/2366),
  [`a90cb81`](https://github.com/jupyter-naas/abi/commit/a90cb814513f3d5cb681709f0e110c6e1bc5574c))

- **nexus**: Within a type, the platform's announcements come first
  ([#2366](https://github.com/jupyter-naas/abi/pull/2366),
  [`ccac813`](https://github.com/jupyter-naas/abi/commit/ccac813bed4561572992f4f0b0adcfeef84304ff))

- **nexus-web**: Announcements banner and its settings page
  ([#2366](https://github.com/jupyter-naas/abi/pull/2366),
  [`40c1ff1`](https://github.com/jupyter-naas/abi/commit/40c1ff1672c8d2369a9f984d8a8a2d7667d77d84))

### Refactoring

- **nexus**: Simpler announcements, for the people of a place only
  ([#2366](https://github.com/jupyter-naas/abi/pull/2366),
  [`6ea9d6e`](https://github.com/jupyter-naas/abi/commit/6ea9d6e7ea28c0640603b398b42e5d08c350ea8a))

### Testing

- **nexus**: Every role of a place reads its announcements, and they add up
  ([#2366](https://github.com/jupyter-naas/abi/pull/2366),
  [`964ac7d`](https://github.com/jupyter-naas/abi/commit/964ac7db54335177d49d3aff657c46616787cc58))


## v8.40.0 (2026-12-28)


## v8.39.0 (2026-12-28)

### Documentation

- Permissions in the platform's graphs, separate graphs per person and the view to come
  ([#2236](https://github.com/jupyter-naas/abi/pull/2236),
  [`1366b1a`](https://github.com/jupyter-naas/abi/commit/1366b1a572acda1903ceac4ff39246d76cecbb8b))

### Features

- **nexus**: A page with too many links draws first the ones that keep it in one piece
  ([#2236](https://github.com/jupyter-naas/abi/pull/2236),
  [`7a6811c`](https://github.com/jupyter-naas/abi/commit/7a6811c4267755ea6ec0af9f4e97aeca5ac61ece))

- **nexus**: Explore opens without IAM's permissions, which come after the names in lists
  ([#2236](https://github.com/jupyter-naas/abi/pull/2236),
  [`8943f07`](https://github.com/jupyter-naas/abi/commit/8943f07fe7caa7bb6fbbc291d35cea141e1657f7))

- **nexus**: Permissions and policies are individuals of the platform's graphs, none stands alone
  ([#2236](https://github.com/jupyter-naas/abi/pull/2236),
  [`10afc6b`](https://github.com/jupyter-naas/abi/commit/10afc6b8e2e414c5d9a301dd9d72de0a4617c0ce))

### Refactoring

- **nexus**: One description of a permission, for a person's graph and the platform's
  ([#2236](https://github.com/jupyter-naas/abi/pull/2236),
  [`07b272f`](https://github.com/jupyter-naas/abi/commit/07b272fe4739af2c79a0fd9d86ba18b2d97e214c))


## v8.38.1 (2026-12-27)

### Bug Fixes

- **agents**: Sheets and Documents tools save on the revision they read
  ([#1301](https://github.com/jupyter-naas/abi/pull/1301),
  [`94c2f4d`](https://github.com/jupyter-naas/abi/commit/94c2f4d0144fac180d34fe2b0078016e9a99467e))

- **nexus**: Refuse a stale save of a workbook or a document
  ([#1301](https://github.com/jupyter-naas/abi/pull/1301),
  [`b0f5b01`](https://github.com/jupyter-naas/abi/commit/b0f5b0162879cdc36e0ccfe80d71dc9ae32ac635))

- **nexus-web**: Keep the draft when a workbook or document changed elsewhere
  ([#1301](https://github.com/jupyter-naas/abi/pull/1301),
  [`9654baf`](https://github.com/jupyter-naas/abi/commit/9654bafa56e7d87d7e1e85b8d98cf6d117e9c9fc))

### Documentation

- **nexus**: Record how conflicting office saves are refused
  ([#1301](https://github.com/jupyter-naas/abi/pull/1301),
  [`1a3fa83`](https://github.com/jupyter-naas/abi/commit/1a3fa83be5b831393f9ef98894ead3848e654fd4))

### Refactoring

- **nexus**: One place decides an office save conflict
  ([#1301](https://github.com/jupyter-naas/abi/pull/1301),
  [`e454b15`](https://github.com/jupyter-naas/abi/commit/e454b1579a758cef9bb6a77f8d4ad4516c527fec))


## v8.38.0 (2026-12-27)

### Bug Fixes

- **nexus**: A map feed that hangs fails alone
  ([#2337](https://github.com/jupyter-naas/abi/pull/2337),
  [`c1db938`](https://github.com/jupyter-naas/abi/commit/c1db9387781de53f676f9a40242477a26199ab93))

- **nexus**: Map layers fed by an API path load with the session
  ([#2337](https://github.com/jupyter-naas/abi/pull/2337),
  [`0dc490c`](https://github.com/jupyter-naas/abi/commit/0dc490cd9fbda8ff8f34a103a0a446dd2d68f7cb))

- **nexus**: No path goes through a class of the graph
  ([#2027](https://github.com/jupyter-naas/abi/pull/2027),
  [`02e20ef`](https://github.com/jupyter-naas/abi/commit/02e20ef855f7d53f1e8ddfb098812d1ed176b1a3))

- **nexus**: Short label where several relations join two instances
  ([#2027](https://github.com/jupyter-naas/abi/pull/2027),
  [`a076abd`](https://github.com/jupyter-naas/abi/commit/a076abd49dc94352806d3a558a4b83bbaf00990f))

### Features

- **nexus**: Bounded search of the paths between two instances of a graph
  ([#2027](https://github.com/jupyter-naas/abi/pull/2027),
  [`7813d9b`](https://github.com/jupyter-naas/abi/commit/7813d9b40b934d6a9392b5cf0e8bc96bfcfeafac))

- **nexus**: Paths tab, how two instances of a graph are connected
  ([#2027](https://github.com/jupyter-naas/abi/pull/2027),
  [`55f5dc4`](https://github.com/jupyter-naas/abi/commit/55f5dc457833354ef486361975843a5bebc6184d))

### Refactoring

- **nexus**: Share the Explorer read and the instance panel head, describe paths and hubs in one
  query ([#2027](https://github.com/jupyter-naas/abi/pull/2027),
  [`0bb3773`](https://github.com/jupyter-naas/abi/commit/0bb377307b9c98994ba14bdc1c92bdb06b9080b3))


## v8.37.1 (2026-12-27)

### Bug Fixes

- **nexus**: Dictation and read aloud send the session
  ([#2334](https://github.com/jupyter-naas/abi/pull/2334),
  [`7bac395`](https://github.com/jupyter-naas/abi/commit/7bac395bdfcc8a394581f47a260c0528cfa1f427))


## v8.37.0 (2026-12-27)

### Features

- **nexus**: The platform's Events tab names each workspace's organization
  ([#2215](https://github.com/jupyter-naas/abi/pull/2215),
  [`014e5dc`](https://github.com/jupyter-naas/abi/commit/014e5dca9f5c1a27321d5a466054e56651243aa8))


## v8.36.2 (2026-12-27)

### Build System

- **nexus**: Move React Flow to 13, with its margins and zoom buttons
  ([`47fdfff`](https://github.com/jupyter-naas/abi/commit/47fdfff8dd113f887d0e7a0e5b151439ec5c5b2a))


## v8.36.1 (2026-12-27)

### Bug Fixes

- **nexus**: Activity and Requests put their title above the tabs too
  ([#2322](https://github.com/jupyter-naas/abi/pull/2322),
  [`c612e03`](https://github.com/jupyter-naas/abi/commit/c612e03c94b8395135ccd8c38ea33bd628b8223b))

- **nexus**: No Export on the Orchestrations page of a phone
  ([#2322](https://github.com/jupyter-naas/abi/pull/2322),
  [`ef77a29`](https://github.com/jupyter-naas/abi/commit/ef77a2958c4f8cb7cf87e1ee8f05607c8677c329))

- **nexus**: Orchestrations puts its title above the tabs, naming the page and the tab
  ([#2322](https://github.com/jupyter-naas/abi/pull/2322),
  [`ec976a3`](https://github.com/jupyter-naas/abi/commit/ec976a309cd8a6e76e042838cb5cee949e24c436))


## v8.36.0 (2026-12-27)

### Bug Fixes

- **nexus**: A neighbour's class named by its label in Explore
  ([#2235](https://github.com/jupyter-naas/abi/pull/2235),
  [`262e446`](https://github.com/jupyter-naas/abi/commit/262e446dc1154d971e6c3fc1a0fe193ad2ee6273))

- **nexus**: A platform graph says an offer as its organization allows it
  ([#2235](https://github.com/jupyter-naas/abi/pull/2235),
  [`ac26085`](https://github.com/jupyter-naas/abi/commit/ac26085e692301a7369b354877956c4934e41e2c))

- **nexus**: Explore draws the instances, not the classes they name
  ([#2235](https://github.com/jupyter-naas/abi/pull/2235),
  [`3d9145e`](https://github.com/jupyter-naas/abi/commit/3d9145ec0228e77d567eb54ecb94a17c97663f9e))

- **nexus**: Instants after the names, a clear page for a graph one may not read
  ([#2235](https://github.com/jupyter-naas/abi/pull/2235),
  [`5f3beb3`](https://github.com/jupyter-naas/abi/commit/5f3beb34339c570e338b0d75a43215b948ce695b))

- **nexus**: Read the classes' hierarchy one graph at a time, and keep no failed read
  ([#2235](https://github.com/jupyter-naas/abi/pull/2235),
  [`2c61bf4`](https://github.com/jupyter-naas/abi/commit/2c61bf4861312545af9fabbc348689ac821c70a7))

- **nexus**: The instances A-Z by name, with Retry, and read again after a change
  ([#2235](https://github.com/jupyter-naas/abi/pull/2235),
  [`6536b58`](https://github.com/jupyter-naas/abi/commit/6536b587cf01f5723c60bb0489ca2f5ec123278d))

- **nexus-web**: No Graph column when there is one graph
  ([#2235](https://github.com/jupyter-naas/abi/pull/2235),
  [`08c8419`](https://github.com/jupyter-naas/abi/commit/08c8419da62e36a58d28487d74e77e3969dab7b1))

- **nexus-web**: The Instances tab lists the graphs shown when no filter is set
  ([#2235](https://github.com/jupyter-naas/abi/pull/2235),
  [`8339bdc`](https://github.com/jupyter-naas/abi/commit/8339bdc5579a3fe598ce7493c85e88f24336e821))

- **ontology**: An organization's Member is no builtin.member
  ([#2235](https://github.com/jupyter-naas/abi/pull/2235),
  [`54ec2fc`](https://github.com/jupyter-naas/abi/commit/54ec2fc923a80ba070a5282b59e6cfb949f86673))

### Documentation

- **nexus**: The platform's graphs, their decisions and their pages
  ([#2235](https://github.com/jupyter-naas/abi/pull/2235),
  [`d14c0e5`](https://github.com/jupyter-naas/abi/commit/d14c0e591bf2e6051b4e9ad2eefafd7a02f8e2dd))

### Features

- **nexus**: A graph of each workspace, for its admins
  ([#2235](https://github.com/jupyter-naas/abi/pull/2235),
  [`1744880`](https://github.com/jupyter-naas/abi/commit/1744880005a0d7bd8d70c39a158e0cf450660526))

- **nexus**: A platform graph defines its own terms
  ([#2235](https://github.com/jupyter-naas/abi/pull/2235),
  [`5457271`](https://github.com/jupyter-naas/abi/commit/5457271cb1a33f4a86138b6bb478cddb2d0536c9))

- **nexus**: Admins open the platform's graphs, no one writes them
  ([#2235](https://github.com/jupyter-naas/abi/pull/2235),
  [`c325b70`](https://github.com/jupyter-naas/abi/commit/c325b70acde27d713772e1a8604e3e01897227a8))

- **nexus**: The identity graph sync builds the platform's graphs
  ([#2235](https://github.com/jupyter-naas/abi/pull/2235),
  [`2e76c5b`](https://github.com/jupyter-naas/abi/commit/2e76c5b30d8ee7d74f8aa1ac0fc11395bead856e))

- **nexus-web**: An organization's Knowledge graph page for its admins
  ([#2235](https://github.com/jupyter-naas/abi/pull/2235),
  [`f2a8080`](https://github.com/jupyter-naas/abi/commit/f2a8080bce5f1f605e318ba02f110fe58fb557c8))

- **nexus-web**: One table for the instances, in a workspace, an organization and the platform
  ([#2235](https://github.com/jupyter-naas/abi/pull/2235),
  [`980c654`](https://github.com/jupyter-naas/abi/commit/980c65440eb5316cff804d7a3f5a368473653f7f))

- **nexus-web**: The usual bar above the instances, its search over all of them
  ([#2235](https://github.com/jupyter-naas/abi/pull/2235),
  [`7b2c71d`](https://github.com/jupyter-naas/abi/commit/7b2c71d87df8c9c64e598bd97466e98d63f4a53c))

### Refactoring

- **nexus**: A platform graph whose inputs are the same is not built again
  ([#2235](https://github.com/jupyter-naas/abi/pull/2235),
  [`362375a`](https://github.com/jupyter-naas/abi/commit/362375a922306b2245ac6d6f7a9cd187e2f81999))

- **nexus-web**: One hook reads what the two knowledge graph pages show
  ([#2235](https://github.com/jupyter-naas/abi/pull/2235),
  [`49598be`](https://github.com/jupyter-naas/abi/commit/49598bef5390c86130120fa03a7f1d714cf893a1))


## v8.35.1 (2026-12-27)

### Bug Fixes

- **nexus**: Remove the Dagster entry of the Services settings
  ([#1335](https://github.com/jupyter-naas/abi/pull/1335),
  [`414e027`](https://github.com/jupyter-naas/abi/commit/414e0277a870e7033b78e155907c78c9ce918a97))

### Build System

- **deps**: Bump the npm-minor-and-patch group across 1 directory with 13 updates
  ([`5b6c645`](https://github.com/jupyter-naas/abi/commit/5b6c645469b7f54fc1cb8b0124211ae172eafcba))

- **deps-dev**: Bump eslint in /libs/naas-abi/naas_abi/apps/nexus
  ([`7764c27`](https://github.com/jupyter-naas/abi/commit/7764c276f00cd53ede59abe72a3603af0c4f2a61))

### Chores

- **deps**: Bump node
  ([`2ffc5ae`](https://github.com/jupyter-naas/abi/commit/2ffc5ae393c2dc6beb81dfb83026959af1035ede))

- **deps**: Bump the python-minor-and-patch group across 2 directories with 12 updates
  ([`742bcfb`](https://github.com/jupyter-naas/abi/commit/742bcfb08760ecaa3beb4e877ba602342a9f90b8))

### Documentation

- **abi**: A project without NATS adds the RabbitMQ extra only
  ([#1335](https://github.com/jupyter-naas/abi/pull/1335),
  [`113bdff`](https://github.com/jupyter-naas/abi/commit/113bdff7b49957fe04fd3c3618038d6c1d85cea6))


## v8.35.0 (2026-12-26)

### Bug Fixes

- **nexus**: The default features button leaves room to the page's title
  ([#1936](https://github.com/jupyter-naas/abi/pull/1936),
  [`ac511ef`](https://github.com/jupyter-naas/abi/commit/ac511efb555c28e51e5754c9155e7fa76ddc227b))

- **nexus**: The workspaces list keeps Settings and what the organization allows
  ([#1936](https://github.com/jupyter-naas/abi/pull/1936),
  [`ce4a73c`](https://github.com/jupyter-naas/abi/commit/ce4a73cd887c206612ddbb85f3f09b58038adeb1))

### Features

- **nexus**: A deployment chooses the features a new workspace starts with
  ([#1936](https://github.com/jupyter-naas/abi/pull/1936),
  [`8e04e80`](https://github.com/jupyter-naas/abi/commit/8e04e8095362c975de4864c28028a53e11ed8711))

- **nexus**: An organization chooses the features its new workspaces start with
  ([#1936](https://github.com/jupyter-naas/abi/pull/1936),
  [`12a37ff`](https://github.com/jupyter-naas/abi/commit/12a37ffe60b5c3ba0e792f0bfda0d738d8163721))

### Refactoring

- **nexus**: The starting offer reads its setting directly
  ([#1936](https://github.com/jupyter-naas/abi/pull/1936),
  [`9cfdb1e`](https://github.com/jupyter-naas/abi/commit/9cfdb1ef5ef50859586eb278590d4b157a8776da))

### Testing

- **nexus-web**: Wait for the read instead of one turn of the event loop
  ([#2311](https://github.com/jupyter-naas/abi/pull/2311),
  [`c81d746`](https://github.com/jupyter-naas/abi/commit/c81d7468ba0e640de62bf7a43638ebdbd173a962))

- **nexus-web**: Wait on the answer itself in the loading test
  ([#2311](https://github.com/jupyter-naas/abi/pull/2311),
  [`05a9a8b`](https://github.com/jupyter-naas/abi/commit/05a9a8b2dcd1e8ee998786ea237b6603504cd453))


## v8.34.2 (2026-12-26)

### Bug Fixes

- **nexus-web**: One spacing on every settings page
  ([`1f5a3dc`](https://github.com/jupyter-naas/abi/commit/1f5a3dca1f3f4c8acac969ab575b8ce75629bf13))


## v8.34.1 (2026-12-26)

### Bug Fixes

- **nexus-web**: Keep right-to-left mirroring by direction on Next 16
  ([#2212](https://github.com/jupyter-naas/abi/pull/2212),
  [`bf5b072`](https://github.com/jupyter-naas/abi/commit/bf5b072110a9cf26209bdb697886cff13e356581))

- **nexus-web**: Keep the glass bars' blur on Next 16
  ([#2212](https://github.com/jupyter-naas/abi/pull/2212),
  [`345d8e5`](https://github.com/jupyter-naas/abi/commit/345d8e527c9089cb6dc661efb36f7f4f2bcd59ad))


## v8.34.0 (2026-12-25)

### Features

- **nexus**: A manifest says how its app opens, and /login.html is for portals alone
  ([#2297](https://github.com/jupyter-naas/abi/pull/2297),
  [`493ab49`](https://github.com/jupyter-naas/abi/commit/493ab49b333559232fa84eb593d295bbabbb86fb))


## v8.33.0 (2026-12-25)


## v8.32.1 (2026-12-25)

### Bug Fixes

- **nexus**: A moved workspace keeps the created ontologies it reads
  ([#2295](https://github.com/jupyter-naas/abi/pull/2295),
  [`4231bda`](https://github.com/jupyter-naas/abi/commit/4231bda9ced590a1311033292a782d9acf889a7c))

- **nexus**: Open a created ontology in its organization's access when it is given
  ([#2295](https://github.com/jupyter-naas/abi/pull/2295),
  [`320e695`](https://github.com/jupyter-naas/abi/commit/320e69574f71c85b551afdf287b3b6eae7134820))

### Refactoring

- **nexus**: Open created ontologies in the organization access directly
  ([#2295](https://github.com/jupyter-naas/abi/pull/2295),
  [`04a4dec`](https://github.com/jupyter-naas/abi/commit/04a4deca3f133c97ee471576075b821f3f0e8aef))


## v8.32.0 (2026-12-24)

### Bug Fixes

- **nexus**: Ontology History panel stays in view, compares past loaded versions
  ([#2200](https://github.com/jupyter-naas/abi/pull/2200),
  [`4260d5b`](https://github.com/jupyter-naas/abi/commit/4260d5b163f8d2ca99d5af2a92264cc67b940f09))

- **nexus**: Ontology History tab refreshes in place, one download per version
  ([#2200](https://github.com/jupyter-naas/abi/pull/2200),
  [`de0bdc1`](https://github.com/jupyter-naas/abi/commit/de0bdc1d0038d7d06d4e893efdffa776e338b6c8))

### Chores

- **nexus**: Regenerate the IAM ontology with the ontology version actions
  ([#2200](https://github.com/jupyter-naas/abi/pull/2200),
  [`a5b6f3c`](https://github.com/jupyter-naas/abi/commit/a5b6f3c0c8ce2e7e491e2a20997bb8d35abb62dc))

- **nexus**: Regenerate the platform and IAM ontology modules
  ([#2200](https://github.com/jupyter-naas/abi/pull/2200),
  [`f51ccc5`](https://github.com/jupyter-naas/abi/commit/f51ccc5d128135a5654a9b13a2b5c79a67b52ad6))

### Documentation

- **nexus**: ADR and AGENTS.md for ontology versions
  ([#2200](https://github.com/jupyter-naas/abi/pull/2200),
  [`f703085`](https://github.com/jupyter-naas/abi/commit/f703085d49645a9da84ae708076be76e4d8ed695))

### Features

- **nexus**: Hold ontology saves across API processes and announce versions
  ([#2200](https://github.com/jupyter-naas/abi/pull/2200),
  [`5db2885`](https://github.com/jupyter-naas/abi/commit/5db28854ccd578067933833a5d55f21796f64eca))

- **nexus**: Keep a version history of workspace ontologies
  ([#2200](https://github.com/jupyter-naas/abi/pull/2200),
  [`2b75d91`](https://github.com/jupyter-naas/abi/commit/2b75d91e520dfd684f5664b2ca219db070bcf611))

- **nexus**: Live version history on the ontology page
  ([#2200](https://github.com/jupyter-naas/abi/pull/2200),
  [`db0f8e3`](https://github.com/jupyter-naas/abi/commit/db0f8e3c2de4826d806066059814c7340dfad002))

- **nexus**: Ontology History tab, compare, download and restore versions
  ([#2200](https://github.com/jupyter-naas/abi/pull/2200),
  [`3e6b6c3`](https://github.com/jupyter-naas/abi/commit/3e6b6c3dafd756e5c7dad7a1e67ef5fdb8d3cd8b))

- **nexus**: Tell every workspace that reads an ontology of its new versions
  ([#2200](https://github.com/jupyter-naas/abi/pull/2200),
  [`1bc6de1`](https://github.com/jupyter-naas/abi/commit/1bc6de1c7f9b7a54cd826438933b74a9ae394a56))

- **nexus**: Toast and side-list dot for ontology changes made by others
  ([#2200](https://github.com/jupyter-naas/abi/pull/2200),
  [`d2c0fd3`](https://github.com/jupyter-naas/abi/commit/d2c0fd3f2e2e678bec2f3b9d813b947ed21e6e8f))

### Refactoring

- **nexus**: Simplify the ontology version history
  ([#2200](https://github.com/jupyter-naas/abi/pull/2200),
  [`f4b722e`](https://github.com/jupyter-naas/abi/commit/f4b722e25a21e85528832def77908ad212546780))


## v8.31.0 (2026-12-23)

### Bug Fixes

- **nexus**: Slides editor classes on logical sides for right to left
  ([#2201](https://github.com/jupyter-naas/abi/pull/2201),
  [`45395a5`](https://github.com/jupyter-naas/abi/commit/45395a571ccf5dc4c34193299d1ddcc059702994))


## v8.30.0 (2026-12-23)

### Bug Fixes

- **nexus**: Right to left, epic review: the column drop line keeps the accent, code needs no dir,
  one resize sign helper ([#2241](https://github.com/jupyter-naas/abi/pull/2241),
  [`c29dbb3`](https://github.com/jupyter-naas/abi/commit/c29dbb31c858177efbe2189bd95caf9fef41c13a))


## v8.29.0 (2026-12-23)

### Bug Fixes

- **ontology**: Resolve only what the platform ontology imports outside a workspace's catalog
  ([#2234](https://github.com/jupyter-naas/abi/pull/2234),
  [`ae0683f`](https://github.com/jupyter-naas/abi/commit/ae0683f9d0b4f5b2225ca7721f0bd39cdc84ed49))

- **ontology**: The platform ontology downloads whole, and its graph follows its files
  ([#2234](https://github.com/jupyter-naas/abi/pull/2234),
  [`4bc6263`](https://github.com/jupyter-naas/abi/commit/4bc62633fe472c110457182e87adf0af2bb51ba6))

### Documentation

- **ontology**: The platform ontology's card holds all of ABI
  ([#2234](https://github.com/jupyter-naas/abi/pull/2234),
  [`5542bfe`](https://github.com/jupyter-naas/abi/commit/5542bfed33b41befcb74f66c17881000384afd2c))

### Features

- **ontology**: One platform ontology of ABI, generated from code, read in every workspace
  ([#2234](https://github.com/jupyter-naas/abi/pull/2234),
  [`1f68d33`](https://github.com/jupyter-naas/abi/commit/1f68d3327d8a1cfaefd9a655563319b78973ad81))

- **ontology**: The platform ontology's card holds all of ABI
  ([#2234](https://github.com/jupyter-naas/abi/pull/2234),
  [`db5dc06`](https://github.com/jupyter-naas/abi/commit/db5dc0618b1d24430adb9e521cbe9711585bd16c))

### Refactoring

- **ontology**: One choke point for the platform ontology, one shared graph
  ([#2234](https://github.com/jupyter-naas/abi/pull/2234),
  [`e1647ca`](https://github.com/jupyter-naas/abi/commit/e1647ca3c035691ac8991e2a415361b10f9fce16))

- **ontology**: The generated part is the IAM ontology, read through the platform ontology
  ([#2234](https://github.com/jupyter-naas/abi/pull/2234),
  [`c5f8570`](https://github.com/jupyter-naas/abi/commit/c5f85706955410b48f0f9f26947d428e3eef8176))

- **ontology**: The platform ontology is one shared, read-only bundle
  ([#2234](https://github.com/jupyter-naas/abi/pull/2234),
  [`f4786ae`](https://github.com/jupyter-naas/abi/commit/f4786ae743feb2e436f619a6420607b0f1264eec))


## v8.28.1 (2026-12-23)

### Bug Fixes

- **nexus**: No client router navigation on Graph and Ontology arrival
  ([`f41330a`](https://github.com/jupyter-naas/abi/commit/f41330a550ea975ba6da7e62ef40b31ddced68a4))

- **nexus**: Released reads and pre-pings hold no transaction on PostgreSQL
  ([`05515b2`](https://github.com/jupyter-naas/abi/commit/05515b2a8435870e35a142bade912837391a6543))

### Refactoring

- **nexus**: One rule for a transaction with nothing to keep; a failed read expires nothing
  ([`2fee32f`](https://github.com/jupyter-naas/abi/commit/2fee32f802bfc23f7485d7baf394369e3dae2fcf))

- **nexus**: Simplify the /graph redirect and the Ontology URL write
  ([`de098db`](https://github.com/jupyter-naas/abi/commit/de098db56f4cd53c1de03815a90441b16931f8dd))


## v8.28.0 (2026-12-23)

### Bug Fixes

- **nexus**: A dictionary term's tabs sit under its title, as on the graph explorer
  ([#2252](https://github.com/jupyter-naas/abi/pull/2252),
  [`11873e0`](https://github.com/jupyter-naas/abi/commit/11873e03dbf75912726f6c1b0bbcd70915cb39c1))

- **nexus**: A workspace ontology's graph is not registered as a knowledge graph
  ([#2199](https://github.com/jupyter-naas/abi/pull/2199),
  [`56a21c8`](https://github.com/jupyter-naas/abi/commit/56a21c8027d921a1ada2990f9d9ba7e7f04866ef))

- **nexus**: Audit points on maintaining ontologies
  ([#2199](https://github.com/jupyter-naas/abi/pull/2199),
  [`ad5e71b`](https://github.com/jupyter-naas/abi/commit/ad5e71bede35d238d126a3ef6cf049648ef1a630))

- **nexus**: Give back the ontologies a platform rebuild took out of their workspace
  ([#2199](https://github.com/jupyter-naas/abi/pull/2199),
  [`46d6c1f`](https://github.com/jupyter-naas/abi/commit/46d6c1f7ee3eeb2361d3569bcb9e5c2709820229))

- **nexus**: Keep workspace ontologies in the catalog when the platform pipeline rebuilds
  ([#2199](https://github.com/jupyter-naas/abi/pull/2199),
  [`068827f`](https://github.com/jupyter-naas/abi/commit/068827f1cb77de97e1ee2f7184464a1c911393d6))

- **nexus**: Key the read-only domain, range and inverse fields of a term page
  ([#2199](https://github.com/jupyter-naas/abi/pull/2199),
  [`d8b3b62`](https://github.com/jupyter-naas/abi/commit/d8b3b623a31ae43aaf1959f36f6e3e2df44ce76a))

- **nexus**: Rebuild the platform catalog once to untangle workspace ontologies
  ([#2199](https://github.com/jupyter-naas/abi/pull/2199),
  [`55e79c0`](https://github.com/jupyter-naas/abi/commit/55e79c0d97ce15c5ef0c33826730b46dccf79a7e))

- **nexus**: The term deletion's plural fits the languages without a singular
  ([#2198](https://github.com/jupyter-naas/abi/pull/2198),
  [`eaba96b`](https://github.com/jupyter-naas/abi/commit/eaba96beedd2853509835eca06bfc9155e20dd7f))

- **nexus**: Untangle the knowledge graph's individual type from a workspace ontology
  ([#2199](https://github.com/jupyter-naas/abi/pull/2199),
  [`e155ee9`](https://github.com/jupyter-naas/abi/commit/e155ee957d760879a375ec8062a98c100d59c12c))

### Code Style

- **nexus**: No rounded corners on the ontology import and term editor
  ([#2199](https://github.com/jupyter-naas/abi/pull/2199),
  [`362710e`](https://github.com/jupyter-naas/abi/commit/362710eaf17c0e934a219eadc3ade46c7a89c25b))

### Documentation

- **nexus**: ADR and AGENTS.md for maintaining a workspace's ontologies
  ([#2199](https://github.com/jupyter-naas/abi/pull/2199),
  [`ded3b2d`](https://github.com/jupyter-naas/abi/commit/ded3b2de98d229c9de50c039b3f318f38db24bba))

### Features

- **nexus**: Import, edit and delete ontologies from the Ontology pages
  ([#2199](https://github.com/jupyter-naas/abi/pull/2199),
  [`9e9f762`](https://github.com/jupyter-naas/abi/commit/9e9f76239e721de38846724bd76ff967fad89f0a))

- **nexus**: Save imported ontologies, edit and delete their terms
  ([#2199](https://github.com/jupyter-naas/abi/pull/2199),
  [`b07c472`](https://github.com/jupyter-naas/abi/commit/b07c47254e7fa88e73dc439731c662eb27ccc669))

### Refactoring

- **nexus**: Simplify the ontology maintenance code
  ([#2199](https://github.com/jupyter-naas/abi/pull/2199),
  [`32aa04f`](https://github.com/jupyter-naas/abi/commit/32aa04f9dfc33ee6631b093000d3f67821f8514b))

### Testing

- **nexus**: Share the ontology test world through a conftest; import limit of 10 MB
  ([#2199](https://github.com/jupyter-naas/abi/pull/2199),
  [`5240fee`](https://github.com/jupyter-naas/abi/commit/5240fee7b181b81eca94ffeb835b1b676b10b1ff))


## v8.27.1 (2026-12-23)

### Bug Fixes

- **iam**: Reserve the nexus bus topic root
  ([`68a5f55`](https://github.com/jupyter-naas/abi/commit/68a5f5592f50ebb12dc5bbfd3ca67577142fa13a))

- **nexus**: List the Home widgets table in Platform settings › Nexus tables
  ([`a5ba793`](https://github.com/jupyter-naas/abi/commit/a5ba793631c7c84c271e8ac2186e11a0b274ef37))

### Testing

- **iam**: Only the API processes reach the Nexus coordination on NATS
  ([`8d7c021`](https://github.com/jupyter-naas/abi/commit/8d7c0217fad92817ce0bd3854eed354739a385bd))


## v8.27.0 (2026-12-23)

### Features

- **nexus**: The Language field says "Language" in English too, whatever the page's language
  ([`f4cd837`](https://github.com/jupyter-naas/abi/commit/f4cd83758bc62791cd0dfcc63e2ab5478e22159e))


## v8.26.0 (2026-12-23)

### Bug Fixes

- **nexus**: A neutral name for the China and Taiwan news region in Chinese
  ([#2223](https://github.com/jupyter-naas/abi/pull/2223),
  [`1a37280`](https://github.com/jupyter-naas/abi/commit/1a37280461537d11645a9b3ab2635de5ffd7bc20))

- **nexus**: Scripts Inter does not hold take the system's sans-serif, not a serif
  ([#2224](https://github.com/jupyter-naas/abi/pull/2224),
  [`2978369`](https://github.com/jupyter-naas/abi/commit/2978369821d47e65e58bc93a4edd36dc5053bfb8))

- **nexus**: The event log knows the platform's colors and an organization's offer of graphs and
  ontologies
  ([`31b16fe`](https://github.com/jupyter-naas/abi/commit/31b16fead523383f388e7fca86e48d2164b37e78))

### Features

- **nexus**: A pull request never touches the languages that may lag
  ([`0a41d83`](https://github.com/jupyter-naas/abi/commit/0a41d833467bdc57ceae9f789e4dc4bc423de1ce))

- **nexus**: Spanish, German, Dutch, Chinese, Russian, Japanese, Korean and Hindi (#2220 to #2227)
  ([`882c6f8`](https://github.com/jupyter-naas/abi/commit/882c6f859e038d528b8e18090305c038757df254))

- **nexus**: The English stays in view beside the key when the languages scroll
  ([`5b40736`](https://github.com/jupyter-naas/abi/commit/5b4073684e7bc2357eeae9fd27ddf61fcc6b9b88))

### Testing

- **nexus**: The Language page's tests wait for the catalogs, not a number of turns
  ([`84256d0`](https://github.com/jupyter-naas/abi/commit/84256d050759aa12dbc0a978d5f016f7266c9374))


## v8.25.0 (2026-12-23)

### Features

- **nexus**: View menu to show or hide the floating chat and Add widgets buttons
  ([#2232](https://github.com/jupyter-naas/abi/pull/2232),
  [`81f3e2d`](https://github.com/jupyter-naas/abi/commit/81f3e2d7c264493443a98d3d88651dee38a366e2))

### Refactoring

- **nexus**: Simplify the View menu and the corner buttons
  ([#2232](https://github.com/jupyter-naas/abi/pull/2232),
  [`ebb67e7`](https://github.com/jupyter-naas/abi/commit/ebb67e736ee1ef9bbb9337071988296670a12489))


## v8.24.0 (2026-12-23)

### Features

- **nexus**: Filter and sort the texts from the columns of the table
  ([#2193](https://github.com/jupyter-naas/abi/pull/2193),
  [`3f04931`](https://github.com/jupyter-naas/abi/commit/3f0493189e73d245821e2c14f7b6f12fa09d3acc))


## v8.23.0 (2026-12-22)

### Bug Fixes

- **nexus**: Analytics is Analytique in French at every level
  ([#2192](https://github.com/jupyter-naas/abi/pull/2192),
  [`26e9542`](https://github.com/jupyter-naas/abi/commit/26e954226613d89ae71ea2ff6ad4b7069e730e0e))

- **nexus**: The platform's analytics access is cached as the other levels'
  ([#2192](https://github.com/jupyter-naas/abi/pull/2192),
  [`cbfe9a8`](https://github.com/jupyter-naas/abi/commit/cbfe9a896de6f003f2a4fbd7fc0e914558ae8434))

### Chores

- **deps**: Bump openai in /libs/naas-abi/naas_abi/apps/nexus/apps/api
  ([`25c5270`](https://github.com/jupyter-naas/abi/commit/25c5270c0b9c3373ef9a9d4eb8cdcc5af59ae5c9))

- **deps**: Bump the npm-minor-and-patch group across 1 directory with 16 updates
  ([`e629f0a`](https://github.com/jupyter-naas/abi/commit/e629f0a8671c5999809d7ecedb5a20967e7f76e2))

### Features

- **nexus**: A session on the platform names its workspace's organization
  ([#2192](https://github.com/jupyter-naas/abi/pull/2192),
  [`c48386e`](https://github.com/jupyter-naas/abi/commit/c48386e14005b8a8a4db2fb0345cb272d7123f48))

- **nexus**: Platform scope for the analytics API
  ([#2192](https://github.com/jupyter-naas/abi/pull/2192),
  [`aa71ce3`](https://github.com/jupyter-naas/abi/commit/aa71ce3834247dc72d4806fb518340499f50cf20))

- **nexus**: Platform settings › Analytics, under Groups
  ([#2192](https://github.com/jupyter-naas/abi/pull/2192),
  [`cef751f`](https://github.com/jupyter-naas/abi/commit/cef751f241ee49b6c04c0463577bab9cc7c58136))

- **nexus**: The platform's workspaces name their organization; ADR, AGENTS.md and benchmark
  ([#2192](https://github.com/jupyter-naas/abi/pull/2192),
  [`979f2b9`](https://github.com/jupyter-naas/abi/commit/979f2b9aef62b966e64901bdd9d4c3a87b703075))

### Refactoring

- **nexus**: One lookup of the organizations and one filter rule for the platform analytics
  ([#2192](https://github.com/jupyter-naas/abi/pull/2192),
  [`a2ee106`](https://github.com/jupyter-naas/abi/commit/a2ee1067d4b2d755a20b15c16cc3653758790048))

- **nexus**: The Code repositories in their own store, read again when they must be
  ([#2191](https://github.com/jupyter-naas/abi/pull/2191),
  [`a24d872`](https://github.com/jupyter-naas/abi/commit/a24d872914f43caafb6686375b010d548d0eeab7))


## v8.22.0 (2026-12-22)

### Features

- **nexus**: Code sidebar and All repositories header aligned with Tasks and Vectors
  ([#2191](https://github.com/jupyter-naas/abi/pull/2191),
  [`9966c53`](https://github.com/jupyter-naas/abi/commit/9966c5312669078c922fd3cfd289ba8a10e19edc))


## v8.21.0 (2026-12-22)


## v8.20.2 (2026-12-22)

### Bug Fixes

- **nexus**: Collapse database Search to an icon on a narrow screen
  ([`5c6d646`](https://github.com/jupyter-naas/abi/commit/5c6d646420deb0bf12e87bfa96e5a3470ea6d442))

- **nexus**: Open phone Search takes the room of the view tabs
  ([`d68e8ef`](https://github.com/jupyter-naas/abi/commit/d68e8ef2873d04cadfab6a657e18a5434bdf585b))

### Chores

- **deps**: Bump the python-minor-and-patch group across 2 directories with 6 updates
  ([`d6d101b`](https://github.com/jupyter-naas/abi/commit/d6d101b6fa9a3e89cd711c58f7fdc7eac2840387))


## v8.20.1 (2026-12-22)


## v8.20.0 (2026-12-21)

### Features

- **nexus**: Badge pending module approvals in Platform Settings
  ([`bd8f967`](https://github.com/jupyter-naas/abi/commit/bd8f967cc40ddd8c5d7503339bd537c42fe6ab23))


## v8.19.3 (2026-12-21)

### Bug Fixes

- **nexus**: Keep organization colours when switching settings
  ([`741ee81`](https://github.com/jupyter-naas/abi/commit/741ee813af88682b9c5be9ad1f2ab6a32fda4a83))


## v8.19.2 (2026-12-21)

### Bug Fixes

- **iam**: Keep organization allow-lists small and grantable fast
  ([`cab0e4c`](https://github.com/jupyter-naas/abi/commit/cab0e4c6e2c1013bb56859accad3ce919bf9444d))


## v8.19.1 (2026-12-21)

### Bug Fixes

- **nexus**: Keep the type scale in cn() and the chat button in its corner under a tablet drawer
  ([#2160](https://github.com/jupyter-naas/abi/pull/2160),
  [`53bd496`](https://github.com/jupyter-naas/abi/commit/53bd496a53376202f3831b83343309533fe8eff1))


## v8.19.0 (2026-12-21)

### Bug Fixes

- **nexus**: Align usage calendar and record meaningful activity
  ([#2158](https://github.com/jupyter-naas/abi/pull/2158),
  [`0c777c4`](https://github.com/jupyter-naas/abi/commit/0c777c40bdc58c45aa539366710cc187fab803aa))

- **nexus**: Include Usage in settings navigation contracts
  ([#2158](https://github.com/jupyter-naas/abi/pull/2158),
  [`0c777c4`](https://github.com/jupyter-naas/abi/commit/0c777c40bdc58c45aa539366710cc187fab803aa))

- **nexus**: Keep the activity filters on one scrollable line on phones
  ([#2158](https://github.com/jupyter-naas/abi/pull/2158),
  [`0c777c4`](https://github.com/jupyter-naas/abi/commit/0c777c40bdc58c45aa539366710cc187fab803aa))

- **nexus**: Space activity log reads and show each feed record once
  ([#2158](https://github.com/jupyter-naas/abi/pull/2158),
  [`0c777c4`](https://github.com/jupyter-naas/abi/commit/0c777c40bdc58c45aa539366710cc187fab803aa))

### Features

- **nexus**: Add personal account usage analytics
  ([#2158](https://github.com/jupyter-naas/abi/pull/2158),
  [`0c777c4`](https://github.com/jupyter-naas/abi/commit/0c777c40bdc58c45aa539366710cc187fab803aa))

- **nexus**: Unify activity analytics on the EventService log
  ([#2158](https://github.com/jupyter-naas/abi/pull/2158),
  [`0c777c4`](https://github.com/jupyter-naas/abi/commit/0c777c40bdc58c45aa539366710cc187fab803aa))


## v8.18.0 (2026-12-21)

### Bug Fixes

- **nexus**: Align usage calendar and record meaningful activity
  ([#2133](https://github.com/jupyter-naas/abi/pull/2133),
  [`eaabb8f`](https://github.com/jupyter-naas/abi/commit/eaabb8f0d3f85245d2bcce7906c532ed93833703))

- **nexus**: Include Usage in settings navigation contracts
  ([#2133](https://github.com/jupyter-naas/abi/pull/2133),
  [`eaabb8f`](https://github.com/jupyter-naas/abi/commit/eaabb8f0d3f85245d2bcce7906c532ed93833703))

### Features

- **nexus**: Add personal account usage analytics
  ([#2133](https://github.com/jupyter-naas/abi/pull/2133),
  [`eaabb8f`](https://github.com/jupyter-naas/abi/commit/eaabb8f0d3f85245d2bcce7906c532ed93833703))


## v8.17.1 (2026-12-21)

### Bug Fixes

- **nexus**: Convert an organization's older access into an allow-list at start
  ([#2141](https://github.com/jupyter-naas/abi/pull/2141),
  [`b35ad15`](https://github.com/jupyter-naas/abi/commit/b35ad15e06db526b884ba9ea4bf39bffddaf4b84))


## v8.17.0 (2026-12-21)

### Bug Fixes

- **nexus**: A first load opens the page's column when none was chosen yet
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: A phone's header actions start under the text
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: A saved view's delete button shows on touch screens
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Analytics events wait for the session's CSRF token
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Audit follow-ups for the phone gate and lists
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Browser bar colour survives navigations
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Chat composer agent, context meter label and landscape composer
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Hover-only controls and settings search fields on touch screens
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Installed app icons and browser bar colour follow the tenant and the theme
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Keep a phone's document column free of a template's full-height body
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Replay the drawer's slide when another pane takes it
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Settings headers, view bar, Code and graph toolbars on narrow screens
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: The More sheet keeps five readable columns on a phone held sideways
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: The open run keeps its tint under its name on phones
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

### Documentation

- **nexus**: AGENTS.md matches the desktop-only gate and the pane rule
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: How a phone reads a document, a deck and a workbook
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Kit Dialog bare and full, SearchBox, chat on a phone rules
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Name the phone's read-only office page
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: The small type sizes and the touch-size sidebar rows in AGENTS.md
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

### Features

- **nexus**: A run reads as a full-screen detail on phones
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: An office item read on a phone ends with the gate's copy-link action
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Full-screen Dialog and overlays moved to the kit
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: List then detail for Documents, Slides, Sheets and Orchestrations on phones
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Nexus mobile, wave 2 (#2114) ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Open-on-a-larger-screen gate for desktop-only features on phones
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Page headers wrap and toolbars fold what does not fit
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Read a deck on a phone, slides at full width one under the other
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Read a document on a phone in one column at the screen's width
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Read a workbook on a phone, scrolling both ways
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Sidebar list rows reach the touch size on a touch screen
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Tables in the read features on phones
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Tablet layout, panes as drawers and a compact dock
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: The last hand-rolled overlays move to the kit Dialog
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

### Refactoring

- **nexus**: Feature CSS widths move to the breakpoint tokens
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: One read-only office page for phones, on the kit
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Settings gate before the settings' reads, simpler phone list-detail
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Simpler phone table rules ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Simpler tablet panes ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Simpler toolbar folding, one wrap rule, one export list
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Simplify part B - CSS frame bar, kit copy buttons, steadier dismiss
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Simplify the S10 follow-ups ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: The Orchestrations frame switches take fill on a phone
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: The type and spacing scale in the shell, the kit and the chat
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Wave-1 debts - one scroll fade, escape and viewport helpers in lib, Card header wraps
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

### Testing

- **nexus**: Responsive checks at four screen sizes
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: Responsive checks catch a squeezed header, and how to run them
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))

- **nexus**: The Runs frame bar fills a phone's line, and the Jobs tests stub the viewport
  ([#2120](https://github.com/jupyter-naas/abi/pull/2120),
  [`e988d37`](https://github.com/jupyter-naas/abi/commit/e988d3759d1563f29bc1fa11e09e3202a6d6c46b))


## v8.16.2 (2026-12-21)

### Bug Fixes

- **nexus**: Theme the floating chat launcher on feature pages (#2134)
  ([#2135](https://github.com/jupyter-naas/abi/pull/2135),
  [`6b5a8af`](https://github.com/jupyter-naas/abi/commit/6b5a8afe649dd0ca54e35a0f54cee06f759c5267))


## v8.16.1 (2026-12-21)

### Bug Fixes

- **nexus**: Keep dragged Home widgets inside the desk
  ([#2118](https://github.com/jupyter-naas/abi/pull/2118),
  [`4e5f104`](https://github.com/jupyter-naas/abi/commit/4e5f104f02f58ce5d764b3b5b6605a62edd1f836))

- **nexus**: Keep Home widgets off the cells under the corner buttons
  ([#2118](https://github.com/jupyter-naas/abi/pull/2118),
  [`4e5f104`](https://github.com/jupyter-naas/abi/commit/4e5f104f02f58ce5d764b3b5b6605a62edd1f836))

- **nexus**: Stretch the Home desk cells so the last column reaches the right edge
  ([#2118](https://github.com/jupyter-naas/abi/pull/2118),
  [`4e5f104`](https://github.com/jupyter-naas/abi/commit/4e5f104f02f58ce5d764b3b5b6605a62edd1f836))


## v8.16.0 (2026-12-20)

### Features

- **nexus**: Trace in-process IAM gateway calls
  ([#2127](https://github.com/jupyter-naas/abi/pull/2127),
  [`5206d38`](https://github.com/jupyter-naas/abi/commit/5206d3800e2148ecbcc47779b2a9e7d07a3d4050))

### Performance Improvements

- **iam**: Bound repeated matching and scope restriction in grantable
  ([#2127](https://github.com/jupyter-naas/abi/pull/2127),
  [`5206d38`](https://github.com/jupyter-naas/abi/commit/5206d3800e2148ecbcc47779b2a9e7d07a3d4050))


## v8.15.0 (2026-12-19)

### Bug Fixes

- **nexus**: /account/notifications redirects to Profile
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: /code/branches with no repository opens the Code home
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: A finger-sized hit area on every chat row menu
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: A graph instance's page keeps printing its IRI
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: Account and settings clear the notch and the home indicator
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: Account › Security no longer lists made-up sessions
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: Account › Security says how to delete an account without alarm
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: An ontology term's page prints its IRI again
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: Android's keyboard resizes the page under a bottom sheet
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: Cited pages keep opening in a new tab
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: Every Code page keeps the repository column and title
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: Feature not available names the section, not its path
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: Ids leave the people, group and policy pages for a Copy id button
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: Keep tree row actions shown on phones as well as without hover
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: Light is the default theme before a workspace is opened
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: Remove Account › Notifications, which saved nothing
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: Remove Account › Security; Profile says who deletes an account
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: Retired workspace pages redirect under /org too
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: The Account nav lists every account page
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: The groups list names each group's owner, not its id
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: The production image lets Next revalidate its pages
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

### Chores

- **nexus**: Delete dead account and sidebar files
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: Drop the dead /ide, /lab and /account/security references
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

### Documentation

- **nexus**: The bottom bar comment points to the registry for the tab order
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

### Features

- **nexus**: Chat on a phone (tables, preview sheet, touch targets, no link probing)
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: Mobile shell S1 - one nav registry, phone bottom bar, landscape, first paint,
  installable ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: Mobile-ready Nexus, Chat first (#2094)
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: Phone bottom bar reads Chat, Apps, Files, More
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: Responsive kit - breakpoints, 16px fields, touch targets, dialog sheets
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

### Refactoring

- **nexus**: CopyButton moves into the design kit
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: One phone media query, in lib/breakpoints
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: Retired workspace routes redirect from next.config
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: Simplify the Code redirect and the blocked section lookup
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: Simplify the phone chat changes
  ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))

- **nexus**: Simplify the S1 shell changes ([#2109](https://github.com/jupyter-naas/abi/pull/2109),
  [`15cbcfb`](https://github.com/jupyter-naas/abi/commit/15cbcfb738d19ba0e03170968684f6590eb33168))


## v8.14.0 (2026-12-19)

### Bug Fixes

- **nexus**: A namespace stays its owner's, whatever is shared, given or created
  ([#1945](https://github.com/jupyter-naas/abi/pull/1945),
  [`5923c6d`](https://github.com/jupyter-naas/abi/commit/5923c6df015f10395fb263b7a9a1429610589d18))

### Features

- **nexus**: Dataset namespaces by workspace slug, described by a module's registry
  ([#1945](https://github.com/jupyter-naas/abi/pull/1945),
  [`5923c6d`](https://github.com/jupyter-naas/abi/commit/5923c6df015f10395fb263b7a9a1429610589d18))

- **nexus**: Give datasets, vectors and maps to a workspace instead of opening them
  ([#1945](https://github.com/jupyter-naas/abi/pull/1945),
  [`5923c6d`](https://github.com/jupyter-naas/abi/commit/5923c6df015f10395fb263b7a9a1429610589d18))

- **nexus**: Give datasets, vectors and maps to a workspace instead of opening them (#1935)
  ([#1945](https://github.com/jupyter-naas/abi/pull/1945),
  [`5923c6d`](https://github.com/jupyter-naas/abi/commit/5923c6df015f10395fb263b7a9a1429610589d18))

### Refactoring

- **nexus**: One helper each for statement parts and dataset entries
  ([#1945](https://github.com/jupyter-naas/abi/pull/1945),
  [`5923c6d`](https://github.com/jupyter-naas/abi/commit/5923c6df015f10395fb263b7a9a1429610589d18))


## v8.13.1 (2026-12-19)

### Bug Fixes

- **orchestrations**: Pause and resume schedules at the platform
  ([#2111](https://github.com/jupyter-naas/abi/pull/2111),
  [`a5dc550`](https://github.com/jupyter-naas/abi/commit/a5dc5507432035660a6966ae6755024a88efa604))

### Testing

- **orchestrations**: Pause a schedule from a workspace request with IAM enforced
  ([#2111](https://github.com/jupyter-naas/abi/pull/2111),
  [`a5dc550`](https://github.com/jupyter-naas/abi/commit/a5dc5507432035660a6966ae6755024a88efa604))


## v8.13.0 (2026-12-19)

### Bug Fixes

- **nexus**: The Runs column title sits on the timeline's days line, above its rule
  ([#2108](https://github.com/jupyter-naas/abi/pull/2108),
  [`b9c16f0`](https://github.com/jupyter-naas/abi/commit/b9c16f044e83f23203205aadfd892db3319054db))

### Features

- **jobs**: A schedule that keeps failing pauses itself, and a probe resumes it
  ([#2110](https://github.com/jupyter-naas/abi/pull/2110),
  [`4b8f973`](https://github.com/jupyter-naas/abi/commit/4b8f973f582f86fb5fa1e5d09dfbc103b6df289a))


## v8.12.0 (2026-12-19)

### Bug Fixes

- **nexus**: A dragged Home widget stays where it is dropped; edit and remove buttons
  ([#2082](https://github.com/jupyter-naas/abi/pull/2082),
  [`559679c`](https://github.com/jupyter-naas/abi/commit/559679c6b164c48206b9fedb8a62354d0569e68f))

- **nexus**: Corner buttons sit in the corner, dark in light mode and light in dark mode
  ([#2082](https://github.com/jupyter-naas/abi/pull/2082),
  [`559679c`](https://github.com/jupyter-naas/abi/commit/559679c6b164c48206b9fedb8a62354d0569e68f))

- **nexus**: Home widgets on a phone: the clock fits a small card, edit and remove show in the edit
  mode ([#2082](https://github.com/jupyter-naas/abi/pull/2082),
  [`559679c`](https://github.com/jupyter-naas/abi/commit/559679c6b164c48206b9fedb8a62354d0569e68f))

- **nexus**: Home widgets read better on light wallpapers; touch screens show edit and remove
  ([#2082](https://github.com/jupyter-naas/abi/pull/2082),
  [`559679c`](https://github.com/jupyter-naas/abi/commit/559679c6b164c48206b9fedb8a62354d0569e68f))

- **nexus**: The chat button is white on the workspace pages, as the Home widgets on Home
  ([#2082](https://github.com/jupyter-naas/abi/pull/2082),
  [`559679c`](https://github.com/jupyter-naas/abi/commit/559679c6b164c48206b9fedb8a62354d0569e68f))

- **nexus**: The chat button sits above the pages' bottom toolbars
  ([#2082](https://github.com/jupyter-naas/abi/pull/2082),
  [`559679c`](https://github.com/jupyter-naas/abi/commit/559679c6b164c48206b9fedb8a62354d0569e68f))

- **nexus**: The Recent conversations widget loads the workspace's conversations
  ([#2082](https://github.com/jupyter-naas/abi/pull/2082),
  [`559679c`](https://github.com/jupyter-naas/abi/commit/559679c6b164c48206b9fedb8a62354d0569e68f))

### Features

- **nexus**: A floating chat button on workspace pages; Add widgets stays on Home
  ([#2082](https://github.com/jupyter-naas/abi/pull/2082),
  [`559679c`](https://github.com/jupyter-naas/abi/commit/559679c6b164c48206b9fedb8a62354d0569e68f))

- **nexus**: Drag Home widgets anywhere on the desk
  ([#2082](https://github.com/jupyter-naas/abi/pull/2082),
  [`559679c`](https://github.com/jupyter-naas/abi/commit/559679c6b164c48206b9fedb8a62354d0569e68f))

- **nexus**: Home widgets on the desk grid, and a floating chat button
  ([#2082](https://github.com/jupyter-naas/abi/pull/2082),
  [`559679c`](https://github.com/jupyter-naas/abi/commit/559679c6b164c48206b9fedb8a62354d0569e68f))

- **nexus**: Icons and widgets share the Home desk grid
  ([#2082](https://github.com/jupyter-naas/abi/pull/2082),
  [`559679c`](https://github.com/jupyter-naas/abi/commit/559679c6b164c48206b9fedb8a62354d0569e68f))

- **nexus**: Widgets on the workspace Home desk
  ([#2082](https://github.com/jupyter-naas/abi/pull/2082),
  [`559679c`](https://github.com/jupyter-naas/abi/commit/559679c6b164c48206b9fedb8a62354d0569e68f))


## v8.11.2 (2026-12-18)

### Bug Fixes

- **nexus**: A workspace opens on its Home, not on Chat (#2083)
  ([#2084](https://github.com/jupyter-naas/abi/pull/2084),
  [`d106002`](https://github.com/jupyter-naas/abi/commit/d106002e25fc1619cdf427c85e612554ac86ab81))


## v8.11.1 (2026-12-18)

### Bug Fixes

- **nexus**: An empty workspace accent falls back to the workspace primary
  ([#2077](https://github.com/jupyter-naas/abi/pull/2077),
  [`ab888a9`](https://github.com/jupyter-naas/abi/commit/ab888a94b3f369db75d5297e62baee432a082c84))


## v8.11.0 (2026-12-18)

### Bug Fixes

- **graph-tools**: Get_graph_stats names classes as the graph's page does
  ([#1409](https://github.com/jupyter-naas/abi/pull/1409),
  [`cdd1102`](https://github.com/jupyter-naas/abi/commit/cdd1102ccec0091d24266c6e118e3e507e733cc5))

- **graph-tools**: Get_graph_stats reports the counts the graph's page shows
  ([#1409](https://github.com/jupyter-naas/abi/pull/1409),
  [`cdd1102`](https://github.com/jupyter-naas/abi/commit/cdd1102ccec0091d24266c6e118e3e507e733cc5))

- **graph-tools**: Load the graph scope for the caller, not their role
  ([#1409](https://github.com/jupyter-naas/abi/pull/1409),
  [`cdd1102`](https://github.com/jupyter-naas/abi/commit/cdd1102ccec0091d24266c6e118e3e507e733cc5))

- **graph-tools**: Read graphs through the caller's workspace scope
  ([#1409](https://github.com/jupyter-naas/abi/pull/1409),
  [`cdd1102`](https://github.com/jupyter-naas/abi/commit/cdd1102ccec0091d24266c6e118e3e507e733cc5))

- **graph-tools**: Read the triple store, never the read model, from a tool's loop
  ([#1409](https://github.com/jupyter-naas/abi/pull/1409),
  [`cdd1102`](https://github.com/jupyter-naas/abi/commit/cdd1102ccec0091d24266c6e118e3e507e733cc5))

- **nexus**: The old Network URL opens the explorer; a column closed under the chat pane stays
  closed ([#1409](https://github.com/jupyter-naas/abi/pull/1409),
  [`cdd1102`](https://github.com/jupyter-naas/abi/commit/cdd1102ccec0091d24266c6e118e3e507e733cc5))

### Features

- **nexus**: Files' Recents offer "See less", back to the first three
  ([#1409](https://github.com/jupyter-naas/abi/pull/1409),
  [`cdd1102`](https://github.com/jupyter-naas/abi/commit/cdd1102ccec0091d24266c6e118e3e507e733cc5))

- **nexus**: Remove the Network page; the Knowledge Graph agent knows the explorer
  ([#1409](https://github.com/jupyter-naas/abi/pull/1409),
  [`cdd1102`](https://github.com/jupyter-naas/abi/commit/cdd1102ccec0091d24266c6e118e3e507e733cc5))

- **nexus**: The chat pane frees the screen: opening it closes the left panel
  ([#1409](https://github.com/jupyter-naas/abi/pull/1409),
  [`cdd1102`](https://github.com/jupyter-naas/abi/commit/cdd1102ccec0091d24266c6e118e3e507e733cc5))


## v8.10.0 (2026-12-18)

### Bug Fixes

- **nexus**: One loading state between features, and the URL's workspace first
  ([#2072](https://github.com/jupyter-naas/abi/pull/2072),
  [`1be8843`](https://github.com/jupyter-naas/abi/commit/1be8843db613e44c4d0f33e84621a83329bb37df))

- **nexus**: The workspace accent falls back to the platform's primary
  ([#2072](https://github.com/jupyter-naas/abi/pull/2072),
  [`1be8843`](https://github.com/jupyter-naas/abi/commit/1be8843db613e44c4d0f33e84621a83329bb37df))

### Features

- **nexus**: A direct URL shows the shell before the workspaces are read
  ([#2072](https://github.com/jupyter-naas/abi/pull/2072),
  [`1be8843`](https://github.com/jupyter-naas/abi/commit/1be8843db613e44c4d0f33e84621a83329bb37df))

- **nexus**: A rail click shows the new feature loading at once
  ([#2072](https://github.com/jupyter-naas/abi/pull/2072),
  [`1be8843`](https://github.com/jupyter-naas/abi/commit/1be8843db613e44c4d0f33e84621a83329bb37df))


## v8.9.3 (2026-12-18)

### Bug Fixes

- **nexus**: Settings content no longer moves under the pointer
  ([#2071](https://github.com/jupyter-naas/abi/pull/2071),
  [`7c98b0a`](https://github.com/jupyter-naas/abi/commit/7c98b0a035a9028446739acadd7e26d341fbfa49))

- **nexus**: The batch bar sits above the unsaved one; pages scroll clear of a floating bar
  ([#2071](https://github.com/jupyter-naas/abi/pull/2071),
  [`7c98b0a`](https://github.com/jupyter-naas/abi/commit/7c98b0a035a9028446739acadd7e26d341fbfa49))


## v8.9.2 (2026-12-18)

### Bug Fixes

- **nexus**: A data read the API never answers ends in an error after 30 s
  ([#2070](https://github.com/jupyter-naas/abi/pull/2070),
  [`7281887`](https://github.com/jupyter-naas/abi/commit/7281887a317e01b294faf6b682076249c6875342))

- **nexus**: Bound the Office PDF preview as a long read; no listener piled on a polling signal
  ([#2070](https://github.com/jupyter-naas/abi/pull/2070),
  [`7281887`](https://github.com/jupyter-naas/abi/commit/7281887a317e01b294faf6b682076249c6875342))

- **nexus**: Lists say loading, empty or failed, and counts wait for the final number
  ([#2069](https://github.com/jupyter-naas/abi/pull/2069),
  [`1cfeae8`](https://github.com/jupyter-naas/abi/commit/1cfeae8297c9a0141dcbb2503b15040f69c48f6d))

- **nexus**: No empty Agents on a return to a workspace; failed reads again keep the rows
  ([#2069](https://github.com/jupyter-naas/abi/pull/2069),
  [`1cfeae8`](https://github.com/jupyter-naas/abi/commit/1cfeae8297c9a0141dcbb2503b15040f69c48f6d))

- **nexus**: Organization › Workspaces prefetches a workspace on intent only
  ([#2068](https://github.com/jupyter-naas/abi/pull/2068),
  [`abfc385`](https://github.com/jupyter-naas/abi/commit/abfc385e5c8793d89353cf52b8f01d5b50cc6c3d))

### Documentation

- **nexus**: Organization › Workspaces prefetches on intent, as the Settings column
  ([#2068](https://github.com/jupyter-naas/abi/pull/2068),
  [`abfc385`](https://github.com/jupyter-naas/abi/commit/abfc385e5c8793d89353cf52b8f01d5b50cc6c3d))


## v8.9.1 (2026-12-18)

### Bug Fixes

- **nexus**: A slug URL on mobile no longer lands on the first workspace
  ([#2062](https://github.com/jupyter-naas/abi/pull/2062),
  [`4ad2945`](https://github.com/jupyter-naas/abi/commit/4ad29457b35154264814f2a8cc622110a9de70a8))

### Chores

- **deps**: Bump @types/node and the npm minor and patch group in Nexus
  ([#2045](https://github.com/jupyter-naas/abi/pull/2045),
  [`7b7219d`](https://github.com/jupyter-naas/abi/commit/7b7219dca5b7df1152c2978f21723e32ac32907c))

- **deps**: Bump five GitHub Actions, pinned by commit
  ([#2045](https://github.com/jupyter-naas/abi/pull/2045),
  [`7b7219d`](https://github.com/jupyter-naas/abi/commit/7b7219dca5b7df1152c2978f21723e32ac32907c))

- **deps**: Bump structlog to 26.1.0 and redis to 8.1.0 in the Nexus API
  ([#2045](https://github.com/jupyter-naas/abi/pull/2045),
  [`7b7219d`](https://github.com/jupyter-naas/abi/commit/7b7219dca5b7df1152c2978f21723e32ac32907c))

- **deps**: Bump the ABI, IdP and Nexus base images
  ([#2045](https://github.com/jupyter-naas/abi/pull/2045),
  [`7b7219d`](https://github.com/jupyter-naas/abi/commit/7b7219dca5b7df1152c2978f21723e32ac32907c))

- **deps**: Lock the workspace packages at their released versions
  ([#2045](https://github.com/jupyter-naas/abi/pull/2045),
  [`7b7219d`](https://github.com/jupyter-naas/abi/commit/7b7219dca5b7df1152c2978f21723e32ac32907c))

- **deps-dev**: Bump mypy to 2.4.1 and pyrefly to 1.5.3
  ([#2045](https://github.com/jupyter-naas/abi/pull/2045),
  [`7b7219d`](https://github.com/jupyter-naas/abi/commit/7b7219dca5b7df1152c2978f21723e32ac32907c))


## v8.9.0 (2026-12-18)

### Features

- **nexus**: Ontology overview drops Individuals and shows its figures on one row
  ([#2059](https://github.com/jupyter-naas/abi/pull/2059),
  [`4710472`](https://github.com/jupyter-naas/abi/commit/4710472c0ede51153f19056681343cb0dd1ce834))


## v8.8.0 (2026-12-18)

### Bug Fixes

- **nexus**: Every ontology keeps the created ontologies, and switching it off names no file
  ([#2017](https://github.com/jupyter-naas/abi/pull/2017),
  [`665b539`](https://github.com/jupyter-naas/abi/commit/665b53953abc299c5fa0a444e6eec72f6eb8a052))

### Features

- **nexus**: Offer every ontology file to a workspace as one ref
  ([#2017](https://github.com/jupyter-naas/abi/pull/2017),
  [`665b539`](https://github.com/jupyter-naas/abi/commit/665b53953abc299c5fa0a444e6eec72f6eb8a052))

- **nexus**: Offer every ontology file to a workspace as one ref (#2016)
  ([#2017](https://github.com/jupyter-naas/abi/pull/2017),
  [`665b539`](https://github.com/jupyter-naas/abi/commit/665b53953abc299c5fa0a444e6eec72f6eb8a052))


## v8.7.0 (2026-12-17)

### Features

- **nexus**: An External viewer level and workspace portals for client agents
  ([#2050](https://github.com/jupyter-naas/abi/pull/2050),
  [`982d777`](https://github.com/jupyter-naas/abi/commit/982d7777d9f3192558be8760dbdfabbdb85c8ae1))


## v8.6.0 (2026-12-17)

### Features

- **nexus**: A third-party app signs a person in through the IdP and calls /api/v1 as them
  ([#2051](https://github.com/jupyter-naas/abi/pull/2051),
  [`d669e6e`](https://github.com/jupyter-naas/abi/commit/d669e6e9093f92d0c8714bfeb7b2b64694f64061))


## v8.5.2 (2026-12-17)

### Bug Fixes

- **nexus**: Never take out whole a wildcard its organization denies in part
  ([#2056](https://github.com/jupyter-naas/abi/pull/2056),
  [`be51126`](https://github.com/jupyter-naas/abi/commit/be51126d4f98630f236a612f51c48719fc486cfd))


## v8.5.1 (2026-12-17)

### Bug Fixes

- **nexus**: A new workspace offers nothing its organization refuses, and a refused feature can be
  taken back ([#2054](https://github.com/jupyter-naas/abi/pull/2054),
  [`67573ba`](https://github.com/jupyter-naas/abi/commit/67573ba202adfdaae479a960331ecc457e8cb599))


## v8.5.0 (2026-12-17)

### Bug Fixes

- **nexus**: A class reaches its BFO bucket through equivalent classes too
  ([`67bc0d0`](https://github.com/jupyter-naas/abi/commit/67bc0d04a3447d9276c0af271e50529dad80c43e))

- **nexus**: A graph card shows its logo alone, at the tile's size, without the tile behind it
  ([`ad2474c`](https://github.com/jupyter-naas/abi/commit/ad2474cc2a09a20e20674b62913f64a7d9099603))

- **nexus**: A graph's logo path is checked when it is set, then shown to every reader of the graph
  ([`a2c8d64`](https://github.com/jupyter-naas/abi/commit/a2c8d642cdd3fbc1837561d01d88e609b77b14ee))

- **nexus**: A logo's values preview their image; Unsaved changes takes the context's primary color
  ([`3434dc9`](https://github.com/jupyter-naas/abi/commit/3434dc97ed9f9b01517d7f3f1a5c815374d34458))

- **nexus**: A logo_path is served only when its reader may read the file; graph reads by POST
  answer in a view
  ([`0f167b4`](https://github.com/jupyter-naas/abi/commit/0f167b48623e28753fdf11840dcdae28d9a94dac))

- **nexus**: A picker's Selected group follows the picks
  ([`609c309`](https://github.com/jupyter-naas/abi/commit/609c309eba374a30434a419b4a9d8014541de45b))

- **nexus**: Align the other graphs with the ontology network
  ([`395f955`](https://github.com/jupyter-naas/abi/commit/395f955964fd96234aa49dd42a7d976ad84459e9))

- **nexus**: An instance's Explore view starts with its filters closed
  ([`9821c31`](https://github.com/jupyter-naas/abi/commit/9821c318ab10f617bfb025c30e77cef64804327c))

- **nexus**: An instance's Explore view zooms with Ctrl + wheel only; the wheel scrolls its page
  ([`d5434f7`](https://github.com/jupyter-naas/abi/commit/d5434f70097fea2203abe243fb86877fccec0a5d))

- **nexus**: An instance's fields each take a whole row: label, Type, Graph, then its properties by
  name
  ([`da9427a`](https://github.com/jupyter-naas/abi/commit/da9427a59bdea14a4adeee793347d230a77ab57e))

- **nexus**: An instance's logo fields (logo, logo_path) each take a whole row
  ([`8293bd0`](https://github.com/jupyter-naas/abi/commit/8293bd003fd6b497d54d6c4af221e85a2245a075))

- **nexus**: An instance's long values can be made taller by their corner, beside scrolling them
  ([`c471696`](https://github.com/jupyter-naas/abi/commit/c4716968742ca23a770beeb2186d8006ce84e888))

- **nexus**: An instance's page cuts a long label in its title; the whole label stays in its tooltip
  ([`53aa76e`](https://github.com/jupyter-naas/abi/commit/53aa76e3beffefbe47877a9937b15410b3cc5d09))

- **nexus**: An instance's page says Read only when its workspace does not write its graph
  ([`7a4392e`](https://github.com/jupyter-naas/abi/commit/7a4392e4abc755e4da824fb51f7a201f35faf7c6))

- **nexus**: Call the ontology tab Terms and keep Zone on the graph
  ([`c68c347`](https://github.com/jupyter-naas/abi/commit/c68c347afa3d0a74ce4ea02ea6a29d7bacb3055e))

- **nexus**: Count each named individual once
  ([`c1f68f6`](https://github.com/jupyter-naas/abi/commit/c1f68f668a5e3a88ba69cb78d860f6e7e66de795))

- **nexus**: Every read-only long value (ontology terms, ontology and graph details, instances) can
  be made taller by its corner
  ([`c7300bf`](https://github.com/jupyter-naas/abi/commit/c7300bf9f00189c1d393911e9a0fbf327a233f4b))

- **nexus**: Explain the knowledge graph figures and drop Board
  ([`5574c70`](https://github.com/jupyter-naas/abi/commit/5574c709af4b1ee3377dd62b5939f2e6f7634136))

- **nexus**: Keep graph read model writes within their columns
  ([`b969d3c`](https://github.com/jupyter-naas/abi/commit/b969d3cd51d283f4cf955e83f3e958d11439f7f3))

- **nexus**: Keep ontology labels on their lines and shift the graph for the side panel
  ([`6c3231d`](https://github.com/jupyter-naas/abi/commit/6c3231d102abe637e05fbe0b9dcff6c5d83b50d5))

- **nexus**: Keep ontology navigation stable and share the file list
  ([`3eb244f`](https://github.com/jupyter-naas/abi/commit/3eb244f81a8baf33afbfeeda08b3fb8b4a07c62a))

- **nexus**: Open ontology zones by default and tuck the overview arrow
  ([`c624537`](https://github.com/jupyter-naas/abi/commit/c62453785d1009fc807100b9396574b90d066a11))

- **nexus**: Paint Ontology gallery icons in the workspace colour
  ([`830c2c8`](https://github.com/jupyter-naas/abi/commit/830c2c8f04f0c694113349971a29e04f5eb7d585))

- **nexus**: Pin ontology tabs under All Ontologies and flatten A–Z
  ([`6c8e7cf`](https://github.com/jupyter-naas/abi/commit/6c8e7cf2ae668da7e8ed70df8580c8c701a0a2c9))

- **nexus**: Put the disabled Save on the term page
  ([`65a8f65`](https://github.com/jupyter-naas/abi/commit/65a8f65616826a9fde98a29e6db8c68133721e4c))

- **nexus**: Recents start afresh per workspace and show errors
  ([`3b93955`](https://github.com/jupyter-naas/abi/commit/3b9395592273cc392b2e97a03bf296c52d7e27e6))

- **nexus**: Saving an instance keeps its page on screen, Save changes after Remove
  ([`217a9c0`](https://github.com/jupyter-naas/abi/commit/217a9c07b2ae03b808f7603598a377c243bd642d))

- **nexus**: Several graphs filtered by a class list every individual of it; a changed ontology is
  counted again
  ([`aa0df06`](https://github.com/jupyter-naas/abi/commit/aa0df06e8ed3566ab9ca1b7878d81d15e31ec984))

- **nexus**: Show a term Network only for classes and object properties
  ([`697cc26`](https://github.com/jupyter-naas/abi/commit/697cc26017e7fe93aec302e1db18a19a4a3499b8))

- **nexus**: The explorer sidebar lists an instance once, with the number of graphs it is in
  ([`c33266f`](https://github.com/jupyter-naas/abi/commit/c33266f181830bd2fe5833ecce640aade40a4b25))

### Code Style

- **nexus**: The Graphs mode line takes the full width; the canvas box gets its top border
  ([`010e1d1`](https://github.com/jupyter-naas/abi/commit/010e1d1dad0472bb3958da18b06bb3344d9ec534))

### Features

- **nexus**: /api/graph/admin/snapshots to list, take and restore snapshots
  ([#1738](https://github.com/jupyter-naas/abi/pull/1738),
  [`2298d04`](https://github.com/jupyter-naas/abi/commit/2298d04a1e66386e254ffbc422052239f409a81e))

- **nexus**: A class's instances alone, search above the table, Export in the page header
  ([#1799](https://github.com/jupyter-naas/abi/pull/1799),
  [`1a655cb`](https://github.com/jupyter-naas/abi/commit/1a655cb8019fad2c4b5a58b5656a7c93d1de1c3c))

- **nexus**: A composition bar opens its individuals in a dialog
  ([`6021417`](https://github.com/jupyter-naas/abi/commit/602141720915b9ef42583171696c1be4eb6f0ecc))

- **nexus**: A graph has a logo, as an instance has: uploaded, a URL or a storage path
  ([`8bf6cf4`](https://github.com/jupyter-naas/abi/commit/8bf6cf40f9316d9d81c76356c3d8b439cf99054a))

- **nexus**: A graph shared with its organization, and who a new resource may be given to
  ([#1716](https://github.com/jupyter-naas/abi/pull/1716),
  [`5dab80f`](https://github.com/jupyter-naas/abi/commit/5dab80fe04bcac677a86ac1c26f897e166faf4ca))

- **nexus**: A graph's composition and an individual's neighbours
  ([`d84fd24`](https://github.com/jupyter-naas/abi/commit/d84fd24dabcbdc3519dce25f400b0172d6337c44))

- **nexus**: A graph's figures as badges beside its name, no KPI cards
  ([`fcdbf40`](https://github.com/jupyter-naas/abi/commit/fcdbf4080fea8cb9cb2ea21fd5c2fe91d91c3ec9))

- **nexus**: A graph's record says when it was made and last changed
  ([#1716](https://github.com/jupyter-naas/abi/pull/1716),
  [`e7fea22`](https://github.com/jupyter-naas/abi/commit/e7fea22f518510c710e01964378f59314d511702))

- **nexus**: A new graph is <namespace>graph/<slug>, given at creation
  ([#1716](https://github.com/jupyter-naas/abi/pull/1716),
  [`c79b795`](https://github.com/jupyter-naas/abi/commit/c79b795bc0bb21674cfad387b5261ed06e7d4e51))

- **nexus**: A selection in Explore shows only its neighbours; Clusters opens on classes
  ([`273c040`](https://github.com/jupyter-naas/abi/commit/273c04032f453c0175309fbf78a8d2ee23c5cc5f))

- **nexus**: A workspace may write every graph of its organization (write_all)
  ([`cc871d9`](https://github.com/jupyter-naas/abi/commit/cc871d95c1a1535094ffc05e1fbaa9f436f40bdd))

- **nexus**: A-Z previews the individuals; a BFO category opens with its neighbours
  ([`80093a7`](https://github.com/jupyter-naas/abi/commit/80093a75e24acbd43e97c8ddb551ac9d360d7f66))

- **nexus**: Align Knowledge graph and Ontology overviews with the platform
  ([`ee19f6f`](https://github.com/jupyter-naas/abi/commit/ee19f6f86069eac3343c1d0c100f00456faf56ff))

- **nexus**: An individual of a composition bar opens Explore centred on it
  ([`5d34ee2`](https://github.com/jupyter-naas/abi/commit/5d34ee2cd9c96ac83a5e29030c476ac722693791))

- **nexus**: An instance's fields name their property, open its definition, and pick a Type with its
  description
  ([`7712927`](https://github.com/jupyter-naas/abi/commit/7712927e7c6b991106346c6eab72cc53c3e4b6b2))

- **nexus**: An instance's logo_path shows its image from the storage
  ([`409ab0d`](https://github.com/jupyter-naas/abi/commit/409ab0d08bfe06b521d03c3188ba80d0a766f247))

- **nexus**: An instance's page edits it: Type, its values, its logo, Save changes and Remove
  instance
  ([`8e911b3`](https://github.com/jupyter-naas/abi/commit/8e911b3f1a7811aff27360709bcee7a6b7b0ad28))

- **nexus**: An instance's page keeps Graph, label, Type and altLabel on top, lists its Data
  Properties apart, and explores its graph from it
  ([`94670c6`](https://github.com/jupyter-naas/abi/commit/94670c60b463e0f7f8f05bab550a92965e288328))

- **nexus**: An instance's relationships are edited and removed on its page; its header stays in
  view
  ([`bf7a75c`](https://github.com/jupyter-naas/abi/commit/bf7a75c94334ff1589c1b39b0532c9fcb24816d0))

- **nexus**: An instance's relationships list outgoing then incoming links by property
  ([`37cda00`](https://github.com/jupyter-naas/abi/commit/37cda005a19cfa7e6d16c1481eea146014230adc))

- **nexus**: An ontology's BFO bucket detail searches its classes and lists 100 at a time
  ([`5bca7fb`](https://github.com/jupyter-naas/abi/commit/5bca7fb1c23eac4949a3bdf3f91f1f16a50777eb))

- **nexus**: An ontology's heading sits above its tabs; Details drops its header
  ([`2aadcba`](https://github.com/jupyter-naas/abi/commit/2aadcbae263407f236d528a51a54194f5bd0c425))

- **nexus**: Clear Explore's instances; each Graphs mode explains itself on hover
  ([`ca9bc2c`](https://github.com/jupyter-naas/abi/commit/ca9bc2c86c57cbd8891dc4cce71f9a27e2f356e6))

- **nexus**: Clusters filters by BFO category and class; the layout at the bottom
  ([`69858c0`](https://github.com/jupyter-naas/abi/commit/69858c0c948646b6c32684079b38b61de964b491))

- **nexus**: Clusters shows instances too; loose individuals in a grid, not a ring
  ([`49c389f`](https://github.com/jupyter-naas/abi/commit/49c389fc614defa379764a53a5639758d84c685c))

- **nexus**: Clusters' BFO layout reads "BFO 7B"
  ([`29c1da3`](https://github.com/jupyter-naas/abi/commit/29c1da3ac017160f87c3edd7ac51a1b0aa426fb1))

- **nexus**: Clusters' layout and links threshold in a filters panel; discs over their links
  ([`3f89afe`](https://github.com/jupyter-naas/abi/commit/3f89afe7bdb79de63d08d0fb6e4ca210610ba18f))

- **nexus**: Create an ontology as a named graph, given at creation, saved as Turtle
  ([#1718](https://github.com/jupyter-naas/abi/pull/1718),
  [`929ffa7`](https://github.com/jupyter-naas/abi/commit/929ffa70f77a7fbaf4a4e85c4052a8887b752974))

- **nexus**: Each Graphs mode says what it is for; Explore opens with its filters
  ([`5224921`](https://github.com/jupyter-naas/abi/commit/5224921c7a4a284fdfc89d0d085d56ae6226a32a))

- **nexus**: Explore a knowledge graph in four modes, see it as a universe
  ([`eaa16c1`](https://github.com/jupyter-naas/abi/commit/eaa16c1cd6d897d922cb21fef9031abe1b984221))

- **nexus**: Explore filters by class; Select all | Deselect all on categories and classes
  ([`b556721`](https://github.com/jupyter-naas/abi/commit/b55672109963fd3b1c83929e87986271c0b18f37))

- **nexus**: Explore frames a selected individual with its neighbours; a lighter inspector
  ([`9a0d6ad`](https://github.com/jupyter-naas/abi/commit/9a0d6ad6e172a9b642e7c38526295265202567ed))

- **nexus**: Explore starts in Force; Select all | Deselect all under the titles; Relationships
  ([`6ede615`](https://github.com/jupyter-naas/abi/commit/6ede61571792f5da82813994f8ffbb704293c344))

- **nexus**: Explore's filters keep the picked individuals in view; layouts at the bottom
  ([`2ac397b`](https://github.com/jupyter-naas/abi/commit/2ac397b8c4062acb72dc6ec253b01c9aa8295de6))

- **nexus**: Explore's layouts sit in its filters; BFO buckets named as in Composition
  ([`ba4c206`](https://github.com/jupyter-naas/abi/commit/ba4c2062750d8dde524ed5f47014e052d19977fd))

- **nexus**: GET /api/tenant answers the domain and the ontology namespace
  ([#1715](https://github.com/jupyter-naas/abi/pull/1715),
  [`dc7ea43`](https://github.com/jupyter-naas/abi/commit/dc7ea43cc713d799dc87cd100d7ee8258858eb16))

- **nexus**: Give a term its own page and polish the ontology overview
  ([`472f147`](https://github.com/jupyter-naas/abi/commit/472f1473c4a0eb4816b4fda2cc25366c75f79c44))

- **nexus**: Give the ontology a Network view and a Terms list
  ([`b9a3fa2`](https://github.com/jupyter-naas/abi/commit/b9a3fa276c34867130a073a48a29c21e038c2364))

- **nexus**: Graph descriptions on the gallery cards; universe hovers on top
  ([`505a921`](https://github.com/jupyter-naas/abi/commit/505a921c5aba0f2b42f898474ce6b17b07e52056))

- **nexus**: Graph overview beside its composition, Graphs tab as a database bar
  ([`b46229c`](https://github.com/jupyter-naas/abi/commit/b46229c37d3275fba6478e7c15a47df984710071))

- **nexus**: Graph overview names owner workspace, access and last change; platform Explorer routes
  ([#1717](https://github.com/jupyter-naas/abi/pull/1717),
  [`4720db4`](https://github.com/jupyter-naas/abi/commit/4720db4cb86fad1ea3cfbcee62a70a334829f22e))

- **nexus**: Graph read model for the Knowledge graph and Ontology pages
  ([#1737](https://github.com/jupyter-naas/abi/pull/1737),
  [`7c272c9`](https://github.com/jupyter-naas/abi/commit/7c272c92f3b7c7fa644b3dfd93d2f739ef4229df))

- **nexus**: Knowledge graph hides the technical graphs; the universe names every class it can;
  graph search shows IRIs
  ([`a272fa0`](https://github.com/jupyter-naas/abi/commit/a272fa04619b1195f087e7a8b05de1c285f4aa57))

- **nexus**: Knowledge graph instances as the Datasets settings table
  ([`bf9c6f4`](https://github.com/jupyter-naas/abi/commit/bf9c6f46f9a1535f29c4e460c655806091c76960))

- **nexus**: Knowledge graph page as a database, graph detail with KPIs and tabs
  ([#1717](https://github.com/jupyter-naas/abi/pull/1717),
  [`c3a6022`](https://github.com/jupyter-naas/abi/commit/c3a6022496e903018478ad43e29dc79d68fe08e2))

- **nexus**: Knowledge universe in flat colours, with spheres and links that show at 300 classes
  ([`98a367c`](https://github.com/jupyter-naas/abi/commit/98a367c022d56079889db51da0ae1c0296d145eb))

- **nexus**: New ontology form, New Class for created ontologies, Save to drive
  ([#1718](https://github.com/jupyter-naas/abi/pull/1718),
  [`1217e67`](https://github.com/jupyter-naas/abi/commit/1217e670739e992e9c131c03dc8d7d47db633886))

- **nexus**: Offer the ontology network as a Types view
  ([`b5c90b6`](https://github.com/jupyter-naas/abi/commit/b5c90b64b8e0ef9d745c1671139d79df3e3a5a85))

- **nexus**: Offers name created ontologies, for a workspace or its organization
  ([#1718](https://github.com/jupyter-naas/abi/pull/1718),
  [`0c106ce`](https://github.com/jupyter-naas/abi/commit/0c106ce2c5ee1b45d6ab5e7aa29f4d0d2402909d))

- **nexus**: One helper builds the ontology namespace, graph and ontology IRIs
  ([#1715](https://github.com/jupyter-naas/abi/pull/1715),
  [`21207e2`](https://github.com/jupyter-naas/abi/commit/21207e2708d5a4326a0a6fedce7700ac1a5d261a))

- **nexus**: One Knowledge graph page per graph, instances only
  ([`a49253e`](https://github.com/jupyter-naas/abi/commit/a49253e51cf767bb2e64d67207b83140165fd74f))

- **nexus**: Ontology dashboard tabs, gallery filters, and term detail layout
  ([`efc288a`](https://github.com/jupyter-naas/abi/commit/efc288ae012256550c874388c82745c3b8cf2403))

- **nexus**: Ontology page and ontology detail, Datasets-style
  ([#1719](https://github.com/jupyter-naas/abi/pull/1719),
  [`87f50f7`](https://github.com/jupyter-naas/abi/commit/87f50f7fd4e986162a26ed0ebf786fb2e067d109))

- **nexus**: Ontology page model: ontologies and terms by type as databases, detail KPIs and tabs
  ([#1719](https://github.com/jupyter-naas/abi/pull/1719),
  [`117998d`](https://github.com/jupyter-naas/abi/commit/117998d28c137b6ab36dc604d7362c37ce51213e))

- **nexus**: Open a knowledge graph in tabs, like an ontology
  ([`1b68007`](https://github.com/jupyter-naas/abi/commit/1b680076333ecf8072db74498aaeabce40dccc17))

- **nexus**: Pick several individuals into Explore; readable small canvases; Paths and Timeline due
  Jan 2027
  ([`1f956f8`](https://github.com/jupyter-naas/abi/commit/1f956f87d984d56a3891ccc97c658cbe6526b35c))

- **nexus**: Platform Settings > General shows the domain and the ontology namespace
  ([#1715](https://github.com/jupyter-naas/abi/pull/1715),
  [`f0c5a63`](https://github.com/jupyter-naas/abi/commit/f0c5a633a846295dc5a645277d1cb1f904d7e86c))

- **nexus**: Platform Settings › Knowledge graph renders the shared page
  ([#1717](https://github.com/jupyter-naas/abi/pull/1717),
  [`858fe21`](https://github.com/jupyter-naas/abi/commit/858fe21d58cb71e98ea724a761ca0e759cb9352a))

- **nexus**: Put a class detail beside the network and on the term page
  ([`b0db8c4`](https://github.com/jupyter-naas/abi/commit/b0db8c41e397ae8b5bf0baab5ea590c72dd90c55))

- **nexus**: Recents from the object storage's log, 20 at most
  ([`71bbdb4`](https://github.com/jupyter-naas/abi/commit/71bbdb42f750a001e156b737c06f639e39de9812))

- **nexus**: Recents under Starred in the Files sidebar
  ([`cdd8a2a`](https://github.com/jupyter-naas/abi/commit/cdd8a2a20cb816c3d2b273a49a6d004a87bc5e17))

- **nexus**: Route ontology restrictions apart and tint the zones
  ([`6c7854f`](https://github.com/jupyter-naas/abi/commit/6c7854fa732f71e3de3acabcc735ed29894587e3))

- **nexus**: Settings table pager over server pages (ServerTablePager)
  ([`db005bf`](https://github.com/jupyter-naas/abi/commit/db005bfe36a77882712c2c5941a1b5a1e37b0dbd))

- **nexus**: Several graphs list as a database with Knowledge and Instances tabs; the ontology
  dictionary is cached
  ([`2e76827`](https://github.com/jupyter-naas/abi/commit/2e768279214560efc9759f5995d8e75fa44c74a2))

- **nexus**: Several graphs' individuals page in one read; Knowledge names its graphs; workspace
  graphs show their id
  ([`64c3586`](https://github.com/jupyter-naas/abi/commit/64c358656700e08b1c6bc0bc229136accb25694e))

- **nexus**: Sidebar A-Z flush left with the selection's count and Clear all filters; one-line graph
  facts
  ([`1c3e80e`](https://github.com/jupyter-naas/abi/commit/1c3e80ed737594d18a0005975c39c8b21d9f9ad3))

- **nexus**: Sidebar pickers show their picks on top, three then See more; no technical graph in the
  graph picker
  ([`ce82d69`](https://github.com/jupyter-naas/abi/commit/ce82d697d28f964cd2193905677fbb6d7d292ca1))

- **nexus**: Snapshots in Platform Settings > Knowledge graph
  ([#1738](https://github.com/jupyter-naas/abi/pull/1738),
  [`92c354f`](https://github.com/jupyter-naas/abi/commit/92c354f8e6d379506e4da74a781220d0285ecc8c))

- **nexus**: The create-graph form gives the graph to other workspaces and the organization
  ([#1716](https://github.com/jupyter-naas/abi/pull/1716),
  [`685d4d2`](https://github.com/jupyter-naas/abi/commit/685d4d2acb66437a7cbd522fbb1a7576122e8a53))

- **nexus**: The graph's views join Individuals; no Graphs tab; Export as a table icon
  ([`8863811`](https://github.com/jupyter-naas/abi/commit/8863811b0da145dcc52faa36c56a2034be6c9a99))

- **nexus**: The graphs' gallery and table show each graph's logo
  ([`1b6ee9d`](https://github.com/jupyter-naas/abi/commit/1b6ee9da376f36cec949af3e494bc4ccbdb16e08))

- **nexus**: The inspector's graph as a section, like Properties
  ([`08a938d`](https://github.com/jupyter-naas/abi/commit/08a938dbe7285e8d5b063fd1cb3c450ef0e7f295))

- **nexus**: The inspector's graph shows its label and uri as Properties do
  ([`701b73d`](https://github.com/jupyter-naas/abi/commit/701b73dd3c5d82d42e42d60e13ac66dd85687727))

- **nexus**: The Instances tab lists every graph's instances as the Graphs table; chart titles go
  ([`d4cee07`](https://github.com/jupyter-naas/abi/commit/d4cee072f128e30b1b686dee119c608f5fd81fb6))

- **nexus**: The Knowledge graph says individuals, not instances
  ([`79a09fb`](https://github.com/jupyter-naas/abi/commit/79a09fb5d0a90a9471fbea02c5bf841946530e55))

- **nexus**: The Knowledge graph says instances; a graph's heading sits above its tabs
  ([`4668240`](https://github.com/jupyter-naas/abi/commit/4668240e3b8739e65fd077d60337e51ebab34d55))

- **nexus**: The Knowledge tab drops its chart titles; GDC reads as Information
  ([`9807873`](https://github.com/jupyter-naas/abi/commit/98078730e87e6229fdb11e924d0e4b3e5f041ee1))

- **nexus**: The Knowledge tab drops its top padding
  ([`8ac567c`](https://github.com/jupyter-naas/abi/commit/8ac567ce00357b1eb6d269e9a113238e717a1b83))

- **nexus**: The Knowledge tab keeps only its graphs' names
  ([`4c34589`](https://github.com/jupyter-naas/abi/commit/4c345899dfbc4435251a2ba72a9f663dda6b6392))

- **nexus**: The knowledge universe shows the classes alone, centred
  ([`746b075`](https://github.com/jupyter-naas/abi/commit/746b075fef566296d22a204f076e80ec105a67ce))

- **nexus**: The ontologies' figures split the properties by kind and count restrictions; cards show
  classes and properties
  ([`4524b61`](https://github.com/jupyter-naas/abi/commit/4524b6120fa7e57f5ec20988191e470be855f130))

- **nexus**: The Ontology overview's Individuals KPI reads OWL:NamedIndividuals
  ([`95346ce`](https://github.com/jupyter-naas/abi/commit/95346ce8d7162ff87e35f3fc8ae1021652ec29fb))

- **nexus**: The platform has a domain; the ontology namespace follows it
  ([#1715](https://github.com/jupyter-naas/abi/pull/1715),
  [`0d4bd53`](https://github.com/jupyter-naas/abi/commit/0d4bd537ec39c746037395530fe8def3164339c6))

- **nexus**: The sidebar's graph search shows where each graph comes from under its name
  ([`0a47e75`](https://github.com/jupyter-naas/abi/commit/0a47e75dbfe9998b8a842c23d5ff327acf6ff1c1))

- **nexus**: Universe of individuals, composition filtered as To complete
  ([`f753a17`](https://github.com/jupyter-naas/abi/commit/f753a17298d2c87816a2baa79a83f94c0a022177))

### Performance Improvements

- **nexus**: A graph is counted again when the triple store writes it, never by age; its page
  recounts it by hand
  ([`ccb84cb`](https://github.com/jupyter-naas/abi/commit/ccb84cb26dbd38c1f4c0f4a029b61463d3decb20))

- **nexus**: A graph's counts are spaced by how long its last count took; recounts asked at once
  share one
  ([`0ab0d4f`](https://github.com/jupyter-naas/abi/commit/0ab0d4fefaf471dd692c47379c79776d61742480))

- **nexus**: Faster individuals pages; Explore opens on what Clusters picked; logos and portraits
  ([`9acdbff`](https://github.com/jupyter-naas/abi/commit/9acdbff3ba4faf06d0df6a470b402ba276f77297))

- **nexus**: The graphs' catalog keeps its classes until a graph changes; the overview consolidates
  off the event loop; Ontology no longer loads every class and relation
  ([`99af573`](https://github.com/jupyter-naas/abi/commit/99af573d635282aa7c4d752c9bb3b79de02efe7a))

### Refactoring

- **nexus**: A storage key's read check lives in Files; the graph routes share one image-key check
  ([`4aa74b3`](https://github.com/jupyter-naas/abi/commit/4aa74b382e41b2cdb7329edd144fc6f5d47a41ee))

- **nexus**: An image key is normalized as Files normalizes a path; the storage read check only
  checks
  ([`bc22128`](https://github.com/jupyter-naas/abi/commit/bc22128818b5178b2846157878a3577c37353a2c))

### Testing

- **nexus**: The Explore seeds test waits for Explore mode to compile
  ([`9a5fab8`](https://github.com/jupyter-naas/abi/commit/9a5fab8c079f66909d74c847873b7a20c54210dd))

- **nexus**: The platform's graph page opens in tabs
  ([`ef4e253`](https://github.com/jupyter-naas/abi/commit/ef4e2530b52121403e3c4b2d9df602a7111fc8b4))

- **nexus**: Vector store service page test awaits every dynamic load
  ([`eb6a865`](https://github.com/jupyter-naas/abi/commit/eb6a8653b53f7934c2f2224226f39ccebfb82b0c))


## v8.4.0 (2026-12-17)

### Bug Fixes

- **nexus**: Bound the root layout's tenant fetch
  ([`f634730`](https://github.com/jupyter-naas/abi/commit/f6347309916db26071fe262602ca586ef94f54d5))

### Features

- **nexus**: A platform default theme for the pages outside a workspace
  ([`5a7afe7`](https://github.com/jupyter-naas/abi/commit/5a7afe7a935d82ee318a382b2d79495912509c6c))

- **nexus**: Branded invitation and "added" mails
  ([`411b2c1`](https://github.com/jupyter-naas/abi/commit/411b2c1de7e8780b9ac9bb9811362960e9f4da4d))


## v8.3.0 (2026-12-17)

### Documentation

- **nexus**: Say that notify governs Nexus's own mails only
  ([`bbb1144`](https://github.com/jupyter-naas/abi/commit/bbb1144fbd413e450a2762cbf2169d4fa2b80014))

### Features

- **nexus**: Invite someone without emailing them (notify: false)
  ([`b077b31`](https://github.com/jupyter-naas/abi/commit/b077b31fe9214e3180ee127bd6f5932928477400))


## v8.2.1 (2026-12-16)

### Bug Fixes

- **nexus**: Give Turbopack the embedpdf alias, ready for Next 16
  ([`3c70468`](https://github.com/jupyter-naas/abi/commit/3c7046800054e381efb7bffea9a9cfdb44ff53e1))

- **nexus**: Install pnpm with npm in the Nexus images, not Corepack
  ([`6a5c366`](https://github.com/jupyter-naas/abi/commit/6a5c3664e848cf579086f050ee7b35d9d226ca5d))


## v8.2.0 (2026-12-16)

### Features

- **nexus**: The OpenAI gateway reaches agents published by remote modules
  ([`a8a1f76`](https://github.com/jupyter-naas/abi/commit/a8a1f763777aeb9ecf1cc47c66020eeff1c0a1f7))


## v8.1.2 (2026-12-16)

### Bug Fixes

- **nexus**: The agent's invite tools count the invite limits on their own engine
  ([`17401b1`](https://github.com/jupyter-naas/abi/commit/17401b1a9d8752f0dbcd0c10ab397c72cf62acf9))

### Chores

- **deps**: Bump the python-minor-and-patch group across 2 directories with 28 updates
  ([`37dd3b4`](https://github.com/jupyter-naas/abi/commit/37dd3b44a62289ebb824822f05b7789126f60f84))


## v8.1.1 (2026-12-16)

### Bug Fixes

- **feature_access**: A PUT answers no state before the caller is checked
  ([`900fa1e`](https://github.com/jupyter-naas/abi/commit/900fa1e918f2c5dd3a2ecbaa93bcb212222c513e))

### Testing

- **feature_access**: A PUT answers no state to a caller who may not read its target
  ([`d7d64fd`](https://github.com/jupyter-naas/abi/commit/d7d64fd6a052c835ef0658b6b95d84e2a888dcbe))


## v8.1.0 (2026-12-16)

### Features

- **nexus**: Refuse accent colors too light to read on white
  ([#2033](https://github.com/jupyter-naas/abi/pull/2033),
  [`a46191c`](https://github.com/jupyter-naas/abi/commit/a46191cdbd4de9d3d75106e53da83956b0ed8201))


## v8.0.0 (2026-12-16)

### Bug Fixes

- **nexus**: Ignore abi_api_key in a Nexus config, with one warning
  ([`e8bf104`](https://github.com/jupyter-naas/abi/commit/e8bf104431cf48f331414c74ad79edb006d00b80))

### Features

- **core, nexus**: Remove the engine invocation routes and ABI_API_KEY
  ([`c742e75`](https://github.com/jupyter-naas/abi/commit/c742e75321dff7da03c594da489cc8da6d19723f))

- **nexus**: Remove the ABI server paths
  ([`8863e99`](https://github.com/jupyter-naas/abi/commit/8863e99941400c28b10561151d205f359445c3c8))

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


## v7.31.2 (2026-12-15)

### Bug Fixes

- **nexus**: The skills list is not asked for when Skills is off for the user
  ([#2012](https://github.com/jupyter-naas/abi/pull/2012),
  [`e58ae8a`](https://github.com/jupyter-naas/abi/commit/e58ae8a4582ce35c5dcec58ee6f136bc5b3e1b39))


## v7.31.1 (2026-12-15)

### Bug Fixes

- **nexus**: An access level cap keeps the workspace's offer readable
  ([#1974](https://github.com/jupyter-naas/abi/pull/1974),
  [`c80c3d3`](https://github.com/jupyter-naas/abi/commit/c80c3d308a2ee7e64759bb2e7ea8332842026b85))


## v7.31.0 (2026-12-15)

### Bug Fixes

- **nexus**: Identity events capture every write, and with the right type
  ([#1956](https://github.com/jupyter-naas/abi/pull/1956),
  [`a7bbc48`](https://github.com/jupyter-naas/abi/commit/a7bbc48eacab54d47916ddfe4c7bcd12f086fd76))

- **nexus**: Identity events name an organization's contact and a member's profile fields, never
  their values ([#1868](https://github.com/jupyter-naas/abi/pull/1868),
  [`704d76e`](https://github.com/jupyter-naas/abi/commit/704d76e2bde02b1232028d24300d46dccb23cc48))

- **nexus**: Route matrix and workspace resources tests match the code
  ([#1962](https://github.com/jupyter-naas/abi/pull/1962),
  [`510008d`](https://github.com/jupyter-naas/abi/commit/510008de83503223ee6f392f73e8e8d9469d7b2f))

- **nexus**: The platform's colors are recorded as a ConfigurationChange
  ([#1862](https://github.com/jupyter-naas/abi/pull/1862),
  [`08660af`](https://github.com/jupyter-naas/abi/commit/08660afb5c1a1afcd9da7487cb866d4e39a88df7))

### Chores

- **iam**: The core services leave the S6 gap list of the coverage gate
  ([#1868](https://github.com/jupyter-naas/abi/pull/1868),
  [`3844c89`](https://github.com/jupyter-naas/abi/commit/3844c89e6795d42dd7de89ec50eaec69f1c07a09))

### Documentation

- Access › Audit shows both families; unknown copied operations are other changes
  ([#1866](https://github.com/jupyter-naas/abi/pull/1866),
  [`e5913d7`](https://github.com/jupyter-naas/abi/commit/e5913d77463f6db55dca7b314a87276e4c0ac090))

- Administration changes in the event log, S4 of the activity permissions bridge
  ([#1866](https://github.com/jupyter-naas/abi/pull/1866),
  [`4a590a3`](https://github.com/jupyter-naas/abi/commit/4a590a3eb4c43b9ee165178170a4e99c29e8e170))

### Features

- **iam**: Coverage gate between Permissions and Activity, with one exemption registry
  ([#1867](https://github.com/jupyter-naas/abi/pull/1867),
  [`f9b62d9`](https://github.com/jupyter-naas/abi/commit/f9b62d96f63ae52b7ff70e29662f5ed5f47c2b03))

- **iam**: Log actions at enforcement, load core ontologies at start
  ([#1865](https://github.com/jupyter-naas/abi/pull/1865),
  [`31cebaa`](https://github.com/jupyter-naas/abi/commit/31cebaa3f9032aa8fb37fe5c03f87c5324c87e44))

- **nexus**: A request's row, events and spans share its trace_id; one actor naming
  ([#1864](https://github.com/jupyter-naas/abi/pull/1864),
  [`9c0e067`](https://github.com/jupyter-naas/abi/commit/9c0e067818fec30b78767ac7139c221ebaae280b))

- **nexus**: Access > Audit shows IAM's sign-outs everywhere and submitted manifests
  ([#1868](https://github.com/jupyter-naas/abi/pull/1868),
  [`7ab07cc`](https://github.com/jupyter-naas/abi/commit/7ab07ccf4856f2a73544427af72a3ffa9479ff6e))

- **nexus**: Access shows what each action emits; Activity shows what authorized each event
  ([#1869](https://github.com/jupyter-naas/abi/pull/1869),
  [`b859046`](https://github.com/jupyter-naas/abi/commit/b859046e46f40817361f6b3758e819a87a5de897))

- **nexus**: Access › Audit lists the System changes and the other changes, with their service
  ([#1866](https://github.com/jupyter-naas/abi/pull/1866),
  [`0cda228`](https://github.com/jupyter-naas/abi/commit/0cda228b03d624b550d660c7c3fd0b0c710abc1a))

- **nexus**: Access › Audit reads the IAM and System changes; unknown copied operations are other
  changes ([#1866](https://github.com/jupyter-naas/abi/pull/1866),
  [`40c72c3`](https://github.com/jupyter-naas/abi/commit/40c72c3db9f3ddf7752f37c3942bef1f90444f8a))

- **nexus**: Access › Audit renders Activity's Events database of the administration changes
  ([#1875](https://github.com/jupyter-naas/abi/pull/1875),
  [`7b5920e`](https://github.com/jupyter-naas/abi/commit/7b5920e97eaae8f39df35185badbaad7497307fd))

- **nexus**: Access › Audit shows and filters the type of each change
  ([#1866](https://github.com/jupyter-naas/abi/pull/1866),
  [`56f7dbf`](https://github.com/jupyter-naas/abi/commit/56f7dbfd106f7e21234d7b0ececd4ad222c31bbe))

- **nexus**: Activity files IAM's action records under the iam service
  ([#1865](https://github.com/jupyter-naas/abi/pull/1865),
  [`36a5289`](https://github.com/jupyter-naas/abi/commit/36a52896dabfc595c28469d6b604e6c5eef18237))

- **nexus**: Administration changes are written to the event log, fail-closed
  ([#1866](https://github.com/jupyter-naas/abi/pull/1866),
  [`2a61e3d`](https://github.com/jupyter-naas/abi/commit/2a61e3d5f043cca9f22e550dd970f9eb2506b9ad))

- **nexus**: API for what each action emits and what authorized an event
  ([#1869](https://github.com/jupyter-naas/abi/pull/1869),
  [`cb9c974`](https://github.com/jupyter-naas/abi/commit/cb9c974d77be4cd073446d8464dff6aadd67a795))

- **nexus**: Audit's default table shows the changed service beside the service; its subtitle names
  the system ([#1875](https://github.com/jupyter-naas/abi/pull/1875),
  [`138ae35`](https://github.com/jupyter-naas/abi/commit/138ae35f31aa18a85067cc570039c26f15beeba6))

- **nexus**: Audit-scoped event log routes, kept to the administration change types on the server
  ([#1875](https://github.com/jupyter-naas/abi/pull/1875),
  [`d03baef`](https://github.com/jupyter-naas/abi/commit/d03baef3a403f58a66e88efda3be26e0b72d0364))

- **nexus**: Copy the sign-in history of audit_logs once into the event log (auth_events_v1)
  ([#1941](https://github.com/jupyter-naas/abi/pull/1941),
  [`186f515`](https://github.com/jupyter-naas/abi/commit/186f515fde52a4ce66bcaa81a3c21a8d8f54eff8))

- **nexus**: Log Nexus's enforcement, show action records in Activity
  ([#1865](https://github.com/jupyter-naas/abi/pull/1865),
  [`ab61fbb`](https://github.com/jupyter-naas/abi/commit/ab61fbb92f25172c1fb10f160767ef19f671497a))

- **nexus**: Nexus's write actions name their events; permanent exemptions for content and
  high-volume actions ([#1868](https://github.com/jupyter-naas/abi/pull/1868),
  [`ab55ff4`](https://github.com/jupyter-naas/abi/commit/ab55ff43137246735209ab9365eb3b3a5c5f50b9))

- **nexus**: Sign-ins and sign-outs in the event log, batched and best effort; nothing writes
  audit_logs ([#1941](https://github.com/jupyter-naas/abi/pull/1941),
  [`8531302`](https://github.com/jupyter-naas/abi/commit/85313027941073b193b5cea636825283233c3754))

- **nexus**: The nexus catalog's actions as ontology process types
  ([#1863](https://github.com/jupyter-naas/abi/pull/1863),
  [`9db9403`](https://github.com/jupyter-naas/abi/commit/9db940329431e7af91424a6fef5611088c695f5c))


## v7.30.2 (2026-12-15)

### Bug Fixes

- **nexus**: A conversation's file index is its owner's alone in /api/vectors
  ([`f22d6ba`](https://github.com/jupyter-naas/abi/commit/f22d6ba08e2d92aaedd00b908b92cec00bc74526))

- **nexus**: The VectorsAgent reads conversation owners on its own session
  ([`8433a18`](https://github.com/jupyter-naas/abi/commit/8433a18b23fb7a6ed1889041d01711b4a99714d3))

- **nexus**: The VectorsAgent sets a collection's model as its caller
  ([`91d0b54`](https://github.com/jupyter-naas/abi/commit/91d0b54a92dee0f34702ead7f85c4828f0da2231))


## v7.30.1 (2026-12-14)

### Bug Fixes

- **sdk**: The app host keeps Nexus's drive decision from its delegation for the user
  ([#2000](https://github.com/jupyter-naas/abi/pull/2000),
  [`65248fb`](https://github.com/jupyter-naas/abi/commit/65248fb4940a3c0eb90761bad63b86a9485e2f51))


## v7.30.0 (2026-12-14)

### Bug Fixes

- **nexus**: Platform and Organization Files in a workspace need its offer too
  ([`7696a55`](https://github.com/jupyter-naas/abi/commit/7696a555094b5f6c8cf8a00c5f7ec4e3ab01475e))

### Features

- **nexus**: Tell a remote app what its user may do with the drives
  ([`b5e02c8`](https://github.com/jupyter-naas/abi/commit/b5e02c8361f2285365243783846373f9496be910))

### Refactoring

- **nexus**: Export drive_access.narrower, which the app proxy uses
  ([`eac0e27`](https://github.com/jupyter-naas/abi/commit/eac0e275d49a43ee70ac334466885ef471053240))


## v7.29.0 (2026-12-11)

### Bug Fixes

- **nexus**: An access policy in an older form says it narrows nothing and is not rewritten
  ([#1910](https://github.com/jupyter-naas/abi/pull/1910),
  [`0680bd4`](https://github.com/jupyter-naas/abi/commit/0680bd472df8daf6f3e4cdcfe2f668435f16768c))

- **nexus**: An organization's admins see no module or level beyond its access
  ([#1910](https://github.com/jupyter-naas/abi/pull/1910),
  [`43c76ca`](https://github.com/jupyter-naas/abi/commit/43c76ca7000675bc3011b9ec87af32caf4dbb6fb))

- **nexus**: An organization's and the platform's Features pages fold under Access › Features, with
  a workspace's icons ([#1910](https://github.com/jupyter-naas/abi/pull/1910),
  [`fdecb63`](https://github.com/jupyter-naas/abi/commit/fdecb6380cc926d18996d47c47da9d95cd8407b7))

- **nexus**: Settings show an access policy in an older form as allowing everything, read-only
  ([#1910](https://github.com/jupyter-naas/abi/pull/1910),
  [`2d00dbc`](https://github.com/jupyter-naas/abi/commit/2d00dbc5b613da8b369006616d458aab6702b3c6))

### Features

- **nexus**: Agents, Apps and Orchestrations pages at the organization and platform levels
  ([#1982](https://github.com/jupyter-naas/abi/pull/1982),
  [`e5050f9`](https://github.com/jupyter-naas/abi/commit/e5050f98e7812492902228f48886f0cf3d620060))

- **nexus**: An organization's own offer under the platform's limit, and its Features pages
  ([#1912](https://github.com/jupyter-naas/abi/pull/1912),
  [`6516963`](https://github.com/jupyter-naas/abi/commit/65169637840ce15f88f410dde6bafe828aa19d3b))

- **nexus**: Models, Search and Ontologies routes for an organization's offer and the platform's
  ([#1913](https://github.com/jupyter-naas/abi/pull/1913),
  [`cccc8d6`](https://github.com/jupyter-naas/abi/commit/cccc8d682c9a5b3932a2744ce3c6cd2d67447269))

- **nexus**: Models, Search, Files and Ontologies pages for organizations and the platform
  ([#1913](https://github.com/jupyter-naas/abi/pull/1913),
  [`8d7b60a`](https://github.com/jupyter-naas/abi/commit/8d7b60a745a50d747cbf3573452993a8a063f15d))

- **nexus**: One "<O> access" per organization, owned by it
  ([#1910](https://github.com/jupyter-naas/abi/pull/1910),
  [`68064da`](https://github.com/jupyter-naas/abi/commit/68064dacc1fe4205beb2861fb41996c8de2e2dab))

- **nexus**: Pick a workspace's policy atop its Features and Access pages
  ([#1910](https://github.com/jupyter-naas/abi/pull/1910),
  [`665d96a`](https://github.com/jupyter-naas/abi/commit/665d96a5f57f11b4450b05222f50422bf507b7d5))

- **nexus**: Platform settings › Features holds Datasets and Vectors
  ([#1911](https://github.com/jupyter-naas/abi/pull/1911),
  [`4da9b6b`](https://github.com/jupyter-naas/abi/commit/4da9b6bd2f3b34cbd9a63161e3889f9b12e645e6))

- **nexus**: The platform's organization pages edit the same "<O> access"
  ([#1910](https://github.com/jupyter-naas/abi/pull/1910),
  [`1dde087`](https://github.com/jupyter-naas/abi/commit/1dde087010d0de5c13805141477176a6f70cff4f))


## v7.28.0 (2026-12-11)

### Documentation

- **nexus**: The workspace default basemap in the maps AGENTS.md
  ([`950d930`](https://github.com/jupyter-naas/abi/commit/950d93087c0c3d6d2a3485a2ab644d332d5c36b6))

### Features

- **nexus**: A workspace's default basemap, set and reset through the API
  ([`72e1a78`](https://github.com/jupyter-naas/abi/commit/72e1a7842f498fc18a4913c1741d5a87dc7b7c5a))

- **nexus-web**: Per-workspace basemap choice and the default in Settings → Maps
  ([`0b6037f`](https://github.com/jupyter-naas/abi/commit/0b6037ff1ccfd2969b255415e85c95a44843c72a))


## v7.27.0 (2026-12-11)

### Features

- **nexus**: Register remote modules' maps manifests as seeds
  ([`d17c798`](https://github.com/jupyter-naas/abi/commit/d17c798407482ff973ea882a2502d8d2d214908a))


## v7.26.0 (2026-12-10)

### Features

- **nexus**: Platform admins edit the platform's primary and accent colors in Settings › General
  ([#1972](https://github.com/jupyter-naas/abi/pull/1972),
  [`b863b15`](https://github.com/jupyter-naas/abi/commit/b863b153e9672768fb152af9dc3e20735e26fe26))


## v7.25.0 (2026-12-10)

### Bug Fixes

- **nexus**: Organization logos stored in object storage and served under /api, as workspace logos
  ([#1970](https://github.com/jupyter-naas/abi/pull/1970),
  [`4b1d64e`](https://github.com/jupyter-naas/abi/commit/4b1d64e20506606c0b3b321ac5a4a20d77f10063))

- **nexus**: Switching workspace closes the Abi pane and drops the previous workspace's agent
  ([#1967](https://github.com/jupyter-naas/abi/pull/1967),
  [`09aa0a8`](https://github.com/jupyter-naas/abi/commit/09aa0a8b4160a011d9dcdc627388347e92e51885))

### Features

- **nexus**: Collapse and expand each organization's workspaces in the sidebar
  ([#1966](https://github.com/jupyter-naas/abi/pull/1966),
  [`374ae03`](https://github.com/jupyter-naas/abi/commit/374ae03063e478cba3f0b0c22c31d6c157e948c6))


## v7.24.0 (2026-12-09)


## v7.23.0 (2026-12-09)

### Features

- **nexus**: Viewers use apps only, members use tasks
  ([#1926](https://github.com/jupyter-naas/abi/pull/1926),
  [`f10346f`](https://github.com/jupyter-naas/abi/commit/f10346f904157afce8addb89d3e252f3e1fedca0))


## v7.22.0 (2026-12-09)

### Features

- **nexus**: Group the default sidebar order by feature type
  ([#1924](https://github.com/jupyter-naas/abi/pull/1924),
  [`e825ad8`](https://github.com/jupyter-naas/abi/commit/e825ad81d80f823d39463baae96838c621f689c2))


## v7.21.0 (2026-12-08)


## v7.20.3 (2026-12-08)

### Bug Fixes

- **home**: Show the workspace wallpaper without a colour filter
  ([`b44062a`](https://github.com/jupyter-naas/abi/commit/b44062a3fa4b6865a7a63724ec43514912276a7e))


## v7.20.2 (2026-12-08)

### Bug Fixes

- **nexus**: The Account menu lists API Keys
  ([#1891](https://github.com/jupyter-naas/abi/pull/1891),
  [`5ff0919`](https://github.com/jupyter-naas/abi/commit/5ff09193cf3536ed8d4ebd2a95822cc09dcd51a8))


## v7.20.1 (2026-12-08)

### Bug Fixes

- **nexus**: Coordination starts on the engine's bus and key-value store
  ([#1888](https://github.com/jupyter-naas/abi/pull/1888),
  [`35f207c`](https://github.com/jupyter-naas/abi/commit/35f207c88aff761a191bf2758465261db09c9a88))

### Chores

- **nexus**: Remove the orphaned Events UI and the unused admin_events relay
  ([#1855](https://github.com/jupyter-naas/abi/pull/1855),
  [`b73da91`](https://github.com/jupyter-naas/abi/commit/b73da910e75575197149b9c671e9d5a6735868d1))


## v7.20.0 (2026-12-08)

### Bug Fixes

- **nexus**: Organization › General shows the slug next to the name, no Organization ID field
  ([`fdd2f4d`](https://github.com/jupyter-naas/abi/commit/fdd2f4d32e3cd6a6fe483b1f12329e6106a3c940))

- **nexus**: Vectors › Info asks for a model when a collection has none
  ([`befa166`](https://github.com/jupyter-naas/abi/commit/befa1660cad8c85c0194eefaf9aa6ea21301a511))

- **nexus**: Vectors › Info sends a platform collection without a model to Platform Settings
  ([`24a524d`](https://github.com/jupyter-naas/abi/commit/24a524d1c80428cdc87c2830477c2705ac7a7fa4))

- **nexus**: Workspace › General shows its organization before the workspace group
  ([`be61705`](https://github.com/jupyter-naas/abi/commit/be617051bc18ede66dd161cd3d5b80c8886b41ef))

### Features

- **nexus**: Platform Settings corrects the locked model of a collection
  ([`7478fd1`](https://github.com/jupyter-naas/abi/commit/7478fd11da953e7cd046cd03ded8f2361d7a6954))

### Performance Improvements

- **nexus**: The Graph catalog read kept in the API process, each caller's view still applied per
  call ([#1849](https://github.com/jupyter-naas/abi/pull/1849),
  [`6fe7ea3`](https://github.com/jupyter-naas/abi/commit/6fe7ea3849d54f44ec48a894bb4f37a23003939b))

### Testing

- **nexus**: A people list read again reads no group membership from the store
  ([#1850](https://github.com/jupyter-naas/abi/pull/1850),
  [`f39e744`](https://github.com/jupyter-naas/abi/commit/f39e744bff9988c483a6a37ae13fb55c4c285207))


## v7.19.1 (2026-12-07)

### Bug Fixes

- **deps**: Drop python-jose (rsa archived), upgrade google-auth and filelock so the advisories
  check passes ([#1829](https://github.com/jupyter-naas/abi/pull/1829),
  [`8d37433`](https://github.com/jupyter-naas/abi/commit/8d37433e6a6d9e669eb011234a7e494fc7490376))


## v7.19.0 (2026-12-04)

### Code Style

- **files**: Ruff format and import order for the folder sizes; the refresh test reads its answer
  ([#1786](https://github.com/jupyter-naas/abi/pull/1786),
  [`c36b558`](https://github.com/jupyter-naas/abi/commit/c36b55881cd4d6c835e73d100fffc47b2c36ab68))

### Documentation

- **nexus**: Folder sizes in the Files section of the Nexus guide
  ([#1786](https://github.com/jupyter-naas/abi/pull/1786),
  [`639bea1`](https://github.com/jupyter-naas/abi/commit/639bea1fb6557dbcddf6feee1abe040ec5174bed))

### Features

- **files**: A folder's size and file count, and every write drops its cached answers
  ([#1786](https://github.com/jupyter-naas/abi/pull/1786),
  [`79e46b8`](https://github.com/jupyter-naas/abi/commit/79e46b8db793220671e6d93d6501a6e7cf934873))

- **files**: Files.stats settings, the limits of a folder's size and count
  ([#1786](https://github.com/jupyter-naas/abi/pull/1786),
  [`e9c5902`](https://github.com/jupyter-naas/abi/commit/e9c59028cd072d6c14e0063afed4869c629f6d63))

- **files**: FolderStatsService, folder sizes cached and listed a few at a time
  ([#1786](https://github.com/jupyter-naas/abi/pull/1786),
  [`f6f5234`](https://github.com/jupyter-naas/abi/commit/f6f523479e7c404a79dc7b8dc4dd4467c81f95c9))

- **files**: GET /api/files/stats/{path} and POST /api/files/stats, a folder's size
  ([#1786](https://github.com/jupyter-naas/abi/pull/1786),
  [`9d259cc`](https://github.com/jupyter-naas/abi/commit/9d259ccb9a4b54715d338d5ebf21132cdf7d3c98))

- **nexus**: Folder rows show their size when in view, and a folder's Details offer Calculate size
  ([#1786](https://github.com/jupyter-naas/abi/pull/1786),
  [`f8cb4f1`](https://github.com/jupyter-naas/abi/commit/f8cb4f10c83f458358d1ca92fda4e24a417e55e3))

- **nexus**: Folder sizes on the web, a cache per path and a batcher per view; every write drops
  them ([#1786](https://github.com/jupyter-naas/abi/pull/1786),
  [`fa5242c`](https://github.com/jupyter-naas/abi/commit/fa5242c234b0163f8ac1f2b7282103a9af9d60d3))


## v7.18.0 (2026-12-04)

### Bug Fixes

- **nexus**: A session whose refresh fails for a moment is kept, answered 503
  ([#1789](https://github.com/jupyter-naas/abi/pull/1789),
  [`19abc03`](https://github.com/jupyter-naas/abi/commit/19abc039db4b2e480183d14247198c982ae9d46f))

- **nexus**: Give a session's connection back after each read
  ([#1785](https://github.com/jupyter-naas/abi/pull/1785),
  [`0bbb1d6`](https://github.com/jupyter-naas/abi/commit/0bbb1d675de2ec1dfa38ab29898fded298a5ee31))

- **nexus**: No empty flash in the Code panel after a change; Tasks board shown without members
  ([`19266cc`](https://github.com/jupyter-naas/abi/commit/19266cc5c8fb571371aa0965843cb1688c282ee1))

### Documentation

- **nexus**: ADR for sessions that release their reads; AGENTS.md rules
  ([#1785](https://github.com/jupyter-naas/abi/pull/1785),
  [`636e370`](https://github.com/jupyter-naas/abi/commit/636e370f1301dbe294b74a6ba723aaf7c8131c45))

### Features

- **nexus**: A load test of the API with signed-in virtual users
  ([#1758](https://github.com/jupyter-naas/abi/pull/1758),
  [`d251274`](https://github.com/jupyter-naas/abi/commit/d25127490d48908359f5e7b53e6ac0a6d61afe2a))

- **nexus**: Code repositories and Marketplace lists on the resource cache
  ([`30a1829`](https://github.com/jupyter-naas/abi/commit/30a1829156607789be9a45915dd01133b8677c57))

- **nexus**: Datasets list and row counts on the resource cache
  ([`bcf4b71`](https://github.com/jupyter-naas/abi/commit/bcf4b7132219c253e9f2e9cf57cc26be881981f3))

- **nexus**: Files views on the resource cache; drop the dead openFilesEntry
  ([`33c9347`](https://github.com/jupyter-naas/abi/commit/33c9347c5758e1c44538ec4f6b5d4c2ccc2941f3))

- **nexus**: Office gallery lists on the resource cache
  ([`bbf63e6`](https://github.com/jupyter-naas/abi/commit/bbf63e674b07ac6af8e709c170ca6bc60a0df44b))

- **nexus**: One cached apps list for Home, the Apps page and its panel
  ([`9e1b2ad`](https://github.com/jupyter-naas/abi/commit/9e1b2ad6583b963175531db47d02a4f6a8bb6016))

- **nexus**: One memory of each feature's last page per tab, kept by the workspace shell, cleared at
  sign-out ([#1757](https://github.com/jupyter-naas/abi/pull/1757),
  [`99ac38e`](https://github.com/jupyter-naas/abi/commit/99ac38e215e69ea2135d43bb8ff4ba76378127cd))

- **nexus**: Page-load measurement and the perf README
  ([#1758](https://github.com/jupyter-naas/abi/pull/1758),
  [`8c867c9`](https://github.com/jupyter-naas/abi/commit/8c867c90ed4df5670a7e47b918ff90a134b3cf4d))

- **nexus**: Phone nav reopens each feature's last page; More gains Documents, Sheets, Tasks,
  Orchestrations ([#1759](https://github.com/jupyter-naas/abi/pull/1759),
  [`141ffe9`](https://github.com/jupyter-naas/abi/commit/141ffe9bfa3dd2519eb75c7d5e7e9b82a4f4c58e))

- **nexus**: Stale-while-revalidate reads for feature lists on the resource cache
  ([`3d53927`](https://github.com/jupyter-naas/abi/commit/3d539272c5d8dd945cfdb064a4ad5dc5b406a6d9))

- **nexus**: Tasks reads on the resource cache
  ([`3f8799b`](https://github.com/jupyter-naas/abi/commit/3f8799b9ac64a404671a28107f241e146dcf8f5b))

- **nexus**: The rail warms a section's list data on hover intent
  ([`c7e30b5`](https://github.com/jupyter-naas/abi/commit/c7e30b53079ef3edadc2cc276cd20bf591a80e00))

- **nexus**: The rail, quick open and the Home desk reopen a feature on its last page; Files no
  longer resets to All Views ([#1757](https://github.com/jupyter-naas/abi/pull/1757),
  [`6d19412`](https://github.com/jupyter-naas/abi/commit/6d1941214b60a4dcaa2ebfe4f8064f0006dd1177))

- **nexus**: Vectors collections on the resource cache
  ([`4461103`](https://github.com/jupyter-naas/abi/commit/4461103d8d7538c4ae845b3b5201301789442089))

### Performance Improvements

- **nexus**: List members, directories and roles in a fixed number of IAM reads
  ([#1789](https://github.com/jupyter-naas/abi/pull/1789),
  [`f021c9f`](https://github.com/jupyter-naas/abi/commit/f021c9f7c5d0716b96fa52ffbbc80e5d00fb9979))

### Refactoring

- **nexus**: Ontology and Apps use the shared feature memory instead of their own
  ([#1757](https://github.com/jupyter-naas/abi/pull/1757),
  [`58cd6f0`](https://github.com/jupyter-naas/abi/commit/58cd6f0260285c6afa8d76fd08a6ff831e22cee1))

- **nexus**: ReadList joins the resource cache's flights only
  ([`ef2241c`](https://github.com/jupyter-naas/abi/commit/ef2241c9c3170875a943648c572d9f7a8c47c550))

- **nexus**: Search reads the Office, Datasets and Vectors lists from the resource cache
  ([`e681491`](https://github.com/jupyter-naas/abi/commit/e6814914c2705ce5319e65dfbb6c58c011d27d9b))

### Testing

- **nexus**: Signed-in requests waiting on IAM share a small pool; sign-in stays off the loop
  ([#1785](https://github.com/jupyter-naas/abi/pull/1785),
  [`1886275`](https://github.com/jupyter-naas/abi/commit/18862753904dcc57c8ead5d26f2f9ff638e876d4))

- **organizations**: Spy on the batched principal read that names the holders
  ([#1789](https://github.com/jupyter-naas/abi/pull/1789),
  [`44eb146`](https://github.com/jupyter-naas/abi/commit/44eb14662718f0dfe4ed5c71402637c2c040fd7e))


## v7.17.0 (2026-12-04)

### Documentation

- Prepared folder archives, the ADR and the Files section of the Nexus guide
  ([#1786](https://github.com/jupyter-naas/abi/pull/1786),
  [`98dc1ba`](https://github.com/jupyter-naas/abi/commit/98dc1ba0b5aecb2adb8d02ac888b0137a642657b))

### Features

- **files**: /api/files/archives, prepare a folder's archive and download it when ready
  ([#1786](https://github.com/jupyter-naas/abi/pull/1786),
  [`c63a7e4`](https://github.com/jupyter-naas/abi/commit/c63a7e4dc4055dcbd1ecc660a20977e30e4183a8))

- **files**: A folder plan leaves out the prepared archives and a build reports its progress
  ([#1786](https://github.com/jupyter-naas/abi/pull/1786),
  [`1e8abc0`](https://github.com/jupyter-naas/abi/commit/1e8abc02d2fa6d1638f362624757fc91fbe3141f))

- **files**: Prepared folder archives, the jobs and their worker
  ([#1786](https://github.com/jupyter-naas/abi/pull/1786),
  [`ef9a488`](https://github.com/jupyter-naas/abi/commit/ef9a4882f2236d5af715f83ac5b4d34024f5257d))

- **nexus**: Files.archive.background, the limits of a prepared folder archive
  ([#1786](https://github.com/jupyter-naas/abi/pull/1786),
  [`1353922`](https://github.com/jupyter-naas/abi/commit/135392243f96ba7ab279200cde90634e978bc83f))

- **nexus-web**: A Progress bar in the kit, and toasts with an action that may stay
  ([#1786](https://github.com/jupyter-naas/abi/pull/1786),
  [`19ff882`](https://github.com/jupyter-naas/abi/commit/19ff88294150a53d884a43804762ab35ddb181b4))

- **nexus-web**: Prepare a folder's archive in the background, and know when it is ready
  ([#1786](https://github.com/jupyter-naas/abi/pull/1786),
  [`bc49920`](https://github.com/jupyter-naas/abi/commit/bc49920427e4fb325c8fb5a472a982f5ff0a0d44))


## v7.16.0 (2026-12-04)

### Bug Fixes

- **files**: Send what the archive holds at least every half second
  ([`cc40a7d`](https://github.com/jupyter-naas/abi/commit/cc40a7d66139408f7866a9bfb0a03854d30cce7c))

### Documentation

- **files**: Folder archive limits, 413 and 429 bodies, streaming
  ([`67a0c79`](https://github.com/jupyter-naas/abi/commit/67a0c79f222e3986613680dc508eeeea5ad668b3))

- **ontology**: Add missing definitions and fix circular ones
  ([`bdf7351`](https://github.com/jupyter-naas/abi/commit/bdf73519e4fdc1e07ae16a99886f463b8b8b882d))

### Features

- **files**: Archive route answers 413/429 before any byte and holds no DB session
  ([`5439558`](https://github.com/jupyter-naas/abi/commit/54395587d380d73168d078ebed61b12db37a585d))

- **files**: Configure the folder archive limits (files.archive)
  ([`9fdf550`](https://github.com/jupyter-naas/abi/commit/9fdf550b1fb7bc287f41d799a3e43be874760af3))

- **files**: Plan a folder archive in one listing and stream it as it is built
  ([`a148f69`](https://github.com/jupyter-naas/abi/commit/a148f69a9301c4654a1fd8c92350bd900d9d9925))

- **files**: Say why a download failed, never "Failed to fetch"
  ([`64afcb9`](https://github.com/jupyter-naas/abi/commit/64afcb90fd8bf8b6bfd1983ca13d8ea198c1dc8b))

- **object-storage**: Recursive listing with sizes, bounded by the caller
  ([`d5e1172`](https://github.com/jupyter-naas/abi/commit/d5e117266137a65a0dd8b98606a4e5f15aa8429f))


## v7.15.0 (2026-12-03)

### Bug Fixes

- **nexus**: All models and All dimensions move to the Vectors sidebar, under All collections
  ([`d3ff7a4`](https://github.com/jupyter-naas/abi/commit/d3ff7a472c2af0bbb9da58b9e56a44c9400444ab))

- **nexus**: Datasets, Maps and Settings agents' code maps name files that exist
  ([`2adb2ab`](https://github.com/jupyter-naas/abi/commit/2adb2ab11b7e524cb138a0029a65487bda493673))

- **nexus**: The Datasets table page's Data tab is named Table
  ([`531c287`](https://github.com/jupyter-naas/abi/commit/531c287cb78c35cf92dd52204f45e30cacd4a844))

- **nexus**: The Vectors search form takes the page's width, as the results' table
  ([`9f19139`](https://github.com/jupyter-naas/abi/commit/9f1913959c43c9521542f3269c6fb3bda2dbd1db))

- **nexus**: Vectors collection in ?collection=, Info tab last, full-width KPIs, borderless sidebar
  filters
  ([`415f6b5`](https://github.com/jupyter-naas/abi/commit/415f6b5b6e4ab14593175ad00ccc301b8423e39a))

- **nexus**: Vectors gallery cards all take the tallest one's height, five properties at most
  ([`b03bb10`](https://github.com/jupyter-naas/abi/commit/b03bb102d9e82e38f0e45723edeafa7a773fc983))

- **nexus**: Vectors search results mark the query's words; the text opens in the title's cell;
  Platform Settings drops the model filters
  ([`1e7319b`](https://github.com/jupyter-naas/abi/commit/1e7319b1a8e7ad51207694db306159d7cf0c938b))

- **nexus**: Vectors search results: one header style, and the text's first lines with More
  ([`42b7101`](https://github.com/jupyter-naas/abi/commit/42b71012efade0ef35384b5df87b91261a7764f2))

- **nexus**: Vectors search: the text, Top k, Min score and Search on one row
  ([`91d10b7`](https://github.com/jupyter-naas/abi/commit/91d10b729e14ebb9ce2ba6c6f9a11a0e9dec5b0c))

- **nexus**: Vectors: changing the search mode searches again; no Platform badge on cards
  ([`7ecadaa`](https://github.com/jupyter-naas/abi/commit/7ecadaa869124391d2f5c1cb0fe8e651109768c0))

### Documentation

- **nexus**: Chat index check: an unrecorded index gets its model from the engine's backfill
  ([`471c5a2`](https://github.com/jupyter-naas/abi/commit/471c5a213b7ff25e7d9365594eccfc90ac40e839))

### Features

- **nexus**: A collection's embedding model setting, its store port and migration 0078
  ([#1748](https://github.com/jupyter-naas/abi/pull/1748),
  [`5a7af88`](https://github.com/jupyter-naas/abi/commit/5a7af889a5c6aafda3eae29216c69b67d1cd9a67))

- **nexus**: A conversation's file index records its embedding model
  ([`780889e`](https://github.com/jupyter-naas/abi/commit/780889e86cca68a3c4eabfe7ae10169e890e2aa2))

- **nexus**: A Vectors search lives in the URL (tab=search&query=…&mode=keyword)
  ([`dabb432`](https://github.com/jupyter-naas/abi/commit/dabb432a4df54b3a2d6e69aa7021d7cede537149))

- **nexus**: A Vectors semantic search gives a Qwen3-Embedding model its query instruction
  ([`fdd6974`](https://github.com/jupyter-naas/abi/commit/fdd6974c45b51be01447e6bd5c11d10a56b23afa))

- **nexus**: The Vectors API and pages show metadata only
  ([#1749](https://github.com/jupyter-naas/abi/pull/1749),
  [`a02ac5a`](https://github.com/jupyter-naas/abi/commit/a02ac5a94a269398f52345db1fb801d4fe91302d))

- **nexus**: The Vectors Info tab sets the collection's model on the vector store's terms
  ([`fdfb48e`](https://github.com/jupyter-naas/abi/commit/fdfb48ec1b5a30a372b0a65c2d7a243b619303c0))

- **nexus**: The Vectors pane binds VectorsAgent and names the open collection
  ([#1726](https://github.com/jupyter-naas/abi/pull/1726),
  [`32e4e54`](https://github.com/jupyter-naas/abi/commit/32e4e54f500ae95ff405fb3018aa02d56ae05f66))

- **nexus**: Vectors API resolves a collection's model, sets it, searches by keyword
  ([#1748](https://github.com/jupyter-naas/abi/pull/1748),
  [`35e9cf7`](https://github.com/jupyter-naas/abi/commit/35e9cf7b631c998116cd0cceeadc54c6851c2431))

- **nexus**: Vectors pages by embedding model, a text Search tab, Info first
  ([#1748](https://github.com/jupyter-naas/abi/pull/1748),
  [`b739d0e`](https://github.com/jupyter-naas/abi/commit/b739d0e4f18a7f34c6971103d9e23e8e6d40ec86))

- **nexus**: Vectors reads and sets a collection's embedding model through the vector store
  ([`0d11eaf`](https://github.com/jupyter-naas/abi/commit/0d11eaf9dc7888a13eebfc5374acdf88f972aa94))

- **nexus**: Vectors' semantic search takes the query template the model registry declares
  ([`b02cf14`](https://github.com/jupyter-naas/abi/commit/b02cf14f2c6d333dd7006f39dd8272e5d369c8b7))

- **nexus**: VectorsAgent, the Vectors office agent, gated by the vectors feature
  ([#1726](https://github.com/jupyter-naas/abi/pull/1726),
  [`cb9db19`](https://github.com/jupyter-naas/abi/commit/cb9db191c3ca3e6b94d5c13c04b8183137d8e725))

### Refactoring

- Callers write and read the vector's metadata, no nested payload
  ([#1749](https://github.com/jupyter-naas/abi/pull/1749),
  [`dd16631`](https://github.com/jupyter-naas/abi/commit/dd166314af21947869462279c09cb61ab57c943d))


## v7.14.0 (2026-12-02)

### Bug Fixes

- **nexus**: Activity panel polish: readable labels, one-line headers, active button, full-width
  toggle ([#1727](https://github.com/jupyter-naas/abi/pull/1727),
  [`de146a6`](https://github.com/jupyter-naas/abi/commit/de146a6bf01e8af68be2bc7250a8fbd64cef704c))

### Features

- **nexus**: Workspace activity keeps each resource's label
  ([#1727](https://github.com/jupyter-naas/abi/pull/1727),
  [`fa95000`](https://github.com/jupyter-naas/abi/commit/fa95000db39d16ac96cf6bfb6a2079a2ef65e956))


## v7.13.0 (2026-12-02)

### Features

- **nexus**: Activity panel beside the Abi pane, This page / This workspace
  ([#1727](https://github.com/jupyter-naas/abi/pull/1727),
  [`89638c3`](https://github.com/jupyter-naas/abi/commit/89638c34d22eb03cba8eb3a75a6d9d2c90b738b3))

- **nexus**: Graph, ontology and dataset writes are the workspace's activity
  ([#1727](https://github.com/jupyter-naas/abi/pull/1727),
  [`32adfbf`](https://github.com/jupyter-naas/abi/commit/32adfbf78a8c96606047fd783231c9be12dc33e9))

- **nexus**: Office, tasks, files, apps and orchestration changes are the workspace's activity
  ([#1727](https://github.com/jupyter-naas/abi/pull/1727),
  [`9f27c9d`](https://github.com/jupyter-naas/abi/commit/9f27c9d25c2b9095241faed3cfdb9e4ca2d3969d))

- **nexus**: Workspace activity table, recorder and read API
  ([#1727](https://github.com/jupyter-naas/abi/pull/1727),
  [`d844fce`](https://github.com/jupyter-naas/abi/commit/d844fceb9c97688b03b553a2de4c6f370e29aad4))


## v7.12.0 (2026-12-02)

### Features

- **nexus**: CodingAgent follows the Code feature
  ([#1726](https://github.com/jupyter-naas/abi/pull/1726),
  [`b41d407`](https://github.com/jupyter-naas/abi/commit/b41d407a951a0abadf9e5eb58c9aa95bf2b896db))

- **nexus**: OrchestrationsAgent, gated by the orchestrations feature
  ([#1726](https://github.com/jupyter-naas/abi/pull/1726),
  [`4e1676e`](https://github.com/jupyter-naas/abi/commit/4e1676ea5c5bd4e8449889fb2f81ab130823b2d4))

### Testing

- **nexus**: Every feature maps to an agent in the registry and the web map
  ([#1726](https://github.com/jupyter-naas/abi/pull/1726),
  [`b3e50d5`](https://github.com/jupyter-naas/abi/commit/b3e50d50c22d08a32d122338ba54233bfd4c271c))


## v7.11.2 (2026-12-02)

### Bug Fixes

- **agents**: Gate, hand off and sync Documents and Sheets like every office agent
  ([#1725](https://github.com/jupyter-naas/abi/pull/1725),
  [`26febb9`](https://github.com/jupyter-naas/abi/commit/26febb9e18a98654b61f89d971ca4aebd107ee16))

### Refactoring

- **nexus**: Documents and Sheets panes pick through pickFeaturePaneAgent
  ([#1725](https://github.com/jupyter-naas/abi/pull/1725),
  [`50c340f`](https://github.com/jupyter-naas/abi/commit/50c340f204dd44ccd034f32bc0b74e7c29d13d34))


## v7.11.1 (2026-12-02)

### Bug Fixes

- **nexus**: Apps page header shows a badge with the count of apps listed
  ([#1724](https://github.com/jupyter-naas/abi/pull/1724),
  [`edf890e`](https://github.com/jupyter-naas/abi/commit/edf890ec419ab03d72b56fb4af8a184774397090))


## v7.11.0 (2026-12-02)

### Bug Fixes

- **nexus**: Datasets list answers at once, rows counted per namespace and cached
  ([#1684](https://github.com/jupyter-naas/abi/pull/1684),
  [`2eb996d`](https://github.com/jupyter-naas/abi/commit/2eb996dcc8735c0ad4f8194ad14c10f8113e1927))

- **nexus**: Office panels land on "All …", no item highlighted there
  ([#1684](https://github.com/jupyter-naas/abi/pull/1684),
  [`cc8c6b3`](https://github.com/jupyter-naas/abi/commit/cc8c6b3382b154c3ab28a2f72480baeae06a3b72))

- **nexus**: Orchestrations opens on its highlighted Dashboard; page tops aligned with Datasets
  ([#1684](https://github.com/jupyter-naas/abi/pull/1684),
  [`35acb75`](https://github.com/jupyter-naas/abi/commit/35acb75bc247b038f966e46010202b82dcfc715a))

### Features

- **nexus**: Datasets namespaces as a database, workspace-coloured highlights, Apps page title
  ([#1684](https://github.com/jupyter-naas/abi/pull/1684),
  [`54d8181`](https://github.com/jupyter-naas/abi/commit/54d818161f1a6acc5ee291710c94440ee5e11bca))

- **nexus**: Datasets without KPIs, namespace properties, column sort and filters, table page tabs
  ([#1684](https://github.com/jupyter-naas/abi/pull/1684),
  [`e6743d2`](https://github.com/jupyter-naas/abi/commit/e6743d2ddb2049d4ad0cc8d943dc10e64afef3c9))

- **nexus**: Office items and templates open a preview in the page; audit fixes
  ([#1684](https://github.com/jupyter-naas/abi/pull/1684),
  [`3f23501`](https://github.com/jupyter-naas/abi/commit/3f235013755ee020b670d70f5f765de94f6b26dd))

- **nexus**: Office New opens a template chooser, a Templates tab, no New in the sidebar
  ([#1684](https://github.com/jupyter-naas/abi/pull/1684),
  [`4b2f453`](https://github.com/jupyter-naas/abi/commit/4b2f453026c7f8da4c14a60723b7dd838eb18311))

- **nexus**: Sheets, Slides and Documents landings as Datasets: header, database with covers
  ([#1684](https://github.com/jupyter-naas/abi/pull/1684),
  [`4c3633d`](https://github.com/jupyter-naas/abi/commit/4c3633d73c6ac0c9065e6ab96c8b64f3d15b3bcf))

- **nexus**: Slides, Documents and Sheets panels as the others: New, All, search, views
  ([#1684](https://github.com/jupyter-naas/abi/pull/1684),
  [`6c570d5`](https://github.com/jupyter-naas/abi/commit/6c570d529645c700cdb573d0408ebc9892476209))


## v7.10.4 (2026-12-01)

### Bug Fixes

- **nexus**: Orchestrations opens on the Overview, its failures notice aligned, the Apps gallery no
  longer one column ([#1706](https://github.com/jupyter-naas/abi/pull/1706),
  [`904c565`](https://github.com/jupyter-naas/abi/commit/904c56515c3f45c912fcd8c8bb70562fdc1c7b0d))


## v7.10.3 (2026-12-01)

### Bug Fixes

- **nexus**: An offer save takes up to 1,000 changes, every module offered at once
  ([#1702](https://github.com/jupyter-naas/abi/pull/1702),
  [`a0ca136`](https://github.com/jupyter-naas/abi/commit/a0ca136f06f324c4c40e503c436651af7730a7d0))


## v7.10.2 (2026-12-01)

### Bug Fixes

- **nexus**: Workspace settings show only what the organization offers, as Features do
  ([#1690](https://github.com/jupyter-naas/abi/pull/1690),
  [`c9a2e9a`](https://github.com/jupyter-naas/abi/commit/c9a2e9a71f1313d642133c0ffc7a364305d0e569))


## v7.10.1 (2026-12-01)

### Bug Fixes

- **nexus**: Lucide-react 1.x, its brand icons gone and graph-star its own
  ([`a945059`](https://github.com/jupyter-naas/abi/commit/a945059fcbcafb2a87faf3da847b055f4d389d4c))


## v7.10.0 (2026-12-01)

### Bug Fixes

- **nexus**: A narrowed API key and a cancel never ride on remembered access
  ([#1667](https://github.com/jupyter-naas/abi/pull/1667),
  [`f968b19`](https://github.com/jupyter-naas/abi/commit/f968b19c475ee42fbaa48417029d8a4ca6be9131))

- **nexus**: Access › Features describes Orchestrations and links its settings page
  ([#1667](https://github.com/jupyter-naas/abi/pull/1667),
  [`d76ab3a`](https://github.com/jupyter-naas/abi/commit/d76ab3aa1a140298936004db06d5e64b0e611c95))

- **nexus**: Every run stays in the workspace it was started from; Runs timeline by day, Stop, Last
  run ([#1667](https://github.com/jupyter-naas/abi/pull/1667),
  [`5f1cf25`](https://github.com/jupyter-naas/abi/commit/5f1cf256c13c4fbeb174a704fa33d81de784d309))

- **nexus**: Orchestrations offered everywhere but to members, view beside the search, icons on
  every row ([#1667](https://github.com/jupyter-naas/abi/pull/1667),
  [`93eee98`](https://github.com/jupyter-naas/abi/commit/93eee98ebc189a56700aeeff3fa37124022d9747))

- **nexus**: Orchestrations wears the Network icon, the triple store graph-star
  ([#1667](https://github.com/jupyter-naas/abi/pull/1667),
  [`114d613`](https://github.com/jupyter-naas/abi/commit/114d6133e464e2ca7e44a4df2d33bd4098fff341))

- **nexus**: Settings › Workflows back as on main, Orchestrations its own page with its own icon
  ([#1667](https://github.com/jupyter-naas/abi/pull/1667),
  [`f8868c3`](https://github.com/jupyter-naas/abi/commit/f8868c3ce4d12fc594618d915c1231dcee1f3374))

- **nexus**: Workflows under a Resources group of workspace settings, the panel says how many
  orchestrations it shows ([#1667](https://github.com/jupyter-naas/abi/pull/1667),
  [`ac1106d`](https://github.com/jupyter-naas/abi/commit/ac1106d8d01336a56b0e001a82f934cc598192bc))

### Features

- **nexus**: Orchestrations as a workspace feature, with its sidebar and dashboard
  ([#1670](https://github.com/jupyter-naas/abi/pull/1670),
  [`4445034`](https://github.com/jupyter-naas/abi/commit/4445034d63271da80874317b907880cb638b9339))

- **nexus**: Orchestrations in a workspace, by module scope
  ([#1669](https://github.com/jupyter-naas/abi/pull/1669),
  [`55a85f2`](https://github.com/jupyter-naas/abi/commit/55a85f2794314da3c75cc4f2e8b4a79d68b8b98c))

- **nexus**: Orchestrations in tabs: Overview with a timeline, a table to pause and run, Runs as a
  table ([#1667](https://github.com/jupyter-naas/abi/pull/1667),
  [`0514ad2`](https://github.com/jupyter-naas/abi/commit/0514ad26befcfc145152d715359206c73c9e654f))

- **nexus**: Orchestrations in two tabs, Runs on a movable timeline frame, new icons
  ([#1667](https://github.com/jupyter-naas/abi/pull/1667),
  [`f63d841`](https://github.com/jupyter-naas/abi/commit/f63d841023eff1243e609ffafce292847d7f2da7))

- **nexus**: Orchestrations Overview tab, Runs over 7 days, lighter reads
  ([#1667](https://github.com/jupyter-naas/abi/pull/1667),
  [`aac2eeb`](https://github.com/jupyter-naas/abi/commit/aac2eeb6941f44727ddd3cce34a656ee9b47861a))

- **nexus**: Orchestrations tables trimmed, Schedules/Sensors and Next run, the organization's
  timezone ([#1667](https://github.com/jupyter-naas/abi/pull/1667),
  [`e856bae`](https://github.com/jupyter-naas/abi/commit/e856bae57e8fd6deb78e07e19a964d5f0d2b6d32))

- **nexus**: Orchestrations tabs Overview, Runs, Jobs, each named in the URL
  ([#1667](https://github.com/jupyter-naas/abi/pull/1667),
  [`15cd66f`](https://github.com/jupyter-naas/abi/commit/15cd66f5c67fa6c13ebc9951027e8a031cde1a76))

- **nexus**: Pause an automation's schedules, from Orchestrations
  ([#1667](https://github.com/jupyter-naas/abi/pull/1667),
  [`e4bb24c`](https://github.com/jupyter-naas/abi/commit/e4bb24ca395649755054a3aa654912f22a8c058d))

- **nexus**: Runs names wear their icon, Jobs on one line, no Events filter for now
  ([#1667](https://github.com/jupyter-naas/abi/pull/1667),
  [`1112fb7`](https://github.com/jupyter-naas/abi/commit/1112fb7bf4e2e4439e595231a117428b08551bcc))

- **nexus**: Settings › Orchestrations picks what the workspace shows, of the modules it offers
  ([#1667](https://github.com/jupyter-naas/abi/pull/1667),
  [`e300352`](https://github.com/jupyter-naas/abi/commit/e300352868a2b5e5b7115278eea804579ab54aed))

- **nexus**: Settings › System › Jobs becomes Orchestrations, laid out as a Settings page
  ([#1668](https://github.com/jupyter-naas/abi/pull/1668),
  [`e3446b8`](https://github.com/jupyter-naas/abi/commit/e3446b894d84401baa37638887bf71ffc544b372))

- **nexus**: The rail shows a workspace's unseen orchestration failures
  ([#1671](https://github.com/jupyter-naas/abi/pull/1671),
  [`f56dfd7`](https://github.com/jupyter-naas/abi/commit/f56dfd7f4dfc4fabfc23e72dd23e98ac6f444b19))

- **nexus**: Workflows becomes a Platform settings › Resources page, gone from workspace settings
  ([#1667](https://github.com/jupyter-naas/abi/pull/1667),
  [`2f3d8a2`](https://github.com/jupyter-naas/abi/commit/2f3d8a2f5b321991887b990ea8982ae78ad1ade8))


## v7.9.2 (2026-12-01)

### Bug Fixes

- **tasks**: The member directory lists the workspace's members through IAM
  ([`1239c76`](https://github.com/jupyter-naas/abi/commit/1239c764f272cc30f1c586754281840a304323ca))


## v7.9.1 (2026-11-30)

### Bug Fixes

- **nexus**: The top bar's Open panel opens the page's section, not Chat
  ([#1665](https://github.com/jupyter-naas/abi/pull/1665),
  [`8179bfe`](https://github.com/jupyter-naas/abi/commit/8179bfe155d47d9ba4a71778d3201cd8deeadb88))


## v7.9.0 (2026-11-30)

### Features

- **nexus**: A–Z / Modules view toggle in the Apps sidebar, in place of the app count
  ([#1663](https://github.com/jupyter-naas/abi/pull/1663),
  [`f9356d8`](https://github.com/jupyter-naas/abi/commit/f9356d84354bc55e7f62f49c92eb374d33cf1ce0))


## v7.8.0 (2026-11-30)

### Bug Fixes

- **nexus**: The view tabs' menus open over the page, not inside the tab strip
  ([#1661](https://github.com/jupyter-naas/abi/pull/1661),
  [`a75510c`](https://github.com/jupyter-naas/abi/commit/a75510c696d6d41bf44d43a07a7418f8728f1cf4))

### Features

- **nexus**: Category and module filters with search in the Apps sidebar, icon-only toolbar
  ([#1661](https://github.com/jupyter-naas/abi/pull/1661),
  [`be6b2e7`](https://github.com/jupyter-naas/abi/commit/be6b2e7a6f78f5635d8a9261de850393a519b5d3))


## v7.7.1 (2026-11-30)

### Bug Fixes

- **analytics**: Count organization pages, and let platform admins include the admins
  ([`db38f7e`](https://github.com/jupyter-naas/abi/commit/db38f7e19d62a4519b751219e459153dd2b061df))

### Testing

- **analytics**: The access store's answers carry can_include_admins
  ([`91b82e6`](https://github.com/jupyter-naas/abi/commit/91b82e653ba6a061387d4d0b570473efa2863965))


## v7.7.0 (2026-11-27)

### Bug Fixes

- **iam**: An organization's people see it, and nothing it holds
  ([`a4b93eb`](https://github.com/jupyter-naas/abi/commit/a4b93eba8d7553aadb4a5955136991bc658a2d35))

- **nexus**: A hard refresh paints the workspace's or organization's colors at once
  ([`82ded78`](https://github.com/jupyter-naas/abi/commit/82ded78c4a58c6411cbfb6c75414e55b3e797b60))

- **nexus**: A picker's list opening above hugs its trigger
  ([`9b9c5c4`](https://github.com/jupyter-naas/abi/commit/9b9c5c4ac1d760bf4307973e3e7d31519c89374c))

- **nexus**: A Viewer is not shown a chat they cannot use
  ([`c9f5cb2`](https://github.com/jupyter-naas/abi/commit/c9f5cb265f0ff0a8db273181a41eaefbfc1af8a0))

- **nexus**: A workspace lists its own policies, and a person's page takes them out of the workspace
  ([`89e15b2`](https://github.com/jupyter-naas/abi/commit/89e15b29dafa50c954ece9cbb5f7e27fff785d75))

- **nexus**: Access lists Groups and Policies first, then Features and Modules
  ([`e2aa244`](https://github.com/jupyter-naas/abi/commit/e2aa244670194764a3259a87ced9929545a95d2f))

- **nexus**: Account settings' Save buttons stay faded until something changes
  ([`b4f6553`](https://github.com/jupyter-naas/abi/commit/b4f6553fdae66fd0bb535b8b63c036f6dcc74bef))

- **nexus**: Features lists the Nexus Files feature, Access orders Services before Modules, the
  Policy dropdown always shows
  ([`1a29f94`](https://github.com/jupyter-naas/abi/commit/1a29f94ceaef045fe374dce646d520c28f8563b8))

- **nexus**: Features' badge reads one value, as Core Services and Modules
  ([`e49c036`](https://github.com/jupyter-naas/abi/commit/e49c0361f98780400980159fe3c908986a27d625))

- **nexus**: Fields and dropdowns keep their border on focus; a toast when a graph is created
  ([`6866044`](https://github.com/jupyter-naas/abi/commit/68660449aec57f144d6283666641b17ac4697870))

- **nexus**: Kit dialogs and menus behave under the keyboard; audit findings
  ([#1513](https://github.com/jupyter-naas/abi/pull/1513),
  [`36b0a49`](https://github.com/jupyter-naas/abi/commit/36b0a49c11c0135b01e3037adec56b1a36669905))

- **nexus**: Links keep the policy picked; the model catalog has a page again
  ([`302ffdf`](https://github.com/jupyter-naas/abi/commit/302ffdfeec71281437b2c06369c78965f1ba6b63))

- **nexus**: No Configure link for a feature at Access None
  ([`01cdb6e`](https://github.com/jupyter-naas/abi/commit/01cdb6e40f673baae11f0b2426287738315a8839))

- **nexus**: Platform settings' Organization picker sits before Policy, in its row
  ([`40974f2`](https://github.com/jupyter-naas/abi/commit/40974f2d673e8a690eb6bfe03be3f8af608a48a0))

- **nexus**: Platform › Users › a person is named from their account
  ([`0674286`](https://github.com/jupyter-naas/abi/commit/06742868c2c2721c6131b29cfc1e3d4a3f3bae65))

- **nexus**: Settings › Files without the section header under the page's own
  ([`bbd80af`](https://github.com/jupyter-naas/abi/commit/bbd80af324f2f5a339438d2aca44542f39eae2c1))

- **nexus**: The Features page says what it edits in one line
  ([`00b5174`](https://github.com/jupyter-naas/abi/commit/00b51745577ce2c224f862a4b04bba33e6925695))

- **nexus**: The offer editor's Models, Maps and Ontologies sections merged as three
  ([`e0910fc`](https://github.com/jupyter-naas/abi/commit/e0910fcb62301bc5fa73584525e39d0816d0077a))

- **nexus**: The Policy dropdown sits under the page's words, at its left (Features, Services,
  Modules)
  ([`c3fb8e3`](https://github.com/jupyter-naas/abi/commit/c3fb8e3f5d19533df4df91d7977ec3d7a56fa424))

### Features

- **iam**: A bound gives its container's people what it names outside it
  ([`3ceb2d8`](https://github.com/jupyter-naas/abi/commit/3ceb2d84abf39658df492e4eb9451c4f2bbdfadd))

- **nexus**: A dataset namespace is offered whole or dataset by dataset
  ([`fddd452`](https://github.com/jupyter-naas/abi/commit/fddd45224c5ec221c07ccda02cb2a7d09edf0d36))

- **nexus**: A feature given brings its Naas Abi agent; Agents brings Abi
  ([`e15e3db`](https://github.com/jupyter-naas/abi/commit/e15e3db3ef2e3fa6cd0fabe872c3bc30a2d73b42))

- **nexus**: A page each for Maps feeds and layers and Search topics
  ([`11dfb80`](https://github.com/jupyter-naas/abi/commit/11dfb801f3599bfef741d05568f2136c1fde4101))

- **nexus**: A workspace's Features pages hang under Access › Features
  ([`02e68a9`](https://github.com/jupyter-naas/abi/commit/02e68a96084823465aa97f75fd3b81dee800823e))

- **nexus**: A workspace's offer gives its files: Organization, Platform, System
  ([`5f0f1c9`](https://github.com/jupyter-naas/abi/commit/5f0f1c94af4818de3d4f44f17353758b74b5711f))

- **nexus**: A workspace's offer gives its shared graphs
  ([`58b54dd`](https://github.com/jupyter-naas/abi/commit/58b54dd0591586c836160e84745673b699e1d583))

- **nexus**: A workspace's offer gives the maps it uses without owning them
  ([`d19c700`](https://github.com/jupyter-naas/abi/commit/d19c70021f3c5807ddb6edb188737e98e524e99b))

- **nexus**: A workspace's offer names the chat models it uses, and its default
  ([`a1f6bc8`](https://github.com/jupyter-naas/abi/commit/a1f6bc8ff71aaadf52279654710092a6b6f77152))

- **nexus**: A workspace's ontologies are its offer
  ([`56b865b`](https://github.com/jupyter-naas/abi/commit/56b865b4afec608d325ad3398d20ae3a67f0ae6d))

- **nexus**: A workspace's search sources are its offer, checked by the API
  ([`4459e56`](https://github.com/jupyter-naas/abi/commit/4459e562582230784ef17afc386e0a559d7f11e8))

- **nexus**: Access levels of Nexus features and core services, a cap in the offer or a grant
  ([`899a735`](https://github.com/jupyter-naas/abi/commit/899a735561e658caed71cc29c62bb7d86392893a))

- **nexus**: Access › Features and Access › Modules choose what a workspace offers
  ([`57c959d`](https://github.com/jupyter-naas/abi/commit/57c959dbe6e3c375c8ebf611686f5de37bf1a2d1))

- **nexus**: Access › Features and Modules edit a policy picked from a dropdown
  ([`eed084f`](https://github.com/jupyter-naas/abi/commit/eed084f53053a220c9eb313e1e91ba2a06de827b))

- **nexus**: Account › Appearance offers Light and Dark, in a settings section
  ([`476282c`](https://github.com/jupyter-naas/abi/commit/476282cf468d830d0bca706b2194a11fd901423e))

- **nexus**: Agents and Skills open an instance page to create and edit
  ([`b3bd107`](https://github.com/jupyter-naas/abi/commit/b3bd1070fb6c01d551ef00434e08ec580b0d58c7))

- **nexus**: Batch changes on Features, Core Services and Modules
  ([`ee81259`](https://github.com/jupyter-naas/abi/commit/ee812599fedbb75df702697c6e4ca4f377d432ed))

- **nexus**: Components settings tables page by 20
  ([`37ac763`](https://github.com/jupyter-naas/abi/commit/37ac7636b5b6d27ede9816ae6c56543c80f7509a))

- **nexus**: Core Services; no count line above the search on Users and Core Services
  ([`1a3c107`](https://github.com/jupyter-naas/abi/commit/1a3c107149e49788e1e016a82fd89ae110d1af9b))

- **nexus**: Datasets sidebar as Ontology's; fields keep their border on focus
  ([`47df254`](https://github.com/jupyter-naas/abi/commit/47df2548e03f83a4f57d8464afaee66479e50e2c))

- **nexus**: Enable or disable module items on Agents, Apps and Workflows
  ([`591fc01`](https://github.com/jupyter-naas/abi/commit/591fc01395893ad26945ce344bd26fe5ffa5c958))

- **nexus**: Every workspace settings list laid out as Users: columns that sort and filter
  ([`166e5a7`](https://github.com/jupyter-naas/abi/commit/166e5a77b49c9bc4b0225382557d08e509f166f3))

- **nexus**: Features keeps one Access column; None takes a feature out
  ([`168568e`](https://github.com/jupyter-naas/abi/commit/168568ecdedd98dd77d635a59722aa01b630a89f))

- **nexus**: Features table: description, access explained, an Enabled checkbox, a link to each
  feature's page
  ([`11ffecc`](https://github.com/jupyter-naas/abi/commit/11ffeccc6689c5e056306828547f2e6e7b015d8d))

- **nexus**: Features: no legend, an unsaved-changes bar, the nav follows at once
  ([`4e9b6fa`](https://github.com/jupyter-naas/abi/commit/4e9b6fa626ba452ba7d1e59974107ac5441ea634))

- **nexus**: Groups sits under Users; Access lists Features, Services, Modules, Policies
  ([`00a900f`](https://github.com/jupyter-naas/abi/commit/00a900f3458ce4683309eaae370facc8fc8b6961))

- **nexus**: Modules: one row per module, its contents and items unfolded under it
  ([`5a6868d`](https://github.com/jupyter-naas/abi/commit/5a6868d8603e58a0285fb46f66716a734b6c4d57))

- **nexus**: Modules: one value in the badge, no count line above the search
  ([`5e7dbee`](https://github.com/jupyter-naas/abi/commit/5e7dbee33c9c1280b13eee13323c6e0848edac95))

- **nexus**: One design kit in components/ui, and a Theme page that shows it
  ([#1513](https://github.com/jupyter-naas/abi/pull/1513),
  [`a352481`](https://github.com/jupyter-naas/abi/commit/a35248185d32ead2f9469f2a0076e51e14497553))

- **nexus**: Organization › Access › Features, Services and Modules on "<O> access"; None denies a
  feature itself
  ([`d39650e`](https://github.com/jupyter-naas/abi/commit/d39650e0e5d38f7a21e822cbbca2a59e03bba257))

- **nexus**: Organization › Branding in the platform's sections, two logo blocks
  ([`35916e2`](https://github.com/jupyter-naas/abi/commit/35916e2f25761d79aca30d175acba3ad1c125c3c))

- **nexus**: Person pages: picture in the header, one profile section, View as first
  ([`3999104`](https://github.com/jupyter-naas/abi/commit/3999104b7f3ebdb2a746ee1b2827a23cd9734bb9))

- **nexus**: Pick the policy of the Features and Access pages in the Settings column
  ([`94b704f`](https://github.com/jupyter-naas/abi/commit/94b704f91301689d8d5f849331b9154b0f04a3ad))

- **nexus**: Platform access, what the platform offers its organizations
  ([`63aa0d2`](https://github.com/jupyter-naas/abi/commit/63aa0d252fa11032c0ccff662e3f9c61dcd7a2c7))

- **nexus**: Platform settings: Groups under Users, Features/Services/Modules in Access
  ([`bcbe4ac`](https://github.com/jupyter-naas/abi/commit/bcbe4aca5e6b8d0dd06cdd1659ec385e13f6eda5))

- **nexus**: Policies first in Access
  ([`1a0c828`](https://github.com/jupyter-naas/abi/commit/1a0c828caef1ecd353f6a3205df577e5cbd892bb))

- **nexus**: Search the Settings column; the Features sub-group behind a rule
  ([`3ea8136`](https://github.com/jupyter-naas/abi/commit/3ea81366701004507668a4d259adfc9799ad8167))

- **nexus**: Services gets its own icon; Models leaves the nav with the chat
  ([`f3d93a0`](https://github.com/jupyter-naas/abi/commit/f3d93a0a625209a40054503c8731d482b2ca88c6))

- **nexus**: Settings column hover tips and shorter page descriptions
  ([`d48f35a`](https://github.com/jupyter-naas/abi/commit/d48f35a10909d4682c8e30699f6a94587d07b420))

- **nexus**: Settings column: the sidebar's icons, level pickers at page size
  ([`59f94d9`](https://github.com/jupyter-naas/abi/commit/59f94d93a3fad0df6e4ee782cb0c2883acd871dc))

- **nexus**: Settings › Datasets selects datasets of an unfolded namespace
  ([`a777865`](https://github.com/jupyter-naas/abi/commit/a777865407764b3d3695b578efb15f2e8cb9d4f9))

- **nexus**: Settings › Datasets unfolds each namespace's datasets
  ([`9ece275`](https://github.com/jupyter-naas/abi/commit/9ece2750b78688bb1b1c129728c0bbf232945dcc))

- **nexus**: Settings › Datasets: the dataset namespaces a workspace uses, in its offer
  ([`5a62dbc`](https://github.com/jupyter-naas/abi/commit/5a62dbc10af05ef5d505b44b6e8bd7cc42bf3f29))

- **nexus**: Settings › Features laid out as Users: search, columns that sort and filter, pages,
  export
  ([`b6c3d6b`](https://github.com/jupyter-naas/abi/commit/b6c3d6b3e9581803d3c7af2f0882db76be2355d0))

- **nexus**: Settings › Files is a table, as the other pages
  ([`50a6195`](https://github.com/jupyter-naas/abi/commit/50a6195f56b86d1912adedee089f1cb3c6ac131d))

- **nexus**: The Configuration tab shows and changes a workspace's ontologies
  ([`6ff76ee`](https://github.com/jupyter-naas/abi/commit/6ff76ee8acfc2e617ad5e60d6c6cd658b03949f3))

- **nexus**: The creation pages share one layout
  ([`4be3bd9`](https://github.com/jupyter-naas/abi/commit/4be3bd9481ada6696dcbcde04eae1d3b882defa5))

- **nexus**: The desk wallpaper zooms out to 50%; the wheel zooms only with Ctrl
  ([`c0de7a6`](https://github.com/jupyter-naas/abi/commit/c0de7a683b402c82ebf8ecfca75b50c8f99ae1d1))

- **nexus**: The three General pages share one layout
  ([`8a69004`](https://github.com/jupyter-naas/abi/commit/8a69004b1b1afb4b6ba1241962b8f97b1da237a1))

- **nexus**: The workspace offer is edited from its settings pages, not the policy's Configuration
  tab
  ([`4bf07d5`](https://github.com/jupyter-naas/abi/commit/4bf07d5c07627ed8a8c7cfd0ce2d97725102a330))

- **nexus**: View as opens a modal, and says why when it is not possible
  ([`7b58cfc`](https://github.com/jupyter-naas/abi/commit/7b58cfc4c1e1d107468902dbaae3a571f3ee3ad4))

- **nexus**: Workspace Settings has a Features page and a Files page
  ([`2e4c21a`](https://github.com/jupyter-naas/abi/commit/2e4c21a4cfd930ce025cc28c89d55bb184b70497))

- **nexus**: Workspace › General saves everything with one Save, kept until then
  ([`655a8b1`](https://github.com/jupyter-naas/abi/commit/655a8b18a65a62a4a2679eaaf38c02329c0ec09c))

- **view-as**: Say why no workspace may be viewed (GET /api/iam/view-as/eligibility)
  ([`0b364a0`](https://github.com/jupyter-naas/abi/commit/0b364a00083561638f6ac1f5f8792ca5b41f020d))

- **workspaces**: Read a member's profile at the workspace (GET …/members/{user_id}/profile)
  ([`81f03d6`](https://github.com/jupyter-naas/abi/commit/81f03d65e0ebeafcd3a5339e30f0eea31a2630a0))

### Refactoring

- **nexus**: An organization skill is no longer switched per workspace
  ([`3c82bb7`](https://github.com/jupyter-naas/abi/commit/3c82bb728444f25af34c1a0340af31d3ab482b3a))

- **nexus**: Documents, Sheets and Slides share one tree, gallery, project menu and status bar
  ([#1513](https://github.com/jupyter-naas/abi/pull/1513),
  [`9e2b3e8`](https://github.com/jupyter-naas/abi/commit/9e2b3e87c268bcc5b442517e9c230b4336b8f490))

- **nexus**: Every app menu bar uses the kit menu
  ([#1513](https://github.com/jupyter-naas/abi/pull/1513),
  [`856eb7f`](https://github.com/jupyter-naas/abi/commit/856eb7f62aff805878fbe224f1e61e34e1a9414a))

- **nexus**: Graph and Ontology toasts use the kit toast
  ([#1513](https://github.com/jupyter-naas/abi/pull/1513),
  [`13abc84`](https://github.com/jupyter-naas/abi/commit/13abc84754e4d17320bfa95d59aa57664235156b))

- **nexus**: One dialog for every modal, no browser alert or confirm
  ([#1513](https://github.com/jupyter-naas/abi/pull/1513),
  [`549a4d8`](https://github.com/jupyter-naas/abi/commit/549a4d8b8ab4d1c9c15c4735991173ed2896adf3))

- **nexus**: One saving rule and batch changes on the Features pages
  ([`b9df5f2`](https://github.com/jupyter-naas/abi/commit/b9df5f2333f8933918d4a603e3f9fe2e34655db5))

- **nexus**: One skeleton for the Workspace settings › Features pages
  ([`420cf36`](https://github.com/jupyter-naas/abi/commit/420cf3688815c7f4fcac463454ec1a04b2e605d8))

- **nexus**: Retire /api/workspaces/{id}/platform-files, Settings › Files writes the offer
  ([`0a45735`](https://github.com/jupyter-naas/abi/commit/0a457354bc4f14da6adf6b12eb4b7fe82f1ce610))

- **nexus**: The Data explorer and System pages use the kit
  ([#1513](https://github.com/jupyter-naas/abi/pull/1513),
  [`cb2a2b9`](https://github.com/jupyter-naas/abi/commit/cb2a2b96757a84ae8050de775102eca79dd0fe30))

- **nexus**: The table of Settings › Users as a shared settings table
  ([`2ae842a`](https://github.com/jupyter-naas/abi/commit/2ae842aa3c0b93d35cb659e152ba69beccfd607c))

### Testing

- **nexus**: The Theme page renders every section of the kit
  ([#1513](https://github.com/jupyter-naas/abi/pull/1513),
  [`f18ff7a`](https://github.com/jupyter-naas/abi/commit/f18ff7ad4e329c1b8d4fe2261255fc9982de5d89))

- **nexus**: Web search is a read by POST in a view
  ([`5acc912`](https://github.com/jupyter-naas/abi/commit/5acc9122c7bf8555df45ddd4db472e9323aaf578))


## v7.6.0 (2026-11-26)


## v7.5.1 (2026-11-25)

### Bug Fixes

- **nexus**: A person's add buttons say what they add, Scope columns, an offer shown at once
  ([`17ed6ce`](https://github.com/jupyter-naas/abi/commit/17ed6ceb13f6aaf1b2f8325656a8ec4accc000bc))

- **nexus**: The access pages ask before what cannot be undone, and leave a group owned above alone
  ([`c8acf87`](https://github.com/jupyter-naas/abi/commit/c8acf872270cab14d0072e24059bbc1f84e5bceb))


## v7.5.0 (2026-11-25)

### Bug Fixes

- **nexus**: A group's Info without the Owned by field (its owner is under its name)
  ([`a643f15`](https://github.com/jupyter-naas/abi/commit/a643f153abccd5474e4b48cf7108f82bc7ca1ef4))

- **nexus**: A person's Info without the ID field (their id is under their name)
  ([`4058519`](https://github.com/jupyter-naas/abi/commit/405851931fa2ccc59c457d72325d61e1fc119693))

### Features

- **nexus**: A group's description on its page
  ([`3303d47`](https://github.com/jupyter-naas/abi/commit/3303d475f00f4ab80c362a0b715937188368644b))

- **nexus**: The access model's groups say what they are for
  ([`5183a9e`](https://github.com/jupyter-naas/abi/commit/5183a9e82cf6b28077b8b99032cdeab7994ef582))


## v7.4.0 (2026-11-25)

### Bug Fixes

- **nexus**: A group page's member changes reach what follows them; members named by their accounts
  ([`065cb8d`](https://github.com/jupyter-naas/abi/commit/065cb8dc4e61397dea397f33ce1af4c0a0293c81))

- **nexus**: A member through a membership group is related to their organization
  ([`d58c788`](https://github.com/jupyter-naas/abi/commit/d58c78870d9460e877b023128ca61752678cb508))

- **nexus**: A policy's sub-policies apart from its description in Info
  ([`f7defd9`](https://github.com/jupyter-naas/abi/commit/f7defd99a041ebe7ae3ee82772d87a6b54c658bc))

- **nexus**: Settings is no switch of an offer
  ([`a63ec5d`](https://github.com/jupyter-naas/abi/commit/a63ec5d1cd46062b7fbbcc1ef7bc56dc02fd89fb))

- **nexus**: The app waits for the workspaces before it shows
  ([`4d5fbb1`](https://github.com/jupyter-naas/abi/commit/4d5fbb185c7a03984d9ac07916a3b5378412a64e))

- **nexus-web**: The organization's Settings tab reads Organization
  ([`7c0ad79`](https://github.com/jupyter-naas/abi/commit/7c0ad7909c0cd7380f26297af27adea02ede2172))

### Features

- **iam**: An organization's admin holds no level
  ([`6f027d8`](https://github.com/jupyter-naas/abi/commit/6f027d89764bf6e82e9b99acafd804573e56e3b9))

- **nexus**: A group's fields as Settings shows them, its policies before its members
  ([`107bbbc`](https://github.com/jupyter-naas/abi/commit/107bbbcccb5898981a04738ed4e1e147d84dfb9c))

- **nexus**: A group's members say when they joined it
  ([`81b5f9a`](https://github.com/jupyter-naas/abi/commit/81b5f9a17b207b5fd12357ec376e1ee41afae89f))

- **nexus**: A group's page in three sections, and Create group opens one
  ([`65c5236`](https://github.com/jupyter-naas/abi/commit/65c52367e34b52eb967f88c984186911aca64990))

- **nexus**: A member's Role at a workspace, shown in Users and changed on their page
  ([`df640e2`](https://github.com/jupyter-naas/abi/commit/df640e217019615a6b54a785d7bb43bb9f72b59c))

- **nexus**: A person's page manages their workspaces, groups and policies
  ([`a48b228`](https://github.com/jupyter-naas/abi/commit/a48b2282d8ee1756f63e617bcd431ed54c639519))

- **nexus**: A policy's Held by after its Configuration, its validity at the section's top
  ([`a203f68`](https://github.com/jupyter-naas/abi/commit/a203f688d65abf2a930e9012b45646cc99b16bb9))

- **nexus**: A policy's page: Discard changes in the header, no Cancel
  ([`776e9ff`](https://github.com/jupyter-naas/abi/commit/776e9ffd1864195de2db81ec31c2190ca8d3f114))

- **nexus**: A policy's page: Held by under its name, its sub-policies counted
  ([`3357be0`](https://github.com/jupyter-naas/abi/commit/3357be0ebd9411e24537855d37681b5712a76834))

- **nexus**: A policy's page: its offer as Configuration, Attach from the header
  ([`830f069`](https://github.com/jupyter-naas/abi/commit/830f069156478609687dc80a182b62bafd5732f5))

- **nexus**: A workspace shows the features it offers, to everyone
  ([`c6dff61`](https://github.com/jupyter-naas/abi/commit/c6dff616bdd044d71b14f09baed7e4ed7817b102))

- **nexus**: Access lists page by 20; Policies reads every page itself
  ([`799e9ae`](https://github.com/jupyter-naas/abi/commit/799e9ae45d0e8f5c6e396864b1faed9a44f9527d))

- **nexus**: An instance's page is shown alone, and opens at once
  ([`ddbd457`](https://github.com/jupyter-naas/abi/commit/ddbd457b0e6ecde9494b7c2a021a4f28cf4d94e2))

- **nexus**: An instance's page opens on its name, then its sections, as Settings shows them
  ([`456ac5d`](https://github.com/jupyter-naas/abi/commit/456ac5d126b5d24ff595a5cb60e14b26ae82212d))

- **nexus**: Joined, Role in the organization's and the platform's Users, org admins write shared
  graphs
  ([`0fd944e`](https://github.com/jupyter-naas/abi/commit/0fd944ed471d5c36901e294f9f24642c0ea51c78))

- **nexus**: Role at an organization and on the platform; Invite user adds or invites
  ([`a240dad`](https://github.com/jupyter-naas/abi/commit/a240dad604f201acc61963d210b944795917ed26))

- **nexus**: The access move drops the admins groups another role already gives
  ([`fce5da1`](https://github.com/jupyter-naas/abi/commit/fce5da137ba74fc8dd7b0759d7f068fbb41d2399))

- **nexus**: Users lists page by 20, their people first and roles after
  ([`3a78303`](https://github.com/jupyter-naas/abi/commit/3a783030bc2e62b9c5fe50d2f6d8b577bda1540f))

- **nexus**: Workspace settings drop Data Export and Secrets
  ([`1430f75`](https://github.com/jupyter-naas/abi/commit/1430f7583f0de84dd5b653ea6a9af5f5586d4ab3))

- **nexus-web**: Add people adds an existing person at once; Users drops IdP groups and Levels
  ([`22a60f5`](https://github.com/jupyter-naas/abi/commit/22a60f576b7195c8ccb31b06e69bb813cb6b6a19))

- **nexus-web**: Add people opens a dialog, with Create user when nobody matches
  ([`936db21`](https://github.com/jupyter-naas/abi/commit/936db216d7c84f84c1c8c9bd358c3e4d25087ae3))

- **nexus-web**: Workspace settings › Users sorts and filters by column, as Platform's
  ([`b9c9661`](https://github.com/jupyter-naas/abi/commit/b9c9661fc4c8f854dae0d2184f0149c61ba23bf4))

### Performance Improvements

- **nexus**: A workspace's members are read from it, not from the whole deployment
  ([`7f52979`](https://github.com/jupyter-naas/abi/commit/7f52979395c98b2b07831cce0a1f6a8a31259fe5))


## v7.3.1 (2026-11-23)

### Bug Fixes

- **nexus-web**: Bind Settings resources as soon as the session is confirmed
  ([#1606](https://github.com/jupyter-naas/abi/pull/1606),
  [`ffc15b2`](https://github.com/jupyter-naas/abi/commit/ffc15b279580da35112093119fb69c0e9c9fe4b5))

- **nexus-web**: Keep page state across the session read of a page load
  ([#1607](https://github.com/jupyter-naas/abi/pull/1607),
  [`aca927d`](https://github.com/jupyter-naas/abi/commit/aca927de2162e28cc5370716897465b5f7c52856))

- **nexus-web**: Keep permission reads across the session read of a page load
  ([#1605](https://github.com/jupyter-naas/abi/pull/1605),
  [`d5f6995`](https://github.com/jupyter-naas/abi/commit/d5f699502043cc96b5d7670d4ec80eb7bf408976))

- **nexus-web**: Keep Settings resources once the session is confirmed
  ([#1606](https://github.com/jupyter-naas/abi/pull/1606),
  [`2b49538`](https://github.com/jupyter-naas/abi/commit/2b49538c6928ae3c20ef0967d127932d2d33aea7))

- **nexus-web**: Keep unknown service names on the generic data view
  ([#1609](https://github.com/jupyter-naas/abi/pull/1609),
  [`132919c`](https://github.com/jupyter-naas/abi/commit/132919c62bf5ec252188f989987156b40533ff10))

### Performance Improvements

- **nexus**: Batch Settings access summaries and bound lists
  ([#1608](https://github.com/jupyter-naas/abi/pull/1608),
  [`9e098dc`](https://github.com/jupyter-naas/abi/commit/9e098dca5f22fd79859faa444b2b2c0afc7df569))

- **nexus-web**: Defer inactive Settings views and bound polling
  ([#1609](https://github.com/jupyter-naas/abi/pull/1609),
  [`2180252`](https://github.com/jupyter-naas/abi/commit/21802527b4816fd8d5843fafd83f83e15bc4709c))

- **nexus-web**: Keep Settings page state across navigation
  ([#1607](https://github.com/jupyter-naas/abi/pull/1607),
  [`e69e64b`](https://github.com/jupyter-naas/abi/commit/e69e64b50448fd1900260d94668e1103fb87a749))

- **nexus-web**: Share permission reads by session and scope
  ([#1605](https://github.com/jupyter-naas/abi/pull/1605),
  [`21702b8`](https://github.com/jupyter-naas/abi/commit/21702b8db3e0536e8b8deb20537c5a7d97f0de5f))

- **nexus-web**: Share Settings resource reads by explicit policy
  ([#1606](https://github.com/jupyter-naas/abi/pull/1606),
  [`d5d6209`](https://github.com/jupyter-naas/abi/commit/d5d62098d82cf4b51f9564dbdec3fa51cb4df00c))


## v7.3.0 (2026-11-23)

### Bug Fixes

- **nexus**: Config.yaml's level_features reaches the Nexus settings
  ([`5b7a2fb`](https://github.com/jupyter-naas/abi/commit/5b7a2fbfda46670705af0afccfdf0c9c9a2bb5cb))

### Features

- **nexus**: A deployment sets the features of the Viewer and Member levels
  ([`413a249`](https://github.com/jupyter-naas/abi/commit/413a2491cf6bc1792b81ce54f1483cf7df942f8e))


## v7.2.0 (2026-11-23)

### Bug Fixes

- **nexus**: The role features move skips scopes of the new model
  ([`b427bc9`](https://github.com/jupyter-naas/abi/commit/b427bc9fe8016e6023cfedab90fd76f6098ee590))

- **nexus**: The sets' move skips grants at ${my workspaces}; a new install's first start records
  every move
  ([`44eecff`](https://github.com/jupyter-naas/abi/commit/44eecffbc3bac5dc946b915d5ea129c0974b8c61))

- **nexus**: The Settings measure script is executable; a view answers capabilities by scope
  ([`4395b3a`](https://github.com/jupyter-naas/abi/commit/4395b3a2e2f0c6ab575fbdc4c382b69e79035802))

- **nexus-api**: Keep Settings cache authorization fresh (#1604)
  ([#1612](https://github.com/jupyter-naas/abi/pull/1612),
  [`d4dcbc3`](https://github.com/jupyter-naas/abi/commit/d4dcbc370900a6313d58ed65bc976dd4ef88f35d))

- **nexus-api**: Write an offer section past 100 items in parts
  ([#1587](https://github.com/jupyter-naas/abi/pull/1587),
  [`edaaff3`](https://github.com/jupyter-naas/abi/commit/edaaff330ec7990c5b5cdabd3e68b2bf4b940140))

### Features

- **nexus**: A workspace's lists show what it offers, for everyone
  ([`d12dc91`](https://github.com/jupyter-naas/abi/commit/d12dc91e4e5ad0e3fb628ed2940e57582b32de8c))

- **nexus**: Convert the legacy drive flags in the access move
  ([#1587](https://github.com/jupyter-naas/abi/pull/1587),
  [`0f0317f`](https://github.com/jupyter-naas/abi/commit/0f0317f1258e40b7a272c7280eaec51f148ff57c))

- **nexus**: Move per-person attachments to the groups model at start
  ([#1587](https://github.com/jupyter-naas/abi/pull/1587),
  [`d04e52f`](https://github.com/jupyter-naas/abi/commit/d04e52f634b2d0c9404d27bd413491fc7fab56de))

- **nexus**: Platform Files setting per workspace, routes, web control and module check
  ([#1590](https://github.com/jupyter-naas/abi/pull/1590),
  [`ce0a034`](https://github.com/jupyter-naas/abi/commit/ce0a034ffefc02462d92c4db739844dfcddd3453))

- **nexus**: The access move applies at start and reports after
  ([`109d384`](https://github.com/jupyter-naas/abi/commit/109d38497dbfdf072e2ebdd543c69f17b0e97d35))

- **nexus-api**: Ceilings as allow-lists, model sets, capability groups, no self-made organizations
  ([#1586](https://github.com/jupyter-naas/abi/pull/1586),
  [`de93749`](https://github.com/jupyter-naas/abi/commit/de93749842279f497a762f1568d6e2f3ba04b130))

- **nexus-api**: Levels as groups, generic level policies, no Owner
  ([#1585](https://github.com/jupyter-naas/abi/pull/1585),
  [`2b3658c`](https://github.com/jupyter-naas/abi/commit/2b3658c8b9fbf91bc0e0643b3b48864d861a9e54))

- **nexus-api**: People flows give a level and groups at the platform, org and workspace
  ([#1589](https://github.com/jupyter-naas/abi/pull/1589),
  [`48da1d2`](https://github.com/jupyter-naas/abi/commit/48da1d27c18f90a76098a0dc2fb0c67abed515ac))

- **nexus-api**: Platform Files given with the workspace, legacy drive flags kept for conversion
  ([#1590](https://github.com/jupyter-naas/abi/pull/1590),
  [`6733917`](https://github.com/jupyter-naas/abi/commit/6733917a810a77e73f9ac2e483974d7ff369fbfc))

- **nexus-api**: Workflow runners attached at ${my workspaces}
  ([#1586](https://github.com/jupyter-naas/abi/pull/1586),
  [`451d1c2`](https://github.com/jupyter-naas/abi/commit/451d1c28927157968eafd6e6c41ef6b69230aa21))

- **nexus-web**: Align the access model with S2's groups, admin refusal at the picker
  ([#1588](https://github.com/jupyter-naas/abi/pull/1588),
  [`bf68dab`](https://github.com/jupyter-naas/abi/commit/bf68dabf88d8a492f2ebf5ea1438d90e302fb9ff))

- **nexus-web**: Groups-first access, workspace offer editor, built-ins hidden, Platform admin
  ([#1588](https://github.com/jupyter-naas/abi/pull/1588),
  [`be7050b`](https://github.com/jupyter-naas/abi/commit/be7050bdbc6f557af13811d481ffb240ae9ab193))

- **nexus-web**: People forms give a level, admin toggles and capability groups
  ([#1589](https://github.com/jupyter-naas/abi/pull/1589),
  [`4de8713`](https://github.com/jupyter-naas/abi/commit/4de87138416d65989106ba18c2bf9e0d17e7dc1d))

- **nexus-web**: Show settings pages while their permission reads answer
  ([`e777cf5`](https://github.com/jupyter-naas/abi/commit/e777cf5a98067c90e4d2c3299bffb9560162df21))

### Testing

- **nexus-api**: Give the twin-merge tests a store clock that only moves forward
  ([#1589](https://github.com/jupyter-naas/abi/pull/1589),
  [`02ccb65`](https://github.com/jupyter-naas/abi/commit/02ccb655ed8347033fba0b693835185f56e76762))

- **nexus-web**: Add a Settings navigation baseline (#1603)
  ([#1611](https://github.com/jupyter-naas/abi/pull/1611),
  [`d5ca24c`](https://github.com/jupyter-naas/abi/commit/d5ca24c7f3f25328fd49e5021c8e1ef5cef7d1a5))


## v7.1.0 (2026-11-20)

### Bug Fixes

- **nexus**: Seeds make only the configured people no provider signs in yet
  ([#1570](https://github.com/jupyter-naas/abi/pull/1570),
  [`b29a328`](https://github.com/jupyter-naas/abi/commit/b29a328c01462b050025c6ad3a94611c6674b00e))

- **nexus**: Settings scopes go by what they are
  ([`a93ed89`](https://github.com/jupyter-naas/abi/commit/a93ed8902e7150a4021dbbb117fe3adba6ed6456))

- **nexus-web**: Add people keeps focus after a pick, aria-controls only while open
  ([#1569](https://github.com/jupyter-naas/abi/pull/1569),
  [`d0d178b`](https://github.com/jupyter-naas/abi/commit/d0d178b5f5c6357f16cf231b007fcaf344d86e08))

- **nexus-web**: Drives sits under Resources in Platform Settings
  ([`9819e8c`](https://github.com/jupyter-naas/abi/commit/9819e8c2d2eea2655a700392d93c4dc118d3bc42))

- **nexus-web**: Help opens to every workspace member, whatever features they hold
  ([`ba23bf8`](https://github.com/jupyter-naas/abi/commit/ba23bf80efc8d3958128ef5c1a2930dac1ccda11))

- **nexus-web**: Platform Settings > Users shows no IAM ID column
  ([`6d9ea32`](https://github.com/jupyter-naas/abi/commit/6d9ea321e332ef476331ab2b5e1a830304f917c5))

- **nexus-web**: The avatar opens Account settings, as #1581 has it
  ([`59d8c3c`](https://github.com/jupyter-naas/abi/commit/59d8c3ccf05b000ace6eba46d10268831b4a8032))

- **nexus-web**: The settings refactor of #1581 beside the account menu and Analytics
  ([`034e404`](https://github.com/jupyter-naas/abi/commit/034e40414cc504c21008d042057761904caea68e))

- **people**: A link keeps the person's org profile; the identity graph sync holds no connection
  while IAM answers
  ([`75f2b36`](https://github.com/jupyter-naas/abi/commit/75f2b36db8ef8be72c7cf1e786111413ecd8039c))

- **people**: Count an address once whatever the case of its stored email
  ([#1566](https://github.com/jupyter-naas/abi/pull/1566),
  [`274dea9`](https://github.com/jupyter-naas/abi/commit/274dea9781dcdf4138d7b64d8e9ee7f3c89455d1))

- **people**: Link the person a creation collides with; ADR for invited rows
  ([`d2db0f3`](https://github.com/jupyter-naas/abi/commit/d2db0f3b49e130a41aa82b8997c28feadd5f9cb9))

- **tools,cli**: Agent admin invite tools and the CLI on the people routes
  ([`ed60399`](https://github.com/jupyter-naas/abi/commit/ed60399ef1810a5662999922243ca2ec2f460032))

### Features

- **accounts**: The platform invite makes a real invited account
  ([`5b441d6`](https://github.com/jupyter-naas/abi/commit/5b441d69868fff19dabf9b3bcbc1fdbd3d65e4e7))

- **iam**: Derive each organization's directory from role attachments
  ([`90425a7`](https://github.com/jupyter-naas/abi/commit/90425a784b8e5ed0799f996390d0e77005d54d3b))

- **nexus**: Configured users are invited people of their provider
  ([#1570](https://github.com/jupyter-naas/abi/pull/1570),
  [`ed6a47d`](https://github.com/jupyter-naas/abi/commit/ed6a47db2f75ae30f918a880c0e45674b2ce5afc))

- **nexus**: Infrastructure is a Settings category, Layers and Diagrams
  ([`75c5eef`](https://github.com/jupyter-naas/abi/commit/75c5eef707f668b1adf4b151f32f29a9b8fef4f8))

- **nexus**: Org directory in member lists, workspace member search and add, invites on the people
  service
  ([`ef998cf`](https://github.com/jupyter-naas/abi/commit/ef998cf6406e6c37d51c7ebb71ce7b262107b958))

- **nexus**: Pending invitations become invited users
  ([#1570](https://github.com/jupyter-naas/abi/pull/1570),
  [`6ec2bd5`](https://github.com/jupyter-naas/abi/commit/6ec2bd50163bbb4f55784577c234072d4ba864de))

- **nexus-web**: Access lists look like Platform Settings > Users
  ([`386498f`](https://github.com/jupyter-naas/abi/commit/386498f8009c0c3fdbaeb7c173b37cc2866c81c5))

- **nexus-web**: Add people by search, shared create-user form, Invited status
  ([#1569](https://github.com/jupyter-naas/abi/pull/1569),
  [`29aa4f0`](https://github.com/jupyter-naas/abi/commit/29aa4f05b93b00c5c9f9166395bab6eaa0246221))

- **nexus-web**: Switch organization and workspace atop the Settings column
  ([`4e2ae51`](https://github.com/jupyter-naas/abi/commit/4e2ae51e4c42d5598f5afe45945368c1c57f553e))

- **nexus-web**: Workspace and organization Members become Users
  ([`54f1778`](https://github.com/jupyter-naas/abi/commit/54f177832994dbadc6d901ad28cc85bd063765a6))

- **org**: Remove someone with workspace access only from the organization
  ([#1566](https://github.com/jupyter-naas/abi/pull/1566),
  [`fe2fc4b`](https://github.com/jupyter-naas/abi/commit/fe2fc4bfe5a3bc426a4afcdff6b63e51243d3166))

- **people**: PeopleService creates or links platform users
  ([`255501b`](https://github.com/jupyter-naas/abi/commit/255501b13dd96d9bac2050c780f6d013c651ed98))

- **people**: Users.status invited → active, activated at the first sign-in
  ([`b960aaa`](https://github.com/jupyter-naas/abi/commit/b960aaa6062a226805bbbc35ea943f42873eb21a))

- **people**: Wire the people service into the member routes and tools
  ([#1566](https://github.com/jupyter-naas/abi/pull/1566),
  [`0bbb838`](https://github.com/jupyter-naas/abi/commit/0bbb83866653b76bdc39a4038186e0cb68739bcb))

### Performance Improvements

- **iam**: One org's directory names only that org's people
  ([`4d01695`](https://github.com/jupyter-naas/abi/commit/4d016955cfc35861cd77eb2e458707d3f9b47a2d))

### Refactoring

- **nexus-web**: One search picker for Files and the Settings switchers
  ([`598b614`](https://github.com/jupyter-naas/abi/commit/598b614e237c5bb0ea391f9054ca9a91bd037f1c))

### Testing

- **nexus-web**: Platform Settings lists Drives under Resources
  ([`67d7615`](https://github.com/jupyter-naas/abi/commit/67d7615dc4f32b563771b155b2b559b8169c9315))


## v7.0.0 (2026-11-20)

### Bug Fixes

- **analytics**: A database fault skips no event; the cursor never moves forward on a rewind
  ([`c2f587c`](https://github.com/jupyter-naas/abi/commit/c2f587ccdb9b121cdea93d93ad6dcca986f1e3f7))

- **analytics**: A workspace pick lets go of a user who is not in it; filter menus close on Escape
  or Tab with focus back on their button, and are labelled
  ([`a27a014`](https://github.com/jupyter-naas/abi/commit/a27a0148afd8874a13083febc26fdfd8a299cb4e))

- **analytics**: Clean the legacy files only once a rolling deploy is over
  ([`78b97a0`](https://github.com/jupyter-naas/abi/commit/78b97a0a4a000f7040d86416cc08c059726e0e73))

- **analytics**: Filters read workspaces, users, then periods; the workspace filter is searchable
  like the user one
  ([`cddc02f`](https://github.com/jupyter-naas/abi/commit/cddc02fa3eceac66729f28c8a8c4476b5371d842))

- **analytics**: Hand a failed batch back off the event loop
  ([`8cd2572`](https://github.com/jupyter-naas/abi/commit/8cd25723eeb0b966d0ca02774d462ea0cebb1c1d))

- **analytics**: Heal lost batches, bound the ingest, register the tables
  ([`449328d`](https://github.com/jupyter-naas/abi/commit/449328d666c1e67ce43a1923b73909e0382c6cc7))

- **analytics**: No event stalls the rollups; every legacy event is replayed before deletion
  ([`7a736f9`](https://github.com/jupyter-naas/abi/commit/7a736f994d080d81915fac9ead4f5d254cce5c9a))

- **analytics**: One IAM pass per scope under concurrent cold reads; right 404 detail
  ([`3702388`](https://github.com/jupyter-naas/abi/commit/370238876181963408e426f384662b08629394ef))

- **analytics**: Retry a failed backfill at upkeep, not at the next process start
  ([`4d6cce6`](https://github.com/jupyter-naas/abi/commit/4d6cce6064aa21d428bde8ffc764b827197f8241))

- **analytics**: The user filter sits before the period buttons
  ([`0ff1eb5`](https://github.com/jupyter-naas/abi/commit/0ff1eb5310bed0b2dfcbb861bb7b8f07586c5b6c))

- **files**: The Files URL no longer drops a navigation or swallows Back
  ([#1576](https://github.com/jupyter-naas/abi/pull/1576),
  [`f43da5b`](https://github.com/jupyter-naas/abi/commit/f43da5bef3a080d5246bd9b21de2a8bbeb8ef902))

- **nexus**: Skip an ADD COLUMN migration once its columns exist
  ([`3891b69`](https://github.com/jupyter-naas/abi/commit/3891b691928f82d9d89b1f722d0329d03e4af200))

- **nexus-web**: Analytics data hook never shows another resource's data
  ([`9209252`](https://github.com/jupyter-naas/abi/commit/92092529b01250b4220de64f1f4037840c86bfa2))

### Chores

- **nexus-web**: Remove the Analytics app; /analytics leads to the organization's section
  ([`ba94100`](https://github.com/jupyter-naas/abi/commit/ba94100b8c17b47dc88bf2241ce6aad9a90db0b3))

### Documentation

- **analytics**: The app's removal in the ADR, the release notes and the IAM guide
  ([`2b5a617`](https://github.com/jupyter-naas/abi/commit/2b5a617cc5d711dd1b632fc236948e789064e337))

### Features

- **analytics**: Delete the legacy object-storage files once the backfill is done
  ([`41ebec8`](https://github.com/jupyter-naas/abi/commit/41ebec8b8cce00aab56c3489617f144d6c11ead3))

- **analytics**: Every member's events are recorded and rolled up
  ([`2fca15b`](https://github.com/jupyter-naas/abi/commit/2fca15b510e50ae670ce903418598c101084cc68))

- **analytics**: Organization and workspace analytics, scoped by IAM
  ([`439fb8a`](https://github.com/jupyter-naas/abi/commit/439fb8a196c9c4f29499d27c17d027e6e6c52143))

- **analytics**: SQL rollups and scoped reads behind two ports
  ([`060dc58`](https://github.com/jupyter-naas/abi/commit/060dc58788a83486670c2495ba5835c36e657659))

- **chat**: Keep a message's feedback and tools beside it
  ([`8e282f6`](https://github.com/jupyter-naas/abi/commit/8e282f6b9815ada299f22cc1138345debdc4513e))

- **chat**: Save a like or dislike through the chat's own route
  ([`0b266ae`](https://github.com/jupyter-naas/abi/commit/0b266ae7f3d31a825ef6358b602a49f3ca22453c))

- **nexus-web**: Analytics sections in Organization and Workspace settings
  ([`424513b`](https://github.com/jupyter-naas/abi/commit/424513b27ec8cde90d5d3316b2b680c9f1de4eea))

- **nexus-web**: Organization timezone in Organization settings › General
  ([`670c639`](https://github.com/jupyter-naas/abi/commit/670c639fa787c3a076f7597108867923ab74b525))

- **nexus-web**: Scoped analytics components and data hook
  ([`f87ba2a`](https://github.com/jupyter-naas/abi/commit/f87ba2a7cef22c18b4c009ccd58ea95e45b4171d))

- **organizations**: An organization has a time zone
  ([`e1c0e1f`](https://github.com/jupyter-naas/abi/commit/e1c0e1ff102486645f3caaa836c15542c4269c97))

### Performance Improvements

- **analytics**: The message facts pass is set-based and keeps its claim while it runs
  ([`62304e6`](https://github.com/jupyter-naas/abi/commit/62304e649552af0b8a2ea4ad085936896ce33ae7))

- **analytics**: The overview reads its five figures at the same time; pages count users per page
  from per-user sums
  ([`02205f5`](https://github.com/jupyter-naas/abi/commit/02205f5580af818c224462bb7e4a99e941b59d84))

### Refactoring

- **analytics**: Remove the platform-wide reads, the rebuild and the JSON store
  ([`1f2db1e`](https://github.com/jupyter-naas/abi/commit/1f2db1e6f4ddfce745dc7a62b322e55106d6d06b))

### Breaking Changes

- **analytics**: The platform-wide GET /api/analytics/* routes are removed; analytics are read under
  /api/organizations/{org_id}/analytics and /api/workspaces/{workspace_id}/analytics.


## v6.0.0 (2026-11-19)

### Bug Fixes

- **files**: A navigation into the open view keeps its folder when the page mounts
  ([`e54d26e`](https://github.com/jupyter-naas/abi/commit/e54d26ec0587ed03856ec281d62f170992a21fa4))

- **files**: Back keeps the folder; URL follows Back/Forward, View-as and dotted folders
  ([`65117ad`](https://github.com/jupyter-naas/abi/commit/65117ad82c05b1e40aaa7cd18e97f2312ddcd279))

- **files**: Dropping a file uploads it instead of opening it; empty-state buttons follow the accent
  ([`f80dc5c`](https://github.com/jupyter-naas/abi/commit/f80dc5c59a246664d5e20bd4866eb62d693d1be3))

- **files**: Switching view after a tree, starred or link navigation lists the new view
  ([`d3b0c1f`](https://github.com/jupyter-naas/abi/commit/d3b0c1fbe38c6b0d3f8debadc08d97603f512f3c))

- **files**: The sidebar tree asks for a folder once, not once per effect
  ([`0da2518`](https://github.com/jupyter-naas/abi/commit/0da2518d96dd19c891a248f8ecfa440d7d3fe511))

- **files**: The sidebar tree drops its cache on a workspace switch only
  ([`95d915a`](https://github.com/jupyter-naas/abi/commit/95d915ac4e7ab8f6baa552f4fbe89b2627176cac))

### Chores

- **web**: Restore runtime-config.js, committed by mistake in f80dc5c59
  ([`c1c9d3b`](https://github.com/jupyter-naas/abi/commit/c1c9d3b32b1ec94d27b4685b80e5f6b702b1da83))

### Documentation

- **files**: Name the views My Files, Workspace Files... in agent text and docstrings
  ([#1530](https://github.com/jupyter-naas/abi/pull/1530),
  [`3354156`](https://github.com/jupyter-naas/abi/commit/3354156156cc0d5677dfd91d391a129c00ead965))

### Features

- **files**: Drive and View dropdowns, views renamed, synced folders removed
  ([#1530](https://github.com/jupyter-naas/abi/pull/1530),
  [`8c89e5b`](https://github.com/jupyter-naas/abi/commit/8c89e5b6e9537d5f82a2fca7779afd6adb13e0f7))

- **files**: Drive and View pickers are the ontology picker, in the sidebar only
  ([`8b6a06c`](https://github.com/jupyter-naas/abi/commit/8b6a06c6a8326df4124fc5fa134d50773866f3d5))

- **files**: Starred above the tree; Files opens on All Views
  ([`3d3ea47`](https://github.com/jupyter-naas/abi/commit/3d3ea471af484b2d66bf11d91ea9d855883e842e))

- **files**: The dock and Home open Files on Workspace Files
  ([#1530](https://github.com/jupyter-naas/abi/pull/1530),
  [`8627979`](https://github.com/jupyter-naas/abi/commit/86279799c45eb8e199fafc6b6188db470525acf0))

- **files**: The Files page keeps its state in the URL
  ([`6502ca8`](https://github.com/jupyter-naas/abi/commit/6502ca838763f0a1dd00932909794866fd683076))

- **files**: Views opened by IAM alone, workspace drive flags removed
  ([#1529](https://github.com/jupyter-naas/abi/pull/1529),
  [`fc44726`](https://github.com/jupyter-naas/abi/commit/fc44726a1f693c577a965d67b3c1377f10b4c672))

- **settings**: Drives sits in Platform Settings › Administration
  ([#1531](https://github.com/jupyter-naas/abi/pull/1531),
  [`d65d546`](https://github.com/jupyter-naas/abi/commit/d65d546e5dfc1aa7010ca9c03c1321f5b7f3a1c3))

- **settings**: Platform settings › Drives lists the storage backends
  ([#1531](https://github.com/jupyter-naas/abi/pull/1531),
  [`04fc0e2`](https://github.com/jupyter-naas/abi/commit/04fc0e266d6cf4dc1fa23b6df3e64a0b4b261670))

- **workspaces**: /api/workspaces no longer answers organization_drive
  ([#1530](https://github.com/jupyter-naas/abi/pull/1530),
  [`47298ba`](https://github.com/jupyter-naas/abi/commit/47298ba3c01c260771834fe21befc3e06f80981a))

### Testing

- **files**: Generated canaries for the drives tests; views hook test mocks hasSession
  ([`a01076e`](https://github.com/jupyter-naas/abi/commit/a01076e18c503d704c14d159e9fd8c9f5427f680))


## v5.0.2 (2026-11-19)

### Bug Fixes

- **nexus**: A seeded user can set a company and a job title
  ([`6ac4301`](https://github.com/jupyter-naas/abi/commit/6ac4301e661275948a268e2c87015c1759b4cd34))

- **nexus**: Remove the placeholder two-factor card from Account > Security
  ([`172022a`](https://github.com/jupyter-naas/abi/commit/172022a67b5936f16d76927c856dbba38301a381))

- **nexus**: The move of the names finds a lost merge again, and seeds demote org-wide
  ([`153dc09`](https://github.com/jupyter-naas/abi/commit/153dc09211a68c460a50df44b9fa55ddd1afa225))

- **nexus**: The move of the names survives roles written while it waited
  ([`0c0ca6c`](https://github.com/jupyter-naas/abi/commit/0c0ca6c5955dd7cfe75f8461cd66a9d78efb43f9))

### Chores

- **deps**: Bump zustand in /libs/naas-abi/naas_abi/apps/nexus
  ([`3c1d56d`](https://github.com/jupyter-naas/abi/commit/3c1d56d31f8209178949bab11154bc26218ba114))

### Code Style

- Ruff format the naas_abi files this change touches
  ([`1c638de`](https://github.com/jupyter-naas/abi/commit/1c638ded4f4afe60a433683127c3986d23cd83ca))


## v5.0.1 (2026-11-19)

### Bug Fixes

- **settings**: A scope switch from Platform settings no longer looks like a no-op
  ([`c042d18`](https://github.com/jupyter-naas/abi/commit/c042d18fda179d4899a3bf25b5a0425b599950aa))


## v5.0.0 (2026-11-19)

### Features

- **marketplace**: X as a remote module, in-engine x removed (#1423, #1425-#1428)
  ([`113b1e9`](https://github.com/jupyter-naas/abi/commit/113b1e9d232e4fd35960e15c69e91278cef8ac25))

### Breaking Changes

- **marketplace**: Naas_abi_marketplace.applications.x is removed. Run the remote module with
  X_CONFIG_FILE (the old config: block, without bearer_token), and run reprocess_tweet_envelopes
  once with force: true to rebuild the dataset in the module's namespace.


## v4.3.1 (2026-11-18)

### Bug Fixes

- **iam**: A policy is held where it applies, not in every container
  ([`1ab4725`](https://github.com/jupyter-naas/abi/commit/1ab4725dc3cd0a018928b6783396f376405f0dc3))

- **invites**: An authorized invitation makes the account at the provider
  ([`dc1943b`](https://github.com/jupyter-naas/abi/commit/dc1943bb482d77c2b887c75916fd1032f6ca93f2))


## v4.3.0 (2026-11-18)

### Features

- **nexus**: A drive per organization, and the workspace list grouped by organization
  ([#1511](https://github.com/jupyter-naas/abi/pull/1511),
  [`a2b549a`](https://github.com/jupyter-naas/abi/commit/a2b549a8c490436be1bc5942e349d46c81fab7f1))


## v4.2.1 (2026-11-18)

### Bug Fixes

- **nexus**: Sockets join their workspace and admin-events rooms
  ([`99df7b2`](https://github.com/jupyter-naas/abi/commit/99df7b289686b945bc2f6bd7b4740a7fd1de642f))


## v4.2.0 (2026-11-18)

### Bug Fixes

- **nexus**: Analytics routes run off the event loop
  ([`1002ac2`](https://github.com/jupyter-naas/abi/commit/1002ac242f3be023b63eae69d8b5f9e8e080c657))

- **nexus**: Avatar menu reads organizations once, shows pending entries
  ([`f92bd66`](https://github.com/jupyter-naas/abi/commit/f92bd66e5e8466b0c5dc3a3de46b0db51b47b418))

- **nexus**: Esc leaves settings only when nothing else takes it
  ([#1493](https://github.com/jupyter-naas/abi/pull/1493),
  [`9826c88`](https://github.com/jupyter-naas/abi/commit/9826c887dcdaad18a1bf8a1369cec8f1ff967691))

- **nexus**: Platform General's refresh is the icon button of Organizations
  ([`fc95897`](https://github.com/jupyter-naas/abi/commit/fc958975bc17bb59cfc3afb75a87cf4414cfdde8))

- **nexus**: Platform Roles & permissions laid out like the organization's
  ([`ca79048`](https://github.com/jupyter-naas/abi/commit/ca7904818a5732fb8c4f8109173d303a13dcfca0))

- **nexus**: Platform Settings speak one design
  ([`6895085`](https://github.com/jupyter-naas/abi/commit/689508593e42c816734da08036e8efb7aa2a6fc1))

- **nexus**: Scope switcher reads Platform, the user's name, Organization · <name>
  ([`fc28bae`](https://github.com/jupyter-naas/abi/commit/fc28bae1c74ac8604db2d6a6bec143b08ab3bbde))

### Chores

- **deps**: Bump @embedpdf/snippet
  ([`b096bc3`](https://github.com/jupyter-naas/abi/commit/b096bc342ff222260d1140914446dbc21a15ded9))

- **deps**: Bump @radix-ui/react-dropdown-menu
  ([`13c1836`](https://github.com/jupyter-naas/abi/commit/13c1836fa4e17a56dca0f4b40c08a847b90bcf14))

- **deps**: Bump @radix-ui/react-separator
  ([`c7a3dc2`](https://github.com/jupyter-naas/abi/commit/c7a3dc2419454327731e3096fd77210f7073b6ed))

- **deps**: Bump @radix-ui/react-slot
  ([`c2032e9`](https://github.com/jupyter-naas/abi/commit/c2032e9f832b8743d46adef08287b73e78fd8e6a))

- **deps**: Bump @radix-ui/react-tabs
  ([`38ac04b`](https://github.com/jupyter-naas/abi/commit/38ac04b3e0b3f5972d4b2df9e7db5941d34d7a22))

- **deps**: Bump three and @types/three
  ([`10625a6`](https://github.com/jupyter-naas/abi/commit/10625a62a926af9f5c14f51eea49934f4b450de6))

- **deps**: Bump vis-network in /libs/naas-abi/naas_abi/apps/nexus
  ([`72777ee`](https://github.com/jupyter-naas/abi/commit/72777ee778ef40f1cd67f44904479ef0c5a0fbf0))

- **deps-dev**: Bump autoprefixer in /libs/naas-abi/naas_abi/apps/nexus
  ([`b473fc6`](https://github.com/jupyter-naas/abi/commit/b473fc6a3ab3a7a170c0b0332857dc154fbaa4d8))

- **deps-dev**: Bump pytest
  ([`a429045`](https://github.com/jupyter-naas/abi/commit/a42904591e384fa7cb6d3cd02a11d854d80b38c0))

- **deps-dev**: Bump pytest-asyncio
  ([`752e30d`](https://github.com/jupyter-naas/abi/commit/752e30d3c79f8e60448f0c6c27410dda87031314))

- **deps-dev**: Bump ruff
  ([`a20aefe`](https://github.com/jupyter-naas/abi/commit/a20aefeec97a90087a98a50ade866ce5c5838908))

### Features

- **nexus**: Infrastructure moves from the sidebar to the avatar menu
  ([`b33fa28`](https://github.com/jupyter-naas/abi/commit/b33fa28abb1ee8d1ee8a588e4a3d62ee8d2d8b98))

- **nexus**: Platform Create user and Create organization buttons, Nexus tables first
  ([`cfffec7`](https://github.com/jupyter-naas/abi/commit/cfffec7fdf7373ffd32d19d8d6bdee16075770e3))

- **nexus**: Platform General, organization identity, Organizations table
  ([`da6e79f`](https://github.com/jupyter-naas/abi/commit/da6e79f225b31b4299817948d14b8b026db37191))


## v4.1.2 (2026-11-18)

### Bug Fixes

- **nexus**: Mirror only each workspace's default agent into the identity graph
  ([`9bd4d62`](https://github.com/jupyter-naas/abi/commit/9bd4d62ba0ae94f28b9625b286e4f1dc794df27f))

- **nexus**: Rebuild the identity graph in batches of 2000 triples
  ([`9f2460c`](https://github.com/jupyter-naas/abi/commit/9f2460cc286fed09431d4bd134d7e790688aebd0))


## v4.1.1 (2026-11-17)

### Bug Fixes

- **nexus**: Jobs overview reads each module once, a few at a time
  ([`3ba403b`](https://github.com/jupyter-naas/abi/commit/3ba403b530b6515083d7827b598357b72549c3ac))

- **nexus**: System polls wait for the previous answer
  ([`f474cf9`](https://github.com/jupyter-naas/abi/commit/f474cf9f7f70d367f4010dc9181c036396011765))


## v4.1.0 (2026-11-17)

### Chores

- Maintenance across core, nexus, marketplace and deploy templates
  ([`232291c`](https://github.com/jupyter-naas/abi/commit/232291c110f3961bfeabc00fbcc3db6c1dc72537))

### Features

- **idp**: Mail the code to login_hint at once, so the address is typed once
  ([`11a41d2`](https://github.com/jupyter-naas/abi/commit/11a41d2a864cac600a9732f9c1b64c8c9e5d2385))


## v4.0.0 (2026-11-16)

### Refactoring

- **marketplace**: Remove the 27 placeholder application agents
  ([`18f7c65`](https://github.com/jupyter-naas/abi/commit/18f7c6540775c0212607a758ba4d99547de0d20c))

- **marketplace**: Remove the in-engine applications that run as remote modules
  ([`575677b`](https://github.com/jupyter-naas/abi/commit/575677b498ac191b68fbd5b4538046ebbd2bbe17))

### Breaking Changes

- **marketplace**: A configuration that loads one of the removed modules fails at load. Remove the
  entry and run the remote module instead; credentials become engine secrets. See
  naas_abi_marketplace/applications/AGENTS.md.


## v3.9.0 (2026-11-16)

### Bug Fixes

- **nexus/home**: Never show a section column on Home
  ([`39c919a`](https://github.com/jupyter-naas/abi/commit/39c919a48621ff63df5355e1193f64b60def3c36))

### Features

- **discovery**: Remote agents carry display name, avatar and suggestions
  ([`d878002`](https://github.com/jupyter-naas/abi/commit/d87800209b387589148ef547ed101c9842d54090))

- **discovery**: Remote apps carry their tile image (avatar_url)
  ([`fe0947c`](https://github.com/jupyter-naas/abi/commit/fe0947c14e46ea9ab88dd5582f0823d7267f47c8))


## v3.8.0 (2026-11-11)


## v3.7.2 (2026-11-10)

### Bug Fixes

- **event**: The terminal author guards, labels identity events, and its limits are recorded
  ([`67713af`](https://github.com/jupyter-naas/abi/commit/67713af455cf85c00f74dd30f4bfdfe0972f33e9))

- **iam**: Platform grants survive a regeneration of the managed policies by any instance
  ([`6ba1e4a`](https://github.com/jupyter-naas/abi/commit/6ba1e4a23c0c5132f7cb6713fa1ec473683ae75b))

- **nexus**: A namespace policy also hides describe and preview of its datasets
  ([`902366e`](https://github.com/jupyter-naas/abi/commit/902366e6184f2794cdfbebc6b81e0298804fa33a))

- **nexus**: Datasets are platform-wide, and the profile email is read-only
  ([`c580e09`](https://github.com/jupyter-naas/abi/commit/c580e0949b7e8ff96ccb13a39200e4a5666407be))

### Testing

- **nexus-web**: Make pnpm test green and run it on pull requests
  ([`4c5b439`](https://github.com/jupyter-naas/abi/commit/4c5b439f920ae27cb782d04fe8e85574a3140d49))


## v3.7.1 (2026-11-09)

### Bug Fixes

- **nexus**: Upgrade an install from before IAM in one start
  ([`8022ccb`](https://github.com/jupyter-naas/abi/commit/8022ccb15f6b3971ce13d88c077f34f2b0b33fa1))


## v3.7.0 (2026-11-07)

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

- Final review round 2
  ([`0eb6cbc`](https://github.com/jupyter-naas/abi/commit/0eb6cbcda98886dc204581e4c91a779407c85f5f))

- Hosts never hold a caller's token; the secret endpoint is an allowlist; no key in logs
  ([`98cefb3`](https://github.com/jupyter-naas/abi/commit/98cefb3be5f00c9b85f90de18d211f0b535abe99))

- Identity on the engine's tokens; Nexus follows service-account subjects
  ([`6494051`](https://github.com/jupyter-naas/abi/commit/64940513972e08c7fdc2b4505435c6cf8f62563b))

- Invitations review round 1: owner invites, shared grants, rollbacks, bindings and sign-in claim
  ([`3f2116c`](https://github.com/jupyter-naas/abi/commit/3f2116ca915296bd8ab4b942b82fb069da66d2f4))

- Nexus signs its own NATS calls and follows the dev ports; docs for the built-in IdP
  ([`5a1b814`](https://github.com/jupyter-naas/abi/commit/5a1b81421d229ebb80e2043e8a3c38755583f872))

- Review round 1 of delegated tokens and API keys
  ([`8fa83a5`](https://github.com/jupyter-naas/abi/commit/8fa83a517556fd85a59ee074efb9a60fa6d5953f))

- The engine's invocation routes take the deployment key only; keys with a limit mint nothing
  ([`278038c`](https://github.com/jupyter-naas/abi/commit/278038c1e7278fc4deae560f079bb0046a2db57e))

- The permission scenario end to end in abi dev up
  ([`80146d4`](https://github.com/jupyter-naas/abi/commit/80146d44c8223ac98a9a1c84620276762eafd3ec))

- Work that runs for no caller gets an identity of its own
  ([`1f2c347`](https://github.com/jupyter-naas/abi/commit/1f2c3472c82f51ab743e8b8ac0333f7a4cb5a8cf))

- **abi**: A turn's copy of Abi names only the sub-agents it keeps
  ([`ecaea43`](https://github.com/jupyter-naas/abi/commit/ecaea439050282ac68b77cf6441bd158afe5fec1))

- **agent**: A turn's copy of an agent leaves out the sub-agents its caller may not use
  ([`3034534`](https://github.com/jupyter-naas/abi/commit/303453408fa15b4da7cf6deaea4842844c61279d))

- **ci**: Restore workspace access deps and NATS model registry token source
  ([`174e326`](https://github.com/jupyter-naas/abi/commit/174e3269012d3bd9b2e1e100af808a21e2bc0406))

- **core**: Make check is green: identity_at on the IdentityIAM Protocol, mypy and test guards for
  naas_abi_idp
  ([`c815326`](https://github.com/jupyter-naas/abi/commit/c81532608c17b93d038d0b02b1297b4f45b80912))

- **core**: No transitional grant reaches another principal's agent run
  ([`608343a`](https://github.com/jupyter-naas/abi/commit/608343aabe175392bd12ef758bc5b2ce2832edfd))

- **core**: Tighten who a call names as its user
  ([`ac64582`](https://github.com/jupyter-naas/abi/commit/ac64582355b0d07d8edeef6c2786b9c080b81c58))

- **deps**: Install naas-abi-proto and naas-abi-sdk wherever they are imported
  ([`f7685c4`](https://github.com/jupyter-naas/abi/commit/f7685c44230cc7ec34bdbcdbdbb6374d91e4405f))

- **discovery**: Let a rollout change jobs, agents and models
  ([`fdc0f15`](https://github.com/jupyter-naas/abi/commit/fdc0f15eb8ecb6d249864140ca5f9d3a70564505))

- **iam**: A platform Deny is attached at a scope by the platform admin only
  ([`632fefd`](https://github.com/jupyter-naas/abi/commit/632fefd28a08f66e1a4618cbb92800346913036e))

- **iam**: Bus wildcards and org workspace assignment are checked
  ([`ea0d68f`](https://github.com/jupyter-naas/abi/commit/ea0d68f19e3c4834446fea65792e7649bb31d065))

- **iam**: Final review round 1 fixes
  ([`234fbf1`](https://github.com/jupyter-naas/abi/commit/234fbf17830d50011b4b4c8d18e91169a70b8b18))

- **iam**: Grant only what you hold, review round 1
  ([`77b7bfd`](https://github.com/jupyter-naas/abi/commit/77b7bfda89f2b80d09abe2ea28515864c7266b65))

- **iam**: Members trigger a module's workflows at the broker, never its plain jobs
  ([`db1f85d`](https://github.com/jupyter-naas/abi/commit/db1f85d83c960853bd3d24f400f639c8f11750b1))

- **iam**: No role widens on a stale catalog; old feature policies stay until moved
  ([`ebdefa5`](https://github.com/jupyter-naas/abi/commit/ebdefa5a1463d34d40e74a4d8a6425c31aa5be47))

- **iam**: Owned groups and the schema 2 upgrade keep to their org
  ([`e9073d8`](https://github.com/jupyter-naas/abi/commit/e9073d80fa304c67207e8613198c7a5885d1dcd0))

- **iam**: Sets follow their org, seeds snapshot no module, migration may run again
  ([`1961b90`](https://github.com/jupyter-naas/abi/commit/1961b901c412c4ca4fa8c4408f6abc3104cad9a7))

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

- **idp**: Review round 1: cookie clearing, credentials changes, shared client addresses, relying
  parties of the route
  ([`309dc8e`](https://github.com/jupyter-naas/abi/commit/309dc8eaa7e7eb18cd47164ae65b5bb493bf6084))

- **nexus**: A chat turn picks only among the agents the listing shows
  ([`56efbef`](https://github.com/jupyter-naas/abi/commit/56efbef000ba7141def5cf670f8eb5a318533183))

- **nexus**: A closed builder group hides its types
  ([`9cfbea3`](https://github.com/jupyter-naas/abi/commit/9cfbea3122651619455c3b646b4fea10ff733405))

- **nexus**: A link to the API never acts as the signed-in user
  ([`19706d7`](https://github.com/jupyter-naas/abi/commit/19706d70306f5c1046fcee7f672aef73a2470d1f))

- **nexus**: A member's page opens on their IAM id, on upgraded installs too
  ([`1dcbd77`](https://github.com/jupyter-naas/abi/commit/1dcbd77fe9229226fafe3b1e487e4c4e5120a715))

- **nexus**: A policy owned at another level is edited at its owner, from any page
  ([`ba274a0`](https://github.com/jupyter-naas/abi/commit/ba274a0368785af134401bbd1c8ef00cd77480b1))

- **nexus**: A provider email the schemas cannot carry is not stored
  ([`f2de30b`](https://github.com/jupyter-naas/abi/commit/f2de30b365733c4ed1e27aa66dc1bdf34c77480b))

- **nexus**: A turn in a workspace with no roster yet seeds it before binding
  ([`53a303b`](https://github.com/jupyter-naas/abi/commit/53a303b1e34146a401140ab5a7af6325ba4eabe3))

- **nexus**: A view answers the workspace's Roles & permissions reads, by the scope they name, and a
  group by id held to the viewed container
  ([`1db9687`](https://github.com/jupyter-naas/abi/commit/1db9687cf1709960f5ad1db808c7840722cf702c))

- **nexus**: A view does not serve the system drive, which holds the person's My Drive and users
  data
  ([`0e825dd`](https://github.com/jupyter-naas/abi/commit/0e825dd8cbe5f3b6b7178e96d5a8c21c566a5cc7))

- **nexus**: A view judges blank workspace ids, lets Stop and sign-out through, and names the person
  by principal id
  ([`12f4477`](https://github.com/jupyter-naas/abi/commit/12f4477033f0866024f7859e2a3946b06be2ed60))

- **nexus**: A view's resource policy is validated, a link made as the view ends is revoked, the
  proxy looks a link up once, and a body read keeps the disconnect
  ([`a72c431`](https://github.com/jupyter-naas/abi/commit/a72c43113c5eeb2c0543b4fbe6d8abd20a851da0))

- **nexus**: A workspace's access is always under its organization's
  ([`0fd947b`](https://github.com/jupyter-naas/abi/commit/0fd947bf6c560fc0997c4c6183789e129c71e2bf))

- **nexus**: ABI changes at an identity provider only the accounts it made
  ([`b73fe52`](https://github.com/jupyter-naas/abi/commit/b73fe5266c41cda9aa68027e06f7340694687135))

- **nexus**: Access pages after review: member ids, empty lists, closing pages
  ([`9e445b1`](https://github.com/jupyter-naas/abi/commit/9e445b1950fb791fcc42f83009acc55743284454))

- **nexus**: Access pages decide roles per principal, and drop stale answers
  ([`8bd18ca`](https://github.com/jupyter-naas/abi/commit/8bd18ca799669858579758d18f44c837315c6b62))

- **nexus**: Access policies and groups are made once, after the moves, and leave nothing on a
  failure
  ([`44b24e0`](https://github.com/jupyter-naas/abi/commit/44b24e0f800bed1898c15c6c371a7e0ffaf4f24a))

- **nexus**: An app link opens its own app's files, not a nested module's
  ([`09779d1`](https://github.com/jupyter-naas/abi/commit/09779d176c4c739377e96039f3decc668283a607))

- **nexus**: An invitation with no date shows none, not 1970
  ([`93ba965`](https://github.com/jupyter-naas/abi/commit/93ba96581b958b33a5cad7a5296dddd34c77bdeb))

- **nexus**: An organization never adopts another's access policy of the same name; its delete holds
  the row FOR UPDATE
  ([`a6196e3`](https://github.com/jupyter-naas/abi/commit/a6196e30c6f88c34f8344f3ec9b1affacc4ee2b4))

- **nexus**: Deleting a workspace never reads abi_servers
  ([`5dba14d`](https://github.com/jupyter-naas/abi/commit/5dba14d0ae94703aa1e8ee5441d5e90bd496ffcc))

- **nexus**: Deleting a workspace no longer reads abi_servers, which no migration creates
  ([`5467e2e`](https://github.com/jupyter-naas/abi/commit/5467e2eef599100c6932bd3ba7b6044c96f0bfb4))

- **nexus**: List workflow_run_owners among Platform Settings' tables
  ([`9e6bfca`](https://github.com/jupyter-naas/abi/commit/9e6bfca7f062bd38b1b525fb0c40ec19f3098499))

- **nexus**: Move role features from what was in force, keep pending invitations
  ([`44855c7`](https://github.com/jupyter-naas/abi/commit/44855c74ce5b54881bb60dc88559ac2363613b73))

- **nexus**: Narrowing a manifest that declares a catalog
  ([`154de08`](https://github.com/jupyter-naas/abi/commit/154de086696054682c8ff8e504a444270f5fdda9))

- **nexus**: Nexus tables lists the tasks tables; no wording of the toggles left
  ([`4f0bd07`](https://github.com/jupyter-naas/abi/commit/4f0bd077434c83b280a66033014d9caeb514274a))

- **nexus**: Offer a sub-policy where IAM lets it be attached
  ([`7bf3dcf`](https://github.com/jupyter-naas/abi/commit/7bf3dcf20720caadbdc72d4e72c4dcb4409e0da6))

- **nexus**: Ontologies are assigned and read per ontology, as IAM decides
  ([`79d12fd`](https://github.com/jupyter-naas/abi/commit/79d12fd497aa137130570c2fd6e3480e24c647ce))

- **nexus**: Platform Settings review round 1
  ([`d85c1a3`](https://github.com/jupyter-naas/abi/commit/d85c1a33ad4eab0fb1fe2ab0673198fb32337edf))

- **nexus**: Prefetch a sidebar panel only for items that have one
  ([`aa9dc1b`](https://github.com/jupyter-naas/abi/commit/aa9dc1bb25d87f82e50f777effa62286e62a9f0f))

- **nexus**: Record the old policies retired only once none is left
  ([`cd2e56c`](https://github.com/jupyter-naas/abi/commit/cd2e56c68cca051d053f265dfae57f6537f886b1))

- **nexus**: Refresh a due session once, route only verified domains
  ([`2fd6ebb`](https://github.com/jupyter-naas/abi/commit/2fd6ebb4652a6f244e90ebc80c519bdf3a7e617b))

- **nexus**: Remote app grants stay narrow, short and out of the logs
  ([`c6064b9`](https://github.com/jupyter-naas/abi/commit/c6064b9721489c157d8f122f6bf37a79f220aceb))

- **nexus**: Remote module apps run sandboxed, under a grant
  ([`2e773d6`](https://github.com/jupyter-naas/abi/commit/2e773d635ba9940604815a14c90812b7adfc16c8))

- **nexus**: Review round 1 of the builder, web side
  ([`c7b09d3`](https://github.com/jupyter-naas/abi/commit/c7b09d3434d3b27aa566917971495c35c3ba5aa4))

- **nexus**: Scoped tokens no longer open the API or the WebSocket
  ([`ce3d301`](https://github.com/jupyter-naas/abi/commit/ce3d301d967614ac7923873db007b3401909aea0))

- **nexus**: Settings are decided on access read for the scope shown
  ([`e4d89d9`](https://github.com/jupyter-naas/abi/commit/e4d89d9c53e5e96d65ea5afff831daaee9a2c304))

- **nexus**: Shared repo seeding and activity actors follow IAM
  ([`aac13c8`](https://github.com/jupyter-naas/abi/commit/aac13c81483f15e7017c66da86d1ef5825ea34cd))

- **nexus**: The attach form chooses nothing, and offers no service account's policy to a person
  ([`b32d600`](https://github.com/jupyter-naas/abi/commit/b32d6007391922667d4a45dc01b4e1607500bc5f))

- **nexus**: The attach form offers no Self to a person or a group
  ([`c64a6d2`](https://github.com/jupyter-naas/abi/commit/c64a6d2d7a35087fc323620d7d8f2933d75af8cf))

- **nexus**: The builder lists only what may be granted of a type
  ([`92ced27`](https://github.com/jupyter-naas/abi/commit/92ced27550ea7acf17c697389f9d805065d4d449))

- **nexus**: The icon route reads only the ontologies the caller may get; listed once
  ([`1b76dbf`](https://github.com/jupyter-naas/abi/commit/1b76dbf2924324e91b3b39dcbf29631e5abb7c5f))

- **nexus**: The modules that exist are read as Nexus, whoever asks
  ([`d10bf13`](https://github.com/jupyter-naas/abi/commit/d10bf13d146cc9c8c7186d84472169fcf6f939c5))

- **nexus**: The move of the sets keeps every decision in the review's cases
  ([`713f9ef`](https://github.com/jupyter-naas/abi/commit/713f9ef4787faab90d058e9503e7229ba5613c7a))

- **nexus**: The policy builder's publishers read the modules once, after IAM
  ([`b3fc1d6`](https://github.com/jupyter-naas/abi/commit/b3fc1d651bc5e363382e614a6093c32299d10073))

- **nexus**: The settings cache holds the reach of a plain session only
  ([`2211988`](https://github.com/jupyter-naas/abi/commit/22119889d285499ae543975ef51146a55424f732))

- **nexus**: The sign-in cookies stay usable over plain http on this machine
  ([`64c4d2f`](https://github.com/jupyter-naas/abi/commit/64c4d2f30f512f7e47c2b7b6637f558a562993f5))

- **nexus**: The start-up moves run in one API process at a time
  ([`f436eaf`](https://github.com/jupyter-naas/abi/commit/f436eaf056e23fc696f2611b8379b97716144d1d))

- **nexus**: The Statements view suggests no wildcard a Deny takes part of back
  ([`2bfacc7`](https://github.com/jupyter-naas/abi/commit/2bfacc71bc8edf67ac96b5cfec50a581dcc0086e))

- **nexus**: The Statements view suggests no wildcard the caller may not grant
  ([`bcde530`](https://github.com/jupyter-naas/abi/commit/bcde53027feed5452332e8ed7bc9bb3d29d5b139))

- **nexus**: The users directory, after review
  ([`9281451`](https://github.com/jupyter-naas/abi/commit/92814516ba7c5d9e56a69fddcac6617992df7ab0))

- **nexus**: Visibility refuses use only; listings ask each resource; resources say what is unknown
  ([`cbe50ab`](https://github.com/jupyter-naas/abi/commit/cbe50abf5972375f5d6dd748520fca391f51cd47))

- **nexus**: Workspace and organization settings open only as IAM allows, by URL too
  ([`19dba2b`](https://github.com/jupyter-naas/abi/commit/19dba2b5377121d11ee301293ce68d6e8e64a862))

- **nexus web**: The account menu shows Organization Settings as IAM decides, not from a workspace
  role
  ([`36efc73`](https://github.com/jupyter-naas/abi/commit/36efc733a2cbd9156c13f334ddca6837bc80815d))

- **nexus, examples**: The scenario's comparator reads exactly; gather resets its context
  ([`6147529`](https://github.com/jupyter-naas/abi/commit/61475291f98fb77882d85a3551fcc60944185579))

- **nexus,web**: A view answers the reads the shell and the workspace's pages make, or the web does
  not ask them
  ([`e7eb828`](https://github.com/jupyter-naas/abi/commit/e7eb828c1c671044d2b0821b48856a9dc3241f15))

- **nexus-web**: A chat message a view refuses shows the server's message, in the bubble and in the
  banner's notice
  ([`7647d6e`](https://github.com/jupyter-naas/abi/commit/7647d6ed20bf06f5ee684b559f6f6c04fd3771d0))

- **nexus-web**: A view lands on the workspace Home, a page, and not on the bare workspace address
  (404)
  ([`43235b9`](https://github.com/jupyter-naas/abi/commit/43235b9ad01ef773070e24c0b4b4df8e809b324d))

- **nexus-web**: Roles & permissions fixes from the abi dev up run
  ([`b208ab0`](https://github.com/jupyter-naas/abi/commit/b208ab09838c7cbeb782143c9b6a2f9e035ebf66))

- **nexus-web**: Roles & permissions review round 1
  ([`b96dee8`](https://github.com/jupyter-naas/abi/commit/b96dee825d1d961f4b97c3889cec1f0795ca9a90))

- **nexus-web**: The Apps page is a surface again, open to all; policies read in the current
  workspace
  ([`5ed7619`](https://github.com/jupyter-naas/abi/commit/5ed7619fd80aabcf714e56785b84646ea5f5ae58))

- **nexus-web**: The person's page and the policy views ask nothing above the viewed workspace, and
  no View as button inside a view
  ([`dcb7d8b`](https://github.com/jupyter-naas/abi/commit/dcb7d8bf9ef0d697d95ecffb6409e1d6e94f2d10))

- **nexus-web**: The view's end reloads on the server's word, and the banner tests no longer depend
  on test order
  ([`00baaa2`](https://github.com/jupyter-naas/abi/commit/00baaa2cc544c9a8fac65017ffa7f80fb06f7d90))

- **sdk**: Keep the instance id when a discovery lease is lost
  ([`db98a9d`](https://github.com/jupyter-naas/abi/commit/db98a9dd7230a1cdac7c859cac206ce4c0e7bc13))

### Chores

- Leave the formatting of files this work touches as it was
  ([`f9222f7`](https://github.com/jupyter-naas/abi/commit/f9222f71f465bae2767990c6670218147d7f9079))

- **nexus**: Drop an unused import from the Nexus tables page
  ([`10d1a21`](https://github.com/jupyter-naas/abi/commit/10d1a21290ef104f6fe15e99342544603fdd6814))

### Code Style

- Fix the 25 ruff findings that fail make check
  ([`ba278ad`](https://github.com/jupyter-naas/abi/commit/ba278ad305e093301c4b24c857a1c3cecaa6ebc8))

- Lint and format the review fixes
  ([`3dc3a7d`](https://github.com/jupyter-naas/abi/commit/3dc3a7dee21caed844af164c4f185e2c1d651c7b))

### Documentation

- Module scopes, declared catalogs and the upgrade note
  ([`d739301`](https://github.com/jupyter-naas/abi/commit/d73930148c9312a6624717408c80305fce3f0a20))

- Nexus has no login of its own: ADR, RFC, AGENTS, guides and the e2e sign-in
  ([`0799cd2`](https://github.com/jupyter-naas/abi/commit/0799cd21cf5d8d4a0b2aea37f42183a3031a62dc))

- Plugging in Okta, Entra, Zitadel and Keycloak; identity in CI
  ([`5c3b711`](https://github.com/jupyter-naas/abi/commit/5c3b711efbbd5f406c59f3b0f31e23a596295e05))

- Provisioning, pending grants and IdP group bindings; 502 when a provider cannot make the person
  ([`f59b482`](https://github.com/jupyter-naas/abi/commit/f59b482bce220000ca30e9eff3f4f67012d7d972))

- Say what things are, not which task built them: stale task numbers and
  ([`c815326`](https://github.com/jupyter-naas/abi/commit/c81532608c17b93d038d0b02b1297b4f45b80912))

- **iam, nexus, examples**: Access policies and default groups, refusals outside the parent, the
  #1413 journeys
  ([`5a738e1`](https://github.com/jupyter-naas/abi/commit/5a738e1476e9e965d35dfa1d404827414230b268))

- **iam, nexus, examples**: The specs say what the acceptance run changed
  ([`d33aece`](https://github.com/jupyter-naas/abi/commit/d33aece73e08d004349bc4763198106f138d1379))

- **nexus**: Platform settings sidebar names its Database group
  ([`9d5e584`](https://github.com/jupyter-naas/abi/commit/9d5e5841d4b21bb1ccfe50edc51964e01883d16c))

### Features

- Discovery and the model registry check the caller's policy
  ([`636b1ac`](https://github.com/jupyter-naas/abi/commit/636b1ac463cde0a23fa06c1a424d2426d91153f3))

- Invite UI, pending invitations, IdP group bindings and abi iam invite
  ([`031e619`](https://github.com/jupyter-naas/abi/commit/031e61946eec043434bea8d7bae03b20ec2203ad))

- Platform tools act for the user who is chatting
  ([`16d4000`](https://github.com/jupyter-naas/abi/commit/16d400049f597933717a085080050f2a685baa2f))

- The built-in IdP is served at /idp and read over NATS
  ([`f2f666a`](https://github.com/jupyter-naas/abi/commit/f2f666a6205c96f49b29af7fdb4384ab9fb4f793))

- **activity_log**: Copy the per-actor SQLite logs into documents as a job
  ([`1ac84c8`](https://github.com/jupyter-naas/abi/commit/1ac84c8cbc367d0e9ec813d5cbc3f97ccc08fcfa))

- **agent**: Run the agent memory migration and pruning as engine jobs
  ([`2eafaf5`](https://github.com/jupyter-naas/abi/commit/2eafaf5a55225cdf41d5a640de8c23550cddbabb))

- **cli**: Abi user migrate moves the old logins to the built-in provider
  ([`524a262`](https://github.com/jupyter-naas/abi/commit/524a26221db1d59f62adcf01a41dea3e3ee624de))

- **core**: Engine tokens, service keys, module manifests and broker confinement
  ([`5427041`](https://github.com/jupyter-naas/abi/commit/54270410aee2bcba731e258f8008492060e50140))

- **core**: Event and activity_log authorize every operation
  ([`cfe19d3`](https://github.com/jupyter-naas/abi/commit/cfe19d327e29e0126b848f9605e0b9346c470207))

- **core**: Every kernel call carries a verified CallContext
  ([`c58683b`](https://github.com/jupyter-naas/abi/commit/c58683bfb1e72d4f1c2f34709c33fb62432925ef))

- **core**: IAM over NATS and the SDK, configured and loaded first
  ([`bff3bf6`](https://github.com/jupyter-naas/abi/commit/bff3bf6c0dfc7458cdf6ee671d61f08c3b292a9e))

- **core**: Identity service verifies OIDC providers' tokens
  ([`a973f51`](https://github.com/jupyter-naas/abi/commit/a973f51f97a4657221c420963c175e177e3353af))

- **core**: Source control and coding environments authorize; bug (b) fixed
  ([`0c57b78`](https://github.com/jupyter-naas/abi/commit/0c57b786e7c8cc47467358a58e59fba5b88c0ccc))

- **core**: The data services enforce IAM in their domain services
  ([`1de96d7`](https://github.com/jupyter-naas/abi/commit/1de96d776ab46fa45b4cb10f4ddf1dd96d0806a8))

- **core,sdk**: A delegated token carries the user; the on-behalf-of header is gone
  ([`2826428`](https://github.com/jupyter-naas/abi/commit/282642841efbb4646e7815a45b7b3b462f64a073))

- **iam**: A sub-policy naming what its parent allows nowhere is refused, not a silent no-op
  ([`f1a0c53`](https://github.com/jupyter-naas/abi/commit/f1a0c5302b4cb4d0dc2b34bf08c268b7b4fef7d5))

- **iam**: Grant only what you hold
  ([`5f39192`](https://github.com/jupyter-naas/abi/commit/5f3919264b2788f2f91c04d3b57c01d9af50f060))

- **iam**: Policies and groups owned by an organisation or a workspace
  ([`c575aad`](https://github.com/jupyter-naas/abi/commit/c575aad2effaa1f31bebb55eafdf018558c23d4b))

- **iam, nexus**: What a sub-policy of a parent may grant
  ([`27e23ee`](https://github.com/jupyter-naas/abi/commit/27e23eecaf4a77302e4f5c4647bcf65f8a423905))

- **iam, sdk, proto**: A principal's groups, and a search for principals
  ([`5669096`](https://github.com/jupyter-naas/abi/commit/566909670c9fe3d4eca2ad94bfd636023f83eb50))

- **iam-admin**: Access at a scope answers for that level; org role feature rights
  ([`6fe8a17`](https://github.com/jupyter-naas/abi/commit/6fe8a178235edc57ae614d68a3a78638499f3272))

- **nexus**: A module's app needs its module scope to be listed or opened
  ([`b45bd62`](https://github.com/jupyter-naas/abi/commit/b45bd6225af3536cce049b30ac3bc76271f86e8e))

- **nexus**: A real API keys page; the engine exchanges an IdP token for a session
  ([`e6f7bce`](https://github.com/jupyter-naas/abi/commit/e6f7bce13cff55fcc623fa31c56f32aaa0db4f90))

- **nexus**: A view keeps the person's content private, writes nothing, and opens their apps
  read-only
  ([`79183e2`](https://github.com/jupyter-naas/abi/commit/79183e280297c75ee104299de211ac346387b73d))

- **nexus**: Attach a policy from a person's page; say what a companion comes with
  ([`83ac4d3`](https://github.com/jupyter-naas/abi/commit/83ac4d3579d7369e9a87aa271aca74647f4524a7))

- **nexus**: Each organization and workspace has its access policy and default groups; organizations
  are deleted
  ([`8c6c715`](https://github.com/jupyter-naas/abi/commit/8c6c71504c50fa5f51fd6f04d1700327083bfa05))

- **nexus**: Every account of the platform, its invitation and lifecycle
  ([`6052ff3`](https://github.com/jupyter-naas/abi/commit/6052ff3885a033bd67e321617214a86a4f8dc940))

- **nexus**: Every authorization decision goes through IAM
  ([`6eeb927`](https://github.com/jupyter-naas/abi/commit/6eeb9275d0748bf16f3837c081bfbc3ab5eb2804))

- **nexus**: Features are granted by policies only
  ([`5511ff6`](https://github.com/jupyter-naas/abi/commit/5511ff69a5a7c155e0933c2d0646ab212b4b3df0))

- **nexus**: IAM admin UI: policies, attachments, groups, service accounts, approvals, simulator and
  audit
  ([`93d5e6d`](https://github.com/jupyter-naas/abi/commit/93d5e6d5e0d6e5f1aa3eab1c25b4fa8f642ef34c))

- **nexus**: Invitations through the identity providers, IdP group bindings
  ([`564683e`](https://github.com/jupyter-naas/abi/commit/564683e66c94e9ca8b74883f24f508cfd759cbbd))

- **nexus**: List and serve the apps of remote modules
  ([`c781461`](https://github.com/jupyter-naas/abi/commit/c7814613443767e5bfee96d31ccc88a891b2a679))

- **nexus**: List every module's scopes, with display data, for the policy editor
  ([`f81393d`](https://github.com/jupyter-naas/abi/commit/f81393d9500b58ded0c3c11a060530a307f965fc))

- **nexus**: Module agents need their module scope in chat, /v1 and the roster
  ([`f9772ed`](https://github.com/jupyter-naas/abi/commit/f9772ed82490f4825688aab30cf8e44505b0f742))

- **nexus**: One place to see a person's, a group's and a policy's access
  ([`553e627`](https://github.com/jupyter-naas/abi/commit/553e627402ce4cdf1cb6c6c53e30bf8b858512ac))

- **nexus**: Organizations and workspaces are IAM containers
  ([`c85872c`](https://github.com/jupyter-naas/abi/commit/c85872c258343455d5c62b932800556e64c424c8))

- **nexus**: Platform Settings > Users
  ([`a4464ba`](https://github.com/jupyter-naas/abi/commit/a4464bada338ba66b6c0cbef9fb320fb3854a38b))

- **nexus**: Platform Settings gets Nexus tables, System and a sidebar by permission
  ([`6dc5851`](https://github.com/jupyter-naas/abi/commit/6dc58512645d774888a27ef6b2fc3ba2505ee734))

- **nexus**: Policies take a parent and show it
  ([`163307c`](https://github.com/jupyter-naas/abi/commit/163307cce69a604f5bc9a8c2317faad7e542b57c))

- **nexus**: Publishers, resource listing, and nothing lists more than the caller may grant
  ([`71020a3`](https://github.com/jupyter-naas/abi/commit/71020a3422f86390ef6fc5528dcf3c2d31127f7e))

- **nexus**: Remove the login: password, magic link, one-time code, reset, signup, refresh tokens
  ([`cbf409f`](https://github.com/jupyter-naas/abi/commit/cbf409fce4cbe07ef1200fd18152a5d677829766))

- **nexus**: Sets replace workspace feature overrides; sets API for the page
  ([`a41512a`](https://github.com/jupyter-naas/abi/commit/a41512a447c27916e60b9538046e28c39b7e8a33))

- **nexus**: Sign-in through the engine's identity providers
  ([`93a1146`](https://github.com/jupyter-naas/abi/commit/93a11465fde6d25d2ab63ca31a4f49912d66a709))

- **nexus**: Stream uploads to remote apps and their answers back
  ([`b733b56`](https://github.com/jupyter-naas/abi/commit/b733b56a5a027115a1da1aaf17d9f3d3476be898))

- **nexus**: The API takes sessions, keys and coding keys where each belongs; links are IAM grants
  ([`0803aba`](https://github.com/jupyter-naas/abi/commit/0803aba2f1aadb283420940e32b692f1b6c15249))

- **nexus**: The first sign-in through the built-in provider links an existing account
  ([`d65e9c1`](https://github.com/jupyter-naas/abi/commit/d65e9c19c8f7ea18b2bf86e0dd8582aa662ea75b))

- **nexus**: The policy builder by publisher, with sub-policies
  ([`8d00071`](https://github.com/jupyter-naas/abi/commit/8d000715ef5749e702b327785f2d62f9c054ddf1))

- **nexus**: The policy builder opens and closes by publisher, groups by service, searches
  ([`35b14a0`](https://github.com/jupyter-naas/abi/commit/35b14a0c28c6af9428ffb555a75cbaf24a4c0a2d))

- **nexus**: The session settings of provider sign-ins are module config
  ([`0c09226`](https://github.com/jupyter-naas/abi/commit/0c09226ebe73f7b76dd43c74c133258f95ee5a98))

- **nexus**: The sets and the workspace toggles become a tree of policies
  ([`d25ac9c`](https://github.com/jupyter-naas/abi/commit/d25ac9c775775c773f840a9adfff6a4a6d526c32))

- **nexus**: View as another person on the server, read-only and confined to one workspace
  ([`bdb43ef`](https://github.com/jupyter-naas/abi/commit/bdb43efa7ce997cdd357ed617d107dea33c869cd))

- **nexus**: Workflows and pipelines in a workspace, by module scope
  ([`3c512b5`](https://github.com/jupyter-naas/abi/commit/3c512b54d7feb360543726fe42d2907752114042))

- **nexus**: Workspaces list only their set; a resource turned off is refused
  ([`0af66c4`](https://github.com/jupyter-naas/abi/commit/0af66c48707a6fd8cd2255228412404a1aa9354d))

- **nexus web**: Platform Settings lists, creates, renames and deletes organizations
  ([`7832c96`](https://github.com/jupyter-naas/abi/commit/7832c96c5cf6709bdd0b924f17b62a0d7229b3f1))

- **nexus, web**: No on/off toggles and no Modules & features pages
  ([`7873416`](https://github.com/jupyter-naas/abi/commit/7873416a05c2df582147756c4a28c3437dc7c045))

- **nexus-web**: Modules x workspaces page in Platform and Organization settings
  ([`4cd9585`](https://github.com/jupyter-naas/abi/commit/4cd958538b716b184d9448b464b959f177002144))

- **nexus-web**: Nexus tables under a Database heading in Platform settings
  ([`d21954c`](https://github.com/jupyter-naas/abi/commit/d21954c09a97d3273c58faa5ec0753c561df8f7d))

- **nexus-web**: No role feature defaults; invitations carry policies
  ([`842ad22`](https://github.com/jupyter-naas/abi/commit/842ad222391c2a1fc56be825e1503057e5906e01))

- **nexus-web**: One Roles & permissions UI for the platform, organizations and workspaces
  ([`bba93fa`](https://github.com/jupyter-naas/abi/commit/bba93fa67ff33789b83cdaf08f3d52597c7de23d))

- **nexus-web**: Sign in through identity providers on a cookie session
  ([`9c925c1`](https://github.com/jupyter-naas/abi/commit/9c925c10e25ffb38f8de3ad6114fba91d017dd07))

- **nexus-web**: Sign-in is the identity provider's, nothing else
  ([`f5580ff`](https://github.com/jupyter-naas/abi/commit/f5580ff5e8d4950cfa70678451d72e32b62524cf))

- **nexus-web**: View as another person, with the picker, the banner and Stop
  ([`6b8e909`](https://github.com/jupyter-naas/abi/commit/6b8e909143b9211877aedb7ddd58e887bb7a280e))

- **nexus-web**: Workspace settings show only the workspace's set
  ([`2016a6a`](https://github.com/jupyter-naas/abi/commit/2016a6afdca499bf553a9300a773308abf9b584b))

- **sdk**: App bodies stream between Nexus and the module
  ([`fadf80f`](https://github.com/jupyter-naas/abi/commit/fadf80fcfd8ef5ed0597fb7716d1dcb22f6cd662))

- **web**: Policies and scopes in container paths
  ([`f32fb6b`](https://github.com/jupyter-naas/abi/commit/f32fb6bebf30afe1d96bba537f497abb682aafa0))

### Refactoring

- Review minors for module scopes
  ([`750e738`](https://github.com/jupyter-naas/abi/commit/750e7389e526924896500b673e1dbdead050381c))

- **nexus**: Group a user's own runs by the action that reads them; type a test's tools
  ([`18ac381`](https://github.com/jupyter-naas/abi/commit/18ac38120fd153fab4f1886c804dcf144f1a1ab2))

### Testing

- The SDK demo reaches identity; client engines get its NATS facade
  ([`6719f48`](https://github.com/jupyter-naas/abi/commit/6719f4822d77543a35c4758e9852fc59466012fb))

- **nexus**: Tell a platform admin apart with an action no Nexus user holds
  ([`b207a58`](https://github.com/jupyter-naas/abi/commit/b207a58845dce8219472acd1223ba98ce8940957))

- **nexus**: The API tests follow the permission system's names and memberships
  ([`b01fd75`](https://github.com/jupyter-naas/abi/commit/b01fd75d2470c644018765dc79fd8ad59bd843e0))

- **nexus**: The platform tables list the accounts ABI made at identity providers
  ([`0411b18`](https://github.com/jupyter-naas/abi/commit/0411b186ce302ce989a14c822b7ee759ac93618d))

- **nexus**: The upgrade of access policies and groups on the SQLite store, with containers made
  after the sets' move
  ([`2135322`](https://github.com/jupyter-naas/abi/commit/2135322a30fbbe5f07bc4a7c610be47ffda05053))

- **nexus-web**: The login page keeps the built-in login beside a default provider
  ([`9c3b0c4`](https://github.com/jupyter-naas/abi/commit/9c3b0c41bd3ea792795468cd15165237a2704e71))


## v3.6.3 (2026-11-04)

### Bug Fixes

- **nexus/apps**: List remote module apps as installed
  ([`deedc33`](https://github.com/jupyter-naas/abi/commit/deedc33ee29505ca12fade86c54b512630815588))


## v3.6.2 (2026-11-04)

### Bug Fixes

- **nexus/maps**: Ignore Leaflet zoom transition end after map teardown
  ([`223c174`](https://github.com/jupyter-naas/abi/commit/223c174f8b85169884cd309ba4aac3b252d4dd77))


## v3.6.1 (2026-11-02)

### Bug Fixes

- **nexus**: Shrink public image assets to cut package size
  ([`e28debd`](https://github.com/jupyter-naas/abi/commit/e28debd7110eedecca87caa8201327757747c358))


## v3.6.0 (2026-10-30)

### Bug Fixes

- **auth**: Reorder imports in auth primary adapter schemas and profile links test
  ([`23e606f`](https://github.com/jupyter-naas/abi/commit/23e606fc7f6c057d2606b300ee32fd93a0b5a9a1))

### Chores

- **nexus-web**: Stop tracking generated next-env.d.ts [skip ci]
  ([`77ca8be`](https://github.com/jupyter-naas/abi/commit/77ca8bef9ee126d5f80b8c6910415c8317fdb50b))

### Features

- **auth,linkedin**: Add owner_linkedin_url support and profile links
  ([`cb75a36`](https://github.com/jupyter-naas/abi/commit/cb75a362bebc608b001214ced4faa265aaf51c30))


## v3.5.0 (2026-10-26)


## v3.4.0 (2026-10-26)

### Bug Fixes

- Review findings of the durable workflows task
  ([`f2d12d8`](https://github.com/jupyter-naas/abi/commit/f2d12d8a8e61352e4f06eea466a48ac643a24a3c))

- **nexus**: A start never answers with an old run under a reused id
  ([`f631c62`](https://github.com/jupyter-naas/abi/commit/f631c62080c432597077a0bf8f93eff122006a19))

- **nexus**: Following a run of an unregistered module lists the catalogs once
  ([`06a22e0`](https://github.com/jupyter-naas/abi/commit/06a22e0d8102e6698c70e67a06e8cae563bb703b))

- **nexus**: Jsonschema>=4.18, steps and previews robust to bad data
  ([`d0636ac`](https://github.com/jupyter-naas/abi/commit/d0636acc38f8a10a0d641110d3d54267c6362996))

- **nexus**: Required inputs first in the launch form, a repeated start answers with its run's state
  ([`2ffeb52`](https://github.com/jupyter-naas/abi/commit/2ffeb5205c6608744c72f3c5dcfa27dcb68cd91d))

- **nexus**: The schema validator resolves references inside the schema only
  ([`e2a430b`](https://github.com/jupyter-naas/abi/commit/e2a430b2fdd410d10f823de1112774c34ee0e2a1))

- **remote-modules**: Close review findings on processes and ontologies
  ([`b5312b0`](https://github.com/jupyter-naas/abi/commit/b5312b0ea30719c8a1075c499b98f0ed3efe0548))

### Documentation

- **nexus**: Workflows in the Jobs tab and /api/workflows
  ([`229306b`](https://github.com/jupyter-naas/abi/commit/229306bf986c022fd1921054ec63fa02c562f0b6))

### Features

- **nexus**: List remote module ontologies in the ontology catalog
  ([`c9510da`](https://github.com/jupyter-naas/abi/commit/c9510da5cb00f668e8b382ebb6d14077da0370f5))

- **nexus**: Workflows in System → Jobs
  ([`a730c27`](https://github.com/jupyter-naas/abi/commit/a730c27e8279d0d34d4d8fe0726c92469b95ace4))

- **nexus**: Workflows in the jobs backend and /api/workflows
  ([`60dd717`](https://github.com/jupyter-naas/abi/commit/60dd717b5885774bc2bf2a41b0d642f09d3ac226))

- **sdk**: Run remote workflows and pipelines as jobs
  ([`290dc66`](https://github.com/jupyter-naas/abi/commit/290dc66602b1f303c5cd3fc051f04b9572235d29))

### Testing

- **nexus**: Workflows wired over the jobs adapters by the factory
  ([`cbf714e`](https://github.com/jupyter-naas/abi/commit/cbf714e8c591c78f82c152fa1c7cd94baf82a2ca))


## v3.3.0 (2026-10-23)

### Features

- **config**: Improve API URL resolution for local and HTTPS environments
  ([`64b6a41`](https://github.com/jupyter-naas/abi/commit/64b6a41ca4c7c33c3e2abf7370ae573c2c3fa559))

- **workspace**: Add WorkspaceGroupSelect component and refactor workspace group selection
  ([`10a8657`](https://github.com/jupyter-naas/abi/commit/10a8657b244e25e8d521d00bec515ae32edba54a))

- **workspace**: Commit staged changes for workspace features
  ([`e1d6e58`](https://github.com/jupyter-naas/abi/commit/e1d6e586e8c9fc234159bad7d52aa6278d6e98bb))

- **workspace-owner-select**: Enhance workspace owner select component with searchable dropdown and
  keyboard navigation
  ([`bf042b4`](https://github.com/jupyter-naas/abi/commit/bf042b4809e39d0c417a933f98526fec843bd9b4))

- **workspaces**: Add default workspace colors from org branding and instance search filter
  ([`44aa71f`](https://github.com/jupyter-naas/abi/commit/44aa71f59d4bb29a8e213e7cb351fbfaed38e0ca))

### Refactoring

- Add owner + enable feature instances on workspace creation
  ([`222e3f4`](https://github.com/jupyter-naas/abi/commit/222e3f4494b239a68074c67ea787c02ecfa97d35))

- Commit staged changes for various libs and apps
  ([`3c52466`](https://github.com/jupyter-naas/abi/commit/3c5246681dfe4a341e18c43897439f1e8989e676))

- **workspace-features**: Update agent feature access and registry
  ([`c898df7`](https://github.com/jupyter-naas/abi/commit/c898df7846fe43200d34aa8f8fb910f46df2092d))


## v3.2.0 (2026-10-22)

### Chores

- Update lockfiles and fix next-env.d.ts reference path
  ([`b9c49a0`](https://github.com/jupyter-naas/abi/commit/b9c49a0665440dd44bf7ccc6a771e9590ba4719b))

### Features

- **workspace**: Add workspace feature overrides validation and preseeding config
  ([`ea6c951`](https://github.com/jupyter-naas/abi/commit/ea6c95154f7a239883a8a55a067a993d4e00faef))

- **workspaces**: Let org admins edit features from workspace settings
  ([`5007e31`](https://github.com/jupyter-naas/abi/commit/5007e31512a24173ba96fcfbf47453f40872ba5d))

- **workspaces**: Reject feature overrides on personal workspaces
  ([`7f56a3e`](https://github.com/jupyter-naas/abi/commit/7f56a3eb47ade9be8a29c179d694a6c4a4e6faa7))


## v3.1.2 (2026-10-21)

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


## v3.1.1 (2026-10-21)


## v3.1.0 (2026-10-21)

### Bug Fixes

- **nexus-web**: Port code added on main to Next 15 and React 19
  ([`7d9d902`](https://github.com/jupyter-naas/abi/commit/7d9d902ef95afcb5913249509e63408dc411c5f4))

### Features

- **nexus-web**: Update and add tests for chat primary adapter and web components
  ([`eda0e8e`](https://github.com/jupyter-naas/abi/commit/eda0e8e6d8b167990115cb053b79640b87daec98))


## v3.0.0 (2026-10-20)


### Upgrade notes (3.0)

- `naas-abi` requires `naas-abi-core[nats]` instead of `naas-abi-core[dagster]`:
  a project without NATS adds the legacy `naas-abi-core[dagster,rabbitmq]`
  extras itself.
- Nexus lists and chats with remote modules' agents (the chat API takes a
  remote agent's id), serves their apps sandboxed under a per-user,
  per-workspace grant (`POST /api/apps/remote-grant`), and has the super-admin
  System app (`/api/admin/system/`).
- App link tokens (`POST /api/apps/access-token`) no longer authenticate
  `/api/*`; a user's agent toggle now sticks across config syncs (migration
  `0057_agent_enabled_override`).
- Guide: [Migrate from 2.x to 3.0](https://docs.naas.ai/user-guide/upgrade/migrate-to-3).
  Every change: [Breaking changes in 3.0](https://docs.naas.ai/user-guide/upgrade/breaking-changes-3).

## v2.89.0 (2026-10-20)

### Bug Fixes

- **slides**: Guard semantic text edits and improve image quality
  ([`d1a017e`](https://github.com/jupyter-naas/abi/commit/d1a017e071ff0dea7f90162431e02c62f0ae4104))

- **slides**: Refresh preview after image replacement
  ([`194a482`](https://github.com/jupyter-naas/abi/commit/194a4824fd5178480e52e3b69ad0bec425274a69))

- **slides**: Satisfy ABI lint checks
  ([`087fd50`](https://github.com/jupyter-naas/abi/commit/087fd50860dbf10530996253258473a75ac060bd))

### Features

- **slides**: Preserve semantic editor contributions
  ([`6f244f6`](https://github.com/jupyter-naas/abi/commit/6f244f6b5165e2fd98850b6c00f3b9cbd1a0057e))

### Refactoring

- **slides**: Keep ABI implementation generic
  ([`146c6ae`](https://github.com/jupyter-naas/abi/commit/146c6ae486aab67bcd69251f97548aa83bb0a37b))


## v2.88.0 (2026-10-20)

### Features

- **org-branding**: Integrate org branding cache for border radius and theme
  ([`ab80e93`](https://github.com/jupyter-naas/abi/commit/ab80e93d31ece6228d0d033a03c4aa0103a86b99))

## v2.87.0 (2026-10-15)

### Bug Fixes

- **roles**: Update roles badge to show count of roles instead of grants
  ([`6a9eaa3`](https://github.com/jupyter-naas/abi/commit/6a9eaa3324344ba4f32304459770c5323cd89a13))

- **workspace**: Remove fallbackColor usage and update desk wallpaper styling
  ([`a9644cf`](https://github.com/jupyter-naas/abi/commit/a9644cfc13f34ac079c03d4936a9e989dffe9ac7))

- **workspaces**: Update workspace link to home instead of maps
  ([`794a38f`](https://github.com/jupyter-naas/abi/commit/794a38faef404f51b877846e482eba4d12367550))

### Chores

- **next**: Update next and eslint-config-next to 14.2.35
  ([`1af4422`](https://github.com/jupyter-naas/abi/commit/1af442203d4ba58080bd45807079d09902db25b3))

### Features

- **auth**: Add per-organization member profile pictures and tests
  ([`a0735f8`](https://github.com/jupyter-naas/abi/commit/a0735f8240bde35bab015e7198e059fe20dc1508))

- **auth,api,web**: Implement nexus org member profile enhancements
  ([`e4d14d2`](https://github.com/jupyter-naas/abi/commit/e4d14d2cef7e76ca6a748d94154c316535f168de))

- **branding**: Redirect old branding route to general branding settings
  ([`57cc8ed`](https://github.com/jupyter-naas/abi/commit/57cc8edb02b5611895c817d3ef73492a6d797827))

- **branding**: Update organization branding settings page and styles
  ([`58d5521`](https://github.com/jupyter-naas/abi/commit/58d5521df033c7dd791fc32e4f5ac94b127d71d6))

- **home**: Add desktop wallpaper editor and home menu bar enhancements
  ([`6414e56`](https://github.com/jupyter-naas/abi/commit/6414e56d4c46944e15d0085cc67e97218020b7ff))

- **next.config**: Disable Image Optimization API for security until Next.js >= 15.5.24
  ([`53bf84b`](https://github.com/jupyter-naas/abi/commit/53bf84b86bd6f5bfddcae38a164da1b760cc9fe1))

- **nexus-org-member-profile**: Add workspace import and update workspace seeding logic
  ([`f0db105`](https://github.com/jupyter-naas/abi/commit/f0db105d9d2d1d0ab5242448f6ddf1de24dd6c99))

- **nexus-org-member-profile**: Update multiple core, service, and UI files with workspace and
  feature flag enhancements
  ([`8809d85`](https://github.com/jupyter-naas/abi/commit/8809d857cd4e1b9d9f5aef718c6b64365d05effb))

- **nexus-org-member-profile**: Update platform managed users and workspace logos
  ([`8f67a03`](https://github.com/jupyter-naas/abi/commit/8f67a03a4bca806b058f1dab9627715beb5cff8a))

- **org-settings**: Add servers and services sections with detailed pages
  ([`9581551`](https://github.com/jupyter-naas/abi/commit/958155153e6a8565a4ccc1c8366c3299eeb2d4b0))

- **roles**: Update roles matrix and feature sorting
  ([`1c3cbe9`](https://github.com/jupyter-naas/abi/commit/1c3cbe91f54dea5f4044474c89ef381ffdb5f233))

- **roles**: Update roles page UI and functionality
  ([`1dcd880`](https://github.com/jupyter-naas/abi/commit/1dcd8804e560e6430834e6c45eebe74bdc4ddda1))

- **roles**: Update save button text to 'Save Changes' and add exclamation on saved
  ([`640f79a`](https://github.com/jupyter-naas/abi/commit/640f79a47162c4b02eaf6bfdbe39ac66bd7fb2d0))

- **workspace**: Add workspace group support in seed and UI
  ([`6dfdda4`](https://github.com/jupyter-naas/abi/commit/6dfdda4e87fc7b848d0843c211d5bf5f64914628))

- **workspaces**: Add group dropdown with new group input in workspace creation
  ([`15f0d74`](https://github.com/jupyter-naas/abi/commit/15f0d74c0c8f45b8f88d86d3fde83918fb59d282))


## v2.86.0 (2026-10-14)

### Bug Fixes

- **maps**: Refactor layer grouping and update dataset categories
  ([`d4a74d7`](https://github.com/jupyter-naas/abi/commit/d4a74d75f66808bfc63c94327ae9130ee506c51c))

- **maps**: Remove presence map references and update to use 'all' map
  ([`532c8f7`](https://github.com/jupyter-naas/abi/commit/532c8f754f79d2391e086353a99395963c2ea253))

- **maps**: Update feed and geojson debug handling
  ([`f1cad6c`](https://github.com/jupyter-naas/abi/commit/f1cad6c1bbff5792716049a4c5f971138f3eae3a))

- **maps,search**: Refine types and update map search subtitle
  ([`dcf6830`](https://github.com/jupyter-naas/abi/commit/dcf68306aecd91fa64842abb2d6c703ed9466734))

- **maps-components**: Adjust legend position and responsive max-width
  ([`99e9396`](https://github.com/jupyter-naas/abi/commit/99e93960c961ce4896a649d28dcf491324e5a8be))

- **nexus-map**: Update workspace maps routes and components
  ([`4035ccc`](https://github.com/jupyter-naas/abi/commit/4035ccc7f770a4e3c86e47bb892d72caaea41997))

### Chores

- **nexus-map**: Commit staged changes and push
  ([`df724fe`](https://github.com/jupyter-naas/abi/commit/df724fe722b9bf76d6508ac88c6ae26b2aa3a29f))

- **scripts**: Make generate_basemap_previews.py executable
  ([`3ffbb24`](https://github.com/jupyter-naas/abi/commit/3ffbb249136e9bf58260e50d4659b013308d9def))

### Code Style

- **web**: Update search input focus styles and clean up CSS
  ([`6bc38b8`](https://github.com/jupyter-naas/abi/commit/6bc38b8da5958092961565211b103d655263c788))

### Features

- **maps**: Add and update multiple map components, API routes, and services
  ([`5d43d37`](https://github.com/jupyter-naas/abi/commit/5d43d37b0d2e86dfc026119a53ac0949a05d6a33))

- **maps**: Add basemap previews and basemap control component
  ([`e5fc896`](https://github.com/jupyter-naas/abi/commit/e5fc8963e416f3e417b8600f3c07b9585b4877be))

- **maps**: Add compactCountryCenters utility and related tests
  ([`1459573`](https://github.com/jupyter-naas/abi/commit/1459573638dda80669ea8eedda90f9a0ade18e94))

- **maps**: Add geojson debug support and modal UI
  ([`ead5430`](https://github.com/jupyter-naas/abi/commit/ead5430786acd60a0a3142abb6c05f73a5829c86))

- **maps**: Add new map icons and layer colors
  ([`36ab3d9`](https://github.com/jupyter-naas/abi/commit/36ab3d9544a495a2cf34983c4045b1a100c12807))

- **maps**: Add point search component and related styles
  ([`9040303`](https://github.com/jupyter-naas/abi/commit/904030374e882fb9a4f08b2de748ee39b4f28942))

- **maps**: Update and add multiple map components and API routes
  ([`0a1c3b5`](https://github.com/jupyter-naas/abi/commit/0a1c3b5c5123e773b54c7071c97d00dbeadd7753))

- **maps**: Update maps components and styles with region filter and sidebar layer counts
  ([`44aa3c0`](https://github.com/jupyter-naas/abi/commit/44aa3c096142682efa16c6810e07c965f1ca77e5))

- **maps**: Update nexus maps groups and related components
  ([`bb22ddd`](https://github.com/jupyter-naas/abi/commit/bb22ddd24bd65dc11e0142186711df5ac43c4127))

- **nexus-map**: Add extensive updates and new features for nexus maps module
  ([`f496b5f`](https://github.com/jupyter-naas/abi/commit/f496b5f77261e496625206703ccea22207e00415))

- **nexus-map**: Update nexus maps groups and workspace config
  ([`d560e24`](https://github.com/jupyter-naas/abi/commit/d560e24a588405e222d1a8321957ef4a6fda0847))


## v2.85.0 (2026-10-13)

### Features

- **workspace**: Add keepPanelClosedOnNextRoute to control panel state on route changes
  ([`a3a1ec6`](https://github.com/jupyter-naas/abi/commit/a3a1ec63c1ceb1ec0bffa28fa1428118f427b221))


## v2.84.0 (2026-10-13)

### Bug Fixes

- **nexus**: Satisfy Users table TypeScript for export and pane
  ([`4436d23`](https://github.com/jupyter-naas/abi/commit/4436d23e7524aae83e9dfddf2bc4869792f2394a))

### Features

- **nexus**: Rebuild org Users table with column filters
  ([`5a46b01`](https://github.com/jupyter-naas/abi/commit/5a46b01e0a6693261c2b162f0eebf158b1b66f64))


## v2.83.1 (2026-10-12)

### Bug Fixes

- **nexus**: Restrict org admin reads to owners and admins
  ([`9bf1349`](https://github.com/jupyter-naas/abi/commit/9bf134980ee79673e942a3400534cfb89b457082))


## v2.83.0 (2026-10-09)

### Bug Fixes

- **identity_graph**: Drop graph silently instead of clear
  ([`3353bef`](https://github.com/jupyter-naas/abi/commit/3353bef7ce404f9728aeb478c246627f5396b9b3))

- **triple_store**: Decode invalid UTF-8 error bodies in _raise_for_status
  ([`3353bef`](https://github.com/jupyter-naas/abi/commit/3353bef7ce404f9728aeb478c246627f5396b9b3))

### Features

- **files**: Add PDF preview support for PPTX files
  ([`f56e33f`](https://github.com/jupyter-naas/abi/commit/f56e33f23b88498cbfb0c3e7d1b9bbc230c0bf8f))

- **identity_graph**: Retry sync on Fuseki dataset lock races
  ([`3353bef`](https://github.com/jupyter-naas/abi/commit/3353bef7ce404f9728aeb478c246627f5396b9b3))

### Refactoring

- **files**: Reorganize file drives and add platform drive
  ([`ad0eed4`](https://github.com/jupyter-naas/abi/commit/ad0eed46afa5d61217b7ab07f63cf35ba1502d72))

### Testing

- **triple_store**: Add test for _raise_for_status decoding invalid UTF-8
  ([`3353bef`](https://github.com/jupyter-naas/abi/commit/3353bef7ce404f9728aeb478c246627f5396b9b3))


## v2.82.0 (2026-10-09)

### Bug Fixes

- **agent**: Add chat_source flag to ToolResponseEvent and support tool metadata opt-out
  ([`e197797`](https://github.com/jupyter-naas/abi/commit/e1977973d8d7c4809c2dd589553ecc7d51563825))

### Features

- **chat**: Add topnav File → New Chat menu to start a new chat
  ([`fbcca0e`](https://github.com/jupyter-naas/abi/commit/fbcca0ebeac462eb6ec5909d5e67ac141af523d9))

- **files**: Add drive settings and refresh integration in files explorer
  ([`79bfcd8`](https://github.com/jupyter-naas/abi/commit/79bfcd828833b4ba3a2224f175c6d10d9c4bb722))

- **files**: Enforce read-only system files with dot-prefix
  ([`697ab03`](https://github.com/jupyter-naas/abi/commit/697ab03ddf46714c6f243ee585e8935b546e5403))

- **maps**: Add comprehensive maps layouts service and UI components
  ([`5e626e6`](https://github.com/jupyter-naas/abi/commit/5e626e606fb5d942df4f0031afd650e8dbb29031))

- **maps**: Add natural earth countries proxy and enhance maps components
  ([`1780b95`](https://github.com/jupyter-naas/abi/commit/1780b95d5d235c23b2f0bfbf4e214f86ca0806e5))

- **people-intel**: Add support for include_suffixes in graph config and workspace manifest
  ([`ac6e604`](https://github.com/jupyter-naas/abi/commit/ac6e6042f0f2ed92ac97fa889d9a559443ea05ba))

- **search**: Add SearchMenuBar component and integrate in workspace search page
  ([`74c7cb3`](https://github.com/jupyter-naas/abi/commit/74c7cb3f46a2e5b62889958ef6f61380d4af2df0))

- **shell**: Improve quick-open positioning and topnav app menu
  ([`c9688bc`](https://github.com/jupyter-naas/abi/commit/c9688bc7899ba06fa6cde3cade9a8be80ac92d63))

- **tenant-context**: Add document title detail context and hook
  ([`b143171`](https://github.com/jupyter-naas/abi/commit/b143171693c9c5121fe2113c0edfd4a70e7512b0))

- **workspaces**: Add background image support with staging, preview, and commit functionality
  ([`9805a4b`](https://github.com/jupyter-naas/abi/commit/9805a4b6d4e89e8a37608d5a6263c1ebf8db2520))

### Refactoring

- **app-menu**: Use shared app menu classes for consistency
  ([`93be22a`](https://github.com/jupyter-naas/abi/commit/93be22a54e70117d9e1096765fa1f842143c3669))

- **graph-explorer-sidebar**: Update sidebar layout and search input styling
  ([`52468b9`](https://github.com/jupyter-naas/abi/commit/52468b934e5527ba2201e41c4d2e1d1b8c4ce23f))

- **maps**: Add basemap radio and home row for layouts
  ([`fe39897`](https://github.com/jupyter-naas/abi/commit/fe39897bcfd8b25df38f7cbb30a901cad8a8b972))

- **sidebar**: Improve panel section handling and prefetching
  ([`26bc4c3`](https://github.com/jupyter-naas/abi/commit/26bc4c395d552b2dc49eed0f70910f21ad4ddc9e))

- **sidebar**: Improve styling of 'All topics' row in search section
  ([`0612d2d`](https://github.com/jupyter-naas/abi/commit/0612d2d77c10d813a3a0d820f3565ba77df78349))

- **workspace**: Minor UI and path comment improvements
  ([`6ef0a2c`](https://github.com/jupyter-naas/abi/commit/6ef0a2cb78d15d6948d39d84405b8147cac77e4c))

- **workspaces**: Apply workspace seed fields with special handling for background image
  ([`a8bc929`](https://github.com/jupyter-naas/abi/commit/a8bc929f260b8cb2f3b95f1211c80b46e70d39c1))


## v2.81.1 (2026-10-08)

### Bug Fixes

- **nexus**: Copy the class name onto the stored agent row
  ([`d7b8105`](https://github.com/jupyter-naas/abi/commit/d7b8105ced6c6371afba3326820a578a5785b22d))


## v2.81.0 (2026-10-07)

### Bug Fixes

- **files**: Handle mixed timezone-aware and naive timestamps in file sorting
  ([`3390a87`](https://github.com/jupyter-naas/abi/commit/3390a872573c98a9595d9feed8d9589fee23d4ff))

### Features

- **files**: Add My Drive support with manifest and default folders
  ([`47892ee`](https://github.com/jupyter-naas/abi/commit/47892ee45e13a4c15f2fde4903358889c1ca5d7d))

- **files-section**: Expand default drives on sidebar open and workspace change
  ([`86615d6`](https://github.com/jupyter-naas/abi/commit/86615d65ba7782366fa8fce35d0ddb7cf83f8832))

- **workspace-drive**: Add workspace drive writer and backfill
  ([`e556b65`](https://github.com/jupyter-naas/abi/commit/e556b65a6dd74e856514434a08bd0bd4e1e20023))

### Testing

- **auth**: Add tests for avatar storage adapter and legacy avatar migration
  ([`7905cbb`](https://github.com/jupyter-naas/abi/commit/7905cbb3396b6977b318ffd8f7c4425bd43e1cde))


## v2.80.2 (2026-10-07)

### Bug Fixes

- **nexus**: Keep the agent list tied to its workspace
  ([`2a5b68d`](https://github.com/jupyter-naas/abi/commit/2a5b68de1d6aa1b4b0124187ac971c473181a541))


## v2.80.1 (2026-10-07)

### Bug Fixes

- **files**: Update legacy storage migration to handle S3-like listing behavior
  ([`adc4e9f`](https://github.com/jupyter-naas/abi/commit/adc4e9f086dc035084ddf4f5d71aa5353d0c18b9))


## v2.80.0 (2026-10-07)

### Bug Fixes

- **search-topics**: Improve snippet explanation and fix thread safety in search
  ([`dd0107f`](https://github.com/jupyter-naas/abi/commit/dd0107f9d8eb916ffff1b67cd9ae2000c964f893))

### Features

- **intel-processes**: Add organization and people logo pipelines and utilities
  ([`d39062b`](https://github.com/jupyter-naas/abi/commit/d39062ba961596f4661354af9a1a47922b1723b3))

- **search**: Add highlight toggle and improve search UI
  ([`41f5a62`](https://github.com/jupyter-naas/abi/commit/41f5a62214dedc9d55b26be1441bd8d0a4537c5c))

- **search**: Add metadata rows display for topic results
  ([`3feb48c`](https://github.com/jupyter-naas/abi/commit/3feb48ca6434c1edc1fa81356e4d8463a47c5492))

- **search**: Add multi-tier caching for topic search results and details
  ([`7436ef7`](https://github.com/jupyter-naas/abi/commit/7436ef7b19892f15965c3baa875f47ff62350078))

- **search**: Enhance person search with weighted text matching and add related test
  ([`b41fa48`](https://github.com/jupyter-naas/abi/commit/b41fa48f3d3f19b8a99374d927252e962ea1e584))

- **search**: Enhance topic search with LinkedIn and website info
  ([`889b508`](https://github.com/jupyter-naas/abi/commit/889b508bf3c5f14840b02ed3e19cc5ff5b48d5c6))

- **search-topics**: Add grouping and client info to topic search results
  ([`c5828e1`](https://github.com/jupyter-naas/abi/commit/c5828e16641d274a00b66e60122edbb944ba05f5))


## v2.79.1 (2026-10-06)

### Bug Fixes

- **nexus**: Forward the content type through the app-html proxy
  ([`e980bf0`](https://github.com/jupyter-naas/abi/commit/e980bf092cf4aa0935c1a87785eee1fea2006a8c))


## v2.79.0 (2026-10-05)

### Bug Fixes

- Onto2py code generated
  ([`3d4283a`](https://github.com/jupyter-naas/abi/commit/3d4283a305bf04794270d4704c3975be63f76e35))

- **ontology-file-network**: Correct initial state of zoneBuckets to false
  ([`9011c2a`](https://github.com/jupyter-naas/abi/commit/9011c2a845dde8f8fa1b45d32029491b3209e63a))

### Chores

- Commit staged changes
  ([`50d907d`](https://github.com/jupyter-naas/abi/commit/50d907d0cb5df755ed38cc2565adf0150a535c8a))

- Run onto2py on NaasABIOntology (conso processes)
  ([`10995d2`](https://github.com/jupyter-naas/abi/commit/10995d2e1b981761dae8946d2da3fee90379055e))

### Features

- **graph**: Add BFO edge rules and orthogonal grid routing
  ([`aacad22`](https://github.com/jupyter-naas/abi/commit/aacad227ed0f3ab02036357a67ac9c07a20b668c))

- **graph**: Enhance BFO edge routing and zone layout
  ([`2941235`](https://github.com/jupyter-naas/abi/commit/2941235726aeadc28a3b33575ff493169379ce32))

- **ontology**: Add ancestor classification for BFO buckets
  ([`70ab431`](https://github.com/jupyter-naas/abi/commit/70ab43175b0c2b11e159a5b0e4eb21024999ec41))

### Refactoring

- **ontologies**: Add action classes for geospatial and administrative regions
  ([`4dbffc8`](https://github.com/jupyter-naas/abi/commit/4dbffc8b5876b5e91593f8794ebef9d08ad196b4))

- **ontologies**: Add new ontology-related modules and tests
  ([`5e9ec6a`](https://github.com/jupyter-naas/abi/commit/5e9ec6a19162fe5263bf7bdcd203f22bb3eb33e4))

- **ontologies**: Improve module ontology consolidation and path resolution
  ([`7d3bc9a`](https://github.com/jupyter-naas/abi/commit/7d3bc9a3eb346e7f116e1f0fa5839c4c6011e64e))

- **ontologies**: Update and add DocumentContentEntity ontology modules and related classes
  ([`fa6df3c`](https://github.com/jupyter-naas/abi/commit/fa6df3c6605687d2e814aa92e4c856c31e8898c1))

- **ontologies**: Update and add multiple ontology classes and processes
  ([`41f436a`](https://github.com/jupyter-naas/abi/commit/41f436a71c5cd42eba37f84a1fbb499a341dc4ca))

- **ontologies**: Update multiple ontology and process modules
  ([`41a95b3`](https://github.com/jupyter-naas/abi/commit/41a95b31bf70d199fc568d22e9db03e990eb8e3e))

- **ontologies**: Update ontology imports and remove deprecated classes
  ([`e85d98a`](https://github.com/jupyter-naas/abi/commit/e85d98a3e14953923aa6d21a17a972b10d14c01d))

- **ontology**: Add process slices endpoint and tests
  ([`d4ef150`](https://github.com/jupyter-naas/abi/commit/d4ef150dadf9489329134745d007e99c5f0c69b7))

- **ontology**: Add support for fiat boundary buckets in BFO ontology
  ([`f47b04a`](https://github.com/jupyter-naas/abi/commit/f47b04a6811fb85bbc946f705af1909fa07a4188))

- **ontology**: Update ontology page and graph components
  ([`6dfcceb`](https://github.com/jupyter-naas/abi/commit/6dfcceb5aefce63a2e2b4aaf27870d84e9904a2d))

- **ontology**: Update sidebar file picker to sync with dashboard selection
  ([`0d79ee2`](https://github.com/jupyter-naas/abi/commit/0d79ee232f2784a9356c264f4a6e6afae58acaa0))

- **search**: Enhance topics builtin queries and enrich data
  ([`08fcf76`](https://github.com/jupyter-naas/abi/commit/08fcf76e6360fc70d2f9c80e45e3cb35c37ccc6e))

### Testing

- **graph**: Add tests for facing cards and improve orthogonal grid routing
  ([`1fb54b6`](https://github.com/jupyter-naas/abi/commit/1fb54b606c90329b43d24208bfba38b77e0ef568))


## v2.78.0 (2026-10-05)

### Features

- **nexus-web**: Raise chat attachment upload limit from 5MB to 10MB
  ([`0d51e97`](https://github.com/jupyter-naas/abi/commit/0d51e9702e5d3811bb4d87e66ba5fd556315ee4f))


## v2.77.0 (2026-10-04)


## v2.76.0 (2026-10-02)

### Features

- **settings**: Update Nexus settings design system and UI components
  ([`f0fa360`](https://github.com/jupyter-naas/abi/commit/f0fa360ecffc894981b2d31f152a5a62190b8efb))

- **settings-cache**: Add 24h API cache for settings pages with manual reload
  ([`df9a6b0`](https://github.com/jupyter-naas/abi/commit/df9a6b058dfcc031f4694a8e6620e5befe3261ec))

- **settings-cache**: Add 24h caching middleware for Nexus settings API
  ([`43b9ebc`](https://github.com/jupyter-naas/abi/commit/43b9ebc5061ea53c5daca65a0332a17ad1e07be4))

### Refactoring

- **settings**: Large refactor of Nexus settings UI and components
  ([`2a04ea2`](https://github.com/jupyter-naas/abi/commit/2a04ea2c8bd406f2671cd40975ca01117ec6bc90))

- **settings**: Update components settings cache and remove reload button from org header
  ([`13b5afc`](https://github.com/jupyter-naas/abi/commit/13b5afcaed8c38983517a2ed53415455f0620047))

- **settings**: Update nexus settings design system and related components
  ([`4daec20`](https://github.com/jupyter-naas/abi/commit/4daec2050a5761d2702aa464c25ea3a6f760025b))


## v2.75.0 (2026-10-01)

### Bug Fixes

- **nexus**: Update workspace navigation to use home path
  ([`e065406`](https://github.com/jupyter-naas/abi/commit/e065406295fd5358a11b7aaba0795f9e04c9b628))

- **search-section**: Remove unused imports and clean up unused variables
  ([`760e2c7`](https://github.com/jupyter-naas/abi/commit/760e2c7a8d1435dbee9580e894137121269bf3c1))

### Features

- Init search
  ([`9f6f600`](https://github.com/jupyter-naas/abi/commit/9f6f60002fe6279b06d26a545cad5b436276e2b6))

- **search**: Add and reorder search section in sidebar navigation
  ([`e50bfb6`](https://github.com/jupyter-naas/abi/commit/e50bfb66ed86556448c59c776ce3cb0012582beb))

- **search**: Add workspace access requirement to topic endpoints
  ([`bfe45fa`](https://github.com/jupyter-naas/abi/commit/bfe45fa8af5cab7878208cee226d5f30b5e5dbfe))

- **search**: Improve safeImage to resolve API base URL
  ([`ad2c8a9`](https://github.com/jupyter-naas/abi/commit/ad2c8a9b4b5e3a81c02d5e3fdb1276286fe51343))

- **search-nexus**: Add client vs employer distinction and improve search topics
  ([`ed746ff`](https://github.com/jupyter-naas/abi/commit/ed746ff428079e8385426ae7bc223f5416af47a0))

### Refactoring

- **agents**: Simplify agents page by removing unused code and hooks
  ([`094e9c7`](https://github.com/jupyter-naas/abi/commit/094e9c74775fab34e7d84c684931c54209c3e182))


## v2.74.0 (2026-09-30)


## v2.73.5 (2026-09-24)

### Bug Fixes

- **auth**: Lock registration, guard Ollama routes, enforce sign-in rate limits
  ([`df2a296`](https://github.com/jupyter-naas/abi/commit/df2a296a88ca4d3da6a1846cc175b76d46525edb))


## v2.73.4 (2026-09-24)

### Bug Fixes

- **auth**: Remove default admin passwords and API key
  ([`731802c`](https://github.com/jupyter-naas/abi/commit/731802cce3fe0aaf3367331ee8216df78a2cbbf9))

### Testing

- **auth**: Generate the custom seed password instead of a literal
  ([`dae7107`](https://github.com/jupyter-naas/abi/commit/dae71072ab2bd36b611ec59d783708d2846b411c))


## v2.73.3 (2026-09-24)

### Bug Fixes

- **api**: Remove the /token endpoint that issued ABI_API_KEY
  ([`101085f`](https://github.com/jupyter-naas/abi/commit/101085f5dbcd209a7d8614b858f7a75fe9ff23cb))

### Code Style

- **naas_abi**: Sort imports after the tools move
  ([`d0b1e77`](https://github.com/jupyter-naas/abi/commit/d0b1e77cb9de0f1ea414816a2e5b0535d0f77935))

### Refactoring

- Nexus shell
  ([`9386e60`](https://github.com/jupyter-naas/abi/commit/9386e60a2af4d2a350120bab7d0b1273142728a5))

- **naas_abi**: Move agents/tools to the module root
  ([`36f6284`](https://github.com/jupyter-naas/abi/commit/36f628425ac59121c8c85bab53a5e0fa40002785))


## v2.73.2 (2026-09-23)

### Bug Fixes

- **nexus**: Renew user sessions automatically
  ([#1251](https://github.com/jupyter-naas/abi/pull/1251),
  [`d331489`](https://github.com/jupyter-naas/abi/commit/d3314893a7b21e18c49e8f6d59aa7c533903b77b))


## v2.73.1 (2026-09-22)

### Bug Fixes

- **nexus/files**: Render markdown and CSV cleanly in preview.
  ([#1295](https://github.com/jupyter-naas/abi/pull/1295),
  [`93a2d87`](https://github.com/jupyter-naas/abi/commit/93a2d87e4df01514f43e57ac160217d0834f3754))


## v2.73.0 (2026-09-22)

### Features

- **nexus**: Native Sheets editor, formulas, resizing, and SheetsAgent
  ([#1297](https://github.com/jupyter-naas/abi/pull/1297),
  [`135967f`](https://github.com/jupyter-naas/abi/commit/135967f33be441c7afa9f4d82e7f1f40a4c7c465))


## v2.72.5 (2026-09-22)

### Bug Fixes

- **graph**: Handle additional exceptions in graph primary adapter and improve instance pairs query
  ([`345d35d`](https://github.com/jupyter-naas/abi/commit/345d35db63f528b12a1d0e2f23b9c7ca4c08774e))

- **graph**: Limit dataset to graphs pinned by VALUES clause
  ([`8c1b85c`](https://github.com/jupyter-naas/abi/commit/8c1b85c358e8587a358d86f656e90dd17b1241d1))

- **graph**: Update explorer and graph service with improved snapshot metrics and error handling
  ([`583c3d8`](https://github.com/jupyter-naas/abi/commit/583c3d8f70a89816028fb3e78ea9c26b7a1c4d3d))

- **graph-explorer**: Remove parallel executor and fix loading message
  ([`1569f40`](https://github.com/jupyter-naas/abi/commit/1569f40b87076468644d521c98b10ff03337e02a))

- **graph-explorer**: Update graph explorer and related services with enhancements and fixes
  ([`ba578e3`](https://github.com/jupyter-naas/abi/commit/ba578e32a07db36be1810ff62349e4b0fd86a4c2))

- **nexus**: Improve graph class counts and loading state handling
  ([`7e39104`](https://github.com/jupyter-naas/abi/commit/7e39104d5106b8732792820790c254e92b1863c4))


## v2.72.4 (2026-09-21)

### Bug Fixes

- **nexus**: Align sidebar rows to 12px and drop app menu hover rings.
  ([`2304325`](https://github.com/jupyter-naas/abi/commit/23043258e933ad57416bf9181aae057dbbd7b85f))

- **nexus**: Open Files on comfortable spacing by default.
  ([`5ad72ab`](https://github.com/jupyter-naas/abi/commit/5ad72ab8a52fa4a4d3ffa43e475bd56023709e9e))

- **nexus**: Restore orthogonal ontology connectors and turn Files into a real explorer.
  ([`1a68145`](https://github.com/jupyter-naas/abi/commit/1a68145f9d252ebdb900b2a50755f60c50d6fbea))


## v2.72.3 (2026-09-21)

### Bug Fixes

- **nexus-web**: Pack dock icons instead of compressing them
  ([`d7c5782`](https://github.com/jupyter-naas/abi/commit/d7c5782737cfd04e9d5bdea35f030bfe0c8fbd73))


## v2.72.2 (2026-09-21)

### Bug Fixes

- **graph**: Avoid label aggregate alias collisions in Fuseki
  ([`12e2765`](https://github.com/jupyter-naas/abi/commit/12e27652b1b01040f310bf6e204cb6931c895f31))


## v2.72.1 (2026-09-21)

### Bug Fixes

- **auth**: Halve login wordmark height
  ([`7034343`](https://github.com/jupyter-naas/abi/commit/70343431062eb186ab529b87e4ff4227be6bc48d))


## v2.72.0 (2026-09-21)

### Bug Fixes

- **nexus-web**: Keep Maps helpers out of Next.js route modules
  ([`f2e5e97`](https://github.com/jupyter-naas/abi/commit/f2e5e97a707326f5e87b4d5a04fd132c0981dc94))

### Features

- **nexus**: Add graph map layers with pin inspector and live AIS/flights
  ([`35301d7`](https://github.com/jupyter-naas/abi/commit/35301d77fe1d42718cb7dabca8be890de3e4e86e))

- **nexus**: Implement method to remove generated catalog while preserving graph metadata
  ([`723af9b`](https://github.com/jupyter-naas/abi/commit/723af9b3e249c5a39717d8c65b8223de3be55bf4))


## v2.71.0 (2026-09-19)

### Features

- **nexus**: Add ontology dictionary, system views, and graph workspace policy
  ([`62be339`](https://github.com/jupyter-naas/abi/commit/62be33980b4364a58478d12e3b163af3ba190742))


## v2.70.0 (2026-09-17)

### Bug Fixes

- **chat**: Add missing class to suggestion label for styling
  ([`1760261`](https://github.com/jupyter-naas/abi/commit/1760261309225894948070a9ebb368160c9e43a3))

- **chat-interface**: Improve stop button behavior and clean up streaming state
  ([`40d3688`](https://github.com/jupyter-naas/abi/commit/40d36881c88ccedb7d1291c7a72ec3bbbf4fba58))

- **web**: Improve text wrapping and UI behavior in workspace home and chat interface
  ([`c7b5317`](https://github.com/jupyter-naas/abi/commit/c7b5317564125992eb8774c9574c693379af6122))

### Code Style

- **web**: Improve table cell word wrapping and responsive layout in globals.css
  ([`c318bf9`](https://github.com/jupyter-naas/abi/commit/c318bf943b382205190d68c98a03d1611cd23981))

### Features

- **abi-orchestrator**: Always enable Abi agent and pack naas_abi agents in chat roster
  ([`4b28516`](https://github.com/jupyter-naas/abi/commit/4b2851655be75137fb18800e407ba448052fa6e5))

- **apps**: Add apps last open session storage key and new app creation UI
  ([`943a23e`](https://github.com/jupyter-naas/abi/commit/943a23e24b26c06a733c1f0e551e57b334b1d33b))

- **apps**: Add support for optional manifest agent binding chat pane
  ([`fc76e13`](https://github.com/jupyter-naas/abi/commit/fc76e13d1da0f75aa7282b3777f1c7b3f31ac6cb))

- **bedrock**: Add GPT-5.6 Sol model support on Amazon Bedrock
  ([`42a9fdf`](https://github.com/jupyter-naas/abi/commit/42a9fdf21c40f8d7090583932a4ef33ffda1a689))

- **chat**: Add panel open state persistence in SuggestionsBlock component
  ([`98ce3ef`](https://github.com/jupyter-naas/abi/commit/98ce3ef63b962e2e8a1da5ee8474155f628291c5))

- **chat**: Wrap GFM tables in scrollable container inside message bubbles
  ([`8aa40db`](https://github.com/jupyter-naas/abi/commit/8aa40db721a3c605962f72aedea21c08ba9edaa5))

- **chat-interface**: Add suggestion preview mode to composer input
  ([`41cdced`](https://github.com/jupyter-naas/abi/commit/41cdced786d74e54f5c2b2b5098d879c5573c365))

- **nexus-build-app**: Add role-based visibility for office agents
  ([`02276d4`](https://github.com/jupyter-naas/abi/commit/02276d49c4f37924f647eb3ca8101dd2155a2f18))

- **nexus-build-app**: Enhance in-process ABI agent model resolution
  ([`2a2621a`](https://github.com/jupyter-naas/abi/commit/2a2621aedf675c485e01ea2cf801412268278a91))

- **skills**: Add Skills office agent for skill creation and management
  ([`fba50dd`](https://github.com/jupyter-naas/abi/commit/fba50ddc4bb068a3faa804270531366fa618f57a))


## v2.69.0 (2026-09-15)

### Features

- **nexus**: Detect slide decks by result shape
  ([`c229191`](https://github.com/jupyter-naas/abi/commit/c22919166e91cc006b28dd7bc82e3f36063ff8d9))


## v2.68.1 (2026-09-14)

### Bug Fixes

- **core,nexus**: Release sticky office turns that would leave empty bubbles
  ([`333e5d8`](https://github.com/jupyter-naas/abi/commit/333e5d8de15984905c21ad244462acc4485dfad7))

- **documents**: Satisfy ruff SIM103 in retains_active_turn
  ([`ba96f93`](https://github.com/jupyter-naas/abi/commit/ba96f930e5544d144d341a1f6c489ef19030eeae))


## v2.68.0 (2026-09-14)

### Bug Fixes

- **nexus**: Add title to slides deck updated event detail
  ([`47249c9`](https://github.com/jupyter-naas/abi/commit/47249c999b6c570fd2078222c01987355d3e729d))

- **nexus**: Export slides auto-title helper for chat
  ([`b447ab9`](https://github.com/jupyter-naas/abi/commit/b447ab97780d95f77a02d1dc56456ea67ea8d2db))

### Chores

- Drop documents CLI and template ADR from integration
  ([`21e04ad`](https://github.com/jupyter-naas/abi/commit/21e04ad2b4abc6fe2d6fdb8d7d1508b015b9035b))

### Features

- **nexus**: Add Documents office product
  ([`f917aa5`](https://github.com/jupyter-naas/abi/commit/f917aa5d475724075c94f87ddf99b90e92a93f4d))


## v2.67.0 (2026-09-11)

### Bug Fixes

- **lint**: Sort apply_nexus_platform_pipeline_test imports
  ([`8f28056`](https://github.com/jupyter-naas/abi/commit/8f280561fa4e21bc9eb234b8b737bb255ce50158))


## v2.66.1 (2026-09-10)

### Bug Fixes

- **apply_nexus_platform_pipeline**: Handle Fuseki write lock busy error
  ([`612e978`](https://github.com/jupyter-naas/abi/commit/612e9780b1e080bbe26b00b131c02f24d8a23996))


## v2.66.0 (2026-09-10)

### Features

- **sidebar**: Add event type picker and options with tests
  ([`3f031a8`](https://github.com/jupyter-naas/abi/commit/3f031a8d9ff5eac3ab980cf1bee923ad95819859))


## v2.65.0 (2026-09-10)

### Bug Fixes

- **quick-open**: Simplify quick open UI and update dependencies
  ([`c2577e2`](https://github.com/jupyter-naas/abi/commit/c2577e291cc348688adcca61f88d04624591212c))

- **shell**: Drop User/Business from the footer and open Workspaces in the column
  ([`957a8b0`](https://github.com/jupyter-naas/abi/commit/957a8b075279df83f74d89dafa02b4de59545e51))

- **slides**: Ignore preview edit-commit unless Manual edit is on
  ([`2b67cc7`](https://github.com/jupyter-naas/abi/commit/2b67cc7fce241831aa113dd4378ca7ca7a0da490))

### Features

- **chat**: Add suggestions block above composer input
  ([`35ee33e`](https://github.com/jupyter-naas/abi/commit/35ee33e50a946d5a40349d2f48d292db1dabaac9))

- **chat**: Integrate files block and update chat interface UI
  ([`4e7d36a`](https://github.com/jupyter-naas/abi/commit/4e7d36ab085232f0692a36664eceabb73bc53295))

- **chat**: Update chat-agent-selector styles and presentation info block
  ([`5f17875`](https://github.com/jupyter-naas/abi/commit/5f178750f0f9d015a60abaca9ed4b8583897a128))

- **events**: Add a JSON and BFO graph canvas
  ([`3e2c36d`](https://github.com/jupyter-naas/abi/commit/3e2c36d48c4bea06cc0b3828bcb80e9af571a8d6))

- **events**: Move the events feed into the left column
  ([`a346087`](https://github.com/jupyter-naas/abi/commit/a34608756de0ecd0d198d103d1ff4990f2ba1ea1))

- **nexus**: Share Monaco between Slides Code and Events JSON
  ([`063e60d`](https://github.com/jupyter-naas/abi/commit/063e60d679c11049b6e0096ac5856ce4bf70c25d))

- **shell**: Add column resize handle component and improve chat pane UI
  ([`b0960f1`](https://github.com/jupyter-naas/abi/commit/b0960f11c4d6e788be27035e81cf2d9c06f39fc2))

- **shell**: Integrate topnav content provider and update header
  ([`7aec8e7`](https://github.com/jupyter-naas/abi/commit/7aec8e761f02522304cce13ac07cffbac7b12a51))

- **shell**: Update platform status footer and sidebar behavior
  ([`b26a2fc`](https://github.com/jupyter-naas/abi/commit/b26a2fcecacc1250904c6167add7b33f9528b168))

- **slides**: Attribute commits to connected user
  ([`85cbd61`](https://github.com/jupyter-naas/abi/commit/85cbd61657cc77d01a074e86ac1fb4f9b419ade3))

- **slides**: Fix asset matching and preview editing
  ([`d9a879a`](https://github.com/jupyter-naas/abi/commit/d9a879ab05384ad5fe08fd6c3a9b452765ddf307))

- **slides**: Track cumulative 0.x semver per commit in history
  ([`50653bc`](https://github.com/jupyter-naas/abi/commit/50653bccc63e5a1bbba0f8b89a3358eb3d19c310))

- **slides**: Update multiple slide-related components and tools
  ([`83046e4`](https://github.com/jupyter-naas/abi/commit/83046e4543272805998cacbb1259a5617d1e9fc5))

### Refactoring

- Quick access topbar
  ([`bf525fa`](https://github.com/jupyter-naas/abi/commit/bf525fad747d85a09010a462887b5d9a7b40bc29))

- **slides**: Update slides tools with conventional commit messages
  ([`33ac2a7`](https://github.com/jupyter-naas/abi/commit/33ac2a7331702a4585ce6d4bc6a9e594d5076924))


## v2.64.1 (2026-09-08)

### Bug Fixes

- Update various files including pyproject.toml, manifest.json, CSS, and TSX components
  ([`2dab230`](https://github.com/jupyter-naas/abi/commit/2dab23059560b1155210787bfc09d855acbd4dd2))


## v2.64.0 (2026-09-08)

### Bug Fixes

- **slides**: Keep catalog headings and fixtures tenant-agnostic
  ([`b5fa830`](https://github.com/jupyter-naas/abi/commit/b5fa8300d61fe1235e93ae25825048a8a0bca820))

- **slides**: Print one 16:9 page per slide
  ([`daf8ec7`](https://github.com/jupyter-naas/abi/commit/daf8ec7a496dbf3c3053247d8e3cc81934a5beb5))

- **slides**: Sort slides_tools_test imports for ruff I001
  ([`782ea04`](https://github.com/jupyter-naas/abi/commit/782ea048a32305c74c069bfa3b36124aca61e406))

### Features

- **slides**: Composer, cover gallery, and pane-bound deck threads
  ([`30ffacd`](https://github.com/jupyter-naas/abi/commit/30ffacd04d923167df57ec0a01c204a0af37eab8))


## v2.63.0 (2026-09-08)

### Features

- **nexus**: Retire Lab and cut first-paint JS on the workspace shell
  ([`40a4c09`](https://github.com/jupyter-naas/abi/commit/40a4c0917193283293195acfa42a663644faa2cc))


## v2.62.0 (2026-09-07)

### Bug Fixes

- **deps**: Stop naming the tenant in ABI
  ([`dbc6835`](https://github.com/jupyter-naas/abi/commit/dbc6835ade860dce65c98d3d1755b61a4afe6c5a))

- **gateway**: Tell the agent who the OpenAI-compatible caller is
  ([`1605404`](https://github.com/jupyter-naas/abi/commit/1605404fe86c9e93a445f0b66405b59494deec60))

- **nexus**: Resolve a model name through a provider routing slug
  ([`0181f4a`](https://github.com/jupyter-naas/abi/commit/0181f4a59fe100f3c0424e95715c7b886cd1f7a9))

- **slides**: Accept the local-directory coding template
  ([`20d2710`](https://github.com/jupyter-naas/abi/commit/20d2710a7cc5fc138db97ddd6e5f21c2f540693f))

- **slides**: Bind web search from ABI, not from the zen repo
  ([`666334e`](https://github.com/jupyter-naas/abi/commit/666334eb8f4f9e0b61ff575956b10c5bc542dbd4))

- **slides**: Clone the local checkout when git is on disk
  ([`af99c28`](https://github.com/jupyter-naas/abi/commit/af99c28f7ee9cc9e53c507d55dd2d69b63cfdbde))

- **slides**: Copy the chat model instead of writing reasoning onto it
  ([`2b30039`](https://github.com/jupyter-naas/abi/commit/2b30039216e82d5999b479eabc77a6159eadf695))

- **slides**: Declare ddgs so web_search works on a bare install
  ([`e680d07`](https://github.com/jupyter-naas/abi/commit/e680d07c84daff027c2af35d9c504db947b72ac7))

- **slides**: Keep phantom rows out of the sidebar tree
  ([`513c5c1`](https://github.com/jupyter-naas/abi/commit/513c5c1deeac47e93994573dc27baa0b72c21e6e))

- **slides**: Log when the slides fallback supplies reasoning effort
  ([`552dcad`](https://github.com/jupyter-naas/abi/commit/552dcadeadcf28e62c38663b9e94cc7790ab267f))

- **slides**: Name the deck in project.json and the tool payload
  ([`b44b9d8`](https://github.com/jupyter-naas/abi/commit/b44b9d8164abe4c3c83d760bfd812a1d3ba7745f))

- **slides**: Only call a deck the current page when the route is on it
  ([`f7bafa7`](https://github.com/jupyter-naas/abi/commit/f7bafa7d576012fc275a541977632d0094409c64))

- **slides**: Open the research gate when no search tool is bound
  ([`40ed72c`](https://github.com/jupyter-naas/abi/commit/40ed72c9b43000720286ffd9a41da2b640326537))

- **slides**: Pass the brief to the model override on the streaming path
  ([`7092440`](https://github.com/jupyter-naas/abi/commit/7092440addbcd228b84ae2f1ef2e50f8627af540))

- **slides**: Persist the model the turn actually ran on
  ([`44fdb9e`](https://github.com/jupyter-naas/abi/commit/44fdb9e7c593072170590b196eda5b5ebb920729))

- **slides**: Raise when the slides model id is missing
  ([`ed1c793`](https://github.com/jupyter-naas/abi/commit/ed1c7931303e7db022371f5edb632ab6b6e87e18))

- **slides**: Recognise a French deck request and keep the brief
  ([`5ca9942`](https://github.com/jupyter-naas/abi/commit/5ca994279f2934ccd095d1078b5c34a5365b37b5))

- **slides**: Ship no slides model default
  ([`3036810`](https://github.com/jupyter-naas/abi/commit/3036810aaba9bb6a6c5ba94af2b768cfbb8f5d2c))

- **slides**: Show the new deck name in the pane and the sidebar tree
  ([`4d860ba`](https://github.com/jupyter-naas/abi/commit/4d860bac30e3348242227c4f19d2d75843529fc9))

- **slides**: Skip the boot check when no slides model is named
  ([`07acb33`](https://github.com/jupyter-naas/abi/commit/07acb33d790533926671ff9104914b8193ebcadd))

- **slides**: Stop asking a model for reasoning it already declares
  ([`54f2dce`](https://github.com/jupyter-naas/abi/commit/54f2dce1282ff5cf2f82d574ceece3f92822d88a))

- **slides**: Stop the assets folder containing itself
  ([`d1e22e8`](https://github.com/jupyter-naas/abi/commit/d1e22e8982e8e55f95f097dee009acd75c4206fb))

- **slides**: Tell the client which model the turn ran on
  ([`0c97685`](https://github.com/jupyter-naas/abi/commit/0c976851252fbd0d1ee071dccf7c0313fa713632))

- **web-tools**: Open only http and https URLs
  ([`574383f`](https://github.com/jupyter-naas/abi/commit/574383f1c655b26164baf6009761236f90c1db0d))

- **web-tools**: Refuse metadata and private hosts
  ([`263975d`](https://github.com/jupyter-naas/abi/commit/263975d978f8e46cac731e5e1cbda3c10d4f74f4))

### Build System

- **lint**: Add FURB162 to the recorded Nexus API debt
  ([`dad7ae1`](https://github.com/jupyter-naas/abi/commit/dad7ae1a43d462a7f0a6f36d9c84ff313c2fd476))

- **lint**: Extend the root ruff config into the Nexus API subtree
  ([`03e82cb`](https://github.com/jupyter-naas/abi/commit/03e82cbcb2990c2b98c4ccb09570d62392a2354b))

- **lint**: Move the Nexus API ruff table to the lint section
  ([`db7315b`](https://github.com/jupyter-naas/abi/commit/db7315b269f6329dde824c52682cd0ec851838fe))

- **lint**: Retire RUF100 from the Nexus API debt
  ([`9fc8a8a`](https://github.com/jupyter-naas/abi/commit/9fc8a8adfeea0f02ffc65cd7ea249227089ea328))

### Chores

- **deps**: Record the markers uv writes for the secretstorage deps
  ([`6d2f9d2`](https://github.com/jupyter-naas/abi/commit/6d2f9d22658043a1341f07d746cf44388b9f0676))

### Code Style

- **slides**: Match both repo id separators in one startswith
  ([`ecf869a`](https://github.com/jupyter-naas/abi/commit/ecf869a5ca68b72ef628189561e7af5ef3108ad1))

- **slides**: Sort the slides adapter test imports
  ([`994e795`](https://github.com/jupyter-naas/abi/commit/994e79538b379fd207bbe669bd132d95a85abef6))

### Documentation

- **abi**: Explain the slides model default without naming the tenant
  ([`e58d1b2`](https://github.com/jupyter-naas/abi/commit/e58d1b2cdb8ca2ec55107358239aeba326af600f))

- **slides**: Describe template sources as configuration
  ([`e427615`](https://github.com/jupyter-naas/abi/commit/e4276158da8508ca733c221cb7c3e8e4fe254c4a))

- **slides**: Say the slides model is optional
  ([`66c42e9`](https://github.com/jupyter-naas/abi/commit/66c42e93af60d2cbdd5fd9e266c3038f97124266))

- **slides**: Tell Abi to name a deck after its topic
  ([`9270b22`](https://github.com/jupyter-naas/abi/commit/9270b22d6fb736fc2484cdfb5064e384ed9e0db5))

### Features

- **nexus**: Declare slides template sources in config
  ([`486198f`](https://github.com/jupyter-naas/abi/commit/486198f54c1ad7c1ab3f2670c2e8dbe2b05fc586))

- **nexus**: Research-first Slides agent with a template rail
  ([`dd20189`](https://github.com/jupyter-naas/abi/commit/dd201892839edd95fba6015eb27eb89873684b7f))

- **slides**: Derive a deck title from the user's brief
  ([`2240d80`](https://github.com/jupyter-naas/abi/commit/2240d80af43d56c62245e9fc84b19571496a39e4))

- **slides**: Fall back to the general agent model
  ([`4b644fb`](https://github.com/jupyter-naas/abi/commit/4b644fb512ba0a20bdb061d5b6fd2085ec0309ec))

- **slides**: Give ABI its own web search stack
  ([`cf95fbf`](https://github.com/jupyter-naas/abi/commit/cf95fbfc65c0f1f52c50c05cf5bc47db31322534))

- **slides**: Let Abi create a deck from the main chat
  ([`ad90e57`](https://github.com/jupyter-naas/abi/commit/ad90e57f6632e8ec3ba72a03406eb9804bf8f866))

- **slides**: Make the sidebar a create button and a file tree
  ([`dfc2f13`](https://github.com/jupyter-naas/abi/commit/dfc2f1317068c286e34bb7ffe039e8d3fcdfb438))

- **slides**: Resolve the configured slides model at boot
  ([`b9cc951`](https://github.com/jupyter-naas/abi/commit/b9cc951ae31040c437b6488bc0239dd5ebc353f7))

- **slides**: Restore SlidesAgent as the office writer
  ([`f7e99f3`](https://github.com/jupyter-naas/abi/commit/f7e99f39d089fe58c170cbb7011de226c6f93000))

- **slides**: Show a deck card in chat that opens the deck in Slides
  ([`6912a6f`](https://github.com/jupyter-naas/abi/commit/6912a6fce64e291946cffe3a35364b7c50cfc9fb))

### Refactoring

- **abi**: Hand deck briefs to SlidesAgent
  ([`3144a6e`](https://github.com/jupyter-naas/abi/commit/3144a6e814a0fc50f4cbbb45a61cd81403ae0d44))

- **chat**: Make the ABI injection preamble impossible to omit
  ([`013567e`](https://github.com/jupyter-naas/abi/commit/013567ec23518c4a4fba1dbe4dc3840a2b37ad42))

- **chat**: Make the streaming user context preamble impossible to omit
  ([`896fcf0`](https://github.com/jupyter-naas/abi/commit/896fcf0ca2e7109dc7f681d110f25a1526d05497))

- **chat**: Require system_prompt on the provider entry points
  ([`97773ae`](https://github.com/jupyter-naas/abi/commit/97773ae072ce50ec6ea64884bc93d76fbbba0656))

- **nexus**: Share one create button between sidebar sections
  ([`eaacee8`](https://github.com/jupyter-naas/abi/commit/eaacee87825021d1b2a0d92db2600a3d50ff64cd))

- **slides**: Delete the hand-rolled OpenRouter routing
  ([`ca682ab`](https://github.com/jupyter-naas/abi/commit/ca682ab42f9f0f3a1118f4c78f36c78b90bb5b1f))

- **slides**: Drop the sidebar filters for a fixed adapter
  ([`645e9c3`](https://github.com/jupyter-naas/abi/commit/645e9c30b58302050004774ad79faf3ab057d1d5))

- **slides**: Let the configured model own every slides turn
  ([`e05550b`](https://github.com/jupyter-naas/abi/commit/e05550b4492714ed5b88e048943d78d142bced36))

- **slides**: Require the model id when building the slides chat model
  ([`0bc4e55`](https://github.com/jupyter-naas/abi/commit/0bc4e556190a3be26feaeb781aca056892875e06))

- **slides**: Resolve seed decks through configured sources
  ([`ad56dfc`](https://github.com/jupyter-naas/abi/commit/ad56dfcc9118f96b091ba2a060873d6b0ac3d021))

- **slides**: Resolve the slides model through the registry
  ([`c39f0db`](https://github.com/jupyter-naas/abi/commit/c39f0db272f743405e7afa1a332dcf8c1d7ef485))

- **slides**: Stop the composer pinning a model it does not choose
  ([`2c29b0a`](https://github.com/jupyter-naas/abi/commit/2c29b0a3fbcc9ba26fc3d367049481c6d37f6884))

- **slides**: Validate the model id before importing a provider
  ([`77fa978`](https://github.com/jupyter-naas/abi/commit/77fa9782cc522856d30edfd4a7179055a597d292))

- **web**: Label a template by its namespace, not by a fixed pair
  ([`3391e9b`](https://github.com/jupyter-naas/abi/commit/3391e9b774c8e7d1ae2d75bb04b34b2621b4fa00))

### Testing

- **agent**: Rename context_test to agent_context_test
  ([`931dacd`](https://github.com/jupyter-naas/abi/commit/931dacd2911d3032f670617d52ec5a2be087165a))

- **agents**: Fold the zen web tools cases into ABI's
  ([`06b9dcf`](https://github.com/jupyter-naas/abi/commit/06b9dcf0b320457aa999573c9fafa8a92984c178))

- **chat**: Pin the ABI injection preamble to its real call site
  ([`b3567e3`](https://github.com/jupyter-naas/abi/commit/b3567e37f87f435186cfb7aa76946b2c34db221d))

- **chat**: Pin the slides model override to the non-streaming call site
  ([`a349d52`](https://github.com/jupyter-naas/abi/commit/a349d52f205a5ef843597a29f282ebc534f42099))

- **chat**: Read the ABI preamble off the prompt the agent runs
  ([`3a3d2f4`](https://github.com/jupyter-naas/abi/commit/3a3d2f4ca449c3533789c27a175807f6a5f6a616))

- **nexus**: Walk a template source from config.yaml to the settings
  ([`7b5fc6f`](https://github.com/jupyter-naas/abi/commit/7b5fc6f377730918cd53020a438df953ad6051ee))

- **slides**: Assert the file:// authority instead of splitting on /tmp
  ([`d484949`](https://github.com/jupyter-naas/abi/commit/d484949b672665d5cb67d59a58db79264c152fd6))

- **slides**: Keep the namespace fixture off /tmp
  ([`08d9c3a`](https://github.com/jupyter-naas/abi/commit/08d9c3a1727ccf3daa1af3ef21000ad388f89e7a))

- **slides**: Lock the deck card to in-app navigation
  ([`e016286`](https://github.com/jupyter-naas/abi/commit/e016286acf861530fead8657a0ae61a411fc897c))

- **slides**: Take the tenant name out of the fixtures
  ([`caf72f6`](https://github.com/jupyter-naas/abi/commit/caf72f65c905cf2a1473149a62fbf3eb21828f6e))


## v2.61.1 (2026-09-07)

### Bug Fixes

- **core,abi,marketplace**: Pass json_schema_extra instead of Field(example=)
  ([`ec8f6fd`](https://github.com/jupyter-naas/abi/commit/ec8f6fda79fa3e47cddfff0736f6590068a98fac))


## v2.61.0 (2026-09-03)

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


## v2.60.0 (2026-09-03)

### Features

- **code**: Add local git and sandbox runtime for Slides-parity dev
  ([#1242](https://github.com/jupyter-naas/abi/pull/1242),
  [`c9beaae`](https://github.com/jupyter-naas/abi/commit/c9beaae75563d8ac0e137ec8da81a48d4472bcaa))

- **code**: Local git + sandbox runtime (Slides-parity)
  ([#1242](https://github.com/jupyter-naas/abi/pull/1242),
  [`c9beaae`](https://github.com/jupyter-naas/abi/commit/c9beaae75563d8ac0e137ec8da81a48d4472bcaa))


## v2.59.0 (2026-09-02)

### Features

- **nexus**: Filter Ontology catalog to workspace seed
  ([`5fe204b`](https://github.com/jupyter-naas/abi/commit/5fe204b30eca3af75f55955c3ba71b330e6ccacf))


## v2.58.0 (2026-08-31)

### Features

- **nexus**: Unify the workspace Header across Home and app embed
  ([`7a8aba3`](https://github.com/jupyter-naas/abi/commit/7a8aba3819a4d7f9f2739c7d62e7f08c79ee5a53))


## v2.57.0 (2026-08-29)

### Features

- **nexus**: Prefix sign-in email subjects on .dev frontends
  ([`28ae377`](https://github.com/jupyter-naas/abi/commit/28ae377b0043b452ff2d5d8f7e0665ddec54d6c9))


## v2.56.3 (2026-08-29)

### Bug Fixes

- **nexus**: Greet the current agent on empty chat
  ([`4ecad11`](https://github.com/jupyter-naas/abi/commit/4ecad119bfe188111fe4d1d20d3857e745b9a36b))

- **nexus**: Hide inactive chat suggestion chips
  ([`7671ee1`](https://github.com/jupyter-naas/abi/commit/7671ee1455f7aacac1a856a642b2a907bcfc4a54))

- **nexus**: Put chat suggestions in one row above the composer
  ([`49b6bae`](https://github.com/jupyter-naas/abi/commit/49b6baeca3a3eb0ca2967d28d9f2377ed3b01a29))


## v2.56.2 (2026-08-29)

### Bug Fixes

- **nexus**: Keep current workspace in Recents with checkmark
  ([`52800bb`](https://github.com/jupyter-naas/abi/commit/52800bb6435a0a6d24eb644053ce4ac2f2590d4e))

- **nexus**: Show workspaces as one alphabetical list
  ([`b858efa`](https://github.com/jupyter-naas/abi/commit/b858efa156d1f53f35e831185f98e39fe2002473))


## v2.56.1 (2026-08-29)

### Bug Fixes

- **nexus**: Drop Apps logo rings and document default-only roster
  ([`daad6c4`](https://github.com/jupyter-naas/abi/commit/daad6c4d32b06d374655844b924324ac38d5ae10))

- **nexus**: Keep workspace catalogs isolated and drop desk rings
  ([`ebdbee6`](https://github.com/jupyter-naas/abi/commit/ebdbee6c6ae37ebc448d70e54390a81b08c5871a))


## v2.56.0 (2026-08-28)

### Features

- **nexus**: Give the workspace a dock, Home desk, and mark switcher
  ([`6e6e65d`](https://github.com/jupyter-naas/abi/commit/6e6e65de5de1d05a03df453098c68f935e56a1f6))


## v2.55.3 (2026-08-28)

### Bug Fixes

- **nexus**: Honor source and path query params on Files
  ([`f87d511`](https://github.com/jupyter-naas/abi/commit/f87d5116e9d8bc0279064abe451839fd5ad6c32a))


## v2.55.2 (2026-08-28)

### Bug Fixes

- **nexus**: Let env PAGES_SSO_SECRET win over empty yaml
  ([`8ff064e`](https://github.com/jupyter-naas/abi/commit/8ff064e6bf522294eb058d1361cbdf5404df4d94))


## v2.55.1 (2026-08-28)


## v2.55.0 (2026-08-28)

### Bug Fixes

- **nexus**: Serve colocated JSON assets under /app-html
  ([`045db96`](https://github.com/jupyter-naas/abi/commit/045db9661f5679b1194e1e9b0e804e4df79e7bb4))

- **nexus-web**: Drop accidental Pages SSO handshake from Apps embed
  ([`6e5b10f`](https://github.com/jupyter-naas/abi/commit/6e5b10f11e2a172e9628c714edf799233f694565))

- **nexus-web**: Keep the current section when switching workspaces
  ([`9f6191e`](https://github.com/jupyter-naas/abi/commit/9f6191e26db116e4ce1c738d5c0f47096efc5f9f))

- **nexus-web**: Keep the workspace shell mounted across switches
  ([`129afde`](https://github.com/jupyter-naas/abi/commit/129afdeff67fe0a1290edbcb430e2df2900e9f08))

- **nexus-web**: Skip agent sync and unused catalog fetches on Apps switch
  ([`4236f0b`](https://github.com/jupyter-naas/abi/commit/4236f0bfa87d2e07f0b531f59c5e7dc149f65c0a))

- **nexus-web**: Stop last-open restore from reverting a workspace switch
  ([`3c4efa6`](https://github.com/jupyter-naas/abi/commit/3c4efa6d21efee337386f47a84fa9c96657cb42f))

### Features

- Add DatasetService and Nexus Datasets UI ([#1213](https://github.com/jupyter-naas/abi/pull/1213),
  [`ab82d5c`](https://github.com/jupyter-naas/abi/commit/ab82d5c7feff1cb90ef6572f0da226d86bbdd5b8))

- **nexus**: Default workspace apps off and seed catalog roster
  ([`0db5a6e`](https://github.com/jupyter-naas/abi/commit/0db5a6e9725fb26695d8a63ecf6ffe7f57871516))

- **nexus**: Mint a Pages SSO handshake token from Apps
  ([`9fdbd0a`](https://github.com/jupyter-naas/abi/commit/9fdbd0a388138ddd957b694d36fcfffb946dece3))


## v2.54.3 (2026-08-25)

### Bug Fixes

- **nexus**: Point module asset URLs at the live API port
  ([`e47fc0d`](https://github.com/jupyter-naas/abi/commit/e47fc0d7a2543950a9b985bd40b1ea422c95254e))

- **nexus**: Resolve module asset URLs from the live API port
  ([`d3b02f2`](https://github.com/jupyter-naas/abi/commit/d3b02f2f5555907a482555a2df3e54c9191cf131))


## v2.54.2 (2026-08-20)

### Bug Fixes

- Error loading app html
  ([`4f84087`](https://github.com/jupyter-naas/abi/commit/4f8408731bbb30711d0512ea8f907f65130975aa))


## v2.54.1 (2026-08-18)

### Bug Fixes

- **nexus**: Show letter when workspace logo fails to load
  ([`e731463`](https://github.com/jupyter-naas/abi/commit/e731463e84443a838be80a8886a4ac5c95f85210))


## v2.54.0 (2026-08-17)

### Features

- **nexus**: Let ABI agents declare multiple chat models
  ([`0851d13`](https://github.com/jupyter-naas/abi/commit/0851d13e875c71987eede88b5a409c58d7edb3d0))


## v2.53.0 (2026-08-11)

### Features

- **app-html**: Add ABI API key and JWT auth for /app-html/ assets
  ([`1ec9534`](https://github.com/jupyter-naas/abi/commit/1ec953401d55525a7fa5f88c686beb070da080cf))


## v2.52.5 (2026-08-11)

### Bug Fixes

- Email login + tenant favicon and title display
  ([`56dec68`](https://github.com/jupyter-naas/abi/commit/56dec68006280bf651a3de64747cd593265a8a76))

- Ruff errors
  ([`bd2907c`](https://github.com/jupyter-naas/abi/commit/bd2907c88e1647f27f72f3a239a683d6a73bddcd))


## v2.52.4 (2026-08-10)

### Bug Fixes

- Improv loading time -n
  ([`cd8d456`](https://github.com/jupyter-naas/abi/commit/cd8d456cfddb05fd9910323a2b9936d20f7fcbef))

- Loading graph
  ([`32b496b`](https://github.com/jupyter-naas/abi/commit/32b496b9c9f4aef9c05fcb220949d295e24b7817))

- Loading graph
  ([`ebca0ad`](https://github.com/jupyter-naas/abi/commit/ebca0add13a4186987ee8a12cbf45c50ec846f27))


## v2.52.3 (2026-08-07)

### Bug Fixes

- Refactor apps section
  ([`634c2df`](https://github.com/jupyter-naas/abi/commit/634c2df5b2b19e3d48d36200bd7f88351b723318))


## v2.52.2 (2026-08-07)

### Bug Fixes

- Chat thread not updating live during streaming, plus restoring the deleted regenerate button
  ([`8ef16ff`](https://github.com/jupyter-naas/abi/commit/8ef16ffcb69bf3a4957a00792d070b7a962c46de))


## v2.52.1 (2026-08-04)

### Bug Fixes

- Resolve public urls asset in app and agent
  ([`54a8327`](https://github.com/jupyter-naas/abi/commit/54a83278ef48cd715b6a639e4ebfe18e9397e12f))


## v2.52.0 (2026-08-03)

### Chores

- Remove Zen product coupling from ABI
  ([`09a7d17`](https://github.com/jupyter-naas/abi/commit/09a7d1749feb7b7df1ba764eeb7bd5c088ff60cd))

### Features

- **nexus**: Use PanelRight icon for Abi chat toggle
  ([`2e28727`](https://github.com/jupyter-naas/abi/commit/2e287270e803e6d1dfedc771d06379fcb0409c4a))


## v2.51.5 (2026-08-03)

### Bug Fixes

- **nexus-web**: Stop prod clients from racing to localhost API
  ([`ba2b88c`](https://github.com/jupyter-naas/abi/commit/ba2b88c9b8831f4cf288dfeb97b2ad3a8a7b0ec4))


## v2.51.4 (2026-08-02)

### Bug Fixes

- **ollama**: Allow private LAN IPs for Ollama provider endpoints
  ([`005aadc`](https://github.com/jupyter-naas/abi/commit/005aadcf394ce3c7ea1e999ff08d3970bfdeedc5))

- **ollama**: Make the Nexus API use the module's endpoint and default model
  ([`ac25c97`](https://github.com/jupyter-naas/abi/commit/ac25c97f30d143523021954c1a544681361d325c))

### Chores

- Remove stale AUDIT.md Explore rework document
  ([`49a00e7`](https://github.com/jupyter-naas/abi/commit/49a00e76497f0e7f7a516127b557be2ff80b8502))


## v2.51.3 (2026-08-02)

### Bug Fixes

- **nexus**: Bake Custom Maps descriptors at image build
  ([`f84dd85`](https://github.com/jupyter-naas/abi/commit/f84dd85984e1e74e5cfd632bcf9cecb62c1062f7))

- **nexus**: Generic Custom Maps extension point + guarded invite sends
  ([`0dc4d91`](https://github.com/jupyter-naas/abi/commit/0dc4d9153a4d1d6b0f765ff1f3eec020f76d6579))


## v2.51.2 (2026-08-02)

### Bug Fixes

- **nexus**: Generic Custom Maps extension point + guarded invite sends
  ([`b1ae09c`](https://github.com/jupyter-naas/abi/commit/b1ae09ca2ba977c64fa5d8f28ae3a356a51be8b8))


## v2.51.1 (2026-08-02)

### Bug Fixes

- **nexus**: Replace central chat download with export menu
  ([`d613215`](https://github.com/jupyter-naas/abi/commit/d61321568943b8abd0e2b4c96bee552e87d0b5d5))


## v2.51.0 (2026-08-01)

### Bug Fixes

- **agents**: Drop email from update_my_profile and harden admin tools
  ([`def5615`](https://github.com/jupyter-naas/abi/commit/def561590f708a7ef172936e5a901bfb3d1186f5))

- **agents**: Fall back to POSTGRES_* for Nexus admin tool DB URL
  ([`8f06a38`](https://github.com/jupyter-naas/abi/commit/8f06a3851b3109e6638e38c12ec2817cc43bdc4a))

- **agents**: Resolve Nexus DB URL at admin tool call time
  ([`1772378`](https://github.com/jupyter-naas/abi/commit/1772378aae24d2366f448a89e594385fd0c30d46))

- **ci**: Clear Ruff failures blocking check-core
  ([`87f8f65`](https://github.com/jupyter-naas/abi/commit/87f8f65b89e9bfda76b751aac8eaeafe7db73b06))

- **nexus**: Accept slides in ABIModule FeatureKey
  ([`b4d1d12`](https://github.com/jupyter-naas/abi/commit/b4d1d125d687d897c8237f2efaab15a28478e755))

- **nexus**: Constrain OTP length and max attempts at config load
  ([`fad444a`](https://github.com/jupyter-naas/abi/commit/fad444a4007a2522bcda35babea1c88e3b997764))

- **nexus**: HMAC OTP codes and keep them out of subjects and logs
  ([`923281d`](https://github.com/jupyter-naas/abi/commit/923281d818eb6b30c048bd54980787b2496d92af))

- **nexus**: Honest BFO Site from PUBLIC_WEB_HOST only
  ([`68db31e`](https://github.com/jupyter-naas/abi/commit/68db31e8f8a09ede8c981702d95cfe066a20dbf8))

- **nexus**: Make agent sync idempotent and collapse duplicates
  ([`a0681f2`](https://github.com/jupyter-naas/abi/commit/a0681f2d1f21eedb5f3c1fd4f4b63e496635cfbe))

- **nexus**: Persist org role-feature overlays in the database
  ([`56f3c58`](https://github.com/jupyter-naas/abi/commit/56f3c5817e9ef4b78b5cb290684dc1c819e68202))

- **nexus**: Require invite workspace_id to belong to org
  ([`e4fe249`](https://github.com/jupyter-naas/abi/commit/e4fe2493a343f6c6e4568761af7c429adac5e189))

- **nexus**: Stop double-prefixing workspace-drive rename paths
  ([`1c0bd27`](https://github.com/jupyter-naas/abi/commit/1c0bd27c94ff069e8efc2b446fc1c4d16059ec19))

- **nexus**: Store role feature overlays per organization
  ([`1db5a99`](https://github.com/jupyter-naas/abi/commit/1db5a992087e0b991116361e08a52bf2e01b44f6))

- **nexus**: Tighten org invite validation and admin listing gates
  ([`11e7f75`](https://github.com/jupyter-naas/abi/commit/11e7f75bf6b1f8c95dbf4567d63101a6778671b5))

- **nexus-api**: Honor ENABLED_BY_DEFAULT on agent sync
  ([`adc2354`](https://github.com/jupyter-naas/abi/commit/adc23540d35e6fcbb715bd60c35fff615f2a50f4))

- **nexus-auth**: Match OTP against any active challenge
  ([`5e4f8b1`](https://github.com/jupyter-naas/abi/commit/5e4f8b17b14be4fac2fa9a85b2594c3cd6ab4fc4))

- **nexus-auth**: Stop auto-creating personal workspaces on invite
  ([`c568690`](https://github.com/jupyter-naas/abi/commit/c5686903ccb532b268f9ca1e82257e721221b113))

- **nexus-web**: Align org Users workspaces column and portal Assign menu
  ([`2f0d1c9`](https://github.com/jupyter-naas/abi/commit/2f0d1c977199b19f93eb1ce98ec1112165dd5cea))

- **nexus-web**: Cursor-style chat pane tabs and history
  ([`be02316`](https://github.com/jupyter-naas/abi/commit/be0231604ebb28f12d37a1918e409aa84a0d2797))

- **nexus-web**: Empty-state when user has no workspace membership
  ([`e334150`](https://github.com/jupyter-naas/abi/commit/e334150873ddc1836cfff8da24e7b78d9c315b18))

- **nexus-web**: Frame org people management as Users, not Admins
  ([`e32a8e8`](https://github.com/jupyter-naas/abi/commit/e32a8e8de46e43c29a726a1e6290b7b3b3a198d7))

- **nexus-web**: Guard Leaflet invalidateSize after map teardown
  ([`75877f9`](https://github.com/jupyter-naas/abi/commit/75877f9be80ae13614512d8516234d65186ae82f))

- **nexus-web**: Rename Platform events nav label to Events
  ([`e75d9ed`](https://github.com/jupyter-naas/abi/commit/e75d9ed1013885647e09edd2ef599b9570178062))

- **nexus-web**: Restore Abi pane on Slides (⌘K + Abi button)
  ([`88481cd`](https://github.com/jupyter-naas/abi/commit/88481cd1c6651e6ceb1b3bffd79dbbcdf7a42baf))

- **nexus-web**: Restore API status detail panel above footer control
  ([`c5d6979`](https://github.com/jupyter-naas/abi/commit/c5d69791d1c70bcc511153542ba444fd287a5181))

- **nexus-web**: Restore pane send when conversation id is orphaned
  ([`5c56b17`](https://github.com/jupyter-naas/abi/commit/5c56b173060b38774f544768367208a5870fd616))

- **nexus-web**: Show Abi on right pane by default
  ([`34a8a8a`](https://github.com/jupyter-naas/abi/commit/34a8a8a0cc4b0adab77a3828df4978bf42c194c6))

- **nexus-web**: Slides Preview|Code toggle and shell Header
  ([`1168f92`](https://github.com/jupyter-naas/abi/commit/1168f925d074678857b896f217c4c89002df87fc))

- **nexus-web**: Stop pane send no-op across workspaces
  ([`a175204`](https://github.com/jupyter-naas/abi/commit/a175204ed35bc8e23203fca0182e0e162f6aae61))

- **security**: Gate Ontologist Maps feed behind Nexus auth
  ([`71a8e3c`](https://github.com/jupyter-naas/abi/commit/71a8e3c60fc94519f70adb10297a915423388119))

- **slides**: Adopt existing Coder workspace on name conflict
  ([`043287e`](https://github.com/jupyter-naas/abi/commit/043287eda9dda7c96d074614fee5ecb9b8ac8293))

- **slides**: Drop duplicate Abi button from menu bar
  ([`3057501`](https://github.com/jupyter-naas/abi/commit/305750169b17ae886eb8545cd020871b48ecf8fd))

- **slides**: Entity-flex mdash replace and generic default-v1 seed
  ([`eb8f32f`](https://github.com/jupyter-naas/abi/commit/eb8f32fba089329b902eda866a89b877bb4afcd1))

- **slides**: Fail closed on unowned legacy decks and bound sidecar wait
  ([`68ddba5`](https://github.com/jupyter-naas/abi/commit/68ddba568998eb6b6a1bc193a84eb190004e4b53))

- **slides**: Namespace decks by workspace and drop repo-wide write
  ([`3b3e8c2`](https://github.com/jupyter-naas/abi/commit/3b3e8c2104386e80a1a4d6f520b2533134b69596))

- **slides**: Present-style preview scale-to-contain
  ([`c20b31f`](https://github.com/jupyter-naas/abi/commit/c20b31f2d822ce8a334e148398c01d78ea260e12))

- **slides**: Preview from sidecar and replace cover HTML entities
  ([`1247d7b`](https://github.com/jupyter-naas/abi/commit/1247d7baa475d940fd67abca3de955622046feaf))

- **slides**: Rename File Commit to Save for business users
  ([`0be71cb`](https://github.com/jupyter-naas/abi/commit/0be71cbc37cd2557663a2fe63a343e71aa93de6f))

- **slides**: Retry Forgejo Contents upsert on PushRejected ref races
  ([`c877d88`](https://github.com/jupyter-naas/abi/commit/c877d8807976818e467e12bf535b5438969a7078))

- **slides**: Sandbox preview without allow-same-origin
  ([`9910fd9`](https://github.com/jupyter-naas/abi/commit/9910fd9e54ddf73eceec84bbe9b8647de6045627))

- **slides**: Scope title replace to cover H1 with amp flex match
  ([`e09ff7d`](https://github.com/jupyter-naas/abi/commit/e09ff7d3b6983f6e1ce08a9a9f85846209c0bc4e))

- **slides**: Stop dumping full deck.html into Abi context
  ([`69cac8e`](https://github.com/jupyter-naas/abi/commit/69cac8e9fac9fcdd3693d48428aa42220ae261fd))

- **slides**: Wait for sidecar health before ready ensure
  ([`800b411`](https://github.com/jupyter-naas/abi/commit/800b411d432cc2d63a647afd5306f2dd57ea5487))

### Chores

- **deploy**: Move coder_prototype under .deploy/docker
  ([`428e6e5`](https://github.com/jupyter-naas/abi/commit/428e6e5238896f8e0200a9015638b40fd5d74cc6))

- **slides**: Ship three preset seeds with minimal-light default
  ([`26b1374`](https://github.com/jupyter-naas/abi/commit/26b1374fd9089b703982add14baeb2239afee92f))

### Features

- **maps**: Add Gulf Strikes live RSS theater layer
  ([`14180bc`](https://github.com/jupyter-naas/abi/commit/14180bc0ed474d96a8055a91b009a1acd0f5ab2a))

- **nexus**: Add email OTP sign-in alongside magic link
  ([`a74d1a6`](https://github.com/jupyter-naas/abi/commit/a74d1a6d6eed7167541d711d073dc3ceaf83e21f))

- **nexus**: Add Slides MVP with Forgejo storage and Monaco editor
  ([`2ff611a`](https://github.com/jupyter-naas/abi/commit/2ff611ab7e8b0af5a7249d7e5c5a6ab77522162a))

- **nexus**: Create-on-invite for org and workspace members
  ([`2c524c6`](https://github.com/jupyter-naas/abi/commit/2c524c6c6d6d0df08b55cf1d19190aa3a013d10b))

- **nexus**: Default AI pane to Abi with org/workspace admin tools
  ([`48eec19`](https://github.com/jupyter-naas/abi/commit/48eec190e401160b1ca41bf09f4768810f8499e9))

- **nexus**: Footer Code workspace opens Coder; show Saved/Unsaved
  ([`2105309`](https://github.com/jupyter-naas/abi/commit/2105309806025447f9c32ff4645c32994ac4fe7d))

- **nexus**: Org Users workspace assign and Roles feature matrix
  ([`4e30fc3`](https://github.com/jupyter-naas/abi/commit/4e30fc352403e7d8d70ca8ca54561cd3c2fb9827))

- **nexus**: Platform status footer for all workspace sections
  ([`b8a81b5`](https://github.com/jupyter-naas/abi/commit/b8a81b56d0cde95aa2fe48e1c3003018be39e653))

- **nexus**: Wire org Users UI to member invite API
  ([`469de41`](https://github.com/jupyter-naas/abi/commit/469de4131eef6147d12edf609867353c7df1e178))

- **nexus-web**: Add Ontologist North America Custom Maps layer
  ([`bbc3347`](https://github.com/jupyter-naas/abi/commit/bbc334795e08e0c4e067b63663a2fdd6b48e2d0e))

- **nexus-web**: BFO 7-bucket Platform events table
  ([`5e5664d`](https://github.com/jupyter-naas/abi/commit/5e5664db8c32c754be85d46a85bd763fa419d97e))

- **nexus-web**: Dual-chat compare pane with full ChatInterface parity
  ([`1bd028d`](https://github.com/jupyter-naas/abi/commit/1bd028d687e0e64d45301f9973d141d5718de2db))

- **nexus-web**: Export AI pane transcript via overflow menu
  ([`1072c0a`](https://github.com/jupyter-naas/abi/commit/1072c0a38abe979742b7719e6f683a0e90e985e6))

- **slides**: Bind Abi pane to open deck via Coder sidecar
  ([`b9436aa`](https://github.com/jupyter-naas/abi/commit/b9436aae97129c19718f8ca8ca052232fddc53c2))

- **slides**: Classic File/View menu bar and presentation file tree
  ([`c794092`](https://github.com/jupyter-naas/abi/commit/c7940928ace4238440a294e6c406783cf940b7c9))

- **slides**: Refresh preview after Abi edits and show real status footer
  ([`3dcf8a3`](https://github.com/jupyter-naas/abi/commit/3dcf8a39a747592e5478ada0f799c660491b13b2))

- **slides**: Template gallery catalog and seed presets
  ([`b83958e`](https://github.com/jupyter-naas/abi/commit/b83958e595bbab8685adc05adf19090289a23119))


## v2.50.1 (2026-07-29)

### Bug Fixes

- **nexus-web**: Hide unfinished account nav sections
  ([`8139e75`](https://github.com/jupyter-naas/abi/commit/8139e7570b42c1b5334f463d6fee103f30d7768c))

### Refactoring

- **nexus-web**: Chat UI module Phase 1/2 scaffolding
  ([`9a626ee`](https://github.com/jupyter-naas/abi/commit/9a626ee07698b02a89ded6440f61ba44225f0ff5))

- **nexus-web**: Migrate Account UI to semantic CSS module
  ([`19ed341`](https://github.com/jupyter-naas/abi/commit/19ed341d9ef0098324ac93658e636cc87fac9332))

- **nexus-web**: Migrate Files UI to Account-style module
  ([`f4d77b4`](https://github.com/jupyter-naas/abi/commit/f4d77b4271bb6da8122aa0a695c9b04baa4ed722))

- **nexus-web**: Organization settings UI module and mobile list-detail
  ([`9939dab`](https://github.com/jupyter-naas/abi/commit/9939dab80495a4e42e73a3c0fc82a0d7c80ad750))


## v2.50.0 (2026-07-29)

### Features

- **nexus-web**: Mobile workspace shell and chat UX foundations
  ([`51713c5`](https://github.com/jupyter-naas/abi/commit/51713c5a4d3f3aa96a8c970d2c25815de33b264f))


## v2.49.0 (2026-07-29)

### Bug Fixes

- **nexus-web**: Remove WOG from upstream Maps Custom datasets
  ([`3b398bd`](https://github.com/jupyter-naas/abi/commit/3b398bdcac19a19dd80fcade9b559b60dde11c7a))

- **nexus-web**: Restore Chat as default authenticated landing
  ([`4de44a3`](https://github.com/jupyter-naas/abi/commit/4de44a3f7998d4c964607b67879eb946c712ee0d))

### Features

- **nexus-web**: Add Public Maps situation-awareness module
  ([`828519d`](https://github.com/jupyter-naas/abi/commit/828519dae8fe06d19cd2da5afddc20d9e9ef9d3a))


## v2.48.0 (2026-07-28)

### Bug Fixes

- **nexus**: Load OpenRouter attribution from settings
  ([`4b3cdf6`](https://github.com/jupyter-naas/abi/commit/4b3cdf6a84da5956653617f95aa9912363826b4f))

- **nexus**: Load OpenRouter TTS attribution from settings
  ([`5932d5e`](https://github.com/jupyter-naas/abi/commit/5932d5e5ab2151b37de83ab82e07a0f197a48885))

- **nexus**: Remove duplicate French word in speech language set
  ([`92acc17`](https://github.com/jupyter-naas/abi/commit/92acc172f8c8d95ea92feb7bbffc8ae7ae6235fa))

- **nexus**: Use OpenRouter for voice transcription when available
  ([`46e2cbd`](https://github.com/jupyter-naas/abi/commit/46e2cbdad905ec915ae3ddab4c16a358efdd910f))

### Features

- **nexus**: Add OpenRouter read-aloud for assistant messages
  ([`9ebe5f2`](https://github.com/jupyter-naas/abi/commit/9ebe5f22f3b72c7e0875e8490f1cc26970911de8))

- **nexus**: Auto-select TTS voice by detected language
  ([`fe4ecd3`](https://github.com/jupyter-naas/abi/commit/fe4ecd33487a54ee515a03f93f0d622d51d09c20))

- **nexus**: Use MAI-Voice for French and long-form narration
  ([`5411d97`](https://github.com/jupyter-naas/abi/commit/5411d97d478658684d20eb6fe3710e915f18d94e))


## v2.47.0 (2026-07-28)

### Features

- **chat**: Add support for message regeneration and superseding
  ([`8fa964c`](https://github.com/jupyter-naas/abi/commit/8fa964cfac1111cd2d7eea5bd922f26c6fce4126))


## v2.46.3 (2026-07-27)

### Bug Fixes

- **nexus**: Remap reserved create-skill slugs in skill drafts
  ([`cb6762a`](https://github.com/jupyter-naas/abi/commit/cb6762a541508ddd22f9f07492d46dfada3531a9))


## v2.46.2 (2026-07-24)

### Bug Fixes

- Make check errors
  ([`326fc5d`](https://github.com/jupyter-naas/abi/commit/326fc5d237a988a6ec37b9cdf39acb9d7d19024b))

- Ruff & mypy errors make check-core
  ([`82b73cb`](https://github.com/jupyter-naas/abi/commit/82b73cb922de295677bb177b6647a6487dc12d29))


## v2.46.1 (2026-07-23)

### Performance Improvements

- **engine**: Do not run ontology codegen on every engine load
  ([#1085](https://github.com/jupyter-naas/abi/pull/1085),
  [`d821755`](https://github.com/jupyter-naas/abi/commit/d82175503470c14c57ada6ac0a266221b5075b40))


## v2.46.0 (2026-07-23)

### Bug Fixes

- **files**: Handle missing metadata gracefully in file listing
  ([`b2737fd`](https://github.com/jupyter-naas/abi/commit/b2737fd62dfe1b352348b3ae90aa976a72545f1f))

### Features

- **files**: Add server-side pagination and search to file listing
  ([`ca59d1c`](https://github.com/jupyter-naas/abi/commit/ca59d1c545aaf98a1e6b4487b3e9647b1e4cd5b6))

- **files**: Add sorting support for file listings
  ([`edbedf7`](https://github.com/jupyter-naas/abi/commit/edbedf78c96f25c5ee536fddf6314d3ab29c082d))


## v2.45.0 (2026-07-21)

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


## v2.44.0 (2026-07-21)


## v2.43.1 (2026-07-20)

### Bug Fixes

- **nexus**: Stop stale localStorage session from swallowing magic links
  ([#1079](https://github.com/jupyter-naas/abi/pull/1079),
  [`3be74cf`](https://github.com/jupyter-naas/abi/commit/3be74cf946edb07d8756668063d2316ffc7d97ac))


## v2.43.0 (2026-07-17)

### Features

- **chat**: Add explicit agent selection state for chat sidebar and interface
  ([`133f4eb`](https://github.com/jupyter-naas/abi/commit/133f4eb90b022431b56a6612e2c7516ca9230b10))

- **chat**: Add pinned and archived flags to conversations
  ([`ce61f7c`](https://github.com/jupyter-naas/abi/commit/ce61f7ce3151bd6f15447732d6ec95fa38806e01))

- **chat**: Sync conversation agent locally on send
  ([`93c7337`](https://github.com/jupyter-naas/abi/commit/93c73377eaa0bfefac5cea471526516af06c5a81))


## v2.42.3 (2026-07-13)

### Bug Fixes

- **nexus**: Stop magic-link login loop when localStorage is blocked
  ([#1076](https://github.com/jupyter-naas/abi/pull/1076),
  [`3a01ea5`](https://github.com/jupyter-naas/abi/commit/3a01ea57e55efa010036a2aed5bd811dbb80eb39))


## v2.42.2 (2026-07-09)

### Bug Fixes

- **agent**: Update OpenRouterAgent and primary adapter for chat model and URL scheme
  ([`c7ce1d8`](https://github.com/jupyter-naas/abi/commit/c7ce1d861c2dd1f1eec9eff4541603213adc6f6c))


## v2.42.1 (2026-07-08)

### Bug Fixes

- Update model references to latest canonical model IDs
  ([`4612bca`](https://github.com/jupyter-naas/abi/commit/4612bcaf67309083758345d999fe9780a0807743))


## v2.42.0 (2026-07-08)

### Features

- **api**: Reconcile workspace agents with code class registry
  ([`2c8c282`](https://github.com/jupyter-naas/abi/commit/2c8c282a671789a3c5bcad9f0eec3272d02a2369))

- **openrouter**: Add create_agents config to control agent creation
  ([`2c8c282`](https://github.com/jupyter-naas/abi/commit/2c8c282a671789a3c5bcad9f0eec3272d02a2369))

- **web**: Sync agents store with backend reconciliation on first fetch
  ([`2c8c282`](https://github.com/jupyter-naas/abi/commit/2c8c282a671789a3c5bcad9f0eec3272d02a2369))


## v2.41.0 (2026-07-08)

### Bug Fixes

- **nexus/graph**: Resolve cross-graph traversal in the Composer query compiler
  ([#1059](https://github.com/jupyter-naas/abi/pull/1059),
  [`c1c531b`](https://github.com/jupyter-naas/abi/commit/c1c531b277015fd129cd444b636e433b47165be6))

### Features

- **nexus/graph**: Cache column discovery (the "add column" dropdown)
  ([#1059](https://github.com/jupyter-naas/abi/pull/1059),
  [`c1c531b`](https://github.com/jupyter-naas/abi/commit/c1c531b277015fd129cd444b636e433b47165be6))

- **nexus/graph**: Cache Composer query results with a bypass toggle
  ([#1059](https://github.com/jupyter-naas/abi/pull/1059),
  [`c1c531b`](https://github.com/jupyter-naas/abi/commit/c1c531b277015fd129cd444b636e433b47165be6))

### Refactoring

- Add support for resolved effective model IDs in agents
  ([`4d90115`](https://github.com/jupyter-naas/abi/commit/4d901152c84ba533f7eb4d857c3ea154105eeb3a))

- **chatbar**: Improve agent selector and update ontology models
  ([`c8fde3c`](https://github.com/jupyter-naas/abi/commit/c8fde3cc62274b3928a74a6f53c89a58291177cb))

- **nexus/graph**: Back the query cache with the engine's multi-tier CacheService
  ([#1059](https://github.com/jupyter-naas/abi/pull/1059),
  [`c1c531b`](https://github.com/jupyter-naas/abi/commit/c1c531b277015fd129cd444b636e433b47165be6))

- **nexus/graph**: Read query-cache TTL from Settings, not raw env
  ([#1059](https://github.com/jupyter-naas/abi/pull/1059),
  [`c1c531b`](https://github.com/jupyter-naas/abi/commit/c1c531b277015fd129cd444b636e433b47165be6))


## v2.40.0 (2026-07-07)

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


## v2.39.1 (2026-07-07)

### Bug Fixes

- **api**: Correct public modules URL format
  ([`3e04a00`](https://github.com/jupyter-naas/abi/commit/3e04a00088d7056e9dd23b627c4609e3b3aa4ff5))


## v2.39.0 (2026-07-01)

### Bug Fixes

- **nexus/graph**: Query instance detail across all selected graphs
  ([#1051](https://github.com/jupyter-naas/abi/pull/1051),
  [`927de67`](https://github.com/jupyter-naas/abi/commit/927de67c0bbdf5549bda603c1bfd23062176051c))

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


## v2.38.1 (2026-06-29)

### Bug Fixes

- **ontology**: Resolve local-external name collisions and add Nexus Agent class
  ([`ae20d94`](https://github.com/jupyter-naas/abi/commit/ae20d9410e72b269dedd6ce60cb11fa51adb95f8))


## v2.38.0 (2026-06-29)

### Features

- **ontology**: Add import and export pages for ontologies
  ([`bcfd6c3`](https://github.com/jupyter-naas/abi/commit/bcfd6c31111775aeadc8f22cfc6329a9308456fa))


## v2.37.0 (2026-06-29)

### Bug Fixes

- **pipelines**: Remove obsolete onto2py classification comments and fixes
  ([`04f9c79`](https://github.com/jupyter-naas/abi/commit/04f9c79358585658eb2b35e566586dbe789f4985))

### Chores

- Update source SHA256 hashes for ontology modules
  ([`04f9c79`](https://github.com/jupyter-naas/abi/commit/04f9c79358585658eb2b35e566586dbe789f4985))

### Features

- **graph**: Add API endpoint and UI button to clear graph caches
  ([`8240425`](https://github.com/jupyter-naas/abi/commit/8240425f3c1313cd630d9aca712c0ee4bc37afcf))

- **ontology**: Add Agent class and related ontology updates
  ([`838feb1`](https://github.com/jupyter-naas/abi/commit/838feb1cf2bb64c5c81b1711d63076b9737093a0))

- **ontology**: Add API endpoint and service method to clear ontology caches
  ([`f343168`](https://github.com/jupyter-naas/abi/commit/f343168b80453617655cfba1a21100748cf663a1))

- **ontology**: Add support for prefixes in ontology overview graph
  ([`d583642`](https://github.com/jupyter-naas/abi/commit/d58364287805acf0ca2362a9e06dfde3ee324730))

- **ontology-service**: Normalize owl:equivalentClass pairs in ontology graph
  ([`04f9c79`](https://github.com/jupyter-naas/abi/commit/04f9c79358585658eb2b35e566586dbe789f4985))

### Refactoring

- **abi-ontology**: Restructure Agent and TemporalInstant classes
  ([`04f9c79`](https://github.com/jupyter-naas/abi/commit/04f9c79358585658eb2b35e566586dbe789f4985))

- **ontologies**: Update ontology classes and modules
  ([`b8f7556`](https://github.com/jupyter-naas/abi/commit/b8f75561a155781ff26d17c242e623b937399075))

- **ontology-service**: Remove unused store variable in list and graph methods
  ([`41b25ac`](https://github.com/jupyter-naas/abi/commit/41b25ac7d3ca556bd71f52f6b707e3b787c364ac))

- **x-ontology**: Update XUser author_id property and fix object properties
  ([`04f9c79`](https://github.com/jupyter-naas/abi/commit/04f9c79358585658eb2b35e566586dbe789f4985))


## v2.36.0 (2026-06-26)

### Features

- **ontology**: Add action classes for ABI ontology entities
  ([`5008a44`](https://github.com/jupyter-naas/abi/commit/5008a44adb45db2b41cce79f4c5ba419a5cd9b95))


## v2.35.0 (2026-06-24)

### Features

- **nexus/composer**: Resizable result table columns
  ([#1040](https://github.com/jupyter-naas/abi/pull/1040),
  [`61e1b6c`](https://github.com/jupyter-naas/abi/commit/61e1b6c3977d78b7b6144b7a344acf48e4c80435))


## v2.34.1 (2026-06-23)

### Bug Fixes

- **api**: Fix public modules url to include https scheme
  ([`2488b8c`](https://github.com/jupyter-naas/abi/commit/2488b8c1c7d64f70b3437af39e9c429caff585ac))


## v2.34.0 (2026-06-22)

### Features

- **composer**: Cross-graph discovery/follow, view descriptions, table UX
  ([#1031](https://github.com/jupyter-naas/abi/pull/1031),
  [`3302f2f`](https://github.com/jupyter-naas/abi/commit/3302f2fd90df1fea164ed05689c29073c4d4ad39))

- **composer**: Cross-graph queries + Composer UX & view descriptions
  ([#1031](https://github.com/jupyter-naas/abi/pull/1031),
  [`3302f2f`](https://github.com/jupyter-naas/abi/commit/3302f2fd90df1fea164ed05689c29073c4d4ad39))

- **composer**: Scope cross-graph columns + tests for graph-scope union
  ([#1031](https://github.com/jupyter-naas/abi/pull/1031),
  [`3302f2f`](https://github.com/jupyter-naas/abi/commit/3302f2fd90df1fea164ed05689c29073c4d4ad39))

- **composer**: Scope cross-graph follow to the target's graph
  ([#1031](https://github.com/jupyter-naas/abi/pull/1031),
  [`3302f2f`](https://github.com/jupyter-naas/abi/commit/3302f2fd90df1fea164ed05689c29073c4d4ad39))

- **composer**: Union-graph (FROM) compiler for cross-graph queries
  ([#1031](https://github.com/jupyter-naas/abi/pull/1031),
  [`3302f2f`](https://github.com/jupyter-naas/abi/commit/3302f2fd90df1fea164ed05689c29073c4d4ad39))


## v2.33.0 (2026-06-19)

### Bug Fixes

- **sidebar**: Remove onAdd handlers from knowledge graph section
  ([`006cb91`](https://github.com/jupyter-naas/abi/commit/006cb91cbf75a1102ebf8abdcc1e55bf54919fb5))

### Features

- **admin**: Add Dagster admin page and platform events admin routes
  ([`6a4dc03`](https://github.com/jupyter-naas/abi/commit/6a4dc03cc55a50a79d4384fa83ba6c8efac9662e))

- **admin**: Add services admin page and docker services registry
  ([`772e3dc`](https://github.com/jupyter-naas/abi/commit/772e3dc279100c87804e1d8dce9e11a1f0754b91))

- **export-page**: Add explicit graph selection and improved export UI
  ([`ae72b0e`](https://github.com/jupyter-naas/abi/commit/ae72b0e6ec02d975f87722cc0d4addd721e8a23f))

- **files**: Add multi-select and HTML preview toggle in file viewer
  ([`e5ff994`](https://github.com/jupyter-naas/abi/commit/e5ff994d68bae32d5645430f1236e5147bce8d36))

- **files-section**: Add refresh and drive settings buttons
  ([`c003bb4`](https://github.com/jupyter-naas/abi/commit/c003bb497a0de610267d25f4d2fe5a31bec6d2c0))

- **graph**: Add graph detail and update endpoints
  ([`80618e8`](https://github.com/jupyter-naas/abi/commit/80618e889b4f448ee0ca8b01de62c3dd041c0edf))

- **graph**: Add KPI cards stacked above graph in network pane
  ([`6c064e5`](https://github.com/jupyter-naas/abi/commit/6c064e5a9f56ebedfe21c1ccc64d4c57bf178f1a))

- **network**: Add network schema models and update network pane
  ([`16ecec9`](https://github.com/jupyter-naas/abi/commit/16ecec9f9a55d9050acca880fc1dccc9deb66a6e))

- **sidebar**: Add section header for graphs in knowledge graph sidebar
  ([`7b0d9de`](https://github.com/jupyter-naas/abi/commit/7b0d9de9f9843aa9dd9ceb29385c09841c96481b))

- **web**: Add quick action buttons for import and export triples in knowledge graph sidebar
  ([`da13831`](https://github.com/jupyter-naas/abi/commit/da1383128783f2b0babf7e4d26cc4dc92ebebfe5))


## v2.32.0 (2026-06-17)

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


## v2.31.0 (2026-06-17)


## v2.30.0 (2026-06-16)


## v2.29.0 (2026-06-16)

### Bug Fixes

- Update AI marketplace module from claude to anthropic
  ([`43c68ab`](https://github.com/jupyter-naas/abi/commit/43c68ab083c1274a7868f87f7375863ad351be04))

- **agents**: Update logo_url in CodingAgent to opencode-logo-light.png
  ([`5f789db`](https://github.com/jupyter-naas/abi/commit/5f789db30219109337eddd702be1d801a1710223))

- **api**: Recursively list model files in model_catalog
  ([`ce3f7b5`](https://github.com/jupyter-naas/abi/commit/ce3f7b560736e92fdc751a856114e271190efcf7))

### Features

- **model-catalog**: Add persistent editable store for AI model display properties
  ([`e5c780e`](https://github.com/jupyter-naas/abi/commit/e5c780eeb17c517c74b6502c44fdf21dfbab08ad))

- **providers**: Add display/branding metadata to AI providers
  ([`3e2ea2a`](https://github.com/jupyter-naas/abi/commit/3e2ea2aa1da2bf078d99b0299e0a004c5aa544ea))


## v2.28.1 (2026-06-10)

### Bug Fixes

- **graph-service**: Format and clean up code for better readability
  ([`043b329`](https://github.com/jupyter-naas/abi/commit/043b329c8a89119fd3a4c8caf0f3aa80de0faf7f))

- **x-integration**: Align graph URI, make bearer_token optional, add agent suggestions
  ([`74838fb`](https://github.com/jupyter-naas/abi/commit/74838fb509c7c4cfb908b11e7dc89ed4137337b4))


## v2.28.0 (2026-06-10)

### Features

- **graph**: Extract export store, add named-individual count & toast host
  ([`98fd01f`](https://github.com/jupyter-naas/abi/commit/98fd01f3990d3a81cda8f34dc9302c18b966b18b))

- **graph-export**: Expand KPI snapshot to include relations and properties
  ([`fb52d13`](https://github.com/jupyter-naas/abi/commit/fb52d13e8d3c2edeacfc49e2e911e6e3936a36c9))


## v2.27.0 (2026-06-09)

### Features

- **graph/individuals**: Replace debounced search with Enter-to-submit
  ([`a398af3`](https://github.com/jupyter-naas/abi/commit/a398af323c3d2315f1fe7bc665f9c4e527fabfd2))


## v2.26.0 (2026-06-09)


## v2.25.0 (2026-06-09)

### Features

- **graph-explore**: Search-first UX with Enter-to-submit & remove sync-models button
  ([`1cf8729`](https://github.com/jupyter-naas/abi/commit/1cf8729dec2620a6e32dc5088be7939cbeff6c04))


## v2.24.0 (2026-06-09)

### Features

- **apps**: Add dynamic HTML asset serving via /app-html/ route
  ([`4b63199`](https://github.com/jupyter-naas/abi/commit/4b631990f463151cd30bec9c260f2546772513b5))


## v2.23.0 (2026-06-09)

### Features

- **graph**: Add graph-level relation-type scan, concurrent enrichment, and instance pagination
  ([`ed2e70e`](https://github.com/jupyter-naas/abi/commit/ed2e70e6d6852fdaaef1256c261ad61134d07bf8))

- **nexus/api**: Serve app HTML assets via /app-html/ and resolve iframe URLs
  ([`ef31e3d`](https://github.com/jupyter-naas/abi/commit/ef31e3d75b45690fec6cb904dd411dda32f90d88))


## v2.22.0 (2026-06-08)

### Bug Fixes

- **graph**: Update redirect path on cancel in create-individual page
  ([`793ff29`](https://github.com/jupyter-naas/abi/commit/793ff29183f9dd4940ff5fca040ef5447da5511f))

### Features

- **graph**: Add API endpoints and UI for deleting and updating data and object properties on
  individuals
  ([`d0193c5`](https://github.com/jupyter-naas/abi/commit/d0193c5c477ec9a9ad98c32a55e38e18de88b474))

- **graph**: Add create-graph and create-individual pages with role and class pickers
  ([`37fc12f`](https://github.com/jupyter-naas/abi/commit/37fc12f17417e253eb46b8cc98c63f07bfa8621e))

- **graph**: Add support for adding data properties to individuals
  ([`095a929`](https://github.com/jupyter-naas/abi/commit/095a929b2984da3a3b0fb563619a9571540f5deb))

- **graph**: Add support for object properties and relations in graph individuals
  ([`3378a97`](https://github.com/jupyter-naas/abi/commit/3378a978b63eadb084dfae3b046fb9695d0906e5))

- **individuals**: Add batch selection and deletion for individuals
  ([`575cddd`](https://github.com/jupyter-naas/abi/commit/575cdddd1ebdd36c450138a6b6594f2d247a8ef9))

- **individuals**: Add pre-selection and creation UI enhancements
  ([`b2669be`](https://github.com/jupyter-naas/abi/commit/b2669bedacd2e748a34bdf8162bd7df6f07e3129))

### Refactoring

- Remove deprecated graph views and simplify network graph
  ([`2e9bdc1`](https://github.com/jupyter-naas/abi/commit/2e9bdc1660abe10169eac7116d3b60dbb6eef541))


## v2.21.0 (2026-06-08)

### Bug Fixes

- **graph**: Comment out initialize_nexus_graph_views call in NexusPlatformPipeline
  ([`443bdef`](https://github.com/jupyter-naas/abi/commit/443bdef056336818c009e4c5b03a1835b6d766e1))

- **graph**: Improve edge labeling and selection behavior
  ([`e6a4d6d`](https://github.com/jupyter-naas/abi/commit/e6a4d6d88aa2960aded4d8b92dd4723f96c5c8d8))

- **graph**: Update icon for Classes KPI card
  ([`8658a6a`](https://github.com/jupyter-naas/abi/commit/8658a6a406f6543e63e52bda18830703f0c42aea))

- **sidebar**: Update graph route to network view
  ([`cc9d31f`](https://github.com/jupyter-naas/abi/commit/cc9d31f5006deea2275a2b8191ebe6704781bdb9))

### Features

- **graph**: Add network schema API and UI integration
  ([`eb82352`](https://github.com/jupyter-naas/abi/commit/eb823522a3f19d22dfac57d10c846b9d83c634ed))

- **graph**: Add pagination and enrich options to discovery queries
  ([`fbc0ddc`](https://github.com/jupyter-naas/abi/commit/fbc0ddc3c35d5382066d92cae48eee2356849139))

- **graph**: Add role support to knowledge graphs and individuals
  ([`c194090`](https://github.com/jupyter-naas/abi/commit/c1940908ebb0d43c6f8f4fcb9b1f6ecad6bf7661))


## v2.20.0 (2026-06-05)

### Bug Fixes

- **pipelines**: Fix intent association and RDF insertion in NexusPlatformPipeline
  ([`65cd49e`](https://github.com/jupyter-naas/abi/commit/65cd49e4e428ba664c15cab91a1ea8d581d006a9))

### Features

- **network**: Add multi-hop edge selection and relation picker dialog
  ([`073d95b`](https://github.com/jupyter-naas/abi/commit/073d95be3770bfad31c10b67e9e7455da1226fbb))


## v2.19.0 (2026-06-05)

### Features

- **graph**: Add chain mode for graph node table and network pane
  ([`82128c7`](https://github.com/jupyter-naas/abi/commit/82128c79b75eaf3480be526277a2650c8f43d316))

- **graph**: Add classes KPI to graph service and schema
  ([`237324b`](https://github.com/jupyter-naas/abi/commit/237324bd254b150e0b768376a804fcfe0fdd6247))

- **graph**: Add CSV export functionality to graph node table
  ([`a7288e4`](https://github.com/jupyter-naas/abi/commit/a7288e4834ad43f59cfde015277e2e0bbd695965))

- **graph**: Add network node properties and instances endpoints
  ([`b3829e0`](https://github.com/jupyter-naas/abi/commit/b3829e04df50540bb1b079c8df69e945510347e0))

- **graph**: Add warning banner for Explore active development
  ([`6deef33`](https://github.com/jupyter-naas/abi/commit/6deef3399a9acf3603e91ef4dd3629d76cb6c1ed))

- **graph**: Improve chain table with multiple relation columns and drag-reorder
  ([`e6a2a36`](https://github.com/jupyter-naas/abi/commit/e6a2a36e0cf146942711d66a7d370ed66db79602))

- **graph**: Improve graph discovery adapter and export formatting
  ([`97448a7`](https://github.com/jupyter-naas/abi/commit/97448a7c3d9239a1e4148ca4aac23a9079a82df4))

- **graph**: Improve graph discovery by selecting first class node
  ([`b0b2fbe`](https://github.com/jupyter-naas/abi/commit/b0b2fbe7581d9b686ac99ca40db2fe0b7ad12e17))

- **graph**: Improve graph discovery with chain pairs and enhanced relation fetching
  ([`0cac995`](https://github.com/jupyter-naas/abi/commit/0cac995fa4cfdf52376953a79f993a7574720f91))

- **graph**: Improve node positioning and compact graph on selection
  ([`5e196fb`](https://github.com/jupyter-naas/abi/commit/5e196fbc0651545a02e3d312f6b7d818ce252a7d))

- **graph**: Improve viewport focus and layout handling
  ([`e496e5c`](https://github.com/jupyter-naas/abi/commit/e496e5c9ec2bcf239ea99b9504a65d18c6c8fe56))

- **graph**: Restrict visible nodes and edges by selection
  ([`79934a9`](https://github.com/jupyter-naas/abi/commit/79934a910a54323a94bc46865addf85e25e26efc))

- **web**: Enhance network graph UI with node property selection and instance table
  ([`b3829e0`](https://github.com/jupyter-naas/abi/commit/b3829e04df50540bb1b079c8df69e945510347e0))

### Refactoring

- **graph**: Rename discovery page to explore
  ([`9222336`](https://github.com/jupyter-naas/abi/commit/9222336ec724a3098c2a10e5522eb08275368acd))


## v2.18.0 (2026-06-05)

### Bug Fixes

- **analytics**: Add scrollable container to bar lists in agent and tool usage cards
  ([`a526969`](https://github.com/jupyter-naas/abi/commit/a526969061c558a17012cd5e1b6543619b03a0ff))

### Code Style

- **web**: Update conversations table row and header styles
  ([`7ea04ec`](https://github.com/jupyter-naas/abi/commit/7ea04ec52330481e388515402320cb94a18bcc96))

### Features

- **analytics**: Add ConversationsTable component and integrate in ChatsSection
  ([`262ea74`](https://github.com/jupyter-naas/abi/commit/262ea7422442c0f9df7051f0dfa591367af9161d))

- **analytics**: Add interactive filtering to bar lists and conversations table
  ([`a435372`](https://github.com/jupyter-naas/abi/commit/a435372fdeb6e44667ef8e91ea25e7206d4588b3))

- **analytics**: Add tools tracking and display in chat analytics
  ([`8582420`](https://github.com/jupyter-naas/abi/commit/8582420e926a8926aac92c40a856a7ac69dfe80b))

- **analytics**: Support multiple agents in chat analytics
  ([`7f6d583`](https://github.com/jupyter-naas/abi/commit/7f6d583c43ccf974115b247dc66e0dbee33e7210))


## v2.17.0 (2026-06-05)

### Bug Fixes

- **chat-interface**: Remove rounded corners from feedback dialog and adjust styling
  ([`f0db7ac`](https://github.com/jupyter-naas/abi/commit/f0db7ac2e9cf526ef671342dcd543f212be89757))

### Chores

- Update naas-abi packages to v2.0.0 and marketplace to v2.1.0 in uv.lock
  ([`8d7d507`](https://github.com/jupyter-naas/abi/commit/8d7d507ac2fd8957fa6ed590f2476c29cdd9cb4a))

### Features

- **chat**: Reset to new chat state with default agent selection
  ([`8d7d507`](https://github.com/jupyter-naas/abi/commit/8d7d507ac2fd8957fa6ed590f2476c29cdd9cb4a))


## v2.16.1 (2026-06-04)

### Bug Fixes

- **api**: Clean up analytics primary adapter code formatting and imports
  ([`e83b4e5`](https://github.com/jupyter-naas/abi/commit/e83b4e52ce91ade2cdb9e813bd041d06ea2995d0))

### Chores

- Update naas-abi and related package versions in uv.lock
  ([`e83b4e5`](https://github.com/jupyter-naas/abi/commit/e83b4e52ce91ade2cdb9e813bd041d06ea2995d0))


## v2.16.0 (2026-06-04)

### Features

- **analytics**: Add chat analytics endpoint and UI enhancements
  ([`727e677`](https://github.com/jupyter-naas/abi/commit/727e67700d8f80e44561a4be572330f53af31103))


## v2.15.1 (2026-06-03)

### Code Style

- Add eslint-disable-next-line for next/no-img-element in multiple files
  ([`f4934d5`](https://github.com/jupyter-naas/abi/commit/f4934d5343c9d13d12260d102f3940dff5aa5116))


## v2.15.0 (2026-06-02)

### Features

- **agent**: Add support for default agents with atomic update in Postgres adapter
  ([`15da825`](https://github.com/jupyter-naas/abi/commit/15da825e4bd96fc522cec91490bd02ed47b73e15))


## v2.14.1 (2026-06-02)

### Bug Fixes

- **nexus/web**: Vendor Inter and JetBrains Mono via next/font/local
  ([#1001](https://github.com/jupyter-naas/abi/pull/1001),
  [`04bb429`](https://github.com/jupyter-naas/abi/commit/04bb4295e16e121da6b936f3bccd3ae77da60164))

### Chores

- **claude**: Allowlist uv/npm/pnpm cache dirs in sandbox
  ([#1001](https://github.com/jupyter-naas/abi/pull/1001),
  [`04bb429`](https://github.com/jupyter-naas/abi/commit/04bb4295e16e121da6b936f3bccd3ae77da60164))


## v2.14.0 (2026-06-01)

### Bug Fixes

- **chat-service**: Reword technical context block message
  ([`be06316`](https://github.com/jupyter-naas/abi/commit/be063167b91a1a956a71a8986b15beb70f362b52))

### Features

- **chat**: Add workspace and conversation context to user profile rendering
  ([`b39953b`](https://github.com/jupyter-naas/abi/commit/b39953b1fcf394b725e12973302f92820dab28a8))


## v2.13.0 (2026-06-01)

### Bug Fixes

- **postgres**: Ensure deterministic ordering of messages by role and creation time
  ([`8322086`](https://github.com/jupyter-naas/abi/commit/83220861b0fb3b9e85b067286771175ff0dbf487))

### Features

- **analytics**: Add extended negative feedback details (type, detail, severity) for chat messages
  ([`2ea3252`](https://github.com/jupyter-naas/abi/commit/2ea3252f8b2d1fa6f267ecec6ec3f505e050f32e))


## v2.12.0 (2026-05-31)

### Bug Fixes

- **workspace**: Add support for draft conversations
  ([`6f4d49d`](https://github.com/jupyter-naas/abi/commit/6f4d49d2695fa47c8b94ceafdeff95cf9b889bd6))

### Features

- **analytics**: Add chat conversations overview and detail support
  ([`bb19316`](https://github.com/jupyter-naas/abi/commit/bb19316948b265b7d763ec72902c0368d03ba7d2))

- **analytics**: Add workspace and user_email filters to analytics endpoints and service
  ([`e9de126`](https://github.com/jupyter-naas/abi/commit/e9de126e5cd93e5259162ce97c9b1f529d1310a0))

- **analytics chat**: Enrich analytics chat list and detail view
  ([`bf8e2ff`](https://github.com/jupyter-naas/abi/commit/bf8e2ffeeb241b54c6cff16462f6d38be573cd2f))

- **chat**: Add feedback feature for assistant messages
  ([`6422624`](https://github.com/jupyter-naas/abi/commit/642262465cb30813a333d478da21956faee3e714))

- **chat**: Enhance export_conversation_as_response with detailed steps and message display
  ([`c664643`](https://github.com/jupyter-naas/abi/commit/c66464381e48d7a2b52aba5979feba3a6afd0cdb))


## v2.11.1 (2026-05-29)

### Bug Fixes

- **abi**: Preserve template supervisor when duplicating in-process agent
  ([`a9bcad3`](https://github.com/jupyter-naas/abi/commit/a9bcad38c1641358ad9be7d1fc713b038743f2dd))

- **api**: Propagate current_active_agent in duplicate_inprocess_agent
  ([`7de688f`](https://github.com/jupyter-naas/abi/commit/7de688f9a9cc669a0fa41d96f5006b665acad6e6))

- **provider_runtime**: Comment out current_active_agent usage in _duplicate_inprocess_agent
  ([`6297b57`](https://github.com/jupyter-naas/abi/commit/6297b57c99e76c1280ac9e06af0aaed034e4f1a3))


## v2.11.0 (2026-05-29)

### Features

- **account**: Increase user bio max length to 2000 characters
  ([`3c8fbec`](https://github.com/jupyter-naas/abi/commit/3c8fbec4d663e9a3815b852562d271004b061b59))


## v2.10.1 (2026-05-29)

### Bug Fixes

- **abi**: Isolate in-process ABI agent instance per request to prevent cross-conversation state
  leakage
  ([`af7bdd9`](https://github.com/jupyter-naas/abi/commit/af7bdd9088d38413f359819ef7ac3e39462de948))

- **account**: Improve error handling and payload structure in ProfilePage
  ([`a00b112`](https://github.com/jupyter-naas/abi/commit/a00b112fbaaa364e7caf506ddea0dd330ec7cd57))

- **api/analytics**: Increase debounce seconds from 10 to 60
  ([`2703521`](https://github.com/jupyter-naas/abi/commit/2703521fd59f6935b5924f4863fec4e7a247f8f7))


## v2.10.0 (2026-05-28)

### Features

- **chat**: Inject user profile context on first chat turn
  ([`0c58f5b`](https://github.com/jupyter-naas/abi/commit/0c58f5b9f008d927128fc7fb0c1672d3f95a4d08))


## v2.9.0 (2026-05-28)

### Features

- **core**: Add ModelRegistry and migrate AbiAgent + claude/chatgpt/bedrock to use it
  ([`7e8cf70`](https://github.com/jupyter-naas/abi/commit/7e8cf7066bc00b6c3390494fcb1fe67e92040f50))

- **core**: Full ModelRegistry adoption — context singleton, auto-discovery, no env-var bridges
  ([`b583ca2`](https://github.com/jupyter-naas/abi/commit/b583ca2506b0bcb033144e03f5bd59fe5431f273))


## v2.8.1 (2026-05-27)

### Bug Fixes

- **nexus/web**: Workspace switch from chat page now redirects reliably
  ([`06d174f`](https://github.com/jupyter-naas/abi/commit/06d174f7d609bb04338e92d80e2aa07ac9e48502))


## v2.8.0 (2026-05-27)

### Features

- **agent**: Emit chat events to EventService + identity ContextVars
  ([`4e9bfae`](https://github.com/jupyter-naas/abi/commit/4e9bfae4bdac73f390031323faf8544a21923c34))

- **core**: Publish typed events from cache, bus, email, keyvalue, secret, triple_store,
  vector_store
  ([`ed97217`](https://github.com/jupyter-naas/abi/commit/ed972173c198f2d05b5a327231ed66045de7dc55))

- **nexus**: Admin live event stream + superadmin user flag
  ([`1d124e9`](https://github.com/jupyter-naas/abi/commit/1d124e9a91c2800a3176b25fe7de54c7d5b46beb))


## v2.7.1 (2026-05-27)

### Bug Fixes

- **naas-abi**: Include analytics app manifest.json in wheel
  ([`c9bdde8`](https://github.com/jupyter-naas/abi/commit/c9bdde85886516f875e8a315036a8ac29e915995))


## v2.7.0 (2026-05-26)

### Chores

- Update naas-abi packages version and add langchain-aws dependency
  ([`cf41b96`](https://github.com/jupyter-naas/abi/commit/cf41b96782ee38e80771238d2fb242c7c51d330d))

### Features

- **analytics**: Reduce recent events limit and increase rebuild debounce
  ([`cf41b96`](https://github.com/jupyter-naas/abi/commit/cf41b96782ee38e80771238d2fb242c7c51d330d))


## v2.6.0 (2026-05-26)

### Refactoring

- **bus**: Split into publish/subscribe + enqueue/dequeue
  ([`0ff1a66`](https://github.com/jupyter-naas/abi/commit/0ff1a66c67707a80f9181c831d849acc9c984dff))


## v2.5.0 (2026-05-26)


## v2.4.0 (2026-05-21)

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


## v2.3.0 (2026-05-21)

### Features

- **analytics**: Add Nexus product analytics feature
  ([`bdc584c`](https://github.com/jupyter-naas/abi/commit/bdc584c9d88ac43f517655be8abead4b3855c202))

- **apps**: Add new apps service and API endpoint
  ([`3ad8ba5`](https://github.com/jupyter-naas/abi/commit/3ad8ba5e8a8b2a0cd9e5d818f27f76c2e33eb5dd))

- **apps**: Add per-workspace app enable/disable state
  ([`e0d2033`](https://github.com/jupyter-naas/abi/commit/e0d2033f4efc1c063340eb25d9f3ec27a285bfc2))

- **chat**: Add PDF preview support with a right-side panel
  ([`131aab4`](https://github.com/jupyter-naas/abi/commit/131aab48de402c1852056aeb649554e263828d46))

- **settings**: Add sidebar and layout for workspace settings
  ([`cdeb381`](https://github.com/jupyter-naas/abi/commit/cdeb381289dbf7c2d8499662c29ee49ac3f5365a))

- **sidebar**: Improve URL-driven active panel section management
  ([`173f299`](https://github.com/jupyter-naas/abi/commit/173f299d68783608ff01afa3a5c2ecaea70ede75))

- **system-drive**: Add support for system drive access in workspaces
  ([`0061150`](https://github.com/jupyter-naas/abi/commit/006115008f4ac3aff1898552665f40a8786a4434))

- **workspace-settings**: Move and update workspace settings UI and routing
  ([`a428ba2`](https://github.com/jupyter-naas/abi/commit/a428ba27a30872ba43b8e69552af364c681e6bb6))


## v2.2.0 (2026-05-19)

### Chores

- **activity_log**: Apply ruff import sort + collections.abc.Iterable
  ([`9ce4738`](https://github.com/jupyter-naas/abi/commit/9ce4738c4152135448690e0259f8b1a7b6362a4b))

### Features

- **activity_log**: Per-actor SQLite activity ledger + Nexus HTTP middleware
  ([`fd7c558`](https://github.com/jupyter-naas/abi/commit/fd7c5585e8936967c66cdafc593ab4a036aac239))

- **activity_log**: Pure-ASGI middleware with request body + query capture
  ([`820c044`](https://github.com/jupyter-naas/abi/commit/820c0447f7a1d3f1adbe0b79113f7a29290425c3))


## v2.1.1 (2026-05-19)

### Bug Fixes

- **nexus**: Align outer FeatureKey literal with new flag set
  ([`d1e0c46`](https://github.com/jupyter-naas/abi/commit/d1e0c46c676775b006a2ac763049bdfda572056d))


## v2.1.0 (2026-05-19)

### Features

- **nexus**: Split feature flags per sidebar section
  ([`29c1a29`](https://github.com/jupyter-naas/abi/commit/29c1a299ea641ec456081dcc25c00453f26ce6e2))


## v2.0.0 (2026-05-19)

### Bug Fixes

- Error dl url
  ([`6dae0a4`](https://github.com/jupyter-naas/abi/commit/6dae0a498ae7eb0dafabaf20d1e873d48e9c6270))

### Features

- **sidebar**: Derive active panel section from URL if no persisted value
  ([`957200b`](https://github.com/jupyter-naas/abi/commit/957200bf44ff80512ca22aa27b4a0a7b6c80b9e0))

### Breaking Changes

- **sidebar**: Workspace store rehydrate state now includes activePanelSection


## v1.55.2 (2026-05-18)


## v1.55.1 (2026-05-18)

### Bug Fixes

- **nexus**: System drive shows full object storage root
  ([`d3a03f9`](https://github.com/jupyter-naas/abi/commit/d3a03f9a7de1ed92dd0606ac1606d23c13e76662))


## v1.55.0 (2026-05-18)

### Bug Fixes

- **auth**: Route magic-link email through engine email service
  ([`658848f`](https://github.com/jupyter-naas/abi/commit/658848fede535486c7e083519cdf8963a20d6e5a))

### Features

- **dev**: Dockerless dev mode via `abi dev` + SQLite Nexus
  ([`7f42bff`](https://github.com/jupyter-naas/abi/commit/7f42bffcf8dc2be1455e53c0d763389bdf72142a))

- **vector-store**: SQLite + sqlite-vec adapter for dev
  ([`eb6b571`](https://github.com/jupyter-naas/abi/commit/eb6b5716b6f041b7f97258efb6b1a63e5158985c))


## v1.54.0 (2026-05-18)

### Features

- **nexus**: Add System Drive for workspace admins
  ([`d39b1c9`](https://github.com/jupyter-naas/abi/commit/d39b1c9ebb85abfdfbaf9adcc0db4ea2a37f8ba5))


## v1.53.1 (2026-05-18)


## v1.53.0 (2026-05-18)


## v1.52.1 (2026-05-18)

### Bug Fixes

- **templatablesparqlquery**: Remove unused graph_names rendering in GenericWorkflow
  ([`425abda`](https://github.com/jupyter-naas/abi/commit/425abdad7d6423dda3f792ee5dcd77abcb00c360))

### Chores

- Update uv.lock version bumps
  ([`425abda`](https://github.com/jupyter-naas/abi/commit/425abdad7d6423dda3f792ee5dcd77abcb00c360))

### Refactoring

- **web**: Update types and imports in apps-section component
  ([`425abda`](https://github.com/jupyter-naas/abi/commit/425abdad7d6423dda3f792ee5dcd77abcb00c360))


## v1.52.0 (2026-05-18)


## v1.51.1 (2026-05-18)


## v1.51.0 (2026-05-18)

### Bug Fixes

- **api**: Deduplicate graph items by name in KnowledgeGraphSection
  ([`00be951`](https://github.com/jupyter-naas/abi/commit/00be95108b62367d2dd8d9529f2fd4c3324de3b1))

- **graph-service**: Improve type check when determining total instances count
  ([`0721ab1`](https://github.com/jupyter-naas/abi/commit/0721ab1f9311d7e1e085b278b3d2b80b1faca5d3))

### Features

- **graph**: Add API endpoints and UI integration for creating and deleting individuals
  ([`9d75ea3`](https://github.com/jupyter-naas/abi/commit/9d75ea3f154d29eb885812c4f84b387a45b9bc67))

- **graph**: Add RDF file analysis and import endpoints and UI enhancements
  ([`a0ed608`](https://github.com/jupyter-naas/abi/commit/a0ed60881528beb04df9b6f45854478519a5b7bb))

- **graph-service**: Add endpoint to export graphs as TTL
  ([`921e0cc`](https://github.com/jupyter-naas/abi/commit/921e0ccefc87f74942d14c537122e067e6c191c0))

- **graph-service**: Enhance drop_graph to remove graph metadata from Nexus graph
  ([`da95de4`](https://github.com/jupyter-naas/abi/commit/da95de48bcada621ac8646bffc6a4254709e1bc0))


## v1.50.0 (2026-05-16)

### Bug Fixes

- **nexus**: Add nav items to AppsSection panel so it isn't empty
  ([`137818c`](https://github.com/jupyter-naas/abi/commit/137818ca10a26291e02d244a4abc9382556d743e))

- **nexus**: Auto-collapse section panel in embed view, restore on back
  ([`c9f6f1a`](https://github.com/jupyter-naas/abi/commit/c9f6f1a7bc6ca32c5fec25d4ba9b657b4f4ff2ed))

- **nexus**: Back link clears store, panel header shows app name
  ([`0283c1e`](https://github.com/jupyter-naas/abi/commit/0283c1e87cca6de79d35368369185e14f9aca834))

- **nexus**: Browse Marketplace switches panel section instead of embedding
  ([`0ada10a`](https://github.com/jupyter-naas/abi/commit/0ada10a2bd20595ce5ef3a14b5275d3a8f9ffdfc))

- **nexus**: Keep panel header as 'Apps' regardless of open app
  ([`ebcbd57`](https://github.com/jupyter-naas/abi/commit/ebcbd57741ee20d01dd4e9950b53789d1564040c))

- **nexus**: Prevent empty panel when chat CTA navigates to Apps page
  ([`473c9d2`](https://github.com/jupyter-naas/abi/commit/473c9d268c891e9eb48ab9d57ba919f27e887992))

- **nexus**: Prevent empty side panel when clicking Apps launcher
  ([`3fc8f2d`](https://github.com/jupyter-naas/abi/commit/3fc8f2d96fe5952ef23765661bf9b10ec47fc054))

- **nexus**: Reclassify Docs/Slides/Sheets/Board/Calendar as applications
  ([`b1e5fa6`](https://github.com/jupyter-naas/abi/commit/b1e5fa63471d3c8e4b72794cee0ed56baef6d498))

- **nexus**: Reclassify tenant apps as applications, not tools
  ([`bfcdbcb`](https://github.com/jupyter-naas/abi/commit/bfcdbcb6567facbe893842b1aa9d370b67fe73f0))

- **nexus**: Remove redundant back button from embed top bar
  ([`9ac18d7`](https://github.com/jupyter-naas/abi/commit/9ac18d7280d6c6db75d3a3ff5df61a77b9bd7dbc))

- **nexus**: Remove stale openParam reference, fix syntax error in AppsSection
  ([`db3d996`](https://github.com/jupyter-naas/abi/commit/db3d9967947cedc6b1006abbcd897a99de2f41b4))

- **nexus**: Remove useRouter from AppsSection to fix hooks count error
  ([`c8bf8ae`](https://github.com/jupyter-naas/abi/commit/c8bf8aed4a235d40e4acb38d05b64b596fc1743c))

- **nexus**: Rename 'Module Apps' section label to 'Apps'
  ([`c858e0c`](https://github.com/jupyter-naas/abi/commit/c858e0cf67a01eef3e5ff044310ffded9c6ae1a7))

- **nexus**: Rename back button label from 'Apps' to 'Back' in embed view
  ([`cf38d9b`](https://github.com/jupyter-naas/abi/commit/cf38d9bbe47f0f5b99ee12011460c5e7b12463b2))

- **nexus**: Use LayoutGrid icon for Apps section instead of AppWindow
  ([`e5f41cd`](https://github.com/jupyter-naas/abi/commit/e5f41cdbffe76f5cf9046893237a64add8716307))

- **nexus**: Use Zustand store for openAppModule so panel reacts instantly
  ([`37465f1`](https://github.com/jupyter-naas/abi/commit/37465f1784f36b605239e1c98015a5721498b34f))

- **nexus**: UX polish on Apps and Marketplace sections
  ([`5a36278`](https://github.com/jupyter-naas/abi/commit/5a362789a44ea792886060f22acef79ff88a7faf))

- **nexus**: Wait for apps fetch before resolving openParam in panel
  ([`c70ce16`](https://github.com/jupyter-naas/abi/commit/c70ce16a936f6f0b50afe568f94abf636c0c4b9e))

- **nexus/apps**: Include app_url and demo creds in installed modules API response
  ([`5efd6cc`](https://github.com/jupyter-naas/abi/commit/5efd6ccc6398e44a92a4fe0f13f1f455f757d6a1))

- **nexus/apps**: Open panel and set module on deep-link restore
  ([`f76fed5`](https://github.com/jupyter-naas/abi/commit/f76fed5a60ccee30c5f39af97a9962b00932e29a))

### Features

- **nexus**: Add Apps launcher page with embedded iframe and demo access
  ([`4bed913`](https://github.com/jupyter-naas/abi/commit/4bed913bce370f5fcc211eddeb4ff1f85f69b0df))

- **nexus**: Add AppsSection panel matching Marketplace layout
  ([`3c4e56d`](https://github.com/jupyter-naas/abi/commit/3c4e56d3d28889b1cbb99fb7b1f4221a55227721))

- **nexus**: Add minimalist re-open tab to section panel when collapsed
  ([`379e548`](https://github.com/jupyter-naas/abi/commit/379e548b864130fe0dafc51ee5f2b3e4bbd2bc21))

- **nexus**: Deep-link apps, Open button in Marketplace, panel polish
  ([`74bf3e1`](https://github.com/jupyter-naas/abi/commit/74bf3e18b0a7b7675cddf0d3ffd2658971a033e9))

- **nexus**: Merge section panel + detail panel into one in embed view
  ([`29a73d1`](https://github.com/jupyter-naas/abi/commit/29a73d1972ed41d23e3ab8dff6d77c2e73023c0b))

- **nexus**: Show real module logo and name in Apps panel nav
  ([`853c1cf`](https://github.com/jupyter-naas/abi/commit/853c1cf4c958e5bab9f0a5fb2aae8a24edb03c4e))

- **nexus/apps**: Add PanelLeft toggle in embed top bar and clean up section panel
  ([`a118ccb`](https://github.com/jupyter-naas/abi/commit/a118ccb3a990ce2a0f8c18d0e62eeff49b7baedd))

### Refactoring

- **nexus**: Rename sidebar sections launcher→apps and apps→marketplace
  ([`1c46a5a`](https://github.com/jupyter-naas/abi/commit/1c46a5a77edd7fb85b0a9f204922c79644347a7c))

- **nexus**: Unify Apps into single panel — remove AppDetailPanel
  ([`6eeccd0`](https://github.com/jupyter-naas/abi/commit/6eeccd07ba3a72f52eeac7ad1392ed411df28de3))

- **wsr**: Make WSR a proper ABI module
  ([`f26aed6`](https://github.com/jupyter-naas/abi/commit/f26aed6b16c9fae773832b4637471e8713d8bbc5))


## v1.49.1 (2026-05-15)

### Bug Fixes

- **nexus**: Expose email_from_address and email_from_name in NexusConfig
  ([`80cb81b`](https://github.com/jupyter-naas/abi/commit/80cb81bce10d33fc80c60d6f2ec4474b8a946268))


## v1.49.0 (2026-05-15)

### Features

- **nexus**: Enhance NexusPlatformPipeline with AIModel and Capabilities support
  ([`49c4a94`](https://github.com/jupyter-naas/abi/commit/49c4a9458f6b052a6593393f3486e4838c11cfe9))


## v1.48.0 (2026-05-15)

### Features

- **auth**: Enforce dynamic rendering for login page
  ([`9ef540e`](https://github.com/jupyter-naas/abi/commit/9ef540e81294ef6abf6447de19f461a414d1378c))


## v1.47.1 (2026-05-15)

### Bug Fixes

- **web**: Import authFetch alongside useAuthStore in chat-interface.tsx
  ([`d139637`](https://github.com/jupyter-naas/abi/commit/d13963799bbc9b35fc8d9a3aa5bc29929fb6eb76))


## v1.47.0 (2026-05-15)


## v1.46.0 (2026-05-15)

### Bug Fixes

- **agents**: Prevent duplicate agent seeding via ON CONFLICT DO NOTHING
  ([`bcd452d`](https://github.com/jupyter-naas/abi/commit/bcd452da649d9e913447f052062fadb2a76426af))

- **apps**: Show Bot fallback icon when module logo fails to load
  ([`30b939a`](https://github.com/jupyter-naas/abi/commit/30b939a84d1d0b03939e071ce897d26e446480a9))

- **chat**: Prevent double-send on suggestion click via isSubmittingRef guard
  ([`82aa443`](https://github.com/jupyter-naas/abi/commit/82aa44399299007b5cac4f3497ac5fac1984a5ad))

- **marketplace**: Add MarketplaceConfig to NexusConfig to allow yaml override
  ([`109ebb2`](https://github.com/jupyter-naas/abi/commit/109ebb206e63996c290072f88f977171f11e61ce))

- **marketplace**: Show model cost on preview cards, whole card is clickable
  ([`ad24a95`](https://github.com/jupyter-naas/abi/commit/ad24a95f14d7dac0765ed723763766858c3922bb))

- **modules**: Correct auth import path for get_current_user_required
  ([`bc842fe`](https://github.com/jupyter-naas/abi/commit/bc842fe713769207d8196eb68b1825ab9d11294d))

- **modules**: Extract AVATAR_URL/NAME/DESCRIPTION module-level constants from agents
  ([`612cc81`](https://github.com/jupyter-naas/abi/commit/612cc817e5c308883ed3ce853fbe5e8976992500))

- **modules**: Handle namespace package — use __path__ instead of __file__
  ([`d7bd6db`](https://github.com/jupyter-naas/abi/commit/d7bd6db70e3a851413c97618e39c9ac09c21910c))

- **modules**: Include domain modules without __init__.py in catalog scan
  ([`f0d3ad5`](https://github.com/jupyter-naas/abi/commit/f0d3ad5d201b7d51cd3747a4dfb8afef327a982b))

- **modules**: Match multi-line logo_url/description regex in agent files
  ([`9e78124`](https://github.com/jupyter-naas/abi/commit/9e78124abad8d865d9da9cc8d23a9ed45523e07e))

- **sidebar**: Use Store icon for Marketplace nav item instead of LayoutGrid
  ([`fc94f8d`](https://github.com/jupyter-naas/abi/commit/fc94f8d54b8e69c9935bebd96072f304dff0f652))

- **suggestions**: Click sends message directly, matching Claude UX
  ([`058a5da`](https://github.com/jupyter-naas/abi/commit/058a5da4ccaa1bae9b4b27b054f0fbf90426c5ff))

- **suggestions**: Update Browse Marketplace cta + fix hover/click input clearing
  ([`8d5ad60`](https://github.com/jupyter-naas/abi/commit/8d5ad60be24d93030fb9f56caca5ad5f09fc21dc))

### Chores

- **cleanup**: Remove legacy /apps route after rename to /marketplace
  ([`2aef5c7`](https://github.com/jupyter-naas/abi/commit/2aef5c757c7bb698b61fef221ca6b7c3d5752791))

### Features

- **apps**: Add Tools tab with workspace productivity roadmap cards
  ([`4fe9d0c`](https://github.com/jupyter-naas/abi/commit/4fe9d0c91d43c8d95b5ca915a65bc1ae32dd69f5))

- **apps**: Agent ID card panel with enriched metadata
  ([`85d34dc`](https://github.com/jupyter-naas/abi/commit/85d34dce891a1516752ed0dfb9d289b0887d6b01))

- **apps**: Rebuild Apps section as a real marketplace
  ([`9cdc8f2`](https://github.com/jupyter-naas/abi/commit/9cdc8f2c832ab805e8e061cc9ba6b3a21b0e5476))

- **apps**: Redesign module cards with prominent hero image area
  ([`24d087f`](https://github.com/jupyter-naas/abi/commit/24d087f549d14f3ab3c93726418104b67df8bf7b))

- **marketplace**: Add enterprise value proposition to agent id card
  ([`e7437bc`](https://github.com/jupyter-naas/abi/commit/e7437bc2622a5a9e570bf50a78b2f23016515a85))

- **marketplace**: Add TCO column to usage tier table (maintenance + LLM)
  ([`00eff80`](https://github.com/jupyter-naas/abi/commit/00eff8085c41bf8342290b1a5d76f333615cd55a))

- **marketplace**: Community vs enterprise pricing model
  ([`4a0f048`](https://github.com/jupyter-naas/abi/commit/4a0f04887a5d031d57c92fb063b4fc49d8ee458f))

- **marketplace**: Credible enterprise pricing — $79/mo standard, $49/mo early access
  ([`8a7524f`](https://github.com/jupyter-naas/abi/commit/8a7524fa7a5bce450fb164ad9657ed00e65863c4))

- **marketplace**: Make pricing data-driven via config.yaml + API
  ([`2e05316`](https://github.com/jupyter-naas/abi/commit/2e05316e6cb792c824e273f7c4a926a69f4b339f))

- **marketplace**: Rename /apps route to /marketplace
  ([`30b1b42`](https://github.com/jupyter-naas/abi/commit/30b1b424c8c3ae707f0733562813bd31d69ec727))

- **marketplace**: Reprice to $199/mo standard, $99/mo early access
  ([`1319477`](https://github.com/jupyter-naas/abi/commit/1319477e49aaf8bf0595a4e0bd793d8ca44e3880))

- **marketplace**: Reprice to expert retainer model — $499/mo standard, $299/mo early access
  ([`de4165e`](https://github.com/jupyter-naas/abi/commit/de4165e015748e3836a4e4d78f578a4e14acb44b))

- **marketplace**: Separate maintenance fee from LLM token costs in TCO
  ([`9de7b20`](https://github.com/jupyter-naas/abi/commit/9de7b20d65c6573c867adb4308e3e2145cae1a21))

- **marketplace**: Sharp corners, pricing badges, and CTA buttons
  ([`4102056`](https://github.com/jupyter-naas/abi/commit/4102056ac8a34fc467f015af16e5fcb4c55d8b7b))

- **marketplace**: TCO estimate and model-based pricing on cards
  ([`5656441`](https://github.com/jupyter-naas/abi/commit/565644156c95f581159f2fba56bff0e007c487e9))

- **marketplace**: Unify marketplace — type filter pills, no tabs
  ([`380e206`](https://github.com/jupyter-naas/abi/commit/380e2060e8e63d124e3df4cb1632de74fb678f2d))

### Performance Improvements

- **modules**: Fast filesystem catalog scan + sidebar sub-nav restore
  ([`1c1a0d3`](https://github.com/jupyter-naas/abi/commit/1c1a0d34b3ea973586f6143ef4458b897c64989a))


## v1.45.1 (2026-05-15)


## v1.45.0 (2026-05-15)

### Bug Fixes

- Update ontology base URI in config and service
  ([`1f3aec8`](https://github.com/jupyter-naas/abi/commit/1f3aec8318a992b92d475713483f302cd6df82b6))

- **graph**: Reduce default limit, add total instance count for graph overview
  ([`9ddd7e1`](https://github.com/jupyter-naas/abi/commit/9ddd7e12805093f9f21e9a4cb3aa13f55a7cc705))

- **workspace**: Correct default and toggle for layout direction in OntologyNetworkView
  ([`e722341`](https://github.com/jupyter-naas/abi/commit/e7223412ebe6b92285f93434979763404fcb8af5))

### Features

- **graph**: Add hierarchy direction control for parent tree layout in graph page
  ([`1a2179c`](https://github.com/jupyter-naas/abi/commit/1a2179c18b1472d14f696702b2ebc19c540b8a63))

- **graph**: Add physics-based bucket layout for graph nodes
  ([`3675218`](https://github.com/jupyter-naas/abi/commit/36752180574507b0859209c526c2670d36c8b314))

- **graph**: Add search API endpoint and backend search support in graph UI
  ([`4bd35c1`](https://github.com/jupyter-naas/abi/commit/4bd35c1d63605c6be6ab4d2018beef3c264ec66f))

- **graph**: Preserve per-graph filter state and restore on graph switch
  ([`3675218`](https://github.com/jupyter-naas/abi/commit/36752180574507b0859209c526c2670d36c8b314))

- **graph**: Support graph URIs parameter and base URI configuration
  ([`bbbb9c5`](https://github.com/jupyter-naas/abi/commit/bbbb9c5057518d4e31d7244dedadf6705ca65724))


## v1.44.0 (2026-05-14)

### Bug Fixes

- **chat**: Merge greeting and hint into single line
  ([`537d799`](https://github.com/jupyter-naas/abi/commit/537d7999ecd964b278781e4eaaafafdb35ede3f5))

- **chat**: Revert greeting size, tune suggestion rows to max-w-lg
  ([`8911d2e`](https://github.com/jupyter-naas/abi/commit/8911d2e7109df467d161044fa7c36f663e8040a3))

- **suggestions**: Activate sidebar panel section on cta card click
  ([`2596b3e`](https://github.com/jupyter-naas/abi/commit/2596b3eb67b4125e484f2e0eacbdb4e98366b7c8))

- **suggestions**: Move router and setActivePanelSection into EmptyState component
  ([`ff51c0e`](https://github.com/jupyter-naas/abi/commit/ff51c0ed9b17a8644e7aaa14c7cfb15a1f0e3944))

- **suggestions**: Restore rich fields after rebase, swap disabled states, rename App to Apps
  ([`9395da1`](https://github.com/jupyter-naas/abi/commit/9395da1c14f11451e8996c3393604189633f7f9f))

- **suggestions**: Tighten card font size and padding to match sidebar scale
  ([`4974170`](https://github.com/jupyter-naas/abi/commit/497417002b09e45ad7d29f17a47fc8c94f228eca))

### Features

- **chat**: Match suggestion width to input bar, enlarge greeting heading
  ([`d14e79c`](https://github.com/jupyter-naas/abi/commit/d14e79c3a0040afbd14dda8011add4a4bc57df32))

- **chat**: Replace static subtitle with time-aware greeting using user name
  ([`81eea7a`](https://github.com/jupyter-naas/abi/commit/81eea7a66e164d221ec8d13f746afcf5843e8490))

- **chat**: Restore onboarding hint below greeting
  ([`c30d26e`](https://github.com/jupyter-naas/abi/commit/c30d26e227f4542680219ecad8c22bdcb7399165))

- **chat**: Simplify greeting to Hello name with short onboarding hint
  ([`bf631b8`](https://github.com/jupyter-naas/abi/commit/bf631b855940df4fce8bfd596b95e0b5d823b45d))

- **suggestions**: Hover prefills input bar, click sends — remove tooltip
  ([`603c6bc`](https://github.com/jupyter-naas/abi/commit/603c6bc69a7374cec1fd61971e2d82a8ff348bf2))

- **suggestions**: Navigate to knowledge graph section on card click
  ([`ba6375b`](https://github.com/jupyter-naas/abi/commit/ba6375b771b160f284270cbf0d5bdb63fee2f6af))

- **suggestions**: Switch from 2x2 grid to single-column rows
  ([`914d162`](https://github.com/jupyter-naas/abi/commit/914d162b2c567cf134c7b07373ddf55b2c1c9bbf))

- **suggestions**: Truncate overflow text, add hover tooltip, fix mobile width
  ([`a8c1bf9`](https://github.com/jupyter-naas/abi/commit/a8c1bf96c18643cada7531cb16ddcadea788a27c))


## v1.43.2 (2026-05-14)

### Bug Fixes

- Refactor chat interface tool call labels
  ([`1e27dd0`](https://github.com/jupyter-naas/abi/commit/1e27dd07edbdbc0cd470050bafce765a7d722b2a))


## v1.43.1 (2026-05-14)

### Bug Fixes

- **engine**: Declare EmailService dependency in ABIModule
  ([`199c306`](https://github.com/jupyter-naas/abi/commit/199c3063a304877f9059a4f8d79e3fe76b1efe7a))


## v1.43.0 (2026-05-14)

### Bug Fixes

- **abi-agent**: Comment out chat-with-agent suggestion instead of deleting
  ([`75c9c6e`](https://github.com/jupyter-naas/abi/commit/75c9c6eea595bbc377e214d107e21081fdd10cf4))

- **abi-agent**: Remove stale chat-with-agent suggestion
  ([`fbbb89f`](https://github.com/jupyter-naas/abi/commit/fbbb89fbb7e30aa97f6d85261f596bdf8acfb71a))

- **auth**: Redirect to actual workspace ID after login instead of slug fallback
  ([`9fe43b1`](https://github.com/jupyter-naas/abi/commit/9fe43b12bdbf4e64d4c17606896fdd2d4b513a2b))

- **auth**: Restore tenant branding and clean up login page regressions
  ([`ff3bfc5`](https://github.com/jupyter-naas/abi/commit/ff3bfc57575ed7d965bc9def3aef083becb46c66))

- **auth**: Route magic-link email through engine email service
  ([`124f23d`](https://github.com/jupyter-naas/abi/commit/124f23d2da946cc826f609afb2b596bf623522c4))

- **header**: Fix user menu and branch menu blocked by sidebar overlay
  ([`a23f751`](https://github.com/jupyter-naas/abi/commit/a23f751ba3d4ff4cdc6374f261bd7d42b0ed1d1e))

- **middleware**: Make post-login default workspace configurable
  ([`88a1362`](https://github.com/jupyter-naas/abi/commit/88a136234c110dea6a238e2b2ffb2ba36f2fd86c))

- **middleware**: Update stale fallback comment to match code
  ([`d31da10`](https://github.com/jupyter-naas/abi/commit/d31da108b59e8faa1f21cf4e10372caeb475d017))

- **nexus**: Default show_powered_by to false for self-hosted deployments
  ([`f53f769`](https://github.com/jupyter-naas/abi/commit/f53f769379f75b0a3718144e6e2fca7c3bba8e57))

- **nexus**: Remove orphaned auto_seed_demo_data block from startup
  ([`14c6a4d`](https://github.com/jupyter-naas/abi/commit/14c6a4d006dd42438a5fd8f5dbfe9e4b5c0df7ad))

- **pr-audit**: Fix three issues found in code review
  ([`8a1f477`](https://github.com/jupyter-naas/abi/commit/8a1f4772b17f4a1fe7b9fba8827a9cc66fd40739))

- **web**: Cookie SameSite, stable workspace ordering, login render
  ([`b6350ec`](https://github.com/jupyter-naas/abi/commit/b6350ec8d1cddfdcf13d358ec9a231d112ef3651))

### Chores

- **nexus**: Remove legacy demo seed script and fake data
  ([`5f06cfc`](https://github.com/jupyter-naas/abi/commit/5f06cfce4f392f2e38de09bfca95c46abe6da86a))

### Documentation

- **nexus**: Remove demo seed references and update credentials
  ([`e34bd31`](https://github.com/jupyter-naas/abi/commit/e34bd31022205eb57fcf7b45fae74eee4eb92ac0))

### Features

- **auth**: Enable password login for local development
  ([`bf182cc`](https://github.com/jupyter-naas/abi/commit/bf182cc1d2ffd0f9049e9976a960fa35346d8432))

- **ux**: Pre-fill login email from NEXUS_USER_ADMIN_EMAIL on local stack start
  ([`92d1fb9`](https://github.com/jupyter-naas/abi/commit/92d1fb90bb4240739a24d777855d67764d315a4d))

### Refactoring

- **middleware**: Replace NEXT_PUBLIC_DEFAULT_WORKSPACE with runtime cookie + server-side env var
  ([`9affadc`](https://github.com/jupyter-naas/abi/commit/9affadcc4e75e567e7a8673a9779427b246e1a50))

- **middleware**: Strip noise comments, remove dead publicRoutes var
  ([`28b0b00`](https://github.com/jupyter-naas/abi/commit/28b0b00dbc3e365ca42f38f14940440247a2df1d))


## v1.42.1 (2026-05-14)

### Bug Fixes

- **pipelines**: Add type assertions and improve label formatting in NexusPlatformPipeline
  ([`a12778a`](https://github.com/jupyter-naas/abi/commit/a12778a9320fd529604dcaceaaa5756c8d26d55d))


## v1.42.0 (2026-05-14)

### Features

- **nexus**: Support folder drag-and-drop upload with progress UI
  ([`eb7ccba`](https://github.com/jupyter-naas/abi/commit/eb7ccbadaade4844c517528874207d9ca7ac8e6c))


## v1.41.0 (2026-05-13)

### Bug Fixes

- **knowledge-graph**: Auto-select first graph and navigate to entities view on first selection
  ([`e669b24`](https://github.com/jupyter-naas/abi/commit/e669b24c7974136fb0a0d4413b583a1d506b59ab))

### Features

- **config**: Add new owners Maxime, Jeremy, and Florent with custom colors
  ([`e669b24`](https://github.com/jupyter-naas/abi/commit/e669b24c7974136fb0a0d4413b583a1d506b59ab))

- **ontology**: Auto-select and navigate to first ontology if none selected
  ([`e669b24`](https://github.com/jupyter-naas/abi/commit/e669b24c7974136fb0a0d4413b583a1d506b59ab))

### Refactoring

- **sidebar**: Remove workspace dropdown outside click handler
  ([`e669b24`](https://github.com/jupyter-naas/abi/commit/e669b24c7974136fb0a0d4413b583a1d506b59ab))


## v1.40.0 (2026-05-13)

### Features

- **nexus-web**: Drive-aware breadcrumb and portalised status popover
  ([`28963e2`](https://github.com/jupyter-naas/abi/commit/28963e2d7df7fdb562b4d608272c74cf5f1d8f65))


## v1.39.0 (2026-05-13)

### Features

- **sidebar**: Add support for selectedOntologyPath in ontology sidebar navigation
  ([`130e417`](https://github.com/jupyter-naas/abi/commit/130e4178e5e9f6ec29a3e85226112d33500625f9))

### Refactoring

- **graph**: Update default settings and add flexible bucket grid layout
  ([`3e4cf9b`](https://github.com/jupyter-naas/abi/commit/3e4cf9ba207de55ec90bc99bdd91fdbef7cf9a00))


## v1.38.0 (2026-05-13)

### Features

- **chat-interface**: Add predefined suggestion label and focus chat input on suggestion click
  ([`7f2d388`](https://github.com/jupyter-naas/abi/commit/7f2d3886511db3c3aa3934a82df8899c41ac9009))

- **chat-interface**: Add sources panel with toggle for extracted URLs
  ([`7e20efb`](https://github.com/jupyter-naas/abi/commit/7e20efba8a4eee2ea80f183eccb9590ac632d365))

- **chat-interface**: Add URL collection and preview panel with resizable preview
  ([`7e37c15`](https://github.com/jupyter-naas/abi/commit/7e37c15b68193670e315871e33250b602cb83f2c))

- **chat-interface**: Add URL embeddability and existence probes for source URLs
  ([`8d245a1`](https://github.com/jupyter-naas/abi/commit/8d245a1e9baf6e3cc397d1d8242af35e369432b3))

- **next.config**: Add '@embedpdf/snippet' to transpilePackages
  ([`299e7ac`](https://github.com/jupyter-naas/abi/commit/299e7ac60af3a9dbbf491bad4f7d8c088aa06e7b))


## v1.37.3 (2026-05-12)

### Performance Improvements

- Cut API boot time from ~13.8s to ~9.9s
  ([`b9bd744`](https://github.com/jupyter-naas/abi/commit/b9bd7443a52e516bad240e9a33286d2381c0bac9))


## v1.37.2 (2026-05-08)

### Bug Fixes

- **core/database**: Return False if table_exists query result is None
  ([`ba03a42`](https://github.com/jupyter-naas/abi/commit/ba03a42656814e6dd1b992dc80aa02d0b8deaa81))

- **nexus**: Improve vis-network graph layout by pre-spreading nodes
  ([`fcb887e`](https://github.com/jupyter-naas/abi/commit/fcb887e682cc143310e8c1646d1c8f84d82b823f))


## v1.37.1 (2026-05-08)

### Bug Fixes

- Add useLayoutEffect for autosizing chat input
  ([`79fa2f4`](https://github.com/jupyter-naas/abi/commit/79fa2f4f198625677363192d0c2cce0739681418))


## v1.37.0 (2026-05-08)


## v1.36.1 (2026-05-07)

### Bug Fixes

- Update document module
  ([`dc94322`](https://github.com/jupyter-naas/abi/commit/dc94322fc3e299fbf99a94c539e6713e760881fa))


## v1.36.0 (2026-05-06)

### Bug Fixes

- **chat**: Standardize JSON string formatting in stream_chat_response
  ([`7feafbc`](https://github.com/jupyter-naas/abi/commit/7feafbcea68d520558a17e3ff6fae2b41648ee7f))

- **provider_runtime**: Refine ABI in-process streaming with required thread_id and enhanced logging
  ([`7b5115a`](https://github.com/jupyter-naas/abi/commit/7b5115ad38aab03c8a1cafcaaf7174a2dc26c98e))

### Chores

- **chat**: Comment out search-related code and functions
  ([`4eb79dd`](https://github.com/jupyter-naas/abi/commit/4eb79dd074fdad5cd1ec82d5a9a4579b72a979ab))

### Features

- **graph**: Add node display limit slider to graph page
  ([`4d853fb`](https://github.com/jupyter-naas/abi/commit/4d853fb5a0439360dd468a646d5c7071e994a05f))


## v1.35.1 (2026-05-06)

### Bug Fixes

- **naas_abi**: Remove unused logger imports and debug logs
  ([`3a2c948`](https://github.com/jupyter-naas/abi/commit/3a2c948ae5158326f1a6ba0fd2469ebd9df1b4f2))


## v1.35.0 (2026-05-06)

### Bug Fixes

- **ontologies**: Update BFO ontology import to a more specific core version
  ([`54521f1`](https://github.com/jupyter-naas/abi/commit/54521f15efdfeff7d7f3cf4fcb75a251eb072582))

### Features

- **nexus-organization**: Rename Organization to NexusOrganization and update ontology
  ([`e371bb5`](https://github.com/jupyter-naas/abi/commit/e371bb559c748ca79ab1217a8ddf3e9ed53304ef))

- **ontology**: Filter import edges in graph edges
  ([`23336ef`](https://github.com/jupyter-naas/abi/commit/23336efb9728121eebf48de6427bcc9a6b96ac24))

- **workspace-graph**: Add per-node visibility toggle with hidden node filter
  ([`a30632f`](https://github.com/jupyter-naas/abi/commit/a30632fd5194e59a438e9c0a84cdd7fa2c2a2882))

- **workspace-graph**: Enable relations filter toggle and default on
  ([`230a5fa`](https://github.com/jupyter-naas/abi/commit/230a5fa1c7bd7de30cf539d5315164578aa9d79d))


## v1.34.1 (2026-05-05)

### Bug Fixes

- **naas-abi**: Add mpymupdf4llm
  ([`30bd827`](https://github.com/jupyter-naas/abi/commit/30bd8270aaa9ad0c251c196852725a9a4f1629c8))


## v1.34.0 (2026-05-05)

### Features

- **chat-interface**: Fix message bubble text alignment for user messages
  ([`828e2f5`](https://github.com/jupyter-naas/abi/commit/828e2f5b7bd4663bf907a72be455d3e06f3bbb86))

- **graph**: Add bucket filtering and auto-reset selection on graph identity change
  ([`e0440d3`](https://github.com/jupyter-naas/abi/commit/e0440d35660e70c0cdaab21fc8404a5009950ba5))

- **graph**: Add Individuals view with split panel and detailed properties
  ([`7a5b649`](https://github.com/jupyter-naas/abi/commit/7a5b64924295e9a72094f6c1f65463e40166c01f))

- **graph**: Add parent class nodes fetching and BFO bucket filtering
  ([`f90d263`](https://github.com/jupyter-naas/abi/commit/f90d2639b1b4c0e848c3ac0667de1d2920e90c69))

- **graph**: Add stabilizeKey trigger for physics re-layout in VisNetwork
  ([`826a695`](https://github.com/jupyter-naas/abi/commit/826a695179a116d19ea5040ffd994cf435203f70))

- **ontology**: Add BFO bucket filtering to ontology network view
  ([`f25a0c0`](https://github.com/jupyter-naas/abi/commit/f25a0c05b2a58e87451c1596051aba331d8e1369))

- **ontology**: Add recursive bucket resolution for nodes
  ([`70a3199`](https://github.com/jupyter-naas/abi/commit/70a31998bc46ee7222a2f57e453c98cfb2e820fa))

- **web/graph**: Add hover tooltip for bucket filters
  ([`5905e51`](https://github.com/jupyter-naas/abi/commit/5905e517608e9c50a6508b548179441285691aeb))

- **workspace-graph**: Simplify BFO bucket filters UI
  ([`f10c59d`](https://github.com/jupyter-naas/abi/commit/f10c59d373dee19271f7ea569dd3cbeb151b552b))


## v1.33.0 (2026-05-04)

### Bug Fixes

- **graph**: Remove unused hierarchy filter in ontology graph page
  ([`6e4cd57`](https://github.com/jupyter-naas/abi/commit/6e4cd5742f623d8818b5a7c7158a97541d77e244))

- **ontology**: Properly key OntologyNetworkView with selectedOntologyPath
  ([`0d531f4`](https://github.com/jupyter-naas/abi/commit/0d531f4066f90a71f2cd1fd17acd54f02608d1b1))


## v1.32.1 (2026-05-04)

### Bug Fixes

- IsStillProcessing to use Boolean constructor
  ([`3599d3c`](https://github.com/jupyter-naas/abi/commit/3599d3c649ecce7560a5fdffaf81a58650223a29))


## v1.32.0 (2026-05-04)

### Features

- **chat**: Add live elapsed timer during processing in chat interface and AI pane
  ([`42da16b`](https://github.com/jupyter-naas/abi/commit/42da16bff256283c70271498351f5443241f3c56))


## v1.31.0 (2026-05-01)

### Bug Fixes

- **nexus-chat-interface**: Disable web search feature until ready
  ([`10fb8fd`](https://github.com/jupyter-naas/abi/commit/10fb8fd9a22d7bade2ecad11f893c34dcd381838))

### Chores

- Comment out ensure_seed_data function in seed.py
  ([`40f17d7`](https://github.com/jupyter-naas/abi/commit/40f17d7e3f8517e66c090ab9b0b45eafba3a3b64))

### Features

- **chat-interface**: Add voice recording keyboard shortcuts and improve controls
  ([`e8d8634`](https://github.com/jupyter-naas/abi/commit/e8d86340d5b0bdc3eb83a30da0c7be6e99bf4999))

- **web**: Add keyboard shortcut Ctrl+M for new chat creation
  ([`5b2a4c4`](https://github.com/jupyter-naas/abi/commit/5b2a4c4105f09b04bb96b002175c7c2ed5150bb9))

### Refactoring

- **knowledge-graph-section**: Comment out pack label above graph list
  ([`031b1c4`](https://github.com/jupyter-naas/abi/commit/031b1c4d2dad6c85883f0176e78e97bb5158f7c5))

- **sidebar/chat-section**: Remove create agent link
  ([`5c8fff0`](https://github.com/jupyter-naas/abi/commit/5c8fff02e48302e209bbe4ba36d1f769d8abdba3))


## v1.30.2 (2026-04-30)

### Bug Fixes

- **agents**: Remove unused OpencodeAgent import in AbiAgent
  ([`1804a6b`](https://github.com/jupyter-naas/abi/commit/1804a6b31f2602fe0c1acd3209d49d97712c4403))

### Chores

- **agent**: Improve logging clarity and comment out debug logs
  ([`6a31f86`](https://github.com/jupyter-naas/abi/commit/6a31f86c65ab45a6b0ceb288d0a6392eff673506))


## v1.30.1 (2026-04-30)

### Bug Fixes

- Remove debug logging for agents and intents
  ([`8552aee`](https://github.com/jupyter-naas/abi/commit/8552aeedbc0af7edff86819070d9d6d6fa06537b))


## v1.30.0 (2026-04-30)

### Bug Fixes

- **naas_abi**: Fix agent logo URL normalization and type safety
  ([`18421b7`](https://github.com/jupyter-naas/abi/commit/18421b786084e141d472d6b3e2840679f2e22616))

- **nexus/agents**: Stop normalizing agent logo URLs
  ([`417ce56`](https://github.com/jupyter-naas/abi/commit/417ce56b24be2ffd9e724930c41cdb74e2b888c6))

### Features

- **agents**: Add module_path field and normalize agent logo URLs
  ([`98d83ce`](https://github.com/jupyter-naas/abi/commit/98d83ceec388f992e8221e7b72442371aeefbd53))

- **agents**: Update logo URL and add new light logo asset
  ([`79735cb`](https://github.com/jupyter-naas/abi/commit/79735cb606c68bd83b3e28bb75b61f3a1bea14f1))


## v1.29.0 (2026-04-29)

### Features

- **nexus/files**: Close preview on Escape, refresh on drive switch, drag-and-drop move
  ([`6b11ccf`](https://github.com/jupyter-naas/abi/commit/6b11ccf6610e4d8641906e9adca2846b0bcbdffd))


## v1.28.0 (2026-04-28)

### Features

- **nexus**: Remove Cloud and Sync Folder entries from files sidebar
  ([`a28953f`](https://github.com/jupyter-naas/abi/commit/a28953f79e692383dfe5179a56f06a495d3ff8df))


## v1.27.0 (2026-04-28)

### Features

- **nexus**: Allow downloading folders as ZIP archives
  ([`308d257`](https://github.com/jupyter-naas/abi/commit/308d257c94b271c563947fbbfb96009ed30d05eb))


## v1.26.0 (2026-04-28)

### Features

- **nexus**: Expand file previews to office docs and plain-text formats
  ([`8eecbf1`](https://github.com/jupyter-naas/abi/commit/8eecbf1dc7319b4626f79eb25978f562339b8b82))


## v1.25.0 (2026-04-28)

### Bug Fixes

- Agent logos
  ([`e199698`](https://github.com/jupyter-naas/abi/commit/e1996981452eb4ae37759053f608bc246ab4863d))

- Default graph and ontology navigation to network tab
  ([`5eda80f`](https://github.com/jupyter-naas/abi/commit/5eda80f5fee06ec0d194b019bfcaf0d5edf22b19))

- Display tool name only
  ([`cb03c23`](https://github.com/jupyter-naas/abi/commit/cb03c2364da49227754e238fc520a9f66663a8b0))

- Display tool name only
  ([`4e656fe`](https://github.com/jupyter-naas/abi/commit/4e656fea0704178ce09a8fce55f55e997c0999f5))

- Load agents from naas-abi module
  ([`be28c97`](https://github.com/jupyter-naas/abi/commit/be28c978714221138f408dabf34f901354bf25c7))

### Features

- Display logos in agent list
  ([`400613a`](https://github.com/jupyter-naas/abi/commit/400613a5b2b5d35af49e9156e2c35607a8673159))

- Pack graphs by roles
  ([`72b3ab2`](https://github.com/jupyter-naas/abi/commit/72b3ab2752345cebd5f7e9f66407aafdfdd58087))

- **AbiAgent**: Enrich routing intents and prompt context
  ([`184f9d1`](https://github.com/jupyter-naas/abi/commit/184f9d122b53dec563bbb80818226fe70f9ccc42))

- **agents-api**: Cache and persist resolved agent logos
  ([`7293a22`](https://github.com/jupyter-naas/abi/commit/7293a227206bda8d8d7c90b19d064bc87b6cafdb))

- **agents-assets**: Add public agent logos
  ([`01362a6`](https://github.com/jupyter-naas/abi/commit/01362a623641ddac27f361e57b0668878c3ff9d9))

- **agents-store**: Map model_id and normalize intent mappings
  ([`91a5c6d`](https://github.com/jupyter-naas/abi/commit/91a5c6d638b6fe6e3c048dd5f5dd0d1c4293fedd))

- **agents-web**: Add dedicated agent detail editor page
  ([`70ac3da`](https://github.com/jupyter-naas/abi/commit/70ac3dae2ab110cf80ea26d8651a292f67d5ff8d))

- **nexus-chat**: Show live activity line for tools and handoffs
  ([`a5cf9d4`](https://github.com/jupyter-naas/abi/commit/a5cf9d4075dbdab3f6dff161106d2c03dee8ecca))

### Performance Improvements

- **AbiAgent**: Load subagents in parallel via ThreadPoolExecutor
  ([`4230350`](https://github.com/jupyter-naas/abi/commit/423035099eef697f682df8e2d1ccc2a975d9e963))

- **agents-adapter**: Resolve agent class registry in parallel via ThreadPoolExecutor
  ([`9bea0f5`](https://github.com/jupyter-naas/abi/commit/9bea0f5db4af875332fb9f6d3fd6e47f675038ca))

### Refactoring

- Abi agents and models
  ([`4d63040`](https://github.com/jupyter-naas/abi/commit/4d630407f5fc1454bbb9970ea1abd32634421a06))

- Abi agents and models
  ([`afc18ae`](https://github.com/jupyter-naas/abi/commit/afc18ae29b805202fa0027f4812c1a0b349a9bd3))

- View endpoint to hexa
  ([`3d26bdb`](https://github.com/jupyter-naas/abi/commit/3d26bdbed8f46921fb2bbf8bc4cb00753cbb54e2))


## v1.24.1 (2026-04-27)

### Bug Fixes

- **nexus**: Remove duplicate socket field in WebSocketContextType
  ([`477898f`](https://github.com/jupyter-naas/abi/commit/477898fbc8494e4f64c52e2c35f9ee0a8c8893d9))


## v1.24.0 (2026-04-23)

### Bug Fixes

- Resolve ruff import sorting violations in ontology and graph services
  ([`d233cce`](https://github.com/jupyter-naas/abi/commit/d233ccecae7cedbb1af54a9aac4eb85de511f89e))

### Features

- **nexus**: Migrate graph endpoint to hexagonal architecture
  ([`a790d12`](https://github.com/jupyter-naas/abi/commit/a790d1200340f7b78107bc1a3ea2c796b21e7bf6))

- **nexus**: Migrate ontology endpoint to hexagonal architecture
  ([`88f8868`](https://github.com/jupyter-naas/abi/commit/88f88684f750fd4f8401385bfdc4f0c2c20f992b))


## v1.23.0 (2026-04-23)

### Bug Fixes

- **auth**: Persist refresh token and add silent session renewal
  ([`b2d5216`](https://github.com/jupyter-naas/abi/commit/b2d5216068ed728f92e73c5ee395b8bd56b5cef5))

- **chat**: Auto-create conversation on first file upload/ingest
  ([`b9cac75`](https://github.com/jupyter-naas/abi/commit/b9cac757bed7b0cfa36a838615e2b2fb4bc88140))

- **chat**: Strip timezone from datetime before INSERT into TIMESTAMP WITHOUT TIME ZONE
  ([`b5bf8ca`](https://github.com/jupyter-naas/abi/commit/b5bf8ca4999b34c2c840c2835ad6477dab6b0651))

- **ci**: Resolve mypy and bandit failures in check-core
  ([`89712a2`](https://github.com/jupyter-naas/abi/commit/89712a26e633bdb68e10b728fbbb6157a1409ef7))

- **ci**: Resolve ruff linting errors
  ([`eb4b926`](https://github.com/jupyter-naas/abi/commit/eb4b92662d5f2765d93a3cd6f646a0332e69a744))

- **test**: Update _FakeMatch stubs to flat SearchResult shape
  ([`a3461b8`](https://github.com/jupyter-naas/abi/commit/a3461b805e7eebb9169fe2ab7561f00b2bcb5327))

### Features

- **cache**: Multi-tier hot/cold cache with explicit tier targeting
  ([`3d1cf07`](https://github.com/jupyter-naas/abi/commit/3d1cf07f244eb44fe904107633c3ba8cae34191d))

- **cache**: Register CacheService in engine with configurable fs/redis/object_storage backends
  ([`f353ffc`](https://github.com/jupyter-naas/abi/commit/f353ffc7c09a91aef02ec9f4b2c5c5e1fef881a9))

- **chat**: Add drag-and-drop file support on the chat bar
  ([`cf70021`](https://github.com/jupyter-naas/abi/commit/cf70021f3d6e05e671e24385165c694264ab2564))

- **chat**: Add granular ingestion progress, fix worker race condition, and file browser UX
  ([`38b0629`](https://github.com/jupyter-naas/abi/commit/38b06295b75615854a4c649e4724b0cc88c71865))

- **chat**: Add My Drive file ingestion with RAG support
  ([`0d73b77`](https://github.com/jupyter-naas/abi/commit/0d73b77519948181632ecbae49576afc18717c60))

- **chat**: Add XLSX ingestion support via openpyxl
  ([`040720e`](https://github.com/jupyter-naas/abi/commit/040720e2700f25b87edfef458f38742d4034fa06))

- **chat**: Surface RAG source attribution as document pills
  ([`8255595`](https://github.com/jupyter-naas/abi/commit/8255595543a2a2a32692ac512a114e2571a6abb4))

### Performance Improvements

- **agents**: Cache agent class registry process-wide
  ([`b2d5216`](https://github.com/jupyter-naas/abi/commit/b2d5216068ed728f92e73c5ee395b8bd56b5cef5))

- **agents**: Pre-populate agent class registry at API startup
  ([`6a9a395`](https://github.com/jupyter-naas/abi/commit/6a9a39531b2532d59dd6bec96dddbe472e4f1437))


## v1.22.5 (2026-04-23)


## v1.22.4 (2026-04-22)


## v1.22.3 (2026-04-22)


## v1.22.2 (2026-04-22)


## v1.22.1 (2026-04-22)

### Bug Fixes

- Create method to get api key and assert not None
  ([`839f52c`](https://github.com/jupyter-naas/abi/commit/839f52c6139cb21d6f3a4afdeb5d33821a84b6de))

- Improv error handling messages for transcribe
  ([`6bea732`](https://github.com/jupyter-naas/abi/commit/6bea732ff53284986b51c517693d5917aa7736ed))


## v1.22.0 (2026-04-21)

### Bug Fixes

- Preserve voice in chat
  ([`9b0bc7f`](https://github.com/jupyter-naas/abi/commit/9b0bc7fb1794a5c227f39523c13109e629878858))


## v1.21.1 (2026-04-21)

### Bug Fixes

- **ci**: Resolve all PR check failures
  ([`5ba33bb`](https://github.com/jupyter-naas/abi/commit/5ba33bbf83483126546daef8815be32f119a45a3))


## v1.21.0 (2026-04-16)


## v1.20.0 (2026-04-16)

### Features

- **nexus**: Enforce workspace feature access by role
  ([`af14f8f`](https://github.com/jupyter-naas/abi/commit/af14f8fe754dc478bbb9ee8b987ecf2fcd0a0697))


## v1.19.4 (2026-04-16)

### Bug Fixes

- Add a CTA to signin after magic link to avoid mail bots authenticating
  ([`ca51e6d`](https://github.com/jupyter-naas/abi/commit/ca51e6ddd7b19ac726ed9ba911421311aa9b916e))


## v1.19.3 (2026-04-16)

### Bug Fixes

- Keep up to 5 magic links active at the same time
  ([`712cc0e`](https://github.com/jupyter-naas/abi/commit/712cc0e464894602b776265e45b6da82f9ca4679))


## v1.19.2 (2026-04-15)

### Bug Fixes

- Trigger build
  ([`e7e9fc3`](https://github.com/jupyter-naas/abi/commit/e7e9fc33ac3e645bb1969d8fd8323b16aac9c7c9))


## v1.19.1 (2026-04-15)

### Bug Fixes

- Working on file upload and fixing build
  ([`541fe08`](https://github.com/jupyter-naas/abi/commit/541fe086637d0f12b3384f14f3b4b9f3e4f1686a))


## v1.19.0 (2026-04-15)

### Bug Fixes

- CodingAgent test
  ([`030f1f9`](https://github.com/jupyter-naas/abi/commit/030f1f9128928ca6dbaf1eb74533d96a669d3326))

### Features

- Working on adding opencode agent
  ([`3f515d4`](https://github.com/jupyter-naas/abi/commit/3f515d48275f55c8ce8844942c4cdc4912698446))


## v1.18.0 (2026-04-15)

### Features

- Make the email customizable
  ([`9860f84`](https://github.com/jupyter-naas/abi/commit/9860f84186f8b411b2869f89d6197408a9d5352b))

- Working on magic link system
  ([`1d036ef`](https://github.com/jupyter-naas/abi/commit/1d036efbdbb05ddaf3baf7be9ef23a7373b20159))

### Refactoring

- Ontologies classes folder renamed (ontopy)
  ([`0050ee8`](https://github.com/jupyter-naas/abi/commit/0050ee878b837bd75fdce8ad5d6c929992852bfe))


## v1.17.1 (2026-04-14)

### Bug Fixes

- Bump versions
  ([`9096426`](https://github.com/jupyter-naas/abi/commit/90964266834d48b55770bccd536f26536bde9aec))

- **nexus**: Files loading race condition
  ([`86b82ee`](https://github.com/jupyter-naas/abi/commit/86b82ee10959b356dd0f812353ea5481066f41f0))


## v1.17.0 (2026-04-07)

### Bug Fixes

- Add logo to agent + rm cache
  ([`26d5f28`](https://github.com/jupyter-naas/abi/commit/26d5f28b1ef317409f946bf76c9a7664113ef23a))

- All ontologies not displayed in ontology section
  ([`2bccf8e`](https://github.com/jupyter-naas/abi/commit/2bccf8e728ebe249da33ab9e7c72c4f60c8004f1))

- Comment query
  ([`5554de4`](https://github.com/jupyter-naas/abi/commit/5554de43c1ede1160899cba5df1e9500eedb190d))

- Display class and object prop labels
  ([`7266403`](https://github.com/jupyter-naas/abi/commit/7266403989bc5eee0c8e27861f9ed529fd4913c6))

- Display ontology hower and active bar
  ([`c0d2953`](https://github.com/jupyter-naas/abi/commit/c0d2953a5cbd1bb171ea627f47409a3a34c30fb6))

- Load ontologies
  ([`8f17414`](https://github.com/jupyter-naas/abi/commit/8f1741414030f130f3f15888386a35f12d065305))

- Ontology display overview
  ([`6fb4cae`](https://github.com/jupyter-naas/abi/commit/6fb4caeb77ef6150a6d958980f1883e3482744d2))

- Ontology graph loading errors
  ([`a9c9e3a`](https://github.com/jupyter-naas/abi/commit/a9c9e3a69640e8d6ad9ad5b3fead1e60ccee5a9e))

- Ontology imports error
  ([`c0747c4`](https://github.com/jupyter-naas/abi/commit/c0747c41727ff31627a6c51daa5dff014f8ebf2d))

- Remove obj prop role
  ([`2442820`](https://github.com/jupyter-naas/abi/commit/2442820379848180756c0da12ecd2c5ae28322f5))

- Rm ontology triples in templatable sparql query tool
  ([`379e097`](https://github.com/jupyter-naas/abi/commit/379e09717933a2b6d587ffbddd1b9950b92d4cfa))

- Ruff errors
  ([`cfd07e1`](https://github.com/jupyter-naas/abi/commit/cfd07e12d5c1b3cbd51685456eb8088c7fa13701))

- Select classes or object properties
  ([`359aa06`](https://github.com/jupyter-naas/abi/commit/359aa06f2111e42a494aec6748ead50036078dc6))

### Features

- Add agent role to kg + ontology
  ([`17c2fad`](https://github.com/jupyter-naas/abi/commit/17c2fadc1ba7ee79d600d38058729c9ee968d511))

- Display logo url
  ([`9f58112`](https://github.com/jupyter-naas/abi/commit/9f58112045e46471ca9c79a2277cbe47d914967c))


## v1.16.3 (2026-04-07)

### Bug Fixes

- Add static method in agents + update pipeline
  ([`5a8aafc`](https://github.com/jupyter-naas/abi/commit/5a8aafcb84d51182e283ea251cb2aba98de0c0de))


## v1.16.2 (2026-04-03)

### Bug Fixes

- Remove unused import in NexusPlatformPipeline.py
  ([`f829279`](https://github.com/jupyter-naas/abi/commit/f829279bfe4e0ea7a91bd01692332b95c1d7e91d))


## v1.16.1 (2026-04-03)

### Bug Fixes

- Remove graph saving logic from NexusPlatformPipeline
  ([`193768e`](https://github.com/jupyter-naas/abi/commit/193768ebe2d999cc836df051f96aa90e8dc87f74))


## v1.16.0 (2026-04-02)

### Bug Fixes

- Nexus pipeline
  ([`85aedc5`](https://github.com/jupyter-naas/abi/commit/85aedc5eb8ca6bb1e6d88da4d9c78b36788a4065))


## v1.15.0 (2026-04-02)

### Bug Fixes

- Add agent tools and intents to ontologies
  ([`46a9410`](https://github.com/jupyter-naas/abi/commit/46a9410ac20e4b4f0c6edc45bb5f0bc9d620d5ce))

- Add description to view and graph + improve graph clear and delete
  ([`25cabc6`](https://github.com/jupyter-naas/abi/commit/25cabc6589f37c0e3e89c10353933e3465f4ef1b))

- Add features and roles to ontology + generate py file
  ([`e932509`](https://github.com/jupyter-naas/abi/commit/e9325090f1b44635f924030e97968c62dc72620f))

- Agent tools & intents in pipeline
  ([`863f200`](https://github.com/jupyter-naas/abi/commit/863f200c2606e1fe794ed3d4c91c670c872c82d0))

- Auto seed demo data False
  ([`ef690ed`](https://github.com/jupyter-naas/abi/commit/ef690ed7a0152911a43745f69438df32b000b89d))

- Comment init view
  ([`4f9724a`](https://github.com/jupyter-naas/abi/commit/4f9724a49e3d4d4964ddf54455df623caa129b3d))

- Create views
  ([`e1b6f4b`](https://github.com/jupyter-naas/abi/commit/e1b6f4b4072ef2c68b70b0d571ae61836aafeb49))

- Error make check
  ([`028b516`](https://github.com/jupyter-naas/abi/commit/028b516808c30931db03afbfdbe6dd0b48a6fb11))

- Exclude turtle files from sandbox folders
  ([`b62ee3d`](https://github.com/jupyter-naas/abi/commit/b62ee3d6eb35eef25eb9b73ebfc2171fa59e07f5))

- Force update nexus graph
  ([`2b64dfa`](https://github.com/jupyter-naas/abi/commit/2b64dfa4f7ee132a635198db1240d438ff59dbae))

- Graph & view order + font
  ([`a8b2af9`](https://github.com/jupyter-naas/abi/commit/a8b2af9dcf53d8f09c6317a8670d108b3be42783))

- Hide actions clear / delete for nexus and schema graph
  ([`1c8ed61`](https://github.com/jupyter-naas/abi/commit/1c8ed61fd4310873facbfc8923f1204bcc3baf9c))

- Kg graph builder agent
  ([`38b3687`](https://github.com/jupyter-naas/abi/commit/38b3687ba274a6321fc57b3ac1a03088803d88c5))

- List graphs in nexus
  ([`e474464`](https://github.com/jupyter-naas/abi/commit/e47446488c2ffe38d23ae4e9891bea18a1ec7ef0))

- List ontologies
  ([`2d29b93`](https://github.com/jupyter-naas/abi/commit/2d29b937296ac46159bf356525db807b0b725e6e))

- Onto2py infite loop on nexus
  ([`886577d`](https://github.com/jupyter-naas/abi/commit/886577dd29700f4a350c40b1e59bab97f4a4aef6))

- Overview + loading time
  ([`b6024c3`](https://github.com/jupyter-naas/abi/commit/b6024c372c4a280adfddf64b021b941f3e6629f3))

- Remove blank nodes
  ([`1cd035a`](https://github.com/jupyter-naas/abi/commit/1cd035a3803cf573365ddf492ef5ce650f041dfd))

- Remove view
  ([`1e05ac3`](https://github.com/jupyter-naas/abi/commit/1e05ac36339be7cac02413adf312a5219e3f4201))

- Renaming endpoint view
  ([`21d4b54`](https://github.com/jupyter-naas/abi/commit/21d4b5464b671e320113c72ccec9c5d7870190b6))

- Tipo
  ([`a49ab9b`](https://github.com/jupyter-naas/abi/commit/a49ab9bd244f687b2b16417c35ea09485775807c))

- Update datasource ontology
  ([`abc4a06`](https://github.com/jupyter-naas/abi/commit/abc4a06047eb189fffc49d44e60b05a6392f33d0))

### Features

- Add agent data properties
  ([`41d8bd5`](https://github.com/jupyter-naas/abi/commit/41d8bd52fd80ae5f729628004185a14511de54b2))

- Add intents and tools to class init
  ([`1b90239`](https://github.com/jupyter-naas/abi/commit/1b9023923b49a8a2bc451480e0cc7d34617327c6))

- Add user as creator
  ([`0351d3d`](https://github.com/jupyter-naas/abi/commit/0351d3df0fc76b20e133e742c81f76d55f1aab23))

- Bind namespace
  ([`03c810c`](https://github.com/jupyter-naas/abi/commit/03c810cf35f4e6e20123dac09418dd18e38dfaea))

- Create views api route
  ([`3100292`](https://github.com/jupyter-naas/abi/commit/3100292cfc6631cfcb84a828cded9ae05147410c))

- Init nexus pipeline & remove legacy
  ([`b968172`](https://github.com/jupyter-naas/abi/commit/b968172bbd5da59e5bf6969ecff392a478c72721))

- Init nexus platform ontologies + refactor structure + rm legacy
  ([`76d571e`](https://github.com/jupyter-naas/abi/commit/76d571eb6c5d4ff3c267b42f078c2a1fd929797d))

- Init nexus with pipeline and create onto2py files
  ([`04cc5a0`](https://github.com/jupyter-naas/abi/commit/04cc5a0140c7952188231b5e45bc2e6db8004031))

- Init views in pipeline nexus
  ([`e060371`](https://github.com/jupyter-naas/abi/commit/e0603716c54632735bb23d6ecbbc9f1118bf0617))

- Load pipeline nexus platform in init
  ([`bec53e0`](https://github.com/jupyter-naas/abi/commit/bec53e04aaf2a6d1a8636ed7a59f960720ba6389))

- Use pipeline in init
  ([`713fe27`](https://github.com/jupyter-naas/abi/commit/713fe2796122ecbb2c413cff184926a619a6c6d8))

### Refactoring

- Graph and view nexus api endpoint & pages
  ([`bc104ac`](https://github.com/jupyter-naas/abi/commit/bc104accec4bd3a517270d461ca0d47b623c4282))

- Nexus platform pipeline
  ([`2d9be72`](https://github.com/jupyter-naas/abi/commit/2d9be72a952c6fb194b9e3f8e525110f4b85d0be))

- Remove individual pipeline
  ([`468b46f`](https://github.com/jupyter-naas/abi/commit/468b46f75684298d7b3ea55f253a7385091b6de2))


## v1.14.0 (2026-04-02)

### Chores

- Update .gitignore, enhance security checks in Makefile, and refine Python version setup in CI
  workflow
  ([`fbb7073`](https://github.com/jupyter-naas/abi/commit/fbb7073adf2ec04d71b013422122ae2321d96346))

### Features

- **auth**: Add avatar removal endpoint and update avatar handling
  ([`506fa32`](https://github.com/jupyter-naas/abi/commit/506fa3208e540ea3bb22a877a0b5ed6f9a5f8200))

- **auth**: Refactor avatar handling to use object storage and add avatar retrieval endpoint
  ([`0ab8842`](https://github.com/jupyter-naas/abi/commit/0ab884234f7a9deadcd37d7ef99085953a4ad624))

### Refactoring

- **auth**: Clean up import statements and enhance error handling in avatar retrieval
  ([`d414e84`](https://github.com/jupyter-naas/abi/commit/d414e84b11c45e3af9c94e5f98b3aab14066526b))

- **auth**: Streamline import statements in FastAPI primary adapter
  ([`f0ebacb`](https://github.com/jupyter-naas/abi/commit/f0ebacb6427b8d035147751b2bdd250804431a20))


## v1.13.0 (2026-03-30)

### Bug Fixes

- Make check
  ([`04f1524`](https://github.com/jupyter-naas/abi/commit/04f1524a0286e004ad9d37db01441d240dbae3d5))

### Features

- Rework remaining endpoints
  ([`988f8a2`](https://github.com/jupyter-naas/abi/commit/988f8a239c1616101fa20d50d86779ba7090ef37))

- Update initialization of the naas-abi module
  ([`b53dff1`](https://github.com/jupyter-naas/abi/commit/b53dff10302ed169354ffc28f67fbab199609aaa))


## v1.12.1 (2026-03-19)

### Bug Fixes

- AppCard null pointer
  ([`a964d71`](https://github.com/jupyter-naas/abi/commit/a964d7134e3adf8ead4a9b02e0360afd4ca546d9))

- Check core
  ([`3362916`](https://github.com/jupyter-naas/abi/commit/336291624113803242f5a059d950f6cdae2771d2))


## v1.12.0 (2026-03-17)

### Bug Fixes

- Apps and files section nexus ui
  ([`1d1072f`](https://github.com/jupyter-naas/abi/commit/1d1072f05f56e27914b2784bfc78381b17038695))

### Features

- Add viewers to files
  ([`79e9068`](https://github.com/jupyter-naas/abi/commit/79e906835240e64170aca034a8a0bbeeb82a4bdc))


## v1.11.0 (2026-03-05)

### Bug Fixes

- Dialog box chat
  ([`b8d5f64`](https://github.com/jupyter-naas/abi/commit/b8d5f644474f263ee79071fe6c30c902aadaedaf))

- Display class name in nexus
  ([`32d8611`](https://github.com/jupyter-naas/abi/commit/32d8611cf0ed12692f8480965dbdbb44f64c1af9))

- Display export above corner tab
  ([`d6052bd`](https://github.com/jupyter-naas/abi/commit/d6052bd409748fac4370b2bc0aaa45f70d01872c))

- Import with example not working
  ([`5c24ec9`](https://github.com/jupyter-naas/abi/commit/5c24ec921b7f015fde9b5c0dba8d2134d80cd67f))

- Improve display of module path
  ([`698c103`](https://github.com/jupyter-naas/abi/commit/698c10317fd8cb3c8a939fd3801ca0b20648bb60))

- Improve href display in chat interface
  ([`56b9c1b`](https://github.com/jupyter-naas/abi/commit/56b9c1b68d62f45e8d8cabe6d79f48fe074b30da))

- Overview data not display + improving create class & object prop
  ([`7d48660`](https://github.com/jupyter-naas/abi/commit/7d486605a65fc47aef5def98ab331b0df8f19a92))

- Rename agents
  ([`73090b9`](https://github.com/jupyter-naas/abi/commit/73090b93c5b1cbb38967fd79af49877f36714a77))

- Tenant display in all sections
  ([`83df650`](https://github.com/jupyter-naas/abi/commit/83df650aacdc3f0dc3ebc47ce159885d989d4f76))

- Type error adapater pg
  ([`e56185a`](https://github.com/jupyter-naas/abi/commit/e56185acc67d119ce407938d391ca093191d4cca))

### Features

- Add system prompt and intents to agent
  ([`039894b`](https://github.com/jupyter-naas/abi/commit/039894b4f495380f9513da6f47a6bf5cbc0e9829))

### Refactoring

- Redirect to agent settings ws on click
  ([`18010f0`](https://github.com/jupyter-naas/abi/commit/18010f05b5f065093be8f70fd4136ead4bdad7c4))

- Update abi with new method
  ([`22a5e00`](https://github.com/jupyter-naas/abi/commit/22a5e001d66d7c5003faaa760d81eb095d73bf23))


## v1.10.0 (2026-03-05)

### Features

- Working on centralizing COES
  ([`5de2a36`](https://github.com/jupyter-naas/abi/commit/5de2a369f0b5908c2fb92f731708da8dc2cfe8bf))

- Working on centralizing CORS usage
  ([`08caa0d`](https://github.com/jupyter-naas/abi/commit/08caa0d2896f03a0c88e25d38ed0f2a076ec73ef))


## v1.9.7 (2026-03-04)

### Bug Fixes

- Make favicon & title persistant
  ([`6602223`](https://github.com/jupyter-naas/abi/commit/66022239cc255ce4bc525d31bd3f9e230dc8d2b2))


## v1.9.6 (2026-03-03)


## v1.9.5 (2026-03-03)

### Bug Fixes

- Exclude agent with no name
  ([`641d7bd`](https://github.com/jupyter-naas/abi/commit/641d7bd7e9ff0acf21a716ff05830fa82d62307b))


## v1.9.4 (2026-03-03)

### Bug Fixes

- Condition to exclude agent.name None
  ([`e889924`](https://github.com/jupyter-naas/abi/commit/e889924299a26ec40a912ff47e8d7b9b9893213d))

- Display logo url of agent in chat interface
  ([`d7a74d9`](https://github.com/jupyter-naas/abi/commit/d7a74d9eaf36e799522bc389d7c9881bd481efdd))

- File lint
  ([`53fe441`](https://github.com/jupyter-naas/abi/commit/53fe4419cf9087ac09375a421d93f80db0dd5c55))

- Get password from secret or add it
  ([`540c7fc`](https://github.com/jupyter-naas/abi/commit/540c7fc39f8ab4fa3a6635915fbfa3257dad0e54))

- Remove icon settings
  ([`a8a76fe`](https://github.com/jupyter-naas/abi/commit/a8a76fe990edd1c4030ea63d6f58ac75fa87e2b1))

### Refactoring

- Display first 2 rows of agent description
  ([`549622c`](https://github.com/jupyter-naas/abi/commit/549622cd94fda66a8b9a91e31995460222d46bf2))


## v1.9.3 (2026-03-02)

### Bug Fixes

- Type 'null' is not assignable to type 'string | number | boolean'.
  ([`83e1a10`](https://github.com/jupyter-naas/abi/commit/83e1a10cfe64bd2de72d0abf80331f0f3b3cfc48))


## v1.9.2 (2026-03-02)


## v1.9.1 (2026-03-02)

### Bug Fixes

- Error build nexus web
  ([`2f9bff2`](https://github.com/jupyter-naas/abi/commit/2f9bff2962a0510e3e3f05fdd63dc6c2cc319e40))


## v1.9.0 (2026-03-02)


## v1.8.2 (2026-03-02)

### Bug Fixes

- Add abi agents to nexus
  ([`dee9936`](https://github.com/jupyter-naas/abi/commit/dee99363e27f5f36935dd23ffb9167dd1f6a25e1))

- Add classname
  ([`0423f88`](https://github.com/jupyter-naas/abi/commit/0423f8809b4bdf3bd60e235e050ac331e19b17f6))

- Code cleaning
  ([`2d2783f`](https://github.com/jupyter-naas/abi/commit/2d2783f8ffd9464985f88489ab3deb771e0f70d8))

- Init hexa archi agents
  ([`ad5a997`](https://github.com/jupyter-naas/abi/commit/ad5a997bc51bd9ed8b2b5092521aa6ddf0a6c92d))

- Mypy errors
  ([`1f53767`](https://github.com/jupyter-naas/abi/commit/1f53767e45700dc6dd9c4c256d79c4589de84614))

- Ollama exception thrown
  ([`9cbb53a`](https://github.com/jupyter-naas/abi/commit/9cbb53a5ea42badc20fbd44cdbaadcc7196daace))

- Remove ollama error from front
  ([`b7b19a9`](https://github.com/jupyter-naas/abi/commit/b7b19a92ae1b42512a2a50b3287b1aadd2e54c9e))

- Rm seeding default agents
  ([`d00665a`](https://github.com/jupyter-naas/abi/commit/d00665af79d4b52a1fa510d2a7fdddbf6aff4368))

- Save agents to db
  ([`2185ae7`](https://github.com/jupyter-naas/abi/commit/2185ae73ebd9ce8ae52bab19fc4511f1d5ca3efa))


## v1.8.1 (2026-02-19)

### Bug Fixes

- Does not make abi load every agent
  ([`ec600b1`](https://github.com/jupyter-naas/abi/commit/ec600b1c85bb3e2b29c3959291dd8eaa1a20109f))


## v1.8.0 (2026-02-19)

### Bug Fixes

- Do not update already existing users
  ([`8754e4b`](https://github.com/jupyter-naas/abi/commit/8754e4b32324ecbaec35d7a0cd30bab13235c101))

- Make checks
  ([`b789da0`](https://github.com/jupyter-naas/abi/commit/b789da0cf1153e81f812fd94aa08abad00f33bf5))

### Features

- **nexus**: Make tenant/org branding and provisioning fully config-driven
  ([`9ce64e5`](https://github.com/jupyter-naas/abi/commit/9ce64e59dc208af2cca659f71f99954b5d1626a8))


## v1.7.14 (2026-02-19)


## v1.7.13 (2026-02-18)

### Bug Fixes

- Nexus web build and service portal links for local dev
  ([`a41432e`](https://github.com/jupyter-naas/abi/commit/a41432e81cfa57a4d2b3af481ba61d5c8fa9297a))


## v1.7.12 (2026-02-18)

### Bug Fixes

- Working on multi env management
  ([`482e67c`](https://github.com/jupyter-naas/abi/commit/482e67c01a4446bbac7fbf9d29948d91851707f4))


## v1.7.11 (2026-02-17)


## v1.7.10 (2026-02-17)

### Bug Fixes

- **nexus**: File manager api url
  ([`09b3fde`](https://github.com/jupyter-naas/abi/commit/09b3fdecae31770a8620284c052b953c1810a7d4))


## v1.7.9 (2026-02-17)


## v1.7.8 (2026-02-17)


## v1.7.7 (2026-02-17)


## v1.7.6 (2026-02-17)


## v1.7.5 (2026-02-17)

### Bug Fixes

- Add missing data in naas_abi release
  ([`4aa9316`](https://github.com/jupyter-naas/abi/commit/4aa9316facc963b4ef4f1653f41b594ea7ae5479))


## v1.7.4 (2026-02-17)


## v1.7.3 (2026-02-17)

### Bug Fixes

- Install nexus-api deps from naas_abi pyproject directly
  ([`a0a5734`](https://github.com/jupyter-naas/abi/commit/a0a57344e2d34adae689b52695b1f586c09b0ab3))


## v1.7.2 (2026-02-17)

### Bug Fixes

- Build nexus for arm64
  ([`859a31b`](https://github.com/jupyter-naas/abi/commit/859a31b68d121bbf5a1370d8daa1661db47831a3))


## v1.7.1 (2026-02-16)


## v1.7.0 (2026-02-16)

### Features

- Trigger release
  ([`cf5dfe9`](https://github.com/jupyter-naas/abi/commit/cf5dfe9691af94ff1d791de0bd0d6a53cb877a32))


## v1.6.1 (2026-02-16)

### Bug Fixes

- Make check-core
  ([`5fcd0cd`](https://github.com/jupyter-naas/abi/commit/5fcd0cd53fb3f02ab12e6f9e65613afc65a7ffbc))


## v1.6.0 (2026-02-16)

### Features

- Working on nexus container release to ghcr
  ([`7f6f441`](https://github.com/jupyter-naas/abi/commit/7f6f441f07c409337e4082ea721a7b71080b49a8))


## v1.5.2 (2026-02-16)

### Bug Fixes

- Remaning issues
  ([`e9480ea`](https://github.com/jupyter-naas/abi/commit/e9480ea53bb33b2358e73dc9fead3915738bc2b8))


## v1.5.1 (2026-02-16)

### Bug Fixes

- **deps**: Move greenlet to nexus-api package
  ([`0a381ae`](https://github.com/jupyter-naas/abi/commit/0a381ae7f92ad326afe18cae21aeceb544c1a597))

- **infra**: Rollback unstable weekend runtime wiring
  ([`aac4a33`](https://github.com/jupyter-naas/abi/commit/aac4a33f2309ebff4a5889f72e45d13192955dd4))


## v1.5.0 (2026-02-13)

### Bug Fixes

- Improve favicon display across browsers
  ([`a26d1aa`](https://github.com/jupyter-naas/abi/commit/a26d1aa674494496045e145604c88535472865dd))

- **infra**: Resolve CORS/500 errors and optimize Docker startup
  ([`661f2cd`](https://github.com/jupyter-naas/abi/commit/661f2cde9390eb34c914e856644b1355d6b4907f))

### Features

- Rename to ABI NEXUS in browser tab
  ([`a8725a6`](https://github.com/jupyter-naas/abi/commit/a8725a6dc1f08879face965fcbe7c7a6487d1b71))


## v1.4.1 (2026-02-13)

### Bug Fixes

- AI Pane SupervisorAgent duplicate streaming and defaults
  ([`f571323`](https://github.com/jupyter-naas/abi/commit/f5713236933003a4e8ace09e58cca4542b355504))


## v1.4.0 (2026-02-12)

### Bug Fixes

- Add header to chat page for settings access
  ([`0cc3604`](https://github.com/jupyter-naas/abi/commit/0cc360414716726366e87f57da18a7e77b334179))

- Working on new project setup
  ([`cd2a5cc`](https://github.com/jupyter-naas/abi/commit/cd2a5ccb156fe540759561e6eeb91abdeb1d4924))

### Features

- Working on wiring nexus to abi
  ([`db01f8b`](https://github.com/jupyter-naas/abi/commit/db01f8b624870b47d1be9a331546ad5313a4204a))


## v1.3.0 (2026-02-11)

### Features

- Migrate assets from root to nexus app
  ([`acea3c8`](https://github.com/jupyter-naas/abi/commit/acea3c88affcbeaf636b953ed04cdfb8e450117d))


## v1.2.0 (2026-02-11)

### Features

- Integrate nexus app into abi monorepo
  ([`f3699f0`](https://github.com/jupyter-naas/abi/commit/f3699f0b84fddd12b0f69d202779ab48ebf16e82))


## v1.1.1 (2026-02-10)

### Bug Fixes

- Get module instances from current module
  ([`a5f4bc3`](https://github.com/jupyter-naas/abi/commit/a5f4bc3376c8f926c4e4959aee7b7dbb3012ba14))


## v1.1.0 (2026-02-09)

### Features

- Working on addint BusService, KeyValueService and reworking Dagster orchestration
  ([`bc448a6`](https://github.com/jupyter-naas/abi/commit/bc448a6a22c9f1788bb204e0671e6efb0c1bb774))


## v1.0.15 (2026-02-02)

### Bug Fixes

- How ABI Agent loads templatable sparql query
  ([`fa80a8c`](https://github.com/jupyter-naas/abi/commit/fa80a8c83f19e485b6d01abbb0573f58e214f517))


## v1.0.14 (2026-01-26)

### Bug Fixes

- CICD checks
  ([`1cc9a0d`](https://github.com/jupyter-naas/abi/commit/1cc9a0d8aa9e5b89c06269f11b8437d3a60d2c23))


## v1.0.13 (2026-01-08)

### Bug Fixes

- Tipo license
  ([`f639213`](https://github.com/jupyter-naas/abi/commit/f639213b6c680d211c9618737842f01b51a65f8d))

- Tipo license
  ([`0269100`](https://github.com/jupyter-naas/abi/commit/0269100ca7d2d338d1f68be0717be6e981cc8eac))


## v1.0.12 (2026-01-08)

### Bug Fixes

- Add project urls in pyproject.toml
  ([`c155efa`](https://github.com/jupyter-naas/abi/commit/c155efa2a794b44312eb90ae19ab1c0da402d3ef))

### Documentation

- Add README.md to naas-abi
  ([`18a5283`](https://github.com/jupyter-naas/abi/commit/18a52833309839e6b0fa90f130cbfb18c174f9d3))


## v1.0.11 (2026-01-08)

### Bug Fixes

- Exclude agents from name
  ([`524944e`](https://github.com/jupyter-naas/abi/commit/524944ead7ebb3dfb6db70ac5c1978a5f6c648ad))

### Refactoring

- Add applications modules as soft
  ([`afe93a4`](https://github.com/jupyter-naas/abi/commit/afe93a42fb1a603f48f331ff74181f45c2941d07))

- Add support and github module to abi init as soft
  ([`1f283db`](https://github.com/jupyter-naas/abi/commit/1f283db8ed540a7681a64d98c28c33c9920ad6ff))


## v1.0.10 (2026-01-03)

### Bug Fixes

- Add agents from dependency modules
  ([`ecfb4f3`](https://github.com/jupyter-naas/abi/commit/ecfb4f34a79e66bba18728c589a3108dd859bc5d))


## v1.0.9 (2026-01-02)

### Bug Fixes

- Enable templatables sparql query
  ([`173eaca`](https://github.com/jupyter-naas/abi/commit/173eaca02526b3fe0f9fff92bd27681bf9efa8fa))

- Errors mypy naas-abi
  ([`a269c0a`](https://github.com/jupyter-naas/abi/commit/a269c0a72430cb029df96cb61daaaa017cfadc1a))

- Move export graph workflow to naas module
  ([`8537e0b`](https://github.com/jupyter-naas/abi/commit/8537e0b75ed9a606c31f15473946e844f1c076e5))

- Mypy
  ([`1dda079`](https://github.com/jupyter-naas/abi/commit/1dda0799adae95f8eabda29e152054b48e4b570f))

- Pyproject.toml
  ([`c8b9c43`](https://github.com/jupyter-naas/abi/commit/c8b9c437949040ae8b07224023346fd3e2e10bac))

- Remove terminal agent not used in naas-abi but core
  ([`1f69255`](https://github.com/jupyter-naas/abi/commit/1f692557d8e07fc5073cc6256a23aac4e10eebba))

- Templatable sparql query
  ([`bc73926`](https://github.com/jupyter-naas/abi/commit/bc73926a2dca407da84ce674446d02e3e4285ba7))

### Refactoring

- Move workflows ontology yaml to naas module
  ([`b4e8e9f`](https://github.com/jupyter-naas/abi/commit/b4e8e9fd738a338c462c9df2525e043cfdf5095d))


## v1.0.8 (2025-12-30)


## v1.0.7 (2025-12-19)

### Bug Fixes

- Inject naas_abi_core.modules.templatablesparqlquery by default
  ([`b6dc785`](https://github.com/jupyter-naas/abi/commit/b6dc78519e71afb46dd2ffc401539fab19fb865f))


## v1.0.6 (2025-12-08)


## v1.0.6-dev.1 (2025-12-08)


## v1.0.3-dev.2 (2025-12-04)

### Bug Fixes

- Use dependencies and not configuration from module
  ([`71e4f10`](https://github.com/jupyter-naas/abi/commit/71e4f102c4a7a5f16ba4d344a5ca878efea8ffe0))


## v1.0.3-dev.1 (2025-12-02)

### Bug Fixes

- Github and support module
  ([`8f113ea`](https://github.com/jupyter-naas/abi/commit/8f113ea071126a4ebd44e2aa22b26f55aa22bee3))
## v1.0.5 (2025-12-02)

### Bug Fixes

- Working on dependencies
  ([`cfb492f`](https://github.com/jupyter-naas/abi/commit/cfb492f5f1604d405ff0221d505e90101614d59e))


## v1.0.4 (2025-12-02)


## v1.0.3 (2025-12-02)

### Bug Fixes

- Update release commit parser option
  ([`6eabfd8`](https://github.com/jupyter-naas/abi/commit/6eabfd8f61681240a1974affd377b983bd7885a9))


## v1.0.2-dev.1 (2025-12-01)
## v1.0.2 (2025-12-01)

### Bug Fixes

- Working on fixing mypy check for core and naas-abi-marketplace linkedin
  ([`fc11437`](https://github.com/jupyter-naas/abi/commit/fc11437fa5b655805327783016318416d17a0f1b))


## v1.0.1 (2025-12-01)


## v1.0.0 (2025-12-01)

### Bug Fixes

- Configure release on main
  ([`fb32b93`](https://github.com/jupyter-naas/abi/commit/fb32b93ef0e3ce1b8bb291fda902a7a03c0f0646))
## v1.0.0-dev.12 (2025-12-01)


## v1.0.0-dev.11 (2025-12-01)


## v1.0.0-dev.10 (2025-11-30)

### Bug Fixes

- Trigger release
  ([`681608b`](https://github.com/jupyter-naas/abi/commit/681608bc3c4732a800c3987521b8fb2637e4ad39))


## v1.0.0-dev.9 (2025-11-30)


## v1.0.0-dev.8 (2025-11-30)


## v1.0.0-dev.7 (2025-11-30)

### Bug Fixes

- Trigger release
  ([`276711d`](https://github.com/jupyter-naas/abi/commit/276711dfe108f150067ac15876dcc191791fc3bc))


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
