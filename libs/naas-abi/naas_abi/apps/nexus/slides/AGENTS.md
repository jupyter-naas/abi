# Slides deck contract

What a Nexus Slides deck is, what it must satisfy before it is saved, how it is drawn and exported. Decisions: [docs/adr/20261222_nexus_slides_deck_contract.md](../../../../../../docs/adr/20261222_nexus_slides_deck_contract.md) (epic #2201, #2202), [docs/adr/20261222_nexus_slides_base_layouts.md](../../../../../../docs/adr/20261222_nexus_slides_base_layouts.md) (#2204: grid, elements, render, measured capacities), [docs/adr/20261223_nexus_slides_render_check.md](../../../../../../docs/adr/20261223_nexus_slides_render_check.md) (#2205: the render check, sealed Chromium, a theme's capacities) and [docs/adr/20261223_nexus_slides_exports.md](../../../../../../docs/adr/20261223_nexus_slides_exports.md) (#2208: HTML, native PPTX, PDF, the parity gate).

## Purpose

`deck.json` is the source of truth of a deck: each slide is a layout and the values of its slots. The agent and the editor write values, never HTML or CSS; the HTML, PPTX and PDF are derived from it. Layouts place fixed boxes on a 1280×720 canvas, and one spec per layout drives the checks, the render (#2204) and the PPTX placeholders (#2208).

Three levels of checks return one report:

1. **schema** (`check_schema`), on every tool call and write: the strict model built from the specs (known layout, slots and value types, required slots, item counts, the Markdown subset), then the capacities of the deck's theme.
2. **structure** (`check_structure`), on every write: the deck as an RDF graph against SHACL structure shapes (also: exactly one cover, first; the agenda lists the section titles in order; unique slide titles; alt text on every image).
3. **render** (`check_render`), on every save: the deck rendered and measured in a sealed headless Chromium, the measurements an RDF graph checked by SHACL render shapes. Same report, `level: "render"`. It runs when the contract has a renderer (`DeckContract(renderer=RenderCheck(theme))`), so levels 1 and 2 need no browser.

This package is shared: the Nexus API (`apps/api`) and the agent tools (`naas_abi/tools/slides_tools.py`, `naas_abi/agents/slides/`) import it, as they import `apps/nexus/sheets`. It imports neither. The one write path that applies the checks and commits is the API's (`services/slides/workspace.py`, [docs/adr/20261223_nexus_slides_write_path.md](../../../../../../docs/adr/20261223_nexus_slides_write_path.md)).

## Files

| File | What it holds |
|---|---|
| `layouts/<id>/layout.yaml` | One authored spec per layout: the nineteen base layouts (cover, cover-image, agenda, section, title-subtitle, frame, one-column, two-columns, comparison, three-columns, four-cells, text-picture, key-figures, workflow, graph, org-chart, profile, closing, blank). |
| `layouts/<id>/slide.html` | The layout's locked template: it only places elements (`{{ slot("<slot>", "<element>") }}`) in the boxes of its spec. |
| `layouts/<id>/capacities/<theme>.json` | Capacities measured for a theme (`measure.py --write`). |
| `chrome.py` | The grid (12 columns, 48 px margins, 24 px gutter) and the master chrome: footer row, logo, tab bar (`TAB_BAR`, `tab_box`, `MAX_TABS`), the section number's box, which role shows what, the footer placeholders' idx, the padding of an item's box. |
| `connectors.py` | The links of a structured layout's presets as polylines (`preset_links`, `preset_geometry`): the render's SVG and #2208's native connectors. |
| `elements/elements.html`, `elements/<element>.css` | The element bank: title, display, lead, text, bullets, heading, figure, label, caption, picture, logo, entries (agenda), quote, cards, and the structured ones (flow, nodes, org, rows: `structured.css`). Each reads only the theme's `--slide-*` roles. |
| `themes.py`, `themes_fixtures/contrast.json` | The built-in themes every layout is measured and checked on, as `slides.theme` models: `default` (`theme/default.json`) and `contrast` (dark, serif headings); `as_theme` reads a `Theme`, a built-in id or a `theme.json` dict. |
| `render.py` | `render_deck_html`: deck.json and a theme to one sealed HTML document; `render_slides`, `render_document`, `agenda_entries`, `sync_agenda`. |
| `browser.py` | Headless Chromium (Playwright), sealed (`launch`, `sealed_context`, `open_document`, `SEALED_POLICY`, `browser_env`, `sandboxed`), never as root (`browser_user`, `launch_options`: as root, through the image's `slides-chromium` as the user `chromium`); `OVERFLOW_JS` / `overflows`: the one overflow rule. Tests: `browser_test.py` (the launch decision, the script). |
| `slides-chromium` | The script a root process starts Chromium through, as the user `chromium` (`browser.AS_USER_SOURCE`): the one copy, installed at `/usr/local/bin/slides-chromium` by the repository's root API image (`.deploy/docker/images/Dockerfile`) and the CLI's (`libs/naas-abi-cli/naas_abi_cli/cli/slides_chromium.py`). Tests: `browser_test.py`, `tests/unit/test_slides_chromium_image.py`. |
| `chromium-seccomp.json` | The seccomp profile of the container that runs the Nexus API (#2281): Docker's default profile, then three rules (`clone` and `unshare` with the user, PID and network namespace flags) so the browser sandboxes itself. The one copy: the root `docker-compose.yml` points at it, `abi deploy local` and `abi deploy dokploy` copy it to `.deploy/docker/` (`libs/naas-abi-cli/naas_abi_cli/cli/slides_chromium.py`). Why each rule, what was measured, how to upgrade a deployment: the render check ADR, D9. Tests: `tests/unit/test_slides_seccomp_profile.py`. |
| `render_check.py`, `render_check.js` | Level 3: `RenderCheck` / `check_render`, the measurement script, `measurement_graph`, `render_shapes`, `RenderCache`. |
| `theme_capacities.py` | `capacities_for_theme`: a theme's capacities, committed, stored (`CapacityStorePort`) or measured once; `DirectoryCapacityStore` (development, tests), `MemoryCapacityStore`, `capacity_key`. |
| `adapters/secondary/object_storage_capacity_store.py` | `ObjectStorageCapacityStore`: `CapacityStorePort` on the platform's object storage (`naas_abi/nexus/slides/capacities/<key>.json`, as `api`), the Nexus API's, shared by every replica. |
| `adapters/secondary/chromium_pool.py` | `ChromiumPool`, `default_pool`: `SealedBrowserPort` on warm browsers, one thread each. |
| `testing.py` | `CleanBrowser`, `MissingBrowser`, `MeasuringBrowser`: sealed browsers for tests without Chromium. |
| `samples.py`, `measure.py` | The sample text, and `measure_capacities` / `write_capacities` and their CLI. |
| `gallery.py` | The stress gallery: every layout at 100 % of its capacity, its check and its captures. |
| `spec.py` | The spec format (`LayoutSpec`, `SlotSpec`, `SlotKind`, `LayoutRole`) and `load_catalog`. |
| `capacities.py` | Spec capacities overridden by a theme's measured ones (`resolve_capacities`, `read_measured_capacities`). |
| `markdown.py` | The Markdown subset (`check_inline`, `check_block`) and `plain_text`, what capacities count. |
| `deck.py` | `DeckDocument` (any deck), `deck_model` (the strict model, built from the specs), `deck_json_schema`. |
| `graph.py` | `deck_graph`: `deck.json` as RDF, and the namespaces. |
| `shapes.py` | `structure_shapes` (SHACL) and `layout_individuals` (TTL), generated from the specs. |
| `schema_check.py`, `structure_check.py` | Levels 1 and 2: from model errors and SHACL results to violations. |
| `report.py` | `Violation`, `Report`: the report every level returns. |
| `port.py`, `adapters/secondary/pyshacl_engine.py` | `ShaclEnginePort` and its pyshacl adapter; `SealedBrowserPort` (`evaluate`, `run`); `CapacityStorePort` (`get`, `put`). |
| `contract.py` | `DeckContract` (`validate`, `check_schema`, `check_structure`, `json_schema`), `default_contract`, `contract_for_theme`. |
| `operations.py` | What a writer does to a deck, pure (#2206): `add_slide`, `set_slots` (None clears), `change_layout` (maps values, `LayoutChange.dropped`), `move_slide`, `reorder`, `duplicate_slide`, `delete_slide`, `new_slide_id` (next free `s<n>`, ids stable), `outline`, `slide_changes` (per-slide diff), `layout_catalogue` (structured, the editor) and `layout_brief` (one line per slot, the agent). Validity is the contract's. |
| `export_port.py` | `DeckExportPort.export(DeckRef, format) -> drive path`, `set_deck_exporter` / `deck_exporter`; the API registers its export service at start (`services/slides/agent.py`, `WorkspaceDeckExporter`), else it refuses (`ExportUnavailable`). |
| `generate.py` | Writes `generated/` (`deck.schema.json`, `structure_shapes.ttl`, `render_shapes.ttl`, `layouts.ttl`) and `export/base.pptx`; `--check` exits 1 when one is stale. |
| `export/` | The exports (#2208): `service.py` (`DeckExporter`, `ExportFormat`, `DeckExport`), `master.py` (the PPTX master, `base.pptx`, `themed_package`), `writer.py` (`deck_to_pptx`, `PptxWriter`, `slide_contexts`), `styles.py` (each slot's element and theme roles), `runs.py` (Markdown to runs), `facts.py` (what the PPTX reads from the render), `chromium.py` (PDF, SVG to PNG, slide shots), `office.py` (`OfficeRendererPort`, `LibreOfficeRenderer`, PDF pages and words), `parity.py` (the gate), `stress.py` (the stress gallery as a PPTX). See Exports below. |
| Package data | Every file here the code reads (layouts, elements, `generated/`, `theme/*.json`, `themes_fixtures/`, `render_check.js`, `export/base.pptx`, `slides-chromium`) is listed under `[tool.setuptools.package-data]` in `libs/naas-abi/pyproject.toml`: `scripts/check_package_data.py` (in `make check-package-size`, CI's package-size job) fails when the wheel lacks one, tests and docs left out. |
| `tests/fixtures/` | `valid_deck.json`, `structure/<rule>.json` and `render/<rule>.json`: a deck and the exact report it gets, one per rule. |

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

`deck.json`: `{"version": 1, "theme": "<id>", "slides": [{"id", "layout", "slots": {...}, "notes"?}]}`. Slot values by kind: `title`, `subtitle`, `lead`, `heading` (a box's heading), `figure`, `caption` take one line of inline Markdown; `text` takes paragraphs and `- ` bullets; `bullets` a list of inline items; `image` `{"src": <drive path>, "alt": <text>}`; `table` a list of rows of cells; `choice` one of its `choices`; `items` a list of objects with the slot's `fields` (each one line of inline Markdown); `tree` an object with the fields and `children` (two levels down at most). Inline Markdown is `**bold**`, `*italic*`, `[link](https://…)`, nothing else.

Rules (`Violation.rule`): `format`, `duplicate-id`, `type`, `markdown` (schema only); `unknown-layout`, `required`, `unknown-slot`, `min-items`, `max-items`, `capacity` (both levels); `cover`, `agenda`, `unique-title`, `image-alt` (structure); `overflow`, `clipped`, `font-floor`, `outside`, `overlap`, `image-resolution`, `footer` (render). `item` counts from 1.

A layout's `role` (cover, agenda, section, content, closing) is what the deck rules read: a new layout needs no new rule. Capacities count what a reader sees: Markdown markup and link targets are not counted.

## Render check (#2205)

```python
from naas_abi.apps.nexus.slides.render_check import RenderCheck

check = RenderCheck(theme, assets=resolve)       # the process's Chromium pool
report = check.check(deck, base=saved)           # only the slides that changed are measured
# slide s4, slot body: text overflows its box by 18 px; shorten it or pick a roomier layout
contract = DeckContract(catalog, capacities_for_theme(theme), renderer=check)
report = contract.validate(deck, base=saved)     # levels 1, 2, 3
```

- **Rules**: `overflow` (text past the top or bottom of a fit box, its scroll height included) and `clipped` (past a side), `font-floor` (under `type_scale.floor_pt`, chrome aside), `outside` (a slot's area out of `chrome.BODY`), `overlap` (two slots, items or chrome pieces), `image-resolution` (a picture's pixels per CSS px under 1), `footer` (the layout's footer not shown). Limits and reasons: the ADR. A field is reported once (its item counts it by its box); a tab on its section divider.
- **Sealed**: scripts off, every request aborted but the document (`DECK_URL`, under `SEALED_POLICY`), a dead proxy, the sandbox on (`SLIDES_CHROMIUM_SANDBOX=0` to run without, development only), a minimal environment. **Never as root**: a root process (the Nexus API in `.deploy/docker/images/Dockerfile`, which `abi stack start` builds, or in a CLI project's image) starts the browser as the system user `chromium` through `slides-chromium` (this folder's, the one copy, which those images install at `/usr/local/bin/slides-chromium`; `setpriv`, Playwright's pipes kept, the launch's profile given to the user and used as its home, only when it is a directory right in the temporary folder, no `.`, `..` or symlink), or refuses to launch when the drop fails. Its sandbox then needs user namespaces, which Docker's default seccomp profile forbids: there the browser runs as `chromium` without it, logged at every launch; a container started with `chromium-seccomp.json` (`security_opt: seccomp=<path>`, set on the `abi` service of every compose file the repository and the CLI ship) gets the sandbox, each renderer in its own namespaces. **Not root** (an API image running as its own user, such as the published `docker/images/Dockerfile.linux.x86_64`, user `abi`; a developer's machine), the same policy: the sandbox first, then, when this process may not create user namespaces (`user_namespaces()`: the kernel's switches, then an `unshare --user --map-root-user` probe, once; never read from a crash), without it, as the process's user, logged at every launch; when it may and the sandbox still fails, the launch is refused (`NO_SANDBOX`). A root process without that user (a developer's container) runs it as root without the sandbox, logged. The ADR (D3) has what was verified and how.
- **Incremental**: a slide's key is a hash of its rendered `<section>` (values, template, number, tab bar, agenda, resolved pictures), the head and the section ids; known keys come from `RenderCache` or, with `base`, are not measured. `base` is trusted as measured on this check: pass it only when its `measurement_stamp` (deck, theme measurement fingerprint, layouts and check) is the one recorded when it was checked, as the Nexus write path does (`project.json` › `render_check`).
- **Without Chromium** `check` raises `BrowserUnavailable`; the API answers 503 (`slides_render_check: optional` in development).
- **A theme's capacities** (`capacities_for_theme`): a built-in theme's when the fonts and sizes are the same, else read from the store by fingerprint, else measured once and written there. The Nexus API's store is the object storage (`ObjectStorageCapacityStore`): one replica measures, the others read. Two that miss the same key at once both measure and write the same value (the measurement is deterministic), so there is no lock; a failing storage costs a measurement, never a save.

## Structured slots and presets

A workflow's steps, a graph's boxes, experiences (`items`) and an organization chart (`tree`) are placed by **presets** of the layout, never freely: a preset serves a count of items (`count`), or a tree's shape (`children` under the root, at most `grandchildren` under each), and, when the slot has `arranged_by`, one value of the layout's choice slot (a graph: `hub`, `chain`, `grid`). It declares each item's box (`"1"`, `"2"`… or `"root"`, `"1"`, `"1.2"`…) and the links it draws (`links` for items; a tree links each person to its parent). `SlotSpec.preset_for(value, choice)` picks it; a value no preset places is refused (rule `arrangement`, with the shapes the layout has). Each field has a capacity per preset (`capacities/<theme>.json`: `"steps": {"row-3": {"label": 26, "text": 87}, …}`), checked at both levels: the schema check, and SHACL shapes whose SPARQL targets select the fields of the slides that preset places (`pres:arrangement "steps@row-3"`, added by `annotate_arrangements`). The PPTX draws them as native shapes and connectors from `preset_geometry` (#2208); an item's fields are its element's boxes, `[data-item] [data-field]` in the render. Editing (#2207) changes text and item counts (add, remove, reorder); the placement follows.

## A cover on a picture

`cover-image` (`backdrop: true` in its spec) covers the slide with its picture, then the chrome's scrim, always dark (`chrome.SCRIM`, `scrim_roles`: the darker of ink and background; opaque from y = 360 down, fading toward the top; its opacity `scrim_alpha(theme)` is the least that keeps the text at 4.5:1 over a white picture), then its text in the lighter of the two (`tone="inverse"`) and the dark logo. `pictures.py` draws the gallery's own pictures (a landscape, a light and busy one).

## Tab bar and section numbers

Derived from the section dividers, never written: the agenda's entries, a section's number (01, 02…, drawn by the master, `SECTION_NUMBER`) and the tab bar on top of the layouts whose spec says `tabs: true` (the content slides). The bar lists the sections (`tab_entries`, seven at most) with each one's `tab_label`, else its title; the current section's tab is drawn like an active browser tab, joined to the slide. Before the first section no tab is active (the bar stays, so the title band never moves); a deck without a section has no bar. A section whose title does not fit a tab and has no tab label is refused (rule `tab-label`): give it a shorter tab label. The tabs are native shapes per slide in the PPTX (`chrome.tab_box`).

## Render

```python
from naas_abi.apps.nexus.slides.render import RenderOptions, render_deck_html

html = render_deck_html(
    deck,  # deck.json, a dict
    "default",  # a built-in theme id, or a theme.json dict
    assets=resolve,  # drive path -> data: URI, or None (an empty tile with the alt text)
    options=RenderOptions(confidentiality="Confidential"),
)
```

`RenderOptions(editing=True)` is the editor's preview (#2207, [docs/adr/20261223_nexus_slides_editor.md](../../../../../../docs/adr/20261223_nexus_slides_editor.md)): every slot the layout places is drawn, an empty one as an empty box marked `data-empty` (an item's empty field too); never for a check or an export. `gallery.layout_samples(catalog, capacities)` is one sample slide per layout (the stress gallery's text at 40 % of each capacity), the editor's Insert gallery.

The document holds no script and fetches nothing. `<main class="deck">` holds one `<section class="slide" data-slide-id data-layout data-role>` of 1280×720 px per slide; each filled slot is a box `data-slot="<slot>" data-kind="<kind>" data-fit` at its spec's position, its text in the element's `[data-fill]` node; an agenda row is a `data-fit` box of its own; the chrome carries `data-chrome` (`logo`, `footer`, `footer-logo`, `confidentiality`, `slide-number`). Empty optional slots are not drawn. Section dividers are numbered by rank when their number is empty; an agenda lists the section dividers (`sync_agenda` writes them into its entries).

Rules for elements and layouts: every shape is square (no `border-radius`; `render_test.py` checks it); an element's stylesheet reads colours, fonts and type sizes from `--slide-*` roles only (`render_test.py` checks it), selectors start from its block (`.el-<name>`), and a rule on a reset tag is qualified with `.slide` so the reset does not win. A layout template places elements and sets nothing else.

## Capacities and the stress gallery

```bash
python -m naas_abi.apps.nexus.slides.measure [--theme default] [--write]   # about 1 s per theme
python -m naas_abi.apps.nexus.slides.gallery --out <dir>                    # captures, both themes
```

`measure_capacities(theme, catalog=None, page=None)` fills each counted slot in Chromium until its box overflows, minus 5 %: text as paragraphs and as bullets (the smaller kept), an agenda entry in its own row, a heading in its own font, each field of a structured slot in each preset (the smallest over its items), a tab label in a bar of seven tabs. `write_capacities` records the theme's `measurement_fingerprint`; `capacities_stale` (`slides.theme`) says when to measure again. A spec's `capacity` is the smallest measured one (`layouts_test.py` checks it). The stress gallery renders every layout with each slot at 100 % of its capacity; `tests/gallery_test.py` requires no overflow on both themes. Chromium is `SLIDES_CHROMIUM`, else an installed Chrome, else Playwright's (`playwright install chromium`); without one the gallery tests skip, unless `SLIDES_REQUIRE_CHROMIUM` is set (CI).

## Tests

```bash
env -u VIRTUAL_ENV uv run pytest --import-mode=importlib libs/naas-abi/naas_abi/apps/nexus/slides libs/naas-abi/naas_abi/ontologies/modules/PresentationOntology_test.py
# the theme alone
env -u VIRTUAL_ENV uv run pytest libs/naas-abi/naas_abi/apps/nexus/slides/theme
python -m naas_abi.apps.nexus.slides.generate --check
```

`generate_test.py` fails when a generated file is stale; the `slides-contract` job of `.github/workflows/pull_request.yml` runs both, with Chromium installed for the stress gallery and the render check (`tests/render_check_test.py`, `tests/sealed_render_test.py`, `adapters/secondary/chromium_pool_test.py`; `SLIDES_REQUIRE_CHROMIUM=1` makes them fail instead of skip).

## Exports (#2208)

```python
from naas_abi.apps.nexus.slides.export.service import DeckExporter
from naas_abi.apps.nexus.slides.export.office import LibreOfficeRenderer

exporter = DeckExporter(browser=default_pool(), office=LibreOfficeRenderer())
export = exporter.export(deck, theme, "pptx", slug="board-review", assets=resolve)
export.content, export.filename, export.media_type, export.parity   # parity: ParityReport
```

- **html** is `render_deck_html`; **pdf** Chromium's print of it (1280 × 720 px pages); **pptx** the native PPTX, then the parity gate when an office renderer is given (a report, never a refusal).
- **The master** (`master.py`): generated from the specs and the chrome, committed as `export/base.pptx` (`generate` writes it, `--check` fails when stale): 22 slide layouts (one per spec, named `pptx_layout`, plus 3 Office defaults), a placeholder per slot of its type and idx at its box, the footer's date, footer and slide number (idx 10–12) on the master and every layout, autofit off, zero insets. `themed_package(theme)` rewrites `theme1.xml`, the master and the layouts for a theme.
- **Text** inherits its placeholder's list style: theme fonts (`+mj-lt`, `+mn-lt`), the type scale's sizes, scheme colours (`styles.scheme_colour`: the muted ink is `tx1` with `satMod`/`lumMod`/`lumOff`). Runs carry bold, italic and hyperlinks only (`runs.py` reads the render's own `inline_html`/`block_html`). No `srgbClr` and no named font anywhere (`writer_test.py`).
- **Native shapes**, all rectangles: the tab bar, the section number, structured items (fields at the boxes the render gives, `facts.py`), links (straight connectors; elbows as open freeforms; arrowheads on a workflow's), the cover-image scrim (a gradient at `chrome.scrim_stops`), the cover logo. The master holds the footer logo.
- **Line breaks** are the render's: a soft break where Chrome broke each line, the box 2 % wider (`master.WRAP_SLACK`), so LibreOffice and PowerPoint break the same lines. Without facts (no browser) the lines wrap freely.
- **The parity gate** (`parity.py`): structure (opens, slide count, shape ids, relationships), then each LibreOffice page against the HTML slide: words' position (3 px + 3 % of size down, 3 px + 1 % into the line across), size (1 %), none missing, pixels outside the words (12 grey levels, worst tile of 8 × 6), fonts. `python -m naas_abi.apps.nexus.slides.export.stress --out <dir> [--pages]` writes the stress gallery's PPTX, reports and LibreOffice pages.
- **Tests**: `export/*_test.py`; the browser and LibreOffice ones skip without them, unless `SLIDES_REQUIRE_CHROMIUM` / `SLIDES_REQUIRE_OFFICE` is set (CI). LibreOffice is `SLIDES_SOFFICE`, else `soffice` on `PATH`.

## Theme (#2203)

`theme/` is a deck's theme: `theme.json` (version 1), derived from the organization's branding, the single source of the HTML render's CSS variables and of the PPTX's `theme1.xml`. Decision: [docs/adr/20261222_nexus_slides_theme.md](../../../../../../docs/adr/20261222_nexus_slides_theme.md).

| File | What it holds |
|---|---|
| `theme/model.py` | `Theme` (`palette`, `fonts`, `logos`, `type_scale`), `load_theme`, `default_theme` |
| `theme/default.json` | The built-in neutral theme, id `default` |
| `theme/derive.py` | `Brand` (the branding fields, a workspace's overrides applied) and `theme_from_brand` |
| `theme/color.py`, `theme/roles.py` | WCAG contrast; `resolve_roles`: what may be drawn where (text 4.5:1, large text and graphics 3:1, fallback to ink or background) |
| `theme/fonts.py` | Office fonts, their metric-compatible stacks (`font_stack`), `HEADING_FONT_REF` / `BODY_FONT_REF` (`+mj-lt`, `+mn-lt`) |
| `theme/css.py` | `to_css_variables(theme)`: the `--slide-*` custom properties, the only values layouts and elements read |
| `theme/ooxml.py` | `to_theme1_xml(theme)` (colour scheme, major and minor fonts, a flat format scheme) and `color_map` (the master's `p:clrMap`) |
| `theme/fingerprint.py` | `theme_fingerprint`, `measurement_fingerprint`, `capacities_stale`: the re-measurement hook |

```python
from naas_abi.apps.nexus.slides.theme import (
    Brand,
    theme_from_brand,
    to_css_variables,
    to_theme1_xml,
    measurement_fingerprint,
)

theme = theme_from_brand(Brand(primary_color="#171c8f"), id="org-1", name="Acme")
css = to_css_variables(theme)  # ":root { --slide-ink: #1d1d1f; ... }"
xml = to_theme1_xml(theme)  # bytes of ppt/theme/theme1.xml
```

- **CSS variables**: `--slide-ink`, `--slide-ink-muted`, `--slide-background`, `--slide-surface`, `--slide-accent-1`…`6`, `--slide-on-accent-1`…`6`, `--slide-accent-text`, `--slide-link`, `--slide-font-heading`, `--slide-font-body`, `--slide-size-title`, `-lead`, `-body`, `-body-min`, `-caption`, `-footer`, `-floor` (pt), `--slide-line-title`, `--slide-line-body` (unitless).
- **Contrast**: the palette keeps the brand's colours as chosen; `resolve_roles` decides their use. `#22c55e` (2.28:1 on white) is a fill behind the ink, never text; `--slide-accent-text` is accent 1 only when it reads (4.5:1), else the ink.
- **Fonts**: office fonts only (PowerPoint has them); the HTML stack adds faces with the same metrics (Arial: Liberation Sans, Arimo). PPTX runs name no font and inherit `+mj-lt` / `+mn-lt`.
- **Re-measurement**: capacities depend on the fonts and the type scale only. A measurement records `"fingerprint": measurement_fingerprint(theme)` in `capacities/<theme>.json`; `capacities_stale(theme, measured)` says to measure again. Nothing is pushed: the theme is derived on every read, so a branding save is seen at the next one.
- **A workspace's theme** (API): `app/services/slides/theme.py` (`workspace_theme`, `resolve_workspace_theme`), `GET /api/slides/theme?workspace_id=` (ETag: `theme_fingerprint`), `GET /api/organizations/{id}/slides-theme` (the organization's, for Branding settings).

## How to add a layout

1. Write `layouts/<id>/layout.yaml` and `layouts/<id>/slide.html` (elements placed in the slots, nothing else). The spec: `id` (the folder's name, kebab-case), `name`, `description`, `role`, `pptx_layout` (the slide layout's name in the master), and `slots` in reading order. Boxes sit on the grid (`chrome.py`). Each slot: `kind`, `required`, `min_items`/`max_items` (bullets, table), `capacity` (characters, per item for a list; text kinds and lists only), `box` (`x`, `y`, `w`, `h` in px, inside 1280×720) and `pptx` (`type`, an OOXML placeholder type, and `idx`, unique in the layout; 10 to 12 are the footer's). Slot names are snake_case; a layout has at most one `title` slot, an agenda exactly one `bullets` slot, a section a `title` slot.
2. Run `python -m naas_abi.apps.nexus.slides.generate` and commit `generated/`.
3. Measure its capacities for each theme: `python -m naas_abi.apps.nexus.slides.measure --write` writes `layouts/<id>/capacities/<theme>.json` (`{"theme": "<theme>", "fingerprint": "…", "slots": {"<slot>": <characters>}}`); set the spec's `capacity` (or each field's) to the smallest, run `generate` again, and look at the stress gallery. A structured slot also needs its `fields`, `presets` and an element that draws them (`structured.css`).
