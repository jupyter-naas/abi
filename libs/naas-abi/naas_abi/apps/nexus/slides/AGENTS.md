# Slides deck contract

What a Nexus Slides deck is, and what it must satisfy before it is saved. Decision: [docs/adr/20261222_nexus_slides_deck_contract.md](../../../../../../docs/adr/20261222_nexus_slides_deck_contract.md) (epic #2201, #2202).

## Purpose

`deck.json` is the source of truth of a deck: each slide is a layout and the values of its slots. The agent and the editor write values, never HTML or CSS; the HTML, PPTX and PDF are derived from it. Layouts place fixed boxes on a 1280×720 canvas, and one spec per layout drives the checks, the render (#2204) and the PPTX placeholders (#2208).

Three levels of checks return one report:

1. **schema** (`check_schema`), on every tool call and write: the strict model built from the specs (known layout, slots and value types, required slots, item counts, the Markdown subset), then the capacities of the deck's theme.
2. **structure** (`check_structure`), on every write: the deck as an RDF graph against SHACL structure shapes (also: exactly one cover, first; the agenda lists the section titles in order; unique slide titles; alt text on every image).
3. **render**, on every save: headless Chromium measurement and SHACL render shapes, #2205. Same report, `level: "render"`.

This package is shared: the Nexus API (`apps/api`) and the agent tools (`naas_abi/tools/slides_tools.py`, `naas_abi/agents/slides/`) import it, as they import `apps/nexus/sheets`. It imports neither.

## Files

| File | What it holds |
|---|---|
| `layouts/<id>/layout.yaml` | One authored spec per layout. The four here (cover, agenda, section, one-column) are samples for the fixtures; #2204 replaces them with the measured base layouts. |
| `layouts/<id>/capacities/<theme>.json` | Capacities measured for a theme (#2204 writes them). |
| `spec.py` | The spec format (`LayoutSpec`, `SlotSpec`, `SlotKind`, `LayoutRole`) and `load_catalog`. |
| `capacities.py` | Spec capacities overridden by a theme's measured ones (`resolve_capacities`, `read_measured_capacities`). |
| `markdown.py` | The Markdown subset (`check_inline`, `check_block`) and `plain_text`, what capacities count. |
| `deck.py` | `DeckDocument` (any deck), `deck_model` (the strict model, built from the specs), `deck_json_schema`. |
| `graph.py` | `deck_graph`: `deck.json` as RDF, and the namespaces. |
| `shapes.py` | `structure_shapes` (SHACL) and `layout_individuals` (TTL), generated from the specs. |
| `schema_check.py`, `structure_check.py` | Levels 1 and 2: from model errors and SHACL results to violations. |
| `report.py` | `Violation`, `Report`: the report every level returns. |
| `port.py`, `adapters/secondary/pyshacl_engine.py` | `ShaclEnginePort` and its pyshacl adapter. |
| `contract.py` | `DeckContract` (`validate`, `check_schema`, `check_structure`, `json_schema`), `default_contract`, `contract_for_theme`. |
| `generate.py` | Writes `generated/` (`deck.schema.json`, `structure_shapes.ttl`, `layouts.ttl`); `--check` exits 1 when one is stale. |
| `tests/fixtures/` | `valid_deck.json`, and `structure/<rule>.json`: a deck and the exact report it gets, one per structure rule. |

The classes and properties are in the presentation ontology, `naas_abi/ontologies/modules/PresentationOntology.ttl` (`pres:`, `http://ontology.naas.ai/presentation/`).

## API

```python
from naas_abi.apps.nexus.slides import contract_for_theme

contract = contract_for_theme("default")
# deck: a dict, or the JSON text
report = contract.validate(deck)
# On failure, one line per violation for the agent:
# slide s4, slot body: 612 characters, capacity 480
message = report.text()
# {"ok": false, "violations": [{"level", "rule", "message", "slide", "slot", ...}]}
payload = report.to_dict()
# deck.json's JSON Schema, x-capacity on each slot
schema = contract.json_schema()
```

`deck.json`: `{"version": 1, "theme": "<id>", "slides": [{"id", "layout", "slots": {...}, "notes"?}]}`. Slot values by kind: `title`, `subtitle`, `lead`, `figure`, `caption` take one line of inline Markdown; `text` takes paragraphs and `- ` bullets; `bullets` a list of inline items; `image` `{"src": <drive path>, "alt": <text>}`; `table` a list of rows of cells. Inline Markdown is `**bold**`, `*italic*`, `[link](https://…)`, nothing else.

Rules (`Violation.rule`): `format`, `duplicate-id`, `type`, `markdown` (schema only); `unknown-layout`, `required`, `unknown-slot`, `min-items`, `max-items`, `capacity` (both levels); `cover`, `agenda`, `unique-title`, `image-alt` (structure). `item` counts from 1.

A layout's `role` (cover, agenda, section, content, closing) is what the deck rules read: a new layout needs no new rule. Capacities count what a reader sees: Markdown markup and link targets are not counted.

## Tests

```bash
env -u VIRTUAL_ENV uv run pytest libs/naas-abi/naas_abi/apps/nexus/slides libs/naas-abi/naas_abi/ontologies/modules/PresentationOntology_test.py
python -m naas_abi.apps.nexus.slides.generate --check
```

`generate_test.py` fails when a generated file is stale; the `slides-contract` job of `.github/workflows/pull_request.yml` runs both.

## How to add a layout

1. Write `layouts/<id>/layout.yaml`: `id` (the folder's name, kebab-case), `name`, `description`, `role`, `pptx_layout` (the slide layout's name in the master), and `slots` in reading order. Each slot: `kind`, `required`, `min_items`/`max_items` (bullets, table), `capacity` (characters, per item for a list; text kinds and lists only), `box` (`x`, `y`, `w`, `h` in px, inside 1280×720) and `pptx` (`type`, an OOXML placeholder type, and `idx`, unique in the layout). Slot names are snake_case; a layout has at most one `title` slot, an agenda exactly one `bullets` slot, a section a `title` slot.
2. Run `python -m naas_abi.apps.nexus.slides.generate` and commit `generated/`.
3. Measure its capacities for each theme (#2204) into `layouts/<id>/capacities/<theme>.json`: `{"theme": "<theme>", "slots": {"<slot>": <characters>}}`.
