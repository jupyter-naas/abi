# Graph read model: Nexus's own tables for the lists, counts and search of the Knowledge graph and Ontology pages

- **Status:** Accepted
- **Date:** 2026-12-02

## Context

Issue #1737 (S6 of epic #1714). The Knowledge graph and Ontology pages read everything
from the triple store on every visit:

- the graphs' list: the `KnowledgeGraph` records of the `nexus` graph, then their dates
  (2 SPARQL queries per list);
- the overview's counts: a per-graph snapshot of about ten full-graph scans (triples,
  instances by class, predicates, labels, relations, literal values), cached on disk
  for five minutes. On a cold cache, five small graphs cost 57 queries, and the page
  waited up to four seconds for them;
- the pickers' search: a SPARQL `CONTAINS` over every readable graph per keystroke;
- the Ontology page's list: the module files parsed, the schema graph and the registry
  read, then the whole workspace dictionary built in the browser to count each file's
  types and coverage.

Those reads grow with the graphs. They are reads of data that changes rarely, mostly
through Nexus's own routes.

## Decision

A read model in Nexus's database, derived from the triple store. The triple store stays
the only source of truth.

- **Ports** (`services/graph_read_model/port.py`): `IGraphCatalogReadModel` (graph and
  ontology rows: upsert, delete, list, page, sort, filter), `IGraphStatsReadModel` (a
  graph's or an ontology's counts with `computed_at`), `IGraphTermIndex` (classes and
  individuals of each graph: IRI, label, class, graph). An SQL adapter and an in-memory
  adapter implement every method and pass one contract suite. A factory picks one by
  `nexus_config.graph_read_model` (`sql` by default, `memory` for local dev).
- **Tables** (migration 0077): `knowledge_graphs`, `ontology_catalog`, `graph_stats`,
  `graph_terms`. Platform Settings › Tables lists them as derived. The legacy
  `ontologies` table had no reader or writer left (its model was unused) and is
  dropped. The new catalog table is not named `ontologies`, because the migration
  runner runs every file at each startup: a `DROP` of a reused name would empty it at
  each boot, and SQLite cannot guard it.
- **Projection.** `GraphService` and the ontology registry (wrapped by
  `ProjectingOntologyRegistry`) tell the read model of each successful write
  (`IGraphProjector`). The catalog row is projected at once. The counts and the term
  index are recomputed in the background, debounced per graph (5 s; a burst is counted
  once, two counts of one graph never overlap). A projection that fails is logged and
  never fails the write. The projection hooks sit in the domain service, not in the
  route adapters, so every caller of `GraphService` is covered. The routes'
  `record_activity` calls are unchanged.
- **Reads.** `list_graphs`, the Explorer overview and catalog, and the Ontology list
  read the read model (`IGraphReadModelReader`); a page never counts. Counts that are
  missing or older than an hour are scheduled in the background and shown as pending.
  The overview answers `computed_at` (the oldest count shown), and each ontology answers
  its `stats` with `computed_at`; the pages say "Counts computed N min ago". An empty
  catalog means "not built yet": the services read the triple store as before.
- **Search.** `GET /api/graph/terms/search` answers from the term index, filtered to
  the graphs the caller reads in the workspace (`GraphAccessScope.readable`, as every
  graph read). The pickers (the Explorer sidebar, the Explore search bar) use it. A
  graph not indexed yet falls back to the store search (`/search`).
- **Ontology KPIs: precomputed server-side.** Each ontology file's types and its label,
  definition and example coverage are computed in the background with the same
  dictionary builder the page uses (`build_workspace_dictionary`, one file at a time).
  They are kept in `graph_stats` (kind `ontology`) and served with the list. The web
  prefers them and keeps counting from the dictionary for a file the server has not
  counted yet. The workspace dictionary itself is still loaded for the page's terms.
- **Reconciliation.** The `naas_abi` module's job `graph_read_model_rebuild`
  (Orchestrations, NATS mode), on no schedule since 2026-12-16 (see the amendment). It
  replaces the catalogs from the sources, drops the rows of graphs gone, and counts what
  is missing (`full`: everything). Platform Settings › Knowledge graph › Read model (next to Snapshots) shows
  the rows and the runs and starts a rebuild through the jobs admin, as snapshots do.
  Without a job host, it runs in the API process. The API also reconciles once at
  startup. A job runs on its host's loop, on a database engine of its own.

## Consequences

- The list, the overview and search no longer query the triple store while a page
  waits. Measured on five graphs with a cold cache: list 2 → 0 store queries, overview
  57 → 0, term search 0 store queries (only Nexus's tables are read).
- Counts are eventually consistent: a write shows in the list at once, and in the
  counts a few seconds later. A write through `TripleStoreService` in any process
  (agents, imports) does too (see the amendment); one that bypasses it (a SPARQL update,
  the store directly) shows after the graph's Recount or a Rebuild. The pages say how old
  the counts are.
- The tables can be dropped and rebuilt at any time: nothing in them is the only copy.
- The term index holds up to 500,000 individuals per graph; past that, search reads
  the first ones (the store search remains for the rest).
- A snapshot restore (#1738) does not yet trigger a rebuild. The next reconciliation
  or a Rebuild repairs the rows; triggering one on restore is a follow-up.
- Graph and ontology services keep working without a read model (`read_model=None`),
  which existing tests rely on.

## Amendment 2026-12-16: counts follow the triple store's writes (#2023)

**Context.** Stats older than an hour were counted again: by the 30-minute job, at
startup, and behind every page that read them. On a store of some 200 graphs, the
counts never stopped (a rebuild lasted about 50 minutes) and held the API's loop and
database pool while pages waited.

**Decision.**

- A graph is counted again when the triple store writes it, and only then. The API
  subscribes to `TripleStoreService`'s events (`TriplesInserted`, `TriplesRemoved`,
  `GraphCreated`, `GraphCleared`, `GraphDropped`), each naming its graph and emitted
  by whichever process wrote. Each recounts that graph, debounced: an import of many
  batches is counted once, after it. Graphs the catalog does not list (Nexus's own, the
  schema) are not counted. Every API process hears every event; each waits a random
  extra moment, and one that finds the graph counted since the write skips it.
- Stats have no age limit: no schedule, and no recount behind a page. Missing stats are
  still counted behind the page that asks for them, and at startup.
- What bypasses the service (a SPARQL update through `query`, the store directly) is
  recounted by hand: a graph's page has a Recount button (`POST /api/graph/explorer/recount`,
  for a graph the caller reads; `/admin/explorer/recount` on the platform), and
  Platform Settings' Rebuild remains.

- A graph's next count waits at least four times as long as its last count took (at
  most 15 minutes): a large graph written all the time is not counted back to back.
  Hand-made recounts asked at once share one count.

**Consequences.** The API no longer counts in the background without a write. A write
that bypasses `TripleStoreService` leaves its graph's counts as they were until someone
recounts it. Several API processes may each count one graph after one write when their
counts overlap.
