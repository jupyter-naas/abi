# Graph read model

## Purpose

What the Knowledge graph and Ontology pages list, count and search, kept in Nexus's
database (#1737, ADR `docs/adr/20261202_graph_read_model.md`). The triple store stays
the only source of truth: every row here is derived, and a rebuild makes them all again.

## Files

| File | What |
|---|---|
| `port.py` | Driven ports `IGraphCatalogReadModel`, `IGraphStatsReadModel`, `IGraphTermIndex` (where it is kept), `IGraphSource`, `IOntologySource` (what it is built from), `IReadModelJobs`; driving ports `IGraphProjector` (what a write tells it), `IGraphReadModelReader` (what a page reads). |
| `service.py` | `GraphReadModelService`: projection, debounced background counts, reads, `rebuild`, `status`. |
| `debounce.py` | `Debouncer`: one key at a time, a burst counted once, never two runs of a key at once; a key's next run spaced by its last run's duration (`spacing`). |
| `factory.py` | `read_model_adapters(kind)`, `build_graph_read_model`, `get_graph_read_model` (`settings.graph_read_model`: `sql` or `memory`). |
| `jobs.py` | The reconciliation as the `naas_abi` job `graph_read_model_rebuild` (no schedule: Platform Settings' Rebuild; `{"full": true}`), the inline rebuild, the startup reconciliation and the subscription to the store's writes. |
| `adapters/primary/triple_store_events.py` | `listen_to_triple_store`: every insert, delete, clear, create or drop event of `TripleStoreService` counts its graph again (`store_changed`, debounced). |
| `adapters/secondary/sql.py` | Tables `knowledge_graphs`, `ontology_catalog`, `graph_stats`, `graph_terms` (migration `0077_graph_read_model.sql`). |
| `adapters/secondary/memory.py` | The same in memory (local dev, tests). |
| `adapters/secondary/rebuild_jobs_admin.py` | `IReadModelJobs` over the jobs admin, as the snapshot jobs. |
| `adapters/secondary/contract_test.py` | One contract both adapters pass. |

The sources live with the data they read: `graph/adapters/secondary/read_model_source.py`
(the triple store) and `ontology/adapters/secondary/read_model_source.py` (the module
files, the schema graph, the registry); `ontology/adapters/secondary/ontology_registry_projecting.py`
projects the registry's writes. `registry_bootstrap.py` wires them; `main.py` binds the
loop and reconciles once at startup.

## Rules

- Never write these tables by hand, and never read them from a route: routes call
  `GraphService`, `OntologyService` or this service.
- A projection never fails the write it follows; the reconciliation repairs it.
- Counting reads whole graphs: only in the background (debounced writes, the store's
  write events, missing stats, the reconciliation) or when someone asks (a graph's
  Recount), as Nexus's `api` service account. Pages read rows. Never by age.
- A snapshot that gains a part raises `GRAPH_STATS_VERSION` (`port.py`): the next start counts
  again, once, the graphs whose stats were written before (#2028).
- Search reads only the graphs given in `TermQuery.graphs`: the caller's readable ones.
- An empty catalog is "not built yet": callers read the triple store instead.
- The job runs on its host's loop: it builds its own engine (`NullPool`), never the
  API's pooled one.
- Both adapters implement every port method; the contract test runs on both.
