# Nexus Slides base layouts: grid, element bank, render, measured capacities, base templates

- **Status:** Accepted
- **Date:** 2026-12-22
- **Issues:** epic #2201, #2204; builds on the deck contract (`20261222_nexus_slides_deck_contract.md`, #2202)

## Context

The deck contract fixed what a deck is (`deck.json`, one spec per layout, capacities measured per
theme) with four sample layouts. Decks still started from three HTML seeds that differed only by
colour, carried their own menubar and PPTX exporter, and were named in code (`minimal-light-v1` in
the API, the web app, the agent tools and the agent's prompt). This ADR records how the base
layouts are drawn, rendered and measured, and what a new deck starts from.

## Decision

### D1: one grid, one master chrome

- The canvas is 1280×720 px. The grid has 12 columns between 48 px side margins, with a 24 px
  gutter (`slides/chrome.py`). Every slot box starts on a column's left edge and ends on a
  column's right edge; a test checks it.
- Content slides share a tab bar (y = 0 to 40), then a title band at (48, 72), 983 px wide (ten
  columns) and 88 px high: two lines of the 28 pt title. The lead sits under it at the reading
  width (eight columns), the body from y = 264 to 616, an optional source line at 628. Display
  titles (cover, section, closing, a message) hold two lines; key figures sit centred in the body.
- The chrome is the master's, never a slot: a footer row at y = 664 (the logo on the left, the
  confidentiality mention and the slide number on the right; PowerPoint's `ftr` and `sldNum`,
  idx 11 and 12, `dt` keeps 10) and a larger logo at the top left of the cover and the closing
  slide. Which slide shows what follows the layout's role.
- The tab bar (review of 2026-12-23): the deck's section dividers as up to seven tabs of equal
  width, on the surface colour; the current section's tab is drawn like an active browser tab,
  filled with the slide's background (it joins the slide) under a thin accent rule. It is derived
  from the sections, like the agenda, never a slot. Before the first section no tab is active (the
  bar stays so that the title band never moves); a deck without a section has no bar. A section
  takes an optional `tab_label` (shown in the tabs only), else its title; a title that does not fit
  a tab is refused (`tab-label`), never shrunk or cut. The tabs are native shapes per slide in the
  PPTX (`chrome.tab_box`).
