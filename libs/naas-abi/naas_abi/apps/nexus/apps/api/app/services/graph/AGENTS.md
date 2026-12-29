# Knowledge graphs - AGENTS.md

## Purpose

Nexus's graph domain: the explorer, the query compiler, views and the workspace's
graph pages. **Nexus does not decide who may read or write a graph.** The kernel's
triple store authorizes every call for the signed-in user, by the workspace IAM
placed each graph in and the statements that share it
([`libs/naas-abi-core/.../services/triple_store/AGENTS.md`](../../../../../../../../../naas-abi-core/naas_abi_core/services/triple_store/AGENTS.md),
[`libs/naas-abi-core/.../services/iam/AGENTS.md`](../../../../../../../../../naas-abi-core/naas_abi_core/services/iam/AGENTS.md)).
What stays in Nexus is the workspace's *view* of the graphs and the editable
document that says what a workspace shares.

## Files

| File | Role |
|---|---|
| `access.py` | `GraphAccessScope`: the graphs *this workspace* offers a caller, already narrowed to what the kernel lets them read (`readable`) and write (`writable`); `workspace_graph_operation` guards every service entry point and maps the kernel's refusals to `GraphAccessError` |
| `adapters/secondary/workspace_policy.py` | `build_scope` / `load_workspace_scope`: the view of one workspace for one user (`graph_config`: what its offer says, else its saved assignments); `catalog_graphs`; `catalog_inventory` (platform administrators) |
| `adapters/secondary/graph_iam.py` | What Nexus asks IAM beyond the kernel's own checks: `allowed` (filter graphs by an action, as the user), `may_create`, `owned_by`, `owners`, `within` (the graphs a `read_all` may reach) |
| `adapters/secondary/graph_placements.py` | `placement_source`: graphs that still carry a `graphWorkspaceId` triple in Nexus's application graph are placed in that workspace at startup |
| `adapters/secondary/scoped_store.py` | Narrows every graph data query to the workspace's SPARQL dataset (its view), on top of the kernel's own checks |
| `paths.py` | `find_paths`: the paths between two individuals, by a bounded search (#2027, below) |
| `timeline.py` | `temporal_inventory`: the dates a graph carries, by kind; `timeline`: individuals placed in time (#2028, below) |
| `service.py`, `explorer.py`, `query/` | The use cases; routes in `adapters/primary/` declare the kernel action they perform (`declares("triple_store:...")`) |

## Decision: a workspace's graphs are IAM placements, and what it shares is an Allow statement

Two authorities (Nexus rewriting queries, the kernel authorizing calls) would
disagree, and the data is reachable without Nexus. So Nexus keeps no graph access
rule of its own.

- **Owned graphs are placements.** The kernel's create rule places a graph created
  through a route in the workspace the call names. At startup `graph_placements`
  places the graphs that still carry a legacy `graphWorkspaceId` triple (the first
  workspace when several are recorded, with a warning). The workspace's roles then
  reach exactly its graphs: viewers list and read, members insert, remove and
  create, admins clear and drop (the levels of the `triple_store` catalog). New
  graphs write no ownership triple.
- **Sharing is the receiving workspace's offer.** What a workspace is given of other
  graphs is the Graphs part of its "<W> access" (`iam/given_graphs.py`, ADR
  `20261125_offer_gives_outside_resources`): Allows on absolute names (`GivenGraphs`,
  `GivenGraphsWrite`, `GivenGraphsAll` for `read_all`), which IAM gives the workspace's
  people while they belong to it, each within their level (a Viewer reads, a Member
  writes), and Denies within `${scope}` for what it closes (`OfferGraphsDeny`: creating
  graphs, its own graphs it excludes). `ClearGraph` and `DropGraph` are never given:
  lifecycle stays with the workspace that owns the graph. Nexus's application graph and
  the schema graph are never given for writing.
- **Settings › Graphs writes the offer.** The editor (`kind=graphs`, routes in
  `services/workspaces/adapters/primary/resource_access.py`) reads the offer and writes
  it as the caller (`FeatureAccessService.set_graphs`), so IAM's held check applies: an
  administrator gives only a graph they hold (to read, or to write). The catalog still
  offers only graphs they may drop or that the workspace holds; turning `read_all` on is
  for platform administrators (`ManageSystem`). A workspace whose access policy is no
  allow-list yet is refused (409); its view goes by `workspace_resource_policies`.
  `graphs_offer_v1` moved the saved assignments and deleted the per-person
  `workspace.<ws>.graphs.read|write` policies of before.
- **What remains in Nexus** is `GraphAccessScope`. A user who belongs to several
  workspaces holds the rights of all their graphs; each workspace's pages still
  list, query and cache only its own.

## Consequences

- **Nothing follows memberships.** A person given a graph through W holds it while they
  belong to W's groups; leaving ends it at the next decision. An organization's admin,
  in none of W's groups, is not given W's graphs (nor held by its Denies).
- `read_all` names patterns, so a graph created later in the organization is read too
  (`write_all`, with it, writes them the same way, the schema graph excepted);
  only those placed in the workspace's own organization (its own for a workspace in
  none), plus the schema graph: never another organization's, nor another personal
  workspace's, nor a platform graph (named in `read` to be given).
- Nexus's own graphs (`graph/nexus`, `graph/nexus-identity`, any `graph/nexus-<name>`:
  `graph_policy_config.is_nexus_system_graph`) are in no workspace's catalog, view or
  assignment, even named.
