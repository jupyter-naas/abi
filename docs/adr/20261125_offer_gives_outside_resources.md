# A workspace's offer gives what lies outside it

- **Status:** Accepted
- **Date:** 2026-11-25
- **Amends:** `20261120_access_levels_and_groups.md`, decision 10 (Platform Files) and the shared-graph note of decision 4.

## Context

"<W> access" is W's offer and its ceiling. Its sections name what lies **in** W: its modules' agents, apps, workflows and pipelines, its features, and its search sources (`${scope}/...`). A level grants a type; the offer, held by "<W> workspace" at W as W's **bound**, says which items of that type.

A workspace also uses what lies **outside** it, and no section can say so:

| What | Where it lives | How W's people reach it today |
|---|---|---|
| Platform Files | `abi:nexus:platform_file/*`, `naas_abi/platform-drive` | A platform group per workspace, "Platform Files · <W> (<id>)", holding a platform policy; Nexus keeps its members equal to W's people. |
| System Files | every key of the object storage | Only the platform admin. |
| Organization Files | `<O>/nexus:file/organization/*` | Only people with a role at the organization; W cannot give it. |
| Another workspace's or the platform's graphs | `abi:triple_store:graph/<iri>` | Two policies per workspace (`workspace.<ws>.graphs.read|write`) attached to each person, without scope; Nexus keeps the holders in step (`graph_grants`). A policy past 100 patterns fails (two workspaces of a deployment). |
| Map layers, feeds and basemaps of the platform | `nexus:layout|feed_layer|basemap/<id>` | `maps_grants.workspace_ids`, filtered by Nexus. |

Each is a second mechanism beside the offer, edited on its own page, kept in step by Nexus, and drifting when IAM is changed around Nexus. Administrators expect to read and change what a workspace may use in one place: its offer.

The reason they are not in the offer is the bound rule (#1585). What a membership group holds at its own container bounds that container and grants nothing, and IAM refuses an unscoped attachment to a group a workspace owns. Decision 10 rejected a core exception (option b) and chose a group per workspace.

## Decision

1. **"Given" sections.** "<W> access" may hold Allow statements whose resources are named **outside** W: absolute names, not `${scope}/`. IAM reads them as **grants** to the people of W, held while they belong to W. Its `${scope}/` statements stay W's bound, as today.
   - Sids: `GivenPlatformFiles`, `GivenSystemFiles`, `GivenOrgFiles`, `GivenGraphs`, `GivenMaps`. Past `MAX_PATTERNS`, a section is written in parts (`GivenGraphs2`...), as the offer's sections are.
   - The people of W are the members of its membership groups, "<W> workspace" and "<W> admins". Leaving W ends the grant at once. Nothing is kept in step by Nexus.
2. **Grant only what you hold.** Writing a given section is held-checked like any grant: the writer must hold each action on each resource. As a result:
   - only the platform admin gives Platform Files and System Files;
   - an org admin gives their organization's files, and the graphs they hold;
   - a workspace admin may take a given section away (narrowing), never add one.
3. **The level still decides what is done.** A given statement's action counts for a person only when their level in W grants that action's level: a Viewer reads, a Member writes, a Workspace admin administers. "Read and write" Platform Files therefore lets a Viewer of W read them, not write them.
4. **One editor.** The policy page's Configuration of "<W> access" shows the given sections beside the offer's:
   - **Files**: My Files and Workspace Files (on by default); Organization Files, Platform Files (Off / Read / Read and write); System Files (Off / Read).
   - **Graphs**: read and write, by graph.
   - **Maps**: by layer, feed and basemap.

   General › Platform Files, the graph assignments and Maps' "which workspaces" become this editor, or read from it.

   *Amended 2026-11-26:* the editor is the workspace's settings pages, one part each. Access › Features and Access › Modules choose what the workspace offers (features; the agents, apps, workflows and pipelines of each module, whole or item by item); the pages under Features then show what is offered, and Files, Search, Graphs, Maps, Ontologies and Models (its models and default) edit their own part. The policy page of "<W> access" no longer has a Configuration tab: it shows the document (Advanced, Builder, Code), so each part has one editor. Features and Modules are policy wrappers: a Policy dropdown picks another policy the workspace owns, and the same switches write its sections (what it grants its holders, within the offer).
5. **Migration** (`offer_gives_v1`), run once and reported:
   - Each "Platform Files · <W>" group becomes `GivenPlatformFiles` in "<W> access", in the same mode. The groups and the two platform policies are deleted.
   - Each `workspace.<ws>.graphs.read|write` becomes `GivenGraphs` statements. The per-person attachments and the policies go. The two workspaces past 100 patterns get their grants for the first time: they are reported as widenings.
   - `maps_grants` and the maps' `hidden_*` become `GivenMaps`. Hidden items stay a display choice of the workspace.
   - `workspace_drive_flags_legacy.system_drive_enabled` is reported, not converted, as decision 10 did.

## Decided with the product owner (2026-11-25)

- **Writing a graph W is given:** Members of W write it, as they write W's own; Viewers read it.
- **The level caps what is given** (decision 3), confirmed.
- **My Files** is always on for Members and Workspace admins. A workspace may turn it off for its **Viewers** only (`GivenMyFiles` names who keeps it).

## Maps (decided on implementation, 2026-11-26)

- **What is given.** The Maps items a workspace uses without owning them: the deployment's feeds (`layout`) and
  basemaps (seeds, copied into each workspace that uses them) and the ones another workspace shares with it. A
  feed's layers follow their feed; built-in feeds and graph layers are not in it.
- **Sections.** `GivenMaps` (feeds: `ListLayouts`, `GetLayout`) and `GivenBasemaps` (`ListBasemaps`, `GetBasemap`),
  Allows on absolute names: `abi:nexus:<kind>/*` (every deployment item, the ones added later too),
  `abi:nexus:<kind>/<id>`, or `<V>/nexus:<kind>/<id>` for V's item. And `OfferMapsDeny`, `OfferBasemapsDeny`, Denies
  of W's bound on `${scope}/nexus:<kind>/<id>`: a deployment item W does not use though every one is given (a row
  of `maps_grants` narrowing it away). List and read only: W administers its own copies through its roles.
