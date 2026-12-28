# Nexus Slides deck contract: deck.json, layout specs, three levels of checks

- **Status:** Accepted
- **Date:** 2026-12-22
- **Issues:** epic #2201, #2202 (this contract); #2203 to #2210 build on it

## Context

Nexus Slides stored a free-form `deck.html` that the Slides agent wrote directly. Nothing checked it
but regex guards in the agent tools: no ontology, no schema, no shapes. Three layouts were known by
convention (`cover`, `section-divider`, `content`). Exports were drawn in the browser, the PPTX shape
by shape at hard-coded coordinates, with no master, layouts or placeholders. Each deck was a branch of
one platform-wide repository, and a Coder sidecar became a second source of truth.

The epic decided, on 2026-12-22, what replaces it: a deck is data checked before it is saved, its
positions belong to layouts, its PPTX is native, and its source lives in the workspace's Code
repository. This ADR records the contract every later issue builds on.

## Decision

### D1: `deck.json` is the source of truth

```json
{"version": 1, "theme": "default", "slides": [
  {"id": "s1", "layout": "cover", "slots": {"title": "Q3 review"}, "notes": "…"}
]}
```

- A slide is a layout and the values of its slots, nothing else. The agent and the editor write
  values; they never write HTML or CSS. HTML, PPTX and PDF are derived from `deck.json` and the
  theme.
- A slide's `id` is stable: moving it, editing it or changing its layout keeps it. Reports, history
  and the editor's selection point at it.
- Slot values by kind: `title`, `subtitle`, `lead`, `figure` and `caption` take one line of inline
  Markdown; `text` takes paragraphs and `- ` bullets; `bullets` takes a list of inline items; `image`
  takes `{"src": <path in the workspace drive>, "alt": <text>}`; `table` (a placeholder until the
  table layouts of phase 2) takes rows of cells.
- The Markdown is a subset: `**bold**`, `*italic*`, `[links](https://…)` (http, https, mailto) and,
  in a text slot, paragraphs and bullets. No headings, quotes, numbered or nested lists, code, tables,
  rules, images or HTML: what the layout does not place, the value cannot bring.
