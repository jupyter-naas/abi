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

Every write names the version it starts from (`base`, the `commit_sha` of the read). The commit
is conditional on it: source control compares the deck's head with `base` and commits in one
atomic step; a different head raises `DeckConflictError` with the current head (409
`{message, base, conflict}`). Two writes from the same base: the first lands, the second is
refused, never merged, also from two API replicas. The agent's tools read and write inside one
operation, so they start from the latest version; a save in between is the conflict they report.
A write of metadata alone (`PATCH /projects/{slug}`: rename, archive; the agent's `rename_deck`)
commits `project.json` on the head it read in the same way, so it never overwrites a `theme` or
`template_id` that `apply-template` saved meanwhile. It answers 409 like a save, and is not
retried: the client reads again, as for every other write.

The conditional commit is the source control port's (follow-up of #2275, done):

- **Port.** `upsert_files(..., expected_head=<commit>)`: the commit lands only if the branch is
  still at that commit, else `HeadMovedError` carrying the branch's head now; one commit, never
  retried on a newer head. A parameter of the existing multi-file commit rather than a new
  method: it is the same write, and every Slides write already goes through `upsert_files`.
- **Local git** builds the commit in an index of its own from `expected_head`'s tree
  (`read-tree`, `hash-object`, `update-index`, `write-tree`, `commit-tree -p`), never in the
  checkout, then swaps the ref with `git update-ref <ref> <new> <expected>`, which compares and
  writes under git's ref lock: atomic across processes. The checkout's next plain write starts
  with `checkout -f`, so its index follows a ref moved that way.
- **In memory** compares and commits under a lock.
- **Forgejo** has no ref compare-and-swap in its API (change-files takes a blob `sha` per file,
  `new_branch` creates, the branch `PATCH` only renames). The adapter checks the head under its
  branch lock, then sends every file's blob as it was at `expected_head` (`update` with that
  `sha`, `create` for a file it lacked), which Forgejo verifies in the commit it pushes; a refusal
  is answered as `HeadMovedError` with the head re-read. So a write lands only if the files it
  touches are as they were at `expected_head`: a concurrent commit to other files only can land
  before it, and nothing is overwritten. A Slides save always writes `deck.json` and
  `project.json` (its `updated_at`), so two Slides saves on one base always meet on a file. A
  ref-level swap would need a git push with the old value (a local clone per write) or a
  fast-forward-only merge request per save; neither is worth it for that gap.
- **NATS.** `UpsertFilesRequest.expected_head` (field 8); the refusal is the error code
  `HEAD_MOVED` with `UpsertFilesResponse.error_detail.head` (field 3, as `triple_store`'s
  `error_detail`). An engine older than the field ignores it and commits
  unconditionally: deploy the engine with the API.
- **Nexus.** The git-backed project layer's `commit(..., base=)` passes it as `expected_head` and
  answers `ProjectConflictError(base, current)`; `SlidesDecks.commit` turns it into
  `DeckConflictError`. The per-process deck lock of #2206 is gone: it no longer decides anything,
  and the conditional commit is the one mechanism, the same in one process or many.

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
  route taking HTML, publish; `workspace_test.py`: two replica processes on one local git
  repository, no lock in common, saving on one base inside the commit at once: one lands, the
  other gets the 409); source control's `ConditionalWriteContract` (local git, in memory, the
  NATS client on a local `nats-server`) and the Forgejo adapter's conditional-write tests; `naas_abi/tools/slides_tools_test.py` (operations, reports, strict
  schemas); `naas_abi/agents/SlidesAgent_deck_test.py` (a scripted model builds a 10-slide deck
  through the real agent, tools, contract and git); `SlidesAgent_test.py` (the prompt, the model
  check).