- The platform's graphs (`graph/platform`, `graph/platform/organization/<id>` and
  `graph/platform/workspace/<id>`:
  `graph_policy_config.is_platform_graph`, #2235, ADR `20261223_platform_graphs`) are
  rebuilt by the identity graph sync and read only: IAM seals their writes, for the platform
  admin too. They are in no workspace's catalog or offer. A workspace's view adds the one about it
  for who may `UpdateWorkspace` there and whom IAM lets read it (`build_scope`,
  `administers`): its admins and its organization's, never its members. They define the terms they use, so the
  Explorer reads those definitions beside the schema graph's (`explorer._defining_graphs`):
  an organization's admin does not read the schema graph. No individual in them stands alone
  (`identity_graph/platform_graphs_test.py`), and IAM's permissions, hundreds per graph, come last
  in lists and are left out of the network until someone expands a role, a service or a feature
  (`explorer.network`).
- The graph about a person (`graph/platform/user/<id>`, #2236, ADR `20261227_user_graphs`) is
  in every workspace's view, for that person (`graph_iam.own_graphs`), and in no other list: IAM
  seals its reads to them, so a platform administrator is refused it on every route. It says
  where they belong, what IAM allows them there, on everything or on some things only, from which
  policies and groups, and what they can use of what each workspace offers (#2347).
- **Account › My graphs reads the Explorer over the caller's own graphs** (#2347).
  `/me/explorer/...` are the same routes (`_explorer_routes`), for anyone signed in: the scope is
  `person_scope`, the graphs of `graph_iam.own_graphs` read only. A new graph about a person joins
  the view by being added to that list. `POST /me/explorer/opening` (`opening.py`) is what the
  page opens on: the person and two steps around them, 50 cards at most, one card per IRI
  whatever the graphs, none apart. A view as someone is refused them (`READS_BY_POST`).
- Dropping or clearing a graph shared for writing is the owning workspace's alone.
- Strings that reach SPARQL are escaped (`query/sparql_safe.py`): Nexus reads every
  graph as itself when it consults its application graph.
- **Uploads are data.** `/analyze` and `/import` read at most `GRAPH_UPLOAD_MAX_BYTES`
  (413 past it) and parse with `naas_abi_core.utils.rdf_upload`: a child process
  with no network and a time limit, off the event loop. JSON-LD may only use
  embedded contexts. Errors are fixed messages; details stay in the log.
- **Caches follow the graphs a scope reads.** A cache key digests the generations
  of the graphs its scope reads (`_scope_cache_key`); a write advances its graph's
  generation (`_invalidate_graph_cache`), so only scopes reading that graph miss.
  The cache directory is pruned by age and count (`_prune_cache_dir`).
- **Platform Settings reads the Explorer over every graph.** `/admin/explorer/{catalog,
  overview,instances,network}` are for platform administrators alone (`require_superadmin`):
  the scope is `platform_scope`, the whole catalog read only (`PLATFORM_SCOPE`, never a
  workspace id), and the kernel still decides each call as the caller. The workspace
  routes keep their own scope. Both overviews name each graph's owner workspace (its IAM
  placement) and carry `can_write` and the catalog's `updated_at` (`dcterms:modified`,
  else `created`), the properties of the web's graphs database.
