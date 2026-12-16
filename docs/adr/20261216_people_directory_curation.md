# People directory: edited names and merged duplicates live in a curation graph

- **Status:** Accepted
- **Date:** 2026-12-16
- **Issues:** #1402 (LinkedIn profile name apart from the display label), #1403 (merge duplicate people)

## Context

The People app lists people from several named graphs, each materialized into its own
dataset and merged per workspace (`graph_datasets.merge_tables`). A user's LinkedIn
graph (`…/<user_id>/linkedin`) is **replaced whole** by each newer export.

Curators need to show a person under another name than the export gave, and to fold two
records of one person into one. Neither decision can be stated in an imported graph: the
next import would take it away. Neither belongs in the datasets either: they are rebuilt
from the graphs.

## Decision

1. **The source keeps its own name.** The import states `linkedin:profile_name` (the
   export's First and Last Name) beside `rdfs:label`, which starts as that name. The
   People tables carry it as `people.profile_name`, searchable as a name, and the
   person's IRI as `people.iri`.
2. **A curation graph per workspace and instance**
   (`http://ontology.naas.ai/graph/<workspace_id>/<namespace>/curation`, or
   `data.curation_graph`), written only by `scripts/curation.py`:
   - `abi:display_label` on a person: the name they are shown under;
   - `abi:mergedInto` (with `owl:sameAs`) from a duplicate to the person kept;
   - `abi:profile_slug` on both, since the tables are keyed by slug;
   - a `prov:Activity` per change: what, whom (`prov:used`), who (`dcterms:creator`),
     when (`prov:endedAtTime`).
3. **Applied on read.** The workspace's store is curated after the datasets are merged
   (`apply_curation`): labels replaced, the duplicate's row folded into the person kept,
   section rows united without repeats, connections re-pointed without self-connections,
   and a merged slug resolving to the person kept. A request never waits for the
   curation graph once a process has read it: the copy kept is answered, and after 5 s
   a background read replaces it. Only the decisions are read (labels, names, merges,
   slugs), never the `prov:Activity` history, which grows with every edit. A write
   replaces the copy at once in the process that made it.
4. **Who may curate.** A viewer who may write at least one of the workspace's people
   graphs (Nexus's `GraphAccessScope.writable`). A supplementary graph (one's own
   LinkedIn graph) does not count. Outside a workspace the directory is read-only.
5. **Imports keep merges.** `curation.read_import_redirects` gives the pipeline's
   `merged_people` (duplicate IRI -> person kept), so the next import writes the person
   kept instead of recreating the duplicate.

## Consequences

- An edit or a merge in one workspace does not change what another workspace shows. The
  same person curated in two workspaces is curated twice.
- The graph view and the SPARQL runner of a profile query the imported graphs: they show
  the person kept by their own triples and the source's label, not the curated ones.
- Another API worker sees a change after about 5 s (the background read included).
- Loading the directory and deciding whether its viewer may curate it ask Nexus for the
  same access scope; a request asks once.
- Existing data: labels are unchanged and the curation starts empty.
  `scripts/backfill_profile_names.py` states `linkedin:profile_name` for connections
  imported before it existed; datasets get `profile_name` and `iri` at their next sync.
  A merge needs the person's IRI. For a dataset written before `people.iri` existed,
  it is one indexed lookup in the triple store over the workspace's graphs
  (`curation.find_person_iri`), never a load of the graphs.
- An instance's import workflow (for example Bob's `LinkedInConnectionsImportWorkflow`)
  must pass `merged_people` to keep merges across imports.
