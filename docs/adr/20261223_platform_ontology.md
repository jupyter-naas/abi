# The platform ontology: one ontology of ABI, generated from code, read in every workspace

- **Status:** Accepted
- **Date:** 2026-12-23
- **Relates to:** #2234 (this), then #2235 (platform and organization graphs) and #2236
  (workspace and user graphs), which type their graphs with it.
  [20261209_activity_permissions_bridge.md](20261209_activity_permissions_bridge.md) (action
  types), [20261202_ontology_created_as_named_graph.md](20261202_ontology_created_as_named_graph.md).

## Context

The platform's pieces had ontologies, but nothing tied them together: 22 core and 7 Nexus event
ontologies, the action types generated from the IAM catalogs, and `NexusPlatformOntology`. No
root imported them, no class named a service, a feature's actions were known only in Python
(`FEATURE_OF`), which role allows which action only in the role policies, and a workspace saw an
ontology only when its offer named it.

## Decision

1. **One root, `abi:PlatformOntology`** (`naas_abi/ontologies/modules/PlatformOntology.ttl`,
   hand-written): imports `NexusPlatformOntology`, `EventOntology`, `ActionOntology`, every core
   and Nexus `*EventOntology` and both action-type files, and holds the schema the generated part
   needs (`abi:Service`, `abi:BuiltInRole`, `abi:hasAction`, `nexus:gatesAction`,
   `abi:allowsActionLevel`) and the 7 buckets of `abi:LogProcess`. It also holds the terms the
   platform's graphs say access with, between individuals (#2236): `abi:Permission`,
   `abi:IAMPolicy`, `abi:grantsPermission`, `abi:isGrantedBy`, `abi:opensService`,
   `abi:permitsAction`, `nexus:gatesPermission`. `PlatformOntology_test.py`
   fails when an event ontology or an action-type file is not imported.
2. **What the code decides is generated, never edited**: `IAMOntology.ttl` (`abi:IAMOntology`, what IAM decides), written by
   `naas_abi.apps.nexus.apps.api.app.services.iam.iam_ontology` (`--check` in CI, like
   `action_types`): one `abi:Service` per IAM catalog linked to its action types (each action has
   exactly one), one `nexus:Feature` per `KNOWN_FEATURE_KEYS` linked to the actions `FEATURE_OF`
   gives it, one `abi:BuiltInRole` subclass per built-in role with the levels `roles.ROLE_LEVELS`
   gives it (every level for `builtin.platform_admin`), the Nexus access roles as its subclasses.
   Service-to-action and feature-to-action links are annotations, as `abi:realizesAction` is: an
   individual or a class to a class, without OWL 2 punning.
3. **The 7 buckets of an event stay BFO-valid.** A user account (`nexus:User`) is a GDC, never a
   participant: the participant is the `abi:Person`, the account is `nexus:hasActorAccount` (HOW
   WE KNOW); the workspace and the organization are `nexus:occursInWorkspace` /
   `nexus:occursInOrganization`; the role realized is an `abi:Role`; the action type stays the
   class-level `abi:realizesAction`. The string properties (`actorUserId`, `actorContainer`,
   `createdAt`, `traceId`) stay: the event log records them, and the graphs of #2235/#2236 link
   them to individuals. Event instances stay in the event log, never in the triple store.
4. **Python classes by onto2py, checked**: `python -m naas_abi_core.utils.onto2py --check <ttl>...`
   fails when a `.py`'s `onto2py-source-sha256` is not the hash of its TTL and its imports as they
   are now (the `iam-activity-coverage` job runs it on both files). Nothing is regenerated to check.
5. **Read in every workspace, written by nobody.** `OntologyService.list_ontology_files`,
   through which every scoped read goes (the routes, the IAM lister, the ontology agent's
   tools), adds the platform ontology to any scope (`with_platform_ontology`): no offer or
   stored list names it, none takes it out, existing workspaces need no migration. It lists
   alone, as a module's file, so `/entity` and `/relationship` answer 409 on it. Its card holds
   all of ABI: `_load_ontology_graph` reads it as the graph of every platform file it imports
   (no BFO or CCO), so its counts, dictionary and graph are the whole platform's. Its imports
   resolve from the platform's files outside the catalog (`load_catalog_import_graph`'s
   `extra`, the closure `service._platform_imports` computes), and its graph is one for every
   workspace. The catalog entry carries `platform` (`ontology_entries`): Settings ›
   Ontologies, the offer editors and Features › Ontologies show it on, read only, with a
   note, and `set_ontologies` never writes it. A `GetOntology` Deny on it still hides it, as
   on any ontology.

## Consequences

- An edit to an event ontology, an action type or `NexusPlatformOntology` makes
  `PlatformOntology.py` stale: regenerate it with onto2py (the CI step says so).
- A new IAM catalog, action, feature or role changes `IAMOntology.ttl`: regenerate it. It is never listed on its own: its terms are in the platform ontology's card.
- `libs/naas-abi/naas_abi/apps/nexus/ontology/` (64 drafts in another namespace, never loaded) is
  gone, and one `BFO7BucketsProcessOntology.ttl` is left: the ontology engineer module's, which
  `naas_abi`'s `OntologyEngineerAgent` reads too.
- Tests: `PlatformOntology_test.py`, `services/iam/iam_ontology_test.py`,
  `ontology_create_test.py` (every workspace reads it, 409), `ontology_workspace_scope_test.py`
  (its imports, one shared graph), `feature_access/service_test.py` (its row, never written),
  `resource-access-model.test.ts`, `ontologies-offer.test.ts`, onto2py's
  `ttl2py_test.py` (`is_stale`).