- **Who gives.** Settings › Maps › Access stays item by item, and writes the offer of each workspace a change
  touches, as the caller: the platform admin gives a deployment item; V's item is given by whoever holds it in V
  and may change W's offer; a workspace admin closes a deployment item in W and never reopens it.
- **Hidden** (`maps_settings.hidden_*`) stays the workspace's display choice: not in the offer.
- **New workspaces** are given every deployment feed and basemap (what no `maps_grants` row meant).
- **Migration** `maps_offer_v1` (not part of `offer_gives_v1`): every deployment item, those narrowed away closed,
  and the shared items by name. `maps_grants` stays for the workspaces whose access policy is no allow-list yet;
  a change one of them would need is refused (409) until it is converted.
- **Every item or those named (2026-12-09, #1935).** Settings › Maps › Access says, per kind, whether a workspace is
  given every deployment item (`abi:nexus:<kind>/*`, the ones added later too) or names the ones it uses
  (`GET|PUT /api/maps/permissions/mode?workspace_id=`, body `{kind, every}`; `given_maps.with_mode`). Switching to
  named gives by name each seed the workspace uses now and drops `*`: a narrowing, a workspace admin's; its closures
  stay (lifting one is the platform admin's). Switching back gives `*` and closes each seed not named: giving every
  item, the platform admin's (IAM's held check). What the workspace uses is unchanged either way; a feed the
  deployment adds later reaches only the workspaces given every one. **Not migrated**: every workspace keeps `*`
  until someone names its items, and new workspaces are still given every item.
- **None at first, on request (2026-12-25, #1936).** An organization whose admins choose the features of its
  new workspaces (Organization settings › Workspaces), or a configuration that does (`new_workspace_features`, of an
  organization or of `feature_flags`), starts them with those features and no deployment item: the platform admin
  gives each the ones it uses, as above. The admins' choice comes first and the configuration is never copied into
  it. When nobody chose, a new workspace is still given every item.

## Datasets (decided on implementation, 2026-11-27)

- **What is used.** The dataset namespaces the deployment shares (`shared_dataset_namespaces`): platform-wide,
  owned by no workspace (`abi:nexus:dataset/<namespace>`). A workspace uses every one unless its offer closes it,
  and an organization's "<O> access" closes one for all its workspaces. No migration: an offer without the section
  closes nothing, so nothing changes on deploy.
- **Section.** `OfferDatasetsDeny` (parts past `MAX_PATTERNS`), a Deny of `ListDatasets`, `GetDataset`,
  `PreviewDataset` and `QueryDataset` on `${scope}/nexus:dataset/<namespace>`. A container's policy names only
  `${scope}` (`check_owned_document`), while IAM decides datasets on their platform names: the Deny records the
  choice and **Nexus applies it** (`datasets/access.py` reads the offer of the workspace and of its organization,
  any spelling), on every path: listing, description, preview, and a query sent to the namespace or whose SQL reads it.
- **Who closes.** Settings › Datasets (`GET|PUT /api/workspaces/{id}/offer/datasets`; the organization's at
  `/api/organizations/{id}/offer/datasets`) writes the section as the caller. A workspace admin closes a namespace;
  reopening lifts a Deny of the bound, which only the platform admin does (IAM), as for the Maps items a workspace
  closes. What "<O> access" closes is read-only on a workspace's page (422 if asked).
- **Whole or dataset by dataset (2026-11-27).** As a module its items, a namespace is offered whole or one dataset
  at a time: the same Deny names `${scope}/nexus:dataset/<namespace>/<name>` for a single dataset (the name IAM
  gives a dataset), and Nexus hides it the same way (listing, description, preview, a query whose SQL reads it).
  Closing a namespace covers its datasets and keeps their own closures (taking one out lifts a Deny); reopening it,
  the platform admin's, offers it whole. A dataset of a closed namespace is not reopened alone (422).
- **Known limit.** IAM refuses a change to a Deny a policy already carries to whoever that policy restricts
  (`_require_keeps_own_denies`), even one that only adds a name, because the closures share one statement. A
  workspace admin who holds "<W> access" closes a first namespace or dataset, not a second; the platform admin
  closes any. One statement per closure, with a stable sid, would lift this.

### Given, not open by default (2026-12-09, #1935)

The rules above opened every namespace to every workspace at Nexus's level (a viewer grant on `dataset/*`) and
let an offer only close; the kernel then decided each read as the user. A namespace a module wrote for one
workspace showed in every workspace whose people the kernel let read it. Now:

- **What workspace W uses** (`datasets/access.py`, on every path): its **own** namespaces (`datasets/owners.py`:
  placed in W by the kernel, as the first table created from W places a new namespace, or declared W's by a
  template of `dataset_namespaces`, e.g. `people__ws_{workspace}_*`; a person's own, `{user}`, for that
  person alone), always, whatever the offer closes; the namespaces the deployment **shares**; and those W's offer
  **gives**; less what W or its organization closes. Nothing else: a namespace no one placed, declared, shared or
  gave is used nowhere. A namespace placed in another workspace is never W's, even to a member of both.
- **Catalog version 27.** The default `dataset/*` viewer grant goes. `PLATFORM_ACCESS` keeps `dataset/-` (the
  workspace's own: its feature, the caller's membership and level), on which the routes' guards and the own
  namespaces are decided. `shared_repo_grants` gives the shared namespaces' Nexus names with their kernel names.
- **Section `GivenDatasets`** (parts past `MAX_PATTERNS`): an Allow of the four read actions on absolute names,
  `abi:nexus:dataset/<ns>` and `.../<ns>/*` for a namespace given whole, `.../<ns>/<name>` for one dataset; and its
  kernel half **`GivenDatasetData`**, the dataset service's reads on `abi:dataset:namespace/<ns>` and
  `abi:dataset:dataset/<ns>/*` (or `/<name>`): IAM gives both to W's people while they belong to W, within their
  level (core "Given statements"), so the kernel lets them read what Nexus shows. Only who holds a namespace
  gives it (the platform admin); a workspace admin takes it back.
- **Settings › Datasets** on a workspace's own page (`"gives": true` in the answer): each row says why W uses a
  namespace (`source`: `own`, `shared`, `given`; `person`, `workspace` for another's own), whether it is given whole
  (`given`), and what the caller may do: give (`givable`), take back or close (`editable`). Using a namespace gives
  it (or reopens a shared one); stopping takes a given one back, or closes a shared one or one dataset of a
  namespace used whole. An own namespace is no row to change (422). An organization's page, and another policy of
  the workspace, still close only: a given statement in "<O> access" would give the organization's people, not a
  workspace's.
- **What a namespace is (labels and descriptions).** The same setting that declares whose a module's
  namespaces are says what they hold: each entry of `dataset_namespaces` is a namespace (`crm`), a pattern
  (`market_*`) or an owner template (`people__ws_{workspace}_*`), with an optional `label` and `description`
  (`datasets/namespaces.py`; an exact name before a pattern or a template). Nexus shows them on the Datasets pages
  (the list answers `namespaces: [{namespace, label, description}]` for the namespaces the workspace uses, and
  no other) and in Settings › Datasets. It is the deployment's declaration, kept by Nexus, so it holds whatever
  store the dataset service runs on: nothing is written to the store, and the kernel's `DatasetPort` is
  unchanged. A module documents the entries for its namespaces; a deployment copies them into its config.
- **Readable names by slug.** A template may name a workspace by its slug, `{workspace_slug}` (Nexus never changes a
  slug), spelled as a namespace holds it: lower case, any other character than a letter or a digit as `_`
  (`acme-eu` gives `people_acme_eu`). Two slugs spelled alike name no namespace: neither workspace owns it, and it
  is logged. `{workspace}` (the id) still works.
- **What a module writes of its namespaces.** A module that chooses its namespaces as it writes them records them
  in a table of its own; the deployment names it (`dataset_namespace_registries: [{namespace, table}]`). Nexus
  reads its columns `namespace`, `label` and `description` (any other ignored) through the dataset service as
  itself (`api`), not as the caller, at most every 30 seconds per process; a registry it cannot read says
  nothing until the next read, and the config still says its part. Each of label and description comes from the
  first that says it: an exact entry of the config, then a registry's row, then a pattern or a template. Reading
  a registry opens nothing: its own namespace, and every namespace it names, are still seen only where they are
  own, shared or given.
- **Where a deployment says it.** `shared_dataset_namespaces`, `dataset_namespaces` and
  `dataset_namespace_registries` are keys of the `naas_abi` module's `nexus_config` in `config.yaml`; when the yaml
  leaves one out, the environment still sets it (`SHARED_DATASET_NAMESPACES`, and the others as JSON).
- **Writes.** A table created in a new namespace runs in W's container, so the kernel places the namespace in W:
  its own. A name W's offer or its organization's closes is not created (403).
- **Migration `given_data_v1`** (`iam/given_data_offer.py`), once, so that nothing anyone sees changes: each
  workspace's offer gives the namespaces of the catalog at that time that **every member** of the workspace
  listed at the kernel (as themselves), less the shared ones, the owned ones and those closed whole in W or above.
  What only some members reached (by a policy of their own) is not given to the whole workspace: the report names
  it (`partial`). Then (`given_data_v1_tidy`, once every workspace is done, so a retried first pass still sees
  them) the closures that say nothing go: a namespace's but a shared one's, a dataset's whose namespace is
  neither given nor shared. Recorded in `iam_migrations` once nothing failed or waits; nothing is written while
  the catalog cannot be listed.

## Open question

- **The core change** is one rule in the evaluation of a membership group's own bound (absolute names become grants to its members, capped by their level, decision 3), and one in the held check. It needs the core security tests: a given statement never reaches a non-member, never outlives the membership, never exceeds the person's level, and never beyond the writer's holdings.

## Consequences

- One place says what a workspace may use, in it or outside it. IAM's `explain` names "<W> access" for both.
- The Platform Files groups, the per-person graph attachments and their sync code go. A membership change made in IAM, around Nexus, is followed at once.
- The 100-pattern failures of graph grants go: sections are written in parts.
- The bound rule gains an exception, which decision 10 avoided. It is narrow: Allow statements only, on absolute names, in a membership group's own container policy, capped by the level.
- Organization Files can be given to a workspace, which is not possible today.
