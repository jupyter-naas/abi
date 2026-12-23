# Nexus Slides write path: one checked, conditional save, operation tools, derived HTML

- **Status:** Accepted
- **Date:** 2026-12-23
- **Issues:** epic #2201, #2206 (this write path); #2207 (the editor) and #2208 (the exports) use it
- **Builds on:** `20261222_nexus_slides_deck_contract.md` (deck.json, three levels, one report),
  `20261223_nexus_slides_render_check.md` (level 3), `20261222_workspace_code_repo_projects.md`
  (decks in the workspace's Code repository)

## Context

After #2202 to #2205 and #2209, a deck is `deck.json` in the workspace's Code repository and the
contract can check it at three levels, but nothing wrote through it: the agent's tools edited
`deck.html` in the platform repository with regex guards (so a deck the agent made showed as
legacy), the routes saved the editor's HTML, a new deck was written in two commits and seeded
with `deck.html`, its title was not checked against the cover, pictures rendered as empty tiles
in the check, and two writers could overwrite each other (#1301).

## Decision

### D1: one write path

`services/slides/workspace.py`, `SlidesWorkspace.save`, is the only way `deck.json` is written,
for the agent's tools, the editor's routes and the CLI:

1. the agenda is set to the section titles (`render.sync_agenda`), so it never drifts;
2. schema, structure, render (`deck_check.check_deck`) on the deck's template and theme, with
   the tenant's own layouts first (`layout_dirs`), its pictures resolved from the drive;
   with `base`, only the slides that render differently from the version saved at `base` are
   measured again;
3. one commit (`SlidesDecks.write_document`), only if the deck's head is still `base`.

A failing check raises `DeckRejected` with the report (422 on the routes, the report's lines
as the tool error); nothing is committed. A deck without `deck.json` is read-only (409), as
legacy decks of the platform repository are.

### D2: conditional on the base commit

Every write names the version it starts from (`base`, the `commit_sha` of the read). Under a
per-deck lock, the head is compared with `base` and the commit made; a different head raises
`DeckConflictError` with the current head (409 `{message, base, conflict}`). Two writes from the
same base: the first lands, the second is refused, never merged. The agent's tools read and
write inside one operation, so they start from the latest version; a save in between is the
conflict they report.

The lock is per process. Source control has no compare-and-swap commit (`upsert_files` takes
no expected parent), so two API replicas can still race inside the compare-and-commit window
(milliseconds). Closing it needs a parent-checked commit in the source control port (Forgejo's
change-files API takes the files' last SHA); that is a source control change, left as a
follow-up.

### D3: `deck.html` is derived, never stored

`GET /projects/{slug}/deck` renders `deck.json` on the workspace's theme on every read
(`SlidesWorkspace.render_html`), pictures embedded. Stored, it would be a second source of
truth that goes stale on every branding change (the theme is derived from the organization on
each read, #2203) and on every layout change, and the editor and the agent would have to keep
it in step on every write. The render costs a few milliseconds; exports (#2208) are files in the
drive, not in git. A `deck.html` a deck still carries from #2204 is deleted by its next write.
A deck made before layouts keeps its stored HTML, read-only.

### D4: the agent works by operation

`naas_abi/tools/slides_tools.py`: `create_deck`, `list_layouts`, `read_deck`, `read_slide`,
`add_slide`, `set_slots`, `change_layout`, `move_slide`, `duplicate_slide`, `delete_slide`,
`validate_deck`, `export_deck`, `publish_deck`, `rename_deck`, `list_decks`, `open_deck`, and the
picture tools (`find_images`, `save_image`, `resolve_person_portrait`). The operations themselves
are pure functions of the contract package (`apps/nexus/slides/operations.py`), shared with the
routes; ids are stable and a new slide takes the next free `s<n>`. The HTML write tools and
their regex guards are gone. The agent's research gate, read budgets and title naming
(`agents/slides/policy.py`, `title.py`) are kept.

- **Strict schemas.** Every tool's arguments are a closed object, every field required (optional
  ones nullable), no default: what OpenAI's and Anthropic's strict tool use accept. Slot values
  are one JSON object passed as a string (`slots`), since a strict schema cannot hold a
  free-form object. The configured Slides models (Claude Sonnet 5 by default, GPT-4.1 mini in
  this repository's config) take strict tools (OpenRouter: `tools`, `structured_outputs`); the
  local Ollama model takes tools without strict decoding.
- **`list_layouts` is short.** A tool result over 8,000 characters is cut before the model reads
  it (`Agent._MAX_TOOL_RESULT_CHARS`), so the catalogue is given as one line per slot
  (`title! 41`, `items! 3-6 items of {label!,text}; characters by count: …`), about 6,000
  characters for the nineteen layouts; the structured catalogue (`layout_catalogue`) is for the
  editor.
- **Bound at the chat boundary.** The tools run on the agent's thread; the workspace's
  repository (made on the first deck), its theme, IAM and the drive need the event loop. The
  chat stream binds an `AgentSlides` session (`services/slides/agent.py`) that runs those on the
  API's loop (`LoopBridge`), each with its own database session, and checks every operation in
  IAM as the signed-in user (`CreateProject`, `EditProject`, `SaveProject`, `PublishProject`):
  the agent can write no deck its user cannot.

### D5: creation is checked

`POST /projects` and `create_deck` check the new deck (its cover holds the title) before
anything is made, and write `deck.json` and `project.json` in one commit. The deck's title stays
metadata up to 120 characters (`PATCH` renames it), but the cover's title slot must fit (41
characters on the default theme): a longer one is refused with the report.

### D6: pictures are resolved from the drive

Image slots name drive paths (`operations/slides/<deck>/assets/…`). The render and the check
read them as the user (`GetFile`) into `data:` URIs (`drive_assets.deck_assets`, 8 MB a picture,
32 MB a deck), so pictures show and `image-resolution` fires on a picture too small for its box.

### D7: the export port

`apps/nexus/slides/export_port.py`: `DeckExportPort.export(DeckRef, format) -> drive path`,
registered with `set_deck_exporter`. The API registers #2208's export service at start
(`services/slides/agent.py`, `WorkspaceDeckExporter`); a process without it raises
`ExportUnavailable` and `export_deck` reports it.

## Consequences

- `PUT /projects/{slug}/deck` refuses HTML for every deck (409): a deck on layouts is saved with
  `PUT /projects/{slug}/document`, a deck made before is read-only. Until #2207 moves the editor
  to `deck.json`, the editor's inline text edits of a deck on layouts are refused; its structure
  actions (insert, delete, duplicate, reorder) run on `deck.json` through the write path.
- A plain duplicate is refused (slide titles are unique): the copy needs its own title.
- `GET /projects/{slug}/history/diff` adds the slides that changed (from `deck.json` at both
  commits); `GET /projects/{slug}/document?ref=` reads a past version.
- `POST /projects/{slug}/publish` (IAM `PublishProject`) puts the deck on the default branch, what
  the workspace's GitHub link (#2210) sends for review.
- Tests: `apps/nexus/slides/operations_test.py`, `export_port_test.py`; the API's
  `services/slides/` (`deck_check_test.py`, `agent_test.py`, the routes' tests: the conflict, no
  route taking HTML, publish); `naas_abi/tools/slides_tools_test.py` (operations, reports, strict
  schemas); `naas_abi/agents/SlidesAgent_deck_test.py` (a scripted model builds a 10-slide deck
  through the real agent, tools, contract and git); `SlidesAgent_test.py` (the prompt, the model
  check).
