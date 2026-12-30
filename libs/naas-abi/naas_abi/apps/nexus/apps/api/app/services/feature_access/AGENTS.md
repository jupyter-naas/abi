# Feature access (Workspace settings > General › Features) - AGENTS.md

## Purpose

What a workspace offers, set from General › Features (**Everyone** or **Nobody**) and from the
offer routes (agents, apps, workflows, pipelines). It decides nothing itself: each choice is a
section of the workspace's access policy, "<W> access" (`services/iam/workspace_offer.py`),
written as the caller, and IAM decides every call.

## Files

| File | Role |
|---|---|
| `port.py` | `FeatureChange`, `CHOICES`, `FeaturePolicyStore` (the "Feature · X" policies an older version wrote, for the marks on Access › Policies) |
| `service.py` | `FeatureAccessService.read / save / read_offer / save_offer / save_search_sources / set_files / set_ontologies / save_ontologies / set_graphs / read_datasets / set_datasets / read_vectors / set_vectors / managed_among`; the pure checks `offered`, `holds`, `names_feature`, `check_changes`, `check_offer_changes`; the offer's rows `file_rows`, `ontology_rows`, `dataset_rows`, `vector_rows` |
| `adapters/secondary/postgres.py` | `SqlFeaturePolicyStore`, table `workspace_feature_policies` (migration `0074_workspace_feature_policies.sql`): read only now |
| `adapters/primary/feature_access__primary_adapter__FastAPI.py` | `GET` / `PUT /api/workspaces/{workspace_id}/feature-access`, `GET` / `PUT /api/workspaces/{workspace_id}/offer`, `PUT .../offer/search-sources`, `PUT .../offer/files`, `PUT .../offer/ontologies`, `GET` / `PUT .../offer/datasets`, `GET` / `PUT .../offer/vectors` (and the organization's) |
| `runtime.py` | The service on the engine's IAM (`iam_admin`'s `EngineIamGateway`), `AUTHZ.container_of`, `CONTAINER_DEFAULTS.record_of`, the audit log, the ontology catalog (`workspaces/.../resource_access.offer_ontology_catalog`, Settings › Ontologies' own), the dataset catalog (the engine's datasets as the caller lists them); `configure` for tests |

## Rules

- **One policy, the workspace's access.** Everyone is the feature in the `OfferFeatures` section of
  "<W> access", Nobody out of it. No "Feature · X" policy is made; those an older version made are
  listed with the other policies naming the feature until the access migration retires them.
