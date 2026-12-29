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
5. **Timeline shows the dates the graph carries, and nothing else** (#2028).
   - *Inventory.* The graph's snapshot also records its temporal properties (`temporal`): for each
     class, the properties that carry dates, their count, first and last, and the ways a date is
     reached (a literal on the individual, or on the temporal region it occupies). No page counts them.
   - *Kinds kept apart.* A date is a `start`, an `end`, an `event`, or `recorded` (when the data was
     asserted, created or imported). A recorded date is listed in the inventory and never places
     anything on the timeline. The kind comes from the property's IRI (known ones, then its words).
   - *The temporal regions lead.* By default only the temporal region an individual occupies (BFO)
     places it: its bounds are stated, not read from a name. Two options, off by default, add the
     dates the individuals hold themselves (`abi:hire_date`), then, as a last resort, when those
     without any other date were recorded (a hollow mark in "No known date", that no period counts).
     The panel lists the properties of the options that are on.
     An individual whose own dates are left out is never listed as undated. The network places its
     neighbours by the same dates: without the option, one with dates of its own alone is drawn as
     having no dated temporal region. A graph no region dates offers its own dates in one click.
   - *Placed by the server.* `POST /explorer/timeline` (and its platform and organization twins)
     returns pages of individuals of the graphs the caller may read, latest first, with their dates
     and their place against a period: `in`, `maybe` or `out`. A date is every moment it may mean
     ("2020" is a year), a side that is not stated leaves the answer at `maybe`, and an individual
     without a date has no place: it is neither active nor inactive, and is listed in its own group.
   - *Temporal network.* The network of the individuals whose dates allow the day or period asked
     for. A neighbour whose dates rule it out is left out and counted; one that may stand, or has no
     date, is drawn with its own outline. A relation is a plain triple and carries no date: its
     validity is that of the individuals it links, and the graph's temporal processes state it.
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
- The graphs counted before the temporal inventory are counted again once, at the next start
  (`GRAPH_STATS_VERSION`); until then Timeline reads their dates from the graph, still places the
  individuals and says that the dates were not counted.
- Other scopes (connected knowledge, workspace) need server work before they can open.
