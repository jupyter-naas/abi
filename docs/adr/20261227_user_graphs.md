# The graph of a person: what each one may do on the platform, for them alone

- **Status:** Accepted
- **Date:** 2026-12-27
- **Relates to:** #2236 (this), after #2235
  ([20261223_platform_graphs.md](20261223_platform_graphs.md), whose builder, terms, seal and sync
  it uses) and #2234 ([20261223_platform_ontology.md](20261223_platform_ontology.md)).

## Context

The platform's graphs say what each built-in role allows, to administrators. Nobody could see what
*they* may do, across their workspaces: a role is not the answer, since an offer, a group, another
policy or a Deny changes it, and IAM had no operation that says it. `explain` answers for one action
on one resource, `grantable` for what one may give to others.

## Decision

1. **IAM says what a principal may do in a container**: `IIAMService.effective_actions(scope,
   principal_id=None)`, per catalog, the actions and the resource patterns, after groups, roles,
   custom policies, the offer's bound, Denies and seals. It is `grantable` (`grants.Holdings`) read
   with what was only *given* to someone counted, and what is sealed taken away: one algorithm, not
   a second evaluator. A contract test compares it with `explain` for every action. About oneself it
   needs no permission; about someone else, `iam:ListAttachments` on them at the scope, and a caller
   without it is told they are not found.
2. **What is held is worked out once per role.** `Holdings.seen_from(scope)` writes what the answer
   depends on relative to the container: everyone who holds the same at a container of the same type
   shares the result (`IAMService._held_there`).
3. **One graph per person**, `graph/platform/user/<id>`, for the whole platform rather than one per
   workspace: their person and account, the organizations and workspaces they belong to, their role
   in each. From each role, `abi:hasRealization` leads to the actions IAM allows *them* there; from
   each workspace, `nexus:hasPart` leads to the features they can use there. No new term. It names
   nobody else, and holds types, never an event. An action allowed on some things only (one's own
   conversations) is listed: the graph says which actions, not on what.
   `<id>` is the id Nexus's calls name the person by (`users.id`), as for My Drive.
4. **IAM seals its reads to that person.** A seal could only name an owner; `Seal.person` leaves what
   a pattern names to the one person it is about. "Every graph", the platform admin's right, does not
   open it, on any path: the kernel decides, so the Graph pages, Settings > Knowledge graph, its
   "Browse and edit", SPARQL and the term search all follow. `builtin.self` gives each person their
   own. A Deny still wins, and nobody writes, clears or drops one.
   *Not chosen:* hiding them in Nexus's pages (each new path would have to remember), or a Deny
   attached to each platform admin (a policy they can detach).
5. **They are not in snapshots**, whose files an administrator can open, and their changes are not
   broadcast. The next sync writes them again.
6. **It is in every workspace's Graph pages**, for that person: `build_scope` adds it as it adds the
   workspace's own graph to its admins. Viewing as someone shows theirs, as view-as does for the
   rest. Its record in the catalog says "My access", never a name; until the sync has written
   it, the pages do not list it. What is cached for a workspace's graphs is by the graphs the
   caller reads, so it is no longer shared between its members.
7. **The identity graph sync keeps them** (`PersonAccessPort`, `person_graphs.py`). What a person may
   do is part of what their graph's digest is made from, so only the graphs of those whose access
   changed are written. A change made by hand in IAM's pages (a policy attached, a member of a
   group) asks for a sync too (`AUTHZ.on_access_changed`).

`user_feature_flags` stays as it is, and the sync calls it: it asks one `filter` for the features of
every workspace listed, where `effective_actions` would be one call per workspace, and the graph
then says exactly what the pages show.

## Consequences

- Measured at 100 workspaces, 300 people and 1,000 memberships (in process): asking IAM for all of
  them takes 10 s the first time and 6 s after, in a worker thread, at each sync; a person's graph is
  about 3,200 triples (5,000 at most) and writes in about 0.2 s; the first sync writes the 287 of
  them in under a minute, a sync where nothing changed takes 0.1 s more than what asking IAM costs.
- "Every graph" is no longer true of a platform admin, so the triple store cannot skip its checks
  for them. A query that says its graphs by `FROM` is told apart without parsing (0.5 ms against
  0.3); one that says them by `GRAPH` or `VALUES` is parsed the first time (5 to 10 ms) and kept.
  Listing the graphs asks IAM of the caller's own person graph, never of the others'
  (1.5 ms against 1.0 for 300 graphs).
- What someone may do changes in the graph at the next sync, a couple of seconds later. The graph
  informs; IAM decides each call.
- A person an administrator suspends keeps their graph, and cannot sign in to read it.
- Someone with direct access to the store's files or to Nexus's database reads everything in them,
  these graphs included: IAM guards what goes through the platform.
- Tests: core `grant_contract.run_effective_actions` (in process and over NATS),
  `TripleStoreService_authorization_test.py`; Nexus `identity_graph/platform_graphs_test.py`,
  `graph/platform_graphs_access_test.py`.