- **Organization settings reads the Explorer over its own graph** (#2235).
  `/organizations/{id}/explorer/...` are the same routes (`_explorer_routes`), guarded by
  `ListOrganizationCatalog` on the organization; the scope is `organization_scope`, its one
  graph read only, empty while IAM does not give it to the caller. `platform_scope` lists
  `graph/platform` and not the graphs below it, which it contains.
- **Snapshots of the triple store** (#1738, ADR `20261202_triple_store_snapshots`).
  `/admin/snapshots` (`graph__primary_adapter__snapshots.py`, mounted on this router,
  `require_superadmin`): `GET` lists them with the latest runs, `POST` starts the
  snapshot job, `POST /{id}/restore` (`{graph}` or `{all: true}`, `confirm` = the id)
  starts the restore job. Runs start through `snapshots.SnapshotJobs` (adapter
  `adapters/secondary/snapshot_jobs_admin.py`, the jobs admin) and answer 202 with
  the run id; checked first: 404 unknown snapshot or graph, 409 unfinished, 400
  confirm, 501 a store without named graphs, 503 no snapshot service or job host.
  Tests: `graph_snapshots_test.py`.
- **The graph read model** (#1737, ADR `20261202_graph_read_model`, package
  `services/graph_read_model/`). `GraphService(read_model=...)` tells it of every
  successful write (`_projected`: never raises) and reads the list (`list_graphs`), the
  overview's and catalog's counts (`_graph_snapshots`: never counted while the page waits,
  `computed_at` in the answer) and the term search (`search_terms`) from it. Without a
  read model (tests, `read_model=None`) every read is the triple store's, as before. Its
  source is `adapters/secondary/read_model_source.py` (as `api`). Routes
  (`graph__primary_adapter__read_model.py`, mounted on this router): `GET /terms/search`
  (the pickers), `GET /admin/read-model`, `POST /admin/read-model/rebuild`. Tests:
  `graph_read_model_test.py` (real IAM and store), `graph_read_model_routes_test.py`.
- **The catalog is kept in the process** (#1849). Nexus's catalog (the
  `KnowledgeGraph` rows of `graph/nexus`: label, role) is read as `api` for no user,
  so it is the same for every caller; `_CATALOG` keeps it per catalog store, as a
  tuple of frozen rows. `list_graphs` applies the caller's view to it on every call
  (the graphs it reads, `can_write`, the graphs its offer gives that the catalog does
  not list). Every change of the generations drops it: a write to any graph
  (`_invalidate_graph_cache`, including create, rename, role change and delete), a
  workspace's refresh (`clear_cache`), a full wipe (`clear_graph_service_caches`), in
  this process or heard from another on the `graph.*` channels. Concurrent misses
  share one read; a read overlapping a drop is not kept.
  **Staleness bound:** a change made through Nexus is seen at once in this process
  and within one NATS publish in the others; a change no invalidation reaches (the
  engine's `NexusPlatformPipeline` writing `graph/nexus`, a broadcast lost while the
  bus restarts) after at most `CATALOG_TTL_SECONDS` (30 s). Who may see a graph is
  never cached here: the view comes from IAM per request.
- **Paths are a bounded search** (#2027, ADR `20261216_graph_exploration_workspace`, decision 7).
  `POST /explorer/paths`, and the same under `/admin` and `/organizations/{id}`, run
  `paths.find_paths` over the scope's graphs: a breadth-first search from both ends, whose every query carries a `LIMIT` and whose
  whole is bounded by a time and a link budget. An end is always read, even when it is a hub; no path goes through a class, as `network`
  draws none.
  The answer names what cut it (`limits`: `paths`, `neighbors`, `links`, `timeout`; `hubs`);
  a store that hangs past the time given answers 503. Keep its `VALUES (?g ?node)` pairs: with
  graphs and individuals in two `VALUES`, Oxigraph scans the whole graph. Tests:
  `paths_test.py`, and `graph_authorization_test.py` (no path through a graph the workspace
  does not read).
- **Dates are read per graph and per way** (#2028, same ADR, decision 5). The snapshot's `temporal`
  (`temporal_inventory`) names the ways a graph's dates are reached; `POST /explorer/timeline` (same
  three scopes) reads pages through them. `date_kind` tells a start, an end, an event and a
  `recorded` date apart; `recorded` never places anything (`TimelineSearch.recorded` gives it apart, for the undated; the web asks for the regions' dates alone first, `own_dates=False`), and `place` says `in`, `maybe` or `out`,
  or nothing without a date: never read a missing date as active or inactive. Keep one flat `UNION`
  branch per graph and way, its graph and properties written out: with `GRAPH ?g`, a nested `UNION`
  or a join around it, Oxigraph's time is quadratic. Keep the queries short too: the scoped store
  parses each one with RDFLib first (about 10 ms a branch, `MAX_WAYS` at most). Tests: `timeline_test.py`, and
  `graph_authorization_test.py` (no date from a graph the workspace does not read).

## Tests

```bash
uv run pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/graph --import-mode=importlib --no-cov -q
```

`graph_authorization_test.py` proves who may read and write which graph on a real
kernel (real IAM and triple store); `access_test.py` the workspace's view;
`graph_routes_authorization_test.py` the routes; `graph_offer_test.py` what a
workspace's offer gives (grouped workspaces, levels, Settings › Graphs).
