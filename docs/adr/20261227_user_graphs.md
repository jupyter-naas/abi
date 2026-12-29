# The graph of a person: what each one may do on the platform, for them alone

- **Status:** Accepted
- **Date:** 2026-12-27, completed 2026-12-28 (#2347: points 10 to 13) and 2026-12-29 (point 14)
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
   in each. From each role, `abi:grantsPermission` leads to the permissions IAM gives *them* there
   and `abi:opensService` to their services; from each workspace, `nexus:hasPart` leads to the
   features they can use there. It names nobody else, and holds types, never an event. Points 11 to
   13 complete it.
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

8. **No individual stands alone, in any of the platform's graphs.** The Graph pages list, draw and
   follow individuals, never classes. An action was a class only, so a service was a dot linked to
   nothing, and what a role allows could not be reached from it: 19 of the 76 individuals of an
   administrator's graph, and 18 in the platform's, an organization's and a workspace's. What a
   role, a policy, a service and a feature have in common is now an individual, the
   `abi:Permission` (`abi:permitsAction` leads to the action's type), and a built-in policy is one
   too (`abi:IAMPolicy`). A feature that nobody offers and that gates nothing is not said.
   Two tests fail when an individual is apart: one on each graph, one on the page Explore opens
   with. Left out: an organization or a workspace where nobody bears a role, which Nexus does not
   let exist (the last owner cannot leave); what roles allow would stand beside it.
   Explore draws 200 links at most. Cut in the order of their IRIs, they left people and services
   in pieces from 6 people in a workspace: the page now keeps first the links that hold it in one
   piece, then some of each property (`explorer._links_to_draw`), in every graph.
   *Not chosen:* drawing classes in the pages (the class behind every individual of every graph
   would come too), or an action both class and individual (OWL 2 punning, which the ontologies
   avoid).
9. **Permissions are drawn when asked for.** A member has 216 of them, which hid the person. They
   come last in the lists of individuals and in the searches; Explore opens without them, on the
   services each role opens, and expanding a role, a service or a feature loads them.
   *Not chosen:* a general limit on links per individual. Most services hold few permissions, so
   half of a member's would still be drawn, and every other graph would open differently.
10. **Access and contents are separate graphs; "My graphs" is the view over them (#2347).**
   This graph is dropped and written whole when a right changes, sealed against every write, left
   out of the snapshots, and bounded by what the platform has, not by what the person does. What a
   person makes grows without limit: one graph for both would rewrite, on each change of role, all
   a person has. The same IRI names the person in each, so a view joins them without copying.
   What a person *does* is no graph (decided 2026-12-28): it is in Nexus's database for 400 days
   already (`analytics_activity_events`), a graph of it would repeat it, and its events lead to the
   person and to little else. Measured on Fuseki with 150 people at 10 events a day over 400 days:
   4.2 M triples instead of 0.9 M, 1.6 GB instead of 0.3 GB, and a daily compaction, which holds
   back the writes, of about 3 minutes instead of 17 s. "My graphs" reads recent activity from the
   database. The contents will be written from the database too, so they stay out of the snapshots.
11. **It says what the person can use** (#2347): of the agents, apps, ontologies, models and given
   graphs each workspace offers, the ones they may use there, linked from the workspace as its own
   graph links them (`IdentityOffer`, `PlatformGraphBuilder.offer`). For agents, apps and
   ontologies that is the offer met with the patterns `effective_actions` already gives
   (`workspace_offer.usable_items`, `usable_ids`), which costs no other question to IAM; the models
   are also those the person's model sets let them chat with, and the graphs those they may query.
   A module or "every model" of which something is refused them is named item by item instead,
   from what the deployment has (`container_defaults.deployment_known`).
   The workspace's own graphs are one individual, "Every graph of <W>", for whoever reads them all.
   *Not chosen:* naming each of them, which would write the graph of every member whole again each
   time a graph is made. Not said: the agents built inside a workspace, which the workspace's own
   graph does not name either.
12. **It says where each right comes from** (#2347). `effective_actions(origins=True)` adds to each
   action the policies that allow it there by themselves, and the group each is reached through: ids
   only, those `explain` names. In the graph, the role `abi:isGrantedBy` each policy and
   `abi:isGrantedThrough` each group (`abi:IAMGroup`), the group `abi:holdsPolicy` the policy, and
   the policy `abi:grantsPermission` what it gives. So a person reads the names of the groups they
   are in and of the policies that reach them; no other member is named. What a Deny takes away is
   not there, and no Deny is said.
   *Not chosen:* working it out in Nexus from the attachments, a second evaluator.
13. **It tells a permission on everything from one on some things only** (#2347):
   `abi:grantsPermission` or, instead, `abi:grantsPermissionOnSome`. IAM says which
   (`GrantableAction.everywhere`): everything is every resource of the action's types in the
   container, what is sealed aside. On which things is said only for what a workspace offers.

14. **"My graphs" is a page of the person's account** (#2347), `/account/my-graphs`, beside Usage:
   what it shows is about the person across the platform, not about a workspace, so it asks for no
   workspace nor for the Graph feature. "My access" stays in the workspaces' Graph pages as it was.
   - It reads **a list of graphs**, `graph_iam.own_graphs(user)`, which holds this one today. The
     contents graph joins by being added there; a test joins a second graph that way. The scope
     (`workspace_policy.person_scope`) is read only, and IAM still decides each read, so nobody
     else's graph can be named through it, and a view as someone is refused.
   - **The same IRI in two graphs is one card**, described by the first graph that types it.
   - It **opens on the person** and two steps around them, 50 cards at most (`graph/opening.py`):
     what they are linked to, some of each property, then the workspaces, organizations and groups
     these lead to. Permissions, services, policies and dates are read when a card is opened.
   - **No individual stands alone in the view either**: a card that a filter cuts from the person
     is not drawn, and one found by the search comes with its path to them.
   - Recent activity is read from the database when the person opens their own card: the last five
     events of the last twelve months, by the read of the Usage page, with a link to it.
   *Not chosen:* an entry in the Graph pages, which exist per workspace and only where the feature
   is on; opening on everything, which grows with what the person makes.

`user_feature_flags` stays as it is, and the sync calls it: it asks one `filter` for the features of
every workspace listed, where `effective_actions` would be one call per workspace, and the graph
then says exactly what the pages show.

## Consequences

- Measured at 100 workspaces, 300 people and 1,000 memberships (in process): asking IAM for all of
  them takes 8 s the first time and 7 s after, in a worker thread, at each sync; a person's graph is
  about 4,200 triples (6,100 at most) and writes in about 0.3 s; the first sync writes the 287 of
  them in about 80 s, on top of the 34 s of the other graphs; a sync where nothing changed takes
  0.2 s more than what asking IAM costs.
- With what they can use and where it comes from (#2347), the same size of install (300 people,
  1,000 memberships, 100 workspaces) with the groups, levels and offers Nexus makes, against the
  code before on the same machine: asking IAM takes 14.9 s instead of 12.2 the first time, 10.5
  instead of 8.5 after; a person's graph is about 4,600 triples instead of 3,700 (7,300 at most
  instead of 6,000); the first sync with everyone's graph takes 88 s instead of 72. IAM works the
  origins out once for all who hold the same, whichever groups they hold it through
  (`Holdings.seen_with_origins`).
- "My graphs" opens in about 25 ms on this graph alone. With a second graph of 100,000
  individuals linked to the person, made for the measure (in process, embedded Oxigraph on disk),
  it opens in 0.6 s (1.6 s the first time), on 28 cards and 20 kB. Expanding the person's own card
  is not as quick there: `explorer.neighbors` sorts all their links, which takes 17 s. No
  person has as many links today; the contents graph has to deal with it before it is written.
- A right given in a workspace the person is not a member of is not in the graph, so not in the
  view.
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
- Tests: core `grant_contract.run_effective_actions` and
  `run_effective_actions_say_where_they_come_from` (in process and over NATS),
  `TripleStoreService_authorization_test.py`; Nexus `identity_graph/platform_graphs_test.py`,
  `identity_graph__secondary_adapter__access_test.py`, `graph/platform_graphs_access_test.py`,
  `graph/opening_test.py`; web `account/my-graphs/my-graphs.test.ts`, `lib/graph-exploration.test.ts`.
