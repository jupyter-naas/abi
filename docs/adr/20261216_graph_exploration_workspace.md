# Graph exploration workspace in the knowledge graph page

- **Status:** Accepted
- **Date:** 2026-12-16
- **Context:** epic #2023 (sprint 1: #2024, #2025, #2026)

## Context

A knowledge graph opens in tabs (Overview, Network, Individuals, Details). Network drew one page of
individuals and their relations; Overview showed four counts and the instances. People need to see
what a graph is made of and to move through it from an individual, without the browser ever
loading the whole graph, and with nothing simulated when the data is not there.

## Decision

1. **Aggregates come from the read model.** The graph's snapshot (#1737) also records its relation
   types (count per predicate) and its class links (relations summed per pair of classes, 500 at
   most). The overview returns them as `relation_types` and `class_links`, null for a snapshot
   computed before them. Opening a graph runs no new query.
2. **Neighbours are read one step at a time, bounded.** `POST /explorer/neighbors` (and its
   platform twin) returns an individual's distribution by direction and predicate, then pages of
   at most 100 neighbours, in the graphs the caller may read. The browser keeps the budgets: 50
   neighbours loaded at once, 100 per page, 500 individuals per canvas, labels hidden above 150
   relations.
3. **Network is a workspace with four modes** (Explore, Clusters, Paths, Timeline) over one
   exploration state, kept per graph in the browser tab (session storage) and named in the URL
   (`mode`, `seedClass`, `focus`, `within`).
4. **Clusters are real groups**: BFO categories, then classes, sized by their individuals and linked
   by the summed class links. No community detection runs.
5. **Timeline says what it waits for** (#2028: an inventory of temporal properties) instead of
   drawing anything.
6. **No new dependency.** React Flow draws the 2D canvases; three.js (already a dependency) draws the
   3D universe, loaded with its own chunk when the Overview shows it, with a 2D view without WebGL.
   Positions come from deterministic force layouts and are labelled as such.
7. **Paths are searched on the server, within bounds** (#2027). `POST /explorer/paths` (and its
   platform and organization twins) grows from both ends, one hop at a time, always on the side that costs less to
   read, in the graphs the caller may read. The caller sets the depth (3, at most 5), the number
   of paths (10, at most 50), the direction, the predicates, the links above which an individual
   is a hub and is not crossed (200, 0 crosses them all), the links followed from one individual
   (200) and the time (10 s, at most 30); one search reads 50,000 links at most. SPARQL property
   paths were set aside: they return neither the individuals nor the triples between the ends,
   and stores do not bound them. What cut a search is in the answer (`limits`, `hubs`) and on the
   screen: no path found within limits is not said to be no path. A path is a chain of asserted
   triples, and the screen says that it is not a causal link.

## Consequences

- Class links and relation types appear for a graph at its next count refresh; until then the
  Overview and Clusters say so.
- The aggregates cost one extra grouped query per graph refresh; the class pairs are capped.
- A timeline and other scopes (connected knowledge, workspace) need server work
  before their modes can open.
