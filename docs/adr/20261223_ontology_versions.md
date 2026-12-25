# A workspace ontology's version history

- **Status:** Accepted
- **Date:** 2026-12-23
- **Amends:** `20261222_ontology_import_and_maintenance.md` (its Consequences: a term or ontology deletion was final).
- **Issue:** #2200 (epic #2198)

## Context

A workspace's own ontologies (made or imported in Nexus) are maintained term by term (#2199): every change goes
through `OntologyService._change`, which works out the triples it removes and adds and writes them once to the
ontology's named graph. Nothing kept an earlier state: a change could not be seen, compared or undone, and two people
saving at once each wrote over what the other had read.

The content lives in the engine's triple store, a named graph per ontology. A version must also say who made it and
when, be listed newest first and paged at 1,000 versions, follow the ontology's access, and survive a backup and
restore of the platform.

## Decision

1. **The history is in the Nexus database**, not in the triple store: `ontology_histories` (one per ontology IRI and
   life) and `ontology_versions` (migration `0091`). The triple store keeps only the current content, so SPARQL,
   the dictionary and the exports read one graph as before. Who, when and the paging are a SQL query.
2. **A version is a delta, with checkpoints.** Each version stores the triples it removed and added (gzip N-Triples,
   blank nodes skolemized as the triple store keeps them, so each keeps its label from one version to the next).
   Version 1, every 50th (`CHECKPOINT_EVERY`), and any version made on content changed outside Nexus store the whole
   content instead (`checkpoint`). A version's content is the nearest checkpoint at or before it, then the
   deltas after it (`ontology_versions.rebuild`). A saved version is never changed.
3. **Every change is a version, and only a change.** `_change` records the version before it writes the store, with
   the action (`created`, `imported`, `added`, `updated`, `deleted`, `renamed`, `restored`), the term it named and
   its label, the author (`call_subject()`) and the date (UTC). A change with nothing in it writes nothing and makes
   no version. A same-second `dcterms:modified` stamp is neither removed nor added. A failed store write discards the
   version it recorded.
4. **No change is lost silently.** A save holds the ontology's slot of the Nexus coordination
   (`coordination.slots`, a pool of one per ontology) while it reads, computes and writes: on the engine's key-value
   store (Redis in production, over NATS in `abi dev`) once the lifespan starts it, so saves taken by different API
   processes apply one after the other. The slot is renewed while held (`HOLD_SECONDS`) and lapses when a process
   dies; a save that waits more than `WAIT_SECONDS` answers 409. The unique `(history_id, number)` is the last
   guard: a second save of a number answers 409. A writer may name the version it read (`base_version` on every
   change, term additions and restore); a later one answers 409 with "changed since you opened it", and the web app
   forgets the version it knew.
10. **A save answers its own version.** Each write route answers the version its save made, or found when nothing
    changed (`OntologyService.saved_version`, a context variable of the call set inside the held slot), never a
    version another save made after it: what the web app names next matches the content it shows.
11. **Each saved version is told to every workspace that reads the ontology**: the event `ontology.version`
    (`{ontology, label, version, action, author_id, author_name}`) on the ontology's own Socket.IO room, which spans
    the API processes through the engine's bus. A workspace page joins the rooms with `follow_ontologies`: the
    server decides the list as the routes do (the workspace's catalog, then `GetOntology` and
    `ListOntologyVersions` on each), the creating workspace and the ones it was given to alike, and answers each
    one's latest version number. The page open on the ontology updates its last change and its History list as it
    arrives, and a save by someone else shows a toast that offers to reload it; it remembers the version it named
    only when it opened the ontology or reloaded it, so a version told later never hides a conflict. The side list
    marks with a dot each ontology with a version this browser has not opened (the versions seen are kept in the
    browser). Reads of the history take no slot.
5. **An ontology older than the history** gets version 1 (`baseline`) holding its current content the first time its
   history is read or written: author its creator, date its last change. Drift (the store's triple count differs from
   the latest version's, as after a triple-store restore or a SPARQL update) makes the next version a checkpoint, so
   rebuilding never mixes two contents.
6. **Compare is on terms.** Two versions are compared by their named terms (classes, properties, individuals, and the
   `owl:Ontology` header): added, removed, and changed with the predicates whose values changed. Anonymous
   structures (restrictions, unions, lists) count by their content, so a re-import that only renames blank nodes
   changes nothing. `dcterms:modified` is ignored. The triples added and removed are given too.
7. **Restore makes a new version** whose content is the old one; the later versions are kept. For an ontology made in
   Nexus the header keeps one `dcterms:modified`, the restore's. The registry's label and description follow the
   restored header.
8. **Deleting an ontology retires its history**: kept 30 days (`RETIRED_HISTORY_DAYS`), then purged, at each deletion
   and at API start (`OntologyService.purge_histories`). An ontology made again at the same IRI starts a new history
   (the live index is partial: `WHERE deleted_at IS NULL`).
9. **Access.** A version is read by whoever reads the ontology, restored by whoever may change it; a module's
   ontology has no history (404). New IAM actions, feature `ontology`: `ListOntologyVersions` and
   `GetOntologyVersion` (read), `RestoreOntologyVersion` (write, content authoring). Catalog version 30.

## Consequences

- The history is backed up and restored with the Nexus database (PostgreSQL in production); the content with the
  triple store (`triple_store_snapshot`). Restored apart, the next change is a checkpoint (decision 5).
- Storage grows with the changes, not with the ontology's size times its versions: a term changed is a few triples.
  Reading a version reads one checkpoint and at most 49 deltas.
- A deleted ontology's history is not shown anywhere during its 30 days; it can be read from the database by an
  operator, and is gone after.
- Out of scope: branches, merges and change proposals (#865, #879), SPARQL on past versions, versions of module
  ontologies.
- Two API processes that do not share a key-value store (none configured), or a store that cannot be reached at a
  save (logged), fall back to the unique version number: the second save answers 409 instead of waiting.
- Rooms are joined when a page follows its workspace, so a reader whose access is taken away keeps hearing the
  ontology's version numbers until the page follows again (a reload, a reconnection, or a change to the list).
- Sharing stays read-only: only the creating workspace's writers save; the others are told.
- Tests: `services/ontology/ontology_versions_test.py` (service, adapter and routes on SQLite, saves from two
  processes, denied access), `adapters/primary/ontology__primary_adapter__socket_test.py` (who follows what),
  `apps/web/src/lib/ontology-history.test.ts`, `apps/web/src/stores/ontology-versions.test.ts`.
