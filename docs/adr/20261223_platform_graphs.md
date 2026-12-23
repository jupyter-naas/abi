# The platform's graphs: a read-only graph of the platform, and one per organization

- **Status:** Accepted
- **Date:** 2026-12-23
- **Relates to:** #2235 (this), after #2234
  ([20261223_platform_ontology.md](20261223_platform_ontology.md), the terms these graphs are
  typed with), before #2236 (workspace and user graphs).

## Context

Who belongs to what, with which role, and what each workspace offers is spread over Postgres
and IAM. `graph/nexus-identity`, which the identity graph sync rebuilds, holds part of it, for
Nexus's own use: `is_nexus_system_graph` keeps every `graph/nexus-*` out of the Graph pages. An
administrator had no graph to open that says what the platform is made of and allows, and #1494
showed what one node per agent and per workspace costs.

## Decision

1. **Two kinds of graph, one named graph per scope**, outside `graph/nexus-*`:
   `http://ontology.naas.ai/graph/platform` for the platform's administrators, and
   `http://ontology.naas.ai/graph/platform/organization/<id>` for that organization's admins.
   `identity_graph/platform_graphs.py` builds them from the identity graph's snapshot with its
   builder. An organization's snapshot is cut first (`scoped`): it, its workspaces, their members
   and offers. Someone outside it is not named, even as the maker of a workspace.
2. **Types only, never an event.** A graph holds the action types and the event types that record
   them; the events stay in the event log. A person is not an account: the `abi:Person` takes
   part, the `nexus:User` is what the process is known by.
3. **What a role allows is what its built-in policy holds** (`platform_vocabulary.py`), an exact
   `abi:hasRealization` from the built-in role to each action type, not its levels: some actions
   of a level are not the role's. What a role allows *in a workspace* is that, less the actions
   gated by the features the workspace does not offer. It is read with the query
   `ALLOWED_ACTIONS`, not written: workspaces x roles x actions would be most of the graph.
4. **One individual per thing offered.** An agent, an app, a model or an ontology is described
   once, and each workspace offering it links to it; a module offered whole is one individual.
   What a workspace offers is its "<W> access" less what its organization refuses
   (`container_defaults.effective_offers`, over `workspace_offer.within_organization`), as IAM
   decides it. "Every model" stays one individual, though the organization allows fewer: the
   models it stands for are not listed.
5. **A graph defines the terms it uses** (`platform_terms.py`): label, definition, place in the
   hierarchy. The Explorer names classes and finds their bucket in the schema graph, which holds
   every organization's ontologies; an organization's admin does not read it, and giving it to
   them would show the ontologies of the others. The Explorer reads the definitions of the
   platform graphs a scope holds beside the schema graph's.
6. **Nobody writes them.** The writes on `graph/platform` and below are sealed (`Seal.actions`,
   `triple_store/iam_catalog.SEALS`) to `api`, which rebuilds them, and `engine`, which restores
   snapshots, never for a user: the platform admin is refused too. A graph of such a name that a
   workspace had made before is that workspace's: the sync leaves it alone and logs an error.
7. **Reading is IAM's to give.** The graphs are placed at the platform, so its administrators read
   them. An organization's admins get a policy of the platform naming their one graph, attached
   to each member of "<O> admins" by the sync, since IAM attaches no platform policy to a group of
   an organization. The graph is not placed in the organization: "read all graphs" of its
   workspaces would open it to their members. An explicit Deny still wins.
8. **Read where each administrator already is.** The platform's in Settings > Knowledge graph; an
   organization's in Organization settings > Knowledge graph (admins only), the same page and
   the same Explorer routes, under `/graph/organizations/{id}/explorer`. Those are guarded by the
   caller's right on the organization, so an admin removed a moment ago is refused before the
   next sync detaches the policy. The platform page does not list the organizations' graphs: the
   platform's already says all of it, and its counts would double.
9. **The identity graph sync rebuilds them**: at start, after an identity event, and now after a
   change of role or of offer (`MEMBERSHIPS.on_roles_changed`, `AUTHZ.on_offers_changed`),
   coalesced by the read model's `Debouncer`. A change that arrives while a sync runs gets
   another, and a steady flow of them waits as long as the last sync took. Each graph keeps the
   digest of what it is built from (`identity_graph/inputs.py`: its part of the snapshot, the
   code, the ontologies): a graph whose inputs are the same is neither built nor written, so a
   change in one organization writes its graph and the platform's. `graph/nexus-identity` follows
   the same rule, except at a start, which always writes it.
10. **Explore draws instances.** The Explorer's network leaves out the classes an instance names:
    a role linked to 200 action types hid the people behind them. An instance's own page still
    lists them.

## Consequences

- Measured at 100 workspaces offering 200 agents each, 1,000 memberships and 20 organizations:
  the platform's graph is 61,000 triples, built in about 4 s; an organization's is
  about 7,900, in under a second. Finding that none of the 21 graphs changed takes 20 ms. #1494's row per agent per workspace would be 20,000 nodes; here it is 200.
- The 7 buckets are complete for what Nexus knows, not beyond: a Create process has no WHY (no
  role is recorded for it), and a membership held through a group has no WHEN (a group does not
  say since when).
- A grant follows at the next sync, a couple of seconds after the change. Until then a new
  organization admin sees an empty page.
- `OrganizationMemberRole` is no subclass of `builtin.member` in `IAMOntology.ttl`: an organization's
  Member holds none of its actions.
- #2236 builds on `PlatformGraphBuilder`, `terms_of` and the seal, which covers every graph below
  `graph/platform`.
- Tests: `identity_graph/platform_graphs_test.py`, `service_test.py`, the adapters' tests,
  `iam/effective_offer_test.py`, `graph/platform_graphs_access_test.py` (real IAM kernel), and
  core's `TripleStoreService_authorization_test.py`.