- **Each row names who gets the feature** (`levels`): the levels whose policy has it (`admin`, `member`,
  `viewer`, `external_viewer`; `iam/levels.levels_with`, so a deployment's `level_features`). A feature
  offered to a workspace reaches those levels, not everyone in it: the pages show them by name.
- **Only… is refused** (named in `errors`): a feature is offered to the workspace or not; a group
  holding a policy for it gives it to some people.
- **A save first asks the read guard of its page, then IAM decides the write as the caller.** Each
  `PUT` has the guard of its `GET` (`GetWorkspaceConfiguration`, `READ_ORG`, `READ_PLATFORM`): a caller
  who may not read the target gets 403 or 404 and no state of it. Then the write is IAM's, as the
  caller, audited first (`run_audited`, operations `feature-access.everyone|nobody`,
  `workspace-offer.update`): one `UpdatePolicy` of "<W> access", read again first (its revision
  checked). Grant only what you hold; a row changes only for a caller who holds the feature there and
  whom IAM lets update the policy. No role is checked.
- **The bound is the organization's offer** ("<O> access", the parent): a feature it does not offer is
  refused ("not offered in this workspace's organization"); an item beyond it is refused by IAM (422).
- **What the organization denies is dropped first** (issue #2052): every write of "<W> access"
  (`_set_document` through `_set_offer`, and `save_levels`) first takes out of it what a Deny of its
  organization's access names (`workspace_offer.without_denied`, read from the organization's record,
  not the IAM chain of "<W> access"), then applies the change: a workspace written before cannot get
  stuck. Taking back a feature the organization refuses needs no holding it (Nobody on a row
  `offered` false is editable); giving one is still refused.
- **Written on the policy's page** (an Allow outside the sections, a ceiling of an older version): the
  row is read-only and says so.
- **An access policy in an older form** (no allow-list yet: `is_allow_list` false, a wildcard ceiling
  and its Denies, levels and the every-file statement set aside) narrows nothing: every read answers
  `allow_list: false` (`read_levels` also `editable: false` and the reason; `read_offer` no `ceiling`
  of its own), and every write into it (`_set_document`, `save_levels`) is refused with
  `NotAnAllowListError` (409), nothing changed, until the access migration converts it. Another policy
  of the container is never refused so.
- **Coexistence**: other policies naming the feature at the workspace are listed with it, Allow or
  Deny. A Deny wins as anywhere.
- **Ontologies** (`OfferOntologies`, by ref): `read_offer` answers `ontologies` (`offered`: the refs as
  written; `rows`: every file of the deployment, by label, `offered` when a ref names it, `assignable` when
  the caller may assign it there, `AssignOntology` in the workspace's organization, `editable`, `reason`; a ref
  no file answers to is a row with `available` false; `error` when the files could not be listed), or null
  where the deployment has no ontology. `save_ontologies` (`PUT .../offer/ontologies`, `{changes: {id:
  offered}}`) adds a file only for whoever may assign it (`PermissionDeniedError`, 403), refuses an id of no
  file (422), takes a file back by every ref naming it, then writes through `set_ontologies`, as Settings ›
  Ontologies does: an organization's admins add, a workspace admin removes. **Every file** (#2016): the
  ref `*` (`EVERY_ONTOLOGY`, `${scope}/nexus:ontology_file/*`) offers every file, the ones added later
  too, as one resource instead of one per file (a policy stays under IAM's 32 KB). `{"*": true}` is for
  whoever may assign each file, refused (422) while a policy above names some only (`every_closed_by`);
  `{"*": false}` names no file of the catalog
  (naming each may not fit the policy: `set_ontologies` refuses a list beyond IAM's 32 KB, 422, with the
  reason); one file taken back names the others. `*` is every file of the catalog: an ontology created in a
  workspace (#1718) stays given by its IRI beside it, and a created one is written by its IRI, not by its
  catalog id (`is_created_ontology`). `every` says it in
  `read_offer`; `ontology_matches_seed` reads `*` as every file, so a seed may name it too, and the
  ontology routes expand it to each file for IAM's `UseOntology`.
- **Datasets** (`GivenDatasets` and `OfferDatasetsDeny`, `iam/given_datasets.py`, ADR
  `20261125_offer_gives_outside_resources`, "Datasets", #1935): on a workspace's own page ("<W> access", `gives`
  true) `read_datasets` answers every namespace of the deployment (and any given or closed one it lost) with
  `source` (`own`, `shared`, `given`; `person`, `workspace` for another's own; null), `given` (whole), `offered`,
  `closed_above`, `editable`, `givable` (the caller holds it: `holds_statements` on what giving it writes) and
  `reason`, and each dataset the same way (`given_dataset_rows`). `set_datasets` (`PUT .../offer/datasets`,
  `{changes: {entry: offered}}`, an entry a namespace or `ns/name`) gives (IAM's held check: the platform admin) or
  reopens a shared one; takes a given one back (a workspace admin may), or closes a shared one or one dataset of a
  namespace used whole. An own namespace is refused (422), and so is giving another workspace's own or a
  person's (`source` `workspace` or `person`: never used here, never `givable`; an older gift is still taken back). On an organization's page or another policy of the
  workspace, closing and reopening only (`dataset_rows`), as before: reopening lifts a Deny of the bound, the
  platform admin's (403); a namespace "<O> access" closes is refused on a workspace (422). Nexus applies the offer
  (`datasets/access.py`), since IAM decides datasets on their platform names. The owners and the shared namespaces
  come from `runtime` (`dataset_owners`, `shared_datasets`); each row also carries the `label` and
  `description` the deployment declares (`dataset_about`, `datasets/namespaces.py`).
- **Vectors** (`GivenVectors` and `OfferVectorsDeny`, `iam/given_vectors.py`, ADR
  `20261202_vector_collections_in_workspaces`): `read_vectors` answers the collections the caller lists that are
  placed in no workspace (and any given or closed one it lost), `available`, `given`, `offered`, `closed_above`,
  `editable`, `givable`, `reason` (`given_vector_rows` on a workspace's own page, `vector_rows` elsewhere);
  `set_vectors` gives or takes back there (the platform admin gives, a workspace admin takes back), and closes or
  reopens elsewhere. A workspace's own collections are never rows: always its own. Nexus applies the offer
  (`vectors/access.py`).

## Decision: a save answers no state before the caller is checked

Found in the security review of #904 (#1342). The `PUT` routes only declared `iam:UpdatePolicy` and
left the check to IAM, inside the call. A change that wrote nothing (a feature already off, a row its
own rules refuse, an ontology file not offered) never asked IAM, and the service answered the state,
read as `api`. Any signed-in user read another organization's access policy, its groups and its offer,
and the platform's, from a `PUT` whose `GET` gave 403.

Decision:

- Each of the 25 `PUT` routes has the read guard of its `GET`, first, and keeps its
  `declares("iam:UpdatePolicy")` (the matrix needs a write action on a write method). The workspace
  router's guard also refuses the platform's ids (`abi:`, `default-organization`): they are no
  workspace. `route_matrix_test.py` lists each `PUT` as `(<read action>, "iam:UpdatePolicy")`, and
  fails for a new `PUT` of these pages that it does not list.
- The service asks IAM for `iam:UpdatePolicy` on the policy it writes, as the caller
  (`_may_change`), before it reads anything of it: in `save()` (the policy `_target` finds), in
  `save_ontologies()` for a workspace, and in `_save_org_ontologies()` (before the catalog and the
  check of unknown files). A route that forgets its guard later still answers no state.
- A refusal names nothing of the target: `CHANGE_REFUSED`, "IAM does not let you change this policy."

Consequences:

- A caller who may read but not write the target gets 403 from `save()`, not 200 with `errors`. The
  pages show those rows as not editable, so they do not send them.
- A caller who may write still gets 200 with `errors` for a row its rules or IAM refuse (Only…, not
  offered, written on the policy's page).
- A `PUT` to a workspace the guard does not find answers as its `GET` does (403, "You do not have
  access to this workspace"), not the service's 404.
- The other offer writes (`save_offer`, `save_search_sources`, `set_models`, `set_files`,
  `set_datasets`, `set_vectors`, `save_levels`) rely on the route guard for their 422 and 404 texts
  (a parent policy's name, a managed policy's name), and on IAM for the write itself.

## Decision: taking back is never refused for what the organization denies

Seen in production on 2026-12-17 (issue #2052). A workspace made in an organization whose "<O> access"
denies a feature (an access level capped to none) offered that feature anyway: a new workspace offered every
enabled feature of the deployment. Every write of its "<W> access" was then refused by IAM's "grant only
what you hold" (the caller's holdings deny the feature, and the chain did not take it back), even to its
admins and the platform admin, and Nobody on the feature was refused by this service's own rule ("You do
not hold Documents here").

Decision:

- A new workspace's offer is met with its organization's access at creation, by its allow-list and its
  Denies (`container_defaults.within_its_organization`, `workspace_offer.within_organization`): `POST
  /api/workspaces`, with or without `catalog_seed`, and a configured workspace (after the configuration
  widened the organization).
- Every write of "<W> access" here drops first what its organization's access denies (`_healed`,
  logged), then the change applies, as the caller. IAM's check of what a write adds is unchanged: core
  IAM is not touched.
- A wildcard of the offer a Deny reaches only in part (every model, `*`, with one model denied; a whole
  module with one of its agents denied) is IAM's to decide where "<W> access" is under its organization's
  (every workspace the code makes): the chain takes the denied part back, IAM accepts it, and a write
  names nothing and refuses nothing. Where "<W> access" is not under it (the workspace of #2052), IAM
  refuses it as it is: the write names a wildcard the offer already held item by item first, what the
  deployment has (`container_defaults.deployment_known`: the engine's chat models, the modules' items,
  read only then) within the organization's allow-lists less what is denied. When that list cannot be
  read, or names none of it (a registry that answered nothing, a module whose worker is not seen yet), the
  wildcard is kept and the write refused (`WildcardNotNamedError`, 409, naming what the organization
  denies and why; issue #2055), never taken out whole: that would take every model, or a whole module,
  from the workspace. A change that takes the wildcard out itself (an explicit model list) goes; one that
  adds a wildcard is an addition, IAM's to decide (403 there). What a write drops or names first is in its
  activity's detail (`healed=...`), and logged.
- **A wildcard named item by item is a list as of then.** Once `*` is written as `gpt-a, gpt-b` (or
  `module/*` as its agents), a model or an agent the deployment adds later does not reach the workspace,
  as `*` would have: its admins add it. Why: where "<W> access" is not under its organization's, IAM refuses
  to write a wildcard a Deny reaches even in part (core's "grant only what you hold"; the chain does not
  take the denied part back), and the offer's sections have no "every one but" form. It concerns only such
  workspaces in organizations that deny one model or one agent; a workspace under its organization's (every
  one the code makes) keeps its wildcard, and a new workspace's is never named.
- Nobody on a feature the organization refuses (`offered` false) is editable without holding it.
- `iam/organization_refusals.py` takes what each organization denies out of every recorded "<W> access",
  once, at start (`iam_migrations` `workspace_offers_without_organization_denies_v1`), logged per workspace;
  a wildcard is named only where "<W> access" is not under its organization's; one it cannot name yet (the
  list unreadable or empty) is kept and leaves the move unrecorded, retried at the next start, up to
  `MAX_ATTEMPTS` (5) starts, then recorded with those workspaces `pending` and a warning. Each policy is
  read once per start, each organization's chain once, and what the deployment has only when needed.

Consequences:

- A feature an organization denies, then allows again, is not given back to its workspaces: their admins
  offer it again, as in a new workspace.
- A name beyond the organization's allow-list in a workspace made before stays (the chain bounds it: it
  grants nothing and blocks no write); a new workspace has none.

## Tests

`within_organization_test.py` (issue #2052): in an organization denying Documents, a new workspace (plain
and from a catalog seed) offers no Documents; `PUT /offer` and `PUT /offer/datasets` succeed on it; a
workspace the old code wrote is refused by IAM, then saved again (self-heal) and cleaned by the migration;
Nobody on Documents succeeds; adding what the caller does not hold is still refused; every model with one
denied, and a whole module with one agent denied, are named item by item by a write and by the migration
(which is not recorded while it cannot name them).
`service_test.py` (real IAM, SQLite, the real organization and workspace creation): Everyone and
Nobody as the offer, Only… refused, a caller who does not hold the feature (and IAM refusing her the
widening itself), the organization's bound, a Deny elsewhere winning and listed, a statement written on
the policy's page, a newcomer, the mark of older policies, agents offered and withdrawn, the ontologies
(`TestOntologies`: read with what the caller may assign, added by an organization's admin, removed by a
workspace admin, refused outside the catalog), and a save by a caller who may not change the policy,
refused first. `cross_org_routes_test.py`: each of the 25 `PUT` routes, for a stranger and the owner of
another organization, with a no-op body and a body the service refuses before IAM: 403 or 404, no state,
no revision changed, no audit record. The routes: `adapters/primary/*_test.py`; the store and
its migration: `adapters/secondary/postgres_test.py`; the routes' declarations:
`services/iam/route_matrix_test.py` (`FEATURE_ACCESS_ROUTES`).
