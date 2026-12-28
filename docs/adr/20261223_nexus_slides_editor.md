# Nexus Slides editor on layouts: slots typed in place, one save path, the report on the slide

- **Status:** Accepted
- **Date:** 2026-12-23
- **Issues:** epic #2201, #2207 (this editor)
- **Builds on:** `20261222_nexus_slides_deck_contract.md` (deck.json, one report),
  `20261222_nexus_slides_base_layouts.md` (the render, presets), `20261223_nexus_slides_write_path.md`
  (the one checked, conditional save), `20261223_nexus_slides_exports.md` (the File menu's exports)

## Context

After #2206, a deck on layouts was `deck.json` saved through one checked write path, but the editor
still edited HTML: its Manual edit rewrote `deck.html` text runs, Insert offered three layout names,
Code showed HTML, the store kept a Coder runtime that no longer exists, the status footer named a
platform repository the deck is not in, and inline edits of a deck on layouts answered 409.

## Decision

### D1: the editor writes values, through the one save path

- The preview is the server's render of `deck.json` with `RenderOptions(editing=True)`: every slot the
  layout places is drawn, an empty one as an empty box marked `data-empty` (an item's empty field too),
  so it can be filled where it sits. Without `editing` nothing changes: the check and the exports never
  see those boxes.
- In the sandboxed preview, a script (`slides-slot-bridge.ts`) makes the `[data-fill]` text of slots,
  items and fields editable, and nothing else: no chrome, no tab, not the agenda's entries (they are the
  sections'). It posts each value as Markdown of the subset (bold, italic, links; paragraphs and
  bullets in a text slot), never HTML, and shows a counter of what a reader sees against the slot's
  capacity (the catalogue's, the field's in the slide's preset). Text over capacity is not cut: the
  save refuses it.
- Every change is `deck.json` saved with `PUT /document` on the version read (`base`), through the
  office save queue. A refused save keeps the change on screen with its report: each violation at its
  slot, item or slide, the slide flagged in the filmstrip, no modal. A conflict reloads the latest
  version and says so.
- Structure actions that only the server can map stay routes (insert, delete, reorder; their answer
  carries the saved document and commit). A layout change asks the server for its mapping
  (`POST /slides/change-layout` with `preview`, `operations.change_layout`), shows what would be
  dropped, then saves the mapped slide through `PUT /document`, so a value the new layout requires
  and the slide lacks (a picture) is shown on the slide by the report, to be filled.
- A draft that moves boxes (an item added, an arrangement, a picture) is drawn by
  `POST /projects/{slug}/preview`: the same render, unsaved and unchecked.

### D2: Insert is a gallery of the real render

`GET /projects/{slug}/layouts` answers the deck's catalogue (`layout_catalogue`) and one sample slide
per layout (`gallery.layout_samples`: the stress gallery's sample text at 40 % of each capacity)
rendered on the deck's theme; the thumbnails are those slides. A new slide gets a word to type over
in each required slot (a title the deck has not used); a layout that requires a picture asks for it
first.

### D3: the agenda takes one entry and up

The agenda's entries are derived from the section dividers (`sync_agenda`). Its minimum of three
entries made a deck with one or two sections unsavable, and refused deleting a section with a
violation on another slide. It takes one and up; the structure fixture of `min-items` uses a short
workflow.

### D4: what goes

The Coder runtime state of the Slides store, the editor's guessed branch and source, and the status
footer's `abi/monorepo`: the footer shows the repository and branch the API names for the open deck.
Manual edit is gone from Slides: a deck on layouts is edited in its slots, a deck made before layouts
is read-only.

## Consequences

- No route of the editor takes HTML; the preview's script cannot write anything but slot values.
- A tenant's own layouts appear in the gallery with the name their spec gives; the built-in ones are
  named in the page's language (`slides.layouts.<id>`).
- Pictures are uploaded with `POST /projects/{slug}/assets` into `operations/slides/<deck>/assets/`
  (the Files rules), and picked there, with their alt text required.
- Tests: the render's editing boxes and the layout samples (`render_test.py`), the editor's routes
  (`slides__primary_adapter__FastAPI_repo_test.py`), the bridge in a DOM (`slides-slot-bridge.test.ts`),
  the editor's document model (`slides-editor-model.test.ts`), the page (`page.test.ts`).