- Existing decks stay `deck.html`, read-only, with no migration (#2206).

### D2: positions belong to the layout, one authored file per layout

- A layout places fixed boxes on a 1280×720 canvas (16:9). Each box is a slot: its kind, whether it
  is required, its item counts, its capacity, its box and the PPTX placeholder (OOXML type and `idx`)
  that carries it. The slot order is the reading order of the HTML and of the PPTX.
- One file per layout, `apps/nexus/slides/layouts/<id>/layout.yaml`, never one registry for all:
  layouts are authored in parallel (#2204), and a shared file would be the merge bottleneck. A
  layout's role (`cover`, `agenda`, `section`, `content`, `closing`) is what the deck rules read, so a
  new layout needs no new rule.
- From the specs, `python -m naas_abi.apps.nexus.slides.generate` writes the JSON Schema of
  `deck.json`, the SHACL structure shapes and the layouts as individuals (TTL). The Pydantic model is
  built from the specs at load, not generated as code, so that a tenant's own layouts
  (`slides_template_sources`, #2204) get the same checks. A test fails when a committed file is stale,
  and the `slides-contract` job of the pull request workflow runs it with `--check`.

### D3: capacities are measured per theme and attach next to the spec

- A slot's capacity is the number of characters a reader sees (Markdown markup and link targets are
  not counted), per item for a list. It is measured in Chromium per layout and theme, minus 5 %
  (#2204), and written to `layouts/<id>/capacities/<theme>.json`:
  `{"theme": "<theme>", "slots": {"<slot>": <characters>}}`. The spec's `capacity` is the fallback.
- One resolved table feeds the three places capacities are read: the schema check, the JSON Schema
  (`x-capacity` on each slot) and the shapes (`sh:maxLength`). A measured slot the spec does not count
  is refused: the measurement is stale.
- Text over capacity is refused, never shrunk.

### D4: three levels of checks, one report

1. **Schema**, on every tool call and every write: the strict model (known layout, the layout's
   slots and no other, value types, required slots, item counts, the Markdown subset), then the
   theme's capacities. About 0.5 ms on a 20-slide deck.
2. **Structure**, on every write: `deck.json` mapped to an RDF graph, checked against the SHACL
   structure shapes: known layout (`sh:class`), required slots (`sh:minCount`), item counts
   (`sh:maxCount`), capacities (`sh:maxLength`), no unknown slot (`sh:closed`), exactly one cover and
   first, the agenda lists the section dividers' titles in order, unique slide titles, alt text on
   every image. The deck rules are SHACL-SPARQL and read roles and slots from the layout individuals.
3. **Render**, on every save, blocking (#2205): headless Chromium measures each slot, and SHACL
   render shapes check the measurement graph.

A write that fails is rejected with the report. Every level returns the same report: one violation
per problem with `level`, `rule`, `slide` (its id), `slot`, `item` (from 1), `limit`, `actual` and a
one-line `message` (`slide s4, slot body: 612 characters, capacity 480`). The agent gets the messages
as its tool error; the editor places each violation on its slide. #2205 adds `level: "render"` and
its own rules, nothing else changes.

### D5: the ontology classifies a deck and a slide as content

- The presentation ontology (`naas_abi/ontologies/modules/PresentationOntology.ttl`, namespace
  `http://ontology.naas.ai/presentation/`) is BFO-aligned through ABI and CCO: `pres:Deck` and
  `pres:Slide` are `abi:DocumentContentEntity` (a generically dependent continuant); `pres:Layout`,
  `pres:Slot` (and its kinds: title, subtitle, lead, text, bullets, image, figure, caption, table
  placeholder) and `pres:Theme` are prescriptive information content entities (CCO directive ICE):
  they prescribe a slide.
- The marketplace PowerPoint ontology classes `ppt:Slide` as an information bearing entity. Both
  hold, for different things: a slide of a `.pptx` file is a bearer, and the `pres:Slide` is the
  content it carries, the same content `deck.json`, the HTML render and the PDF carry. The contract
  needs the content classification, since one deck has several carriers and `deck.json` is the one of
  record. The marketplace module is not changed here; aligning it (`ppt:Slide` bears a `pres:Slide`,
  and `ppt:Presentation`, a content entity whose parts are bearers today, as a `pres:Deck`) is a
  follow-up of that module.
- Layout individuals and the shapes live with the contract (`apps/nexus/slides/generated/`), not in
  the engine's ontologies: the engine does not load them into the triple store, and decks are not
  stored there.

### D6: SHACL engine: pyshacl

- `pyshacl` (0.40) is a dependency of `naas-abi`. It is the reference implementation in Python, on
  rdflib that ABI already uses, with SHACL Core, SHACL-SPARQL and the SPARQL targets of SHACL-AF; the
  render shapes of #2205 run on it too. `naas_abi_core.utils.ontology_checker` already probed for it.
  It adds five small packages (`pyshacl`, `owlrl`, `prettytable`, `wcwidth`, `html5rdf`), no
  advisory.
- Considered: porting a small SHACL Core evaluator. It would cover the per-slot rules, but the deck
  rules need SPARQL constraints, and a home-made evaluator is a second implementation to keep right.
- Measured cost, on a 20-slide deck (cover, agenda, five sections, thirteen content slides), on the
  development host (12 vCPU AMD EPYC): **structure check 0.19–0.20 s median, 0.33 s at worst over
  ten runs; the first check of a process about 0.3 s** (pyshacl's import and the shapes' parse).
  rdflib's SPARQL engine is the cost. The deck rules run once per deck, or once per agenda, not once
  per slide (pyshacl parses a SPARQL constraint again for each focus node), and the unique-title rule
  joins two lists of titles rather than walking every pair of slides: the first version took 1.7 s.
- The engine sits behind `ShaclEnginePort`: an evaluator can replace pyshacl without touching the
  shapes or the report.

### D7: where each artefact lives

| Artefact | Where |
|---|---|
| The contract (specs, generators, checks) | `libs/naas-abi/naas_abi/apps/nexus/slides/`, imported by the Nexus API and the agent tools, as `apps/nexus/sheets` is |
| The presentation ontology | `libs/naas-abi/naas_abi/ontologies/modules/PresentationOntology.ttl` |
| A deck's source (`deck.json`, `project.json`) | The workspace's Code repository, `slides/<deck>/`, one branch per deck, merged into the default branch when published (#2209) |
| Theme overrides | The same repository, `assets/slides/theme/` |
| Exports (HTML, PPTX, PDF) and images | The workspace drive, `operations/slides/<deck>/` (latest at the root, earlier under `versions/<semver>/`, images under `assets/`), never in git (#2208, #2209) |

The workspace repository is shaped like an ABI module. A deck never goes under `ontologies/`: once
the module is merged into a project, everything there is loaded as an ontology.

### D8: linking a workspace to GitHub publishes by pull request, with no mirror and no submodule

A workspace can be linked to a GitHub repository and a target folder (#2210). Publishing copies the
workspace module folder (decks, theme, layouts) into that folder on a review branch and opens a draft
pull request; publishing again updates the same branch. There is no mirror of the workspace
repository and no submodule: either would tie the platform repository's history to every workspace,
push each deck's branches into it, and leak work in progress. A pull request keeps a person's review
between a workspace and the project.

As built (#2210, `services/github_link`): the link is the repository and the folder on the workspace,
the token a workspace secret; what is sent is `slides/` and `assets/slides/` of the workspace
repository's default branch, which are pruned in the folder while the rest of it stays the
project's; the review branch is `nexus/<workspace slug>`, made from the repository's default branch.

## Consequences

- No route or tool takes raw HTML for a v2 deck: the agent's tools write slot values (#2206), and a
  value too long is shortened or moved to a roomier layout, never shrunk.
- A new layout is a folder: its spec, then `generate`; its capacities per theme come from the
  measurement tool (#2204). A theme change re-measures capacities (#2203, #2204).
- The four layouts in `layouts/` are samples for the contract's fixtures; #2204 replaces them with the
  fourteen base layouts.
- A deck that fails the schema check is not checked for structure (`validate` stops at the first
  failing level); `check_structure` alone runs on any deck, which is how the structure fixtures test
  each rule.
- The structure check costs about 0.2 s per write on a 20-slide deck; the render check of #2205 has a
  budget of about 3 s.
- Tests: `apps/nexus/slides/**/*_test.py` (a valid deck passes; each structure rule has a fixture
  under `tests/fixtures/structure/` with its exact report) and
  `ontologies/modules/PresentationOntology_test.py`.