- A section's number is generated from the order of the sections (01, 02…), drawn by the master;
  it is no longer a slot. The closing slide has a logo slot (the theme's logo when empty).
- PPTX placeholders: the title is idx 0 (`ctrTitle` on the cover), the main body 1, the lead 13,
  the source 14; columns, cells and figures take 1 to 8 in reading order. Each layout names its
  PowerPoint layout (`Title Slide`, `Section Header`, `Title and Content`, `Two Content`,
  `Comparison`, `Picture with Caption`, `Title Only`, `Blank`, and custom ones); #2208 builds the
  master from the same specs.

### D2: three levels, theme → elements → layouts

- The theme reaches the page only as the `--slide-*` custom properties of the theme contract
  shared with #2203, written by `slides.theme.to_css_variables`. The built-in themes every
  layout is measured and checked on are `theme/default.json` and `themes_fixtures/contrast.json`
  (dark, serif headings), read by `slides/themes.py`.
- Elements (`slides/elements/elements.html` macros, one stylesheet each) read only those roles; a
  test refuses a colour, a font family or a type size of their own. The one derived step is the
  display size of structure slides, 1.5 × the title size.
- A layout's template (`layouts/<id>/slide.html`) only places elements in the boxes of its spec;
  the boxes' positions are inline styles from the spec, so one spec drives the HTML, the
  measurement and the PPTX placeholders.
- Every shape is square (review of 2026-12-23): no border radius anywhere in the slides' CSS,
  rectangles in the PPTX; `render_test.py` fails on one.
- Design: typography and whitespace only. No rules, cards, shadows or gradients in the base
  layouts; the accent is used for key figures, section numbers and agenda numbers.
- A box heading is its own slot kind, `heading` (`pres:HeadingSlot`): one line, measured in its
  own font and weight.

### D2a: a second cover, on a picture

- `cover-image` (role `cover`, PowerPoint "Title Slide Picture") lays a picture over the whole
  slide, the master's scrim over it, then the title (display size, two lines), the subtitle and
  the date. The scrim is always dark: the darker of the theme's ink and background, the text in
  the lighter of the two, the logo the dark one (`logos.dark`, falling back to the light one). Its spec says `backdrop: true`; the cover rule ("exactly one
  cover, first") reads the role and accepts either cover, with no new rule.
- The scrim (`chrome.SCRIM`, `scrim_roles`, `scrim_alpha`, `scrim_stops`) is a vertical gradient of
  that dark role, opaque from y = 360 down (the text zone and the footer), fading to 35 % of that toward the
  top where the logo sits. Its opacity is the least, by steps of 0.01 and at least 0.5, at which
  the text reads at 4.5:1 on a pure white and on a pure black picture (the display title needs
  3:1). Built-in themes: `default` a scrim of the ink at 0.61 (white text, 4.60:1 at worst),
  `contrast` a scrim of the background at 0.64 (text in the ink, 4.62:1).
- PPTX (#2208): a picture placeholder over the slide, the scrim as a native rectangle with a
  gradient fill of `scrim_colours(theme)[0]` at `scrim_stops`, then the text placeholders.

### D2b: structured layouts, placed by presets

- Four layouts take structured values: `workflow` (3–6 steps, a row of 3 or 4, a snake of two rows
  for 5 or 6, linked by arrows), `graph` (3–6 boxes as a hub, a chain or a grid, chosen by a
  `choice` slot), `org-chart` (a tree: a root, 2–4 under it, people under them, ten boxes at most)
  and `profile` (a one-page CV: photo, name, role, summary, 3–5 experiences, skills or education).
- The spec format gains three kinds: `items` (a list of objects with named `fields`), `tree` and
  `choice`, and `presets`: a fixed arrangement per count of items, or per tree shape, declaring
  each item's box and the links between them. Positions still belong to the layout: users and the
  agent edit text and item counts, and the preset follows. A value no preset places is refused
  (`arrangement`). Links are the preset's; chosen links are not allowed.
- Each field's capacity is measured per preset, item by item; the JSON Schema shows the tightest
  one (`x-capacity`), the schema check and the SHACL shapes check the value's own preset. The
  ontology gains `pres:ItemsSlot`, `pres:TreeSlot`, `pres:ChoiceSlot`, `pres:child` and
  `pres:arrangement`.
- The links are polylines from one function (`connectors.py`), an inline SVG in the HTML and
  native connectors in the PPTX (#2208). Their look: cards on the surface colour, one box in the
  accent (a hub's centre, an organization's root), thin muted links.

### D3: one render, sealed

`render_deck_html(deck, theme, *, assets, options)` (`slides/render.py`) is the render the editor
(#2207), the render check (#2205) and the HTML export (#2208) share. The document has no script and
fetches nothing: an image is shown only as the `assets` resolver returns it (a `data:` URI), else
as an empty tile with its alt text. Each filled slot is a box with `data-slot`, `data-kind` and
`data-fit`; an agenda row is a `data-fit` box of its own. Sections are numbered by rank when their
number is empty, and the agenda lists the section dividers (`agenda_entries`, `sync_agenda`).

### D4: capacities measured in Chromium, the stress gallery in CI

- `measure_capacities(theme)` (`slides/measure.py`, CLI `python -m
  naas_abi.apps.nexus.slides.measure --write`) renders every layout once in headless Chromium and
  fills each counted slot in place with sample text (`samples.py`) until its box overflows
  (`browser.OVERFLOW_JS`: anything reaching past the box, up, down or sideways), then keeps the
  limit minus 5 %. Text is measured as paragraphs and as bullets, the smaller kept; an agenda
  entry in its own row. About 1 s per theme.
- A spec's fallback capacity is the smallest measured one, so a theme not measured yet gets what
  fits in every built-in one.
- The stress gallery (`gallery.py`) renders every layout with each slot at 100 % of its capacity,
  on both themes, as paragraphs, bullets and both. `tests/gallery_test.py` requires no overflow,
  and the `slides-contract` job installs Chromium for it (`SLIDES_REQUIRE_CHROMIUM` makes a
  missing browser fail instead of skip). The captures are the visual baseline.
- Playwright is a dev dependency of the workspace, not of `naas-abi`: #2205 adds Chromium to the
  image and makes it a runtime one.

### D5: a base template is a theme; the seeds are gone

- The three HTML seeds, their catalog, the menubar and exporter they carried and the code that
  hid or replaced them are deleted. A base template is a theme and the base layouts:
  `abi/default`, and those a deploy adds with `slides_template_sources` (a directory of
  `<stem>/theme.json`, optional `<stem>/layouts/`). `slides_default_template_id` and
  `slides_hidden_template_ids` work as Documents' settings; no template id is named in code.
- `abi/default` is the base layouts on the workspace's own theme (`resolve_workspace_theme`,
  #2203), the built-in one without it. A new deck is `deck.json` (a cover holding its title, on the
  template's theme) and `deck.html`,
  its render. `deck.html` stays in the repository only because the agent's HTML tools and the
  editor still read it; #2206 and #2207 move them to `deck.json`. Applying a template changes the
  deck's theme and renders it again; a deck made before `deck.json` answers 409. Legacy decks
  stay readable, read-only.

## Consequences

- A new layout is a folder: its spec, its template, then `measure --write` and `generate`.
- A theme change re-measures (`measure_capacities`), about 1 s.
- The PPTX export still runs in the browser from the live DOM until #2208; the preview injects it
  for every deck. Legacy decks lose the CSS that hid their menubar in the preview.
- The agent still edits `deck.html` until #2206: an edit it makes is not in `deck.json`.
- Tests: `slides/layouts_test.py`, `render_test.py`, `themes_test.py`, `tests/structured_test.py`,
  `tests/gallery_test.py`;
  the Slides API's template tests.
