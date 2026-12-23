# Slides - AGENTS.md

## Purpose

Business slide decks of a workspace (epic #2201). This scope stores them (where a deck
lives, its history, its images) and writes them: the one write path of the agent, the
editor and the CLI (#2206). The deck contract (`deck.json`) is the shared package's
(`apps/nexus/slides`); the editor and the exports are #2207 and #2208. Decision:
[docs/adr/20261223_nexus_slides_write_path.md](../../../../../../../../../../docs/adr/20261223_nexus_slides_write_path.md).

## Files

| File | Role |
|---|---|
| `decks.py` | `DeckKey` / `LegacyDeckKey`, `SlidesDecks`: list, find, create, commit (on `base`: `DeckConflictError`), `read_document` / `read_document_at` / `write_document` (`deck.json`), history, diff, publish; legacy decks read-only |
| `workspace.py` | `SlidesWorkspace`: **the one write path** (`save`: agenda in step, schema, structure, render, one commit on `base`; `apply` an operation; `create` checked, one commit; `publish`, `rename`), reads (`document`, `outline`, `layouts`, `layout_brief`, `render_html`: `deck.html` derived on every read), `DeckRejected` (the report) |
| `factory.py` | `slides_decks` (the workspace's repository, then the platform's legacy decks), `open_decks` (from a request, the repository made on the first deck), `open_workspace` (the routes' `SlidesWorkspace`), `LoopBridge` (a coroutine on the API's loop from a worker thread), `picture_loader` |
| `agent.py` | `AgentSlides`, `bind_agent_slides`: the Slides tools' session, bound by the chat stream for the signed-in user (IAM checked per operation, the loop reached through `LoopBridge`) |
| `drive_assets.py` | A deck's images in the workspace drive: `save_deck_asset`, `read_deck_asset`, `list_deck_assets`, `deck_assets` (its pictures as `data:` URIs, read as the user, for the render and the check) |
| `templates.py` | Base templates: `abi/default` and those of `slides_template_sources`, the default and hidden ones (settings), the starter deck and its files |
| `deck_check.py` | The deck contract on a save (#2205): `require_valid_deck` (levels 1 to 3 on the template's theme and layouts; 422 with the report, 503 without Chromium), `check_deck`, `deck_contract`, the capacities store (`storage/slides/capacities/`), `start_render_pool` / `stop_render_pool` (API start and shutdown) |
| `theme.py` | A workspace's deck theme (#2203): `workspace_theme`, `resolve_workspace_theme`, from its organization's branding with the workspace's overrides; `GET /api/slides/theme?workspace_id=`. See the shared package's AGENTS.md (Theme) |
| `adapters/primary/slides__primary_adapter__FastAPI.py` | The routes (`/api/slides/...`) and the HTML slide mutations |

## Storage (#2209)

- **One Code repository per workspace** (`git_projects/workspace_repo.py`), shaped like an
  ABI module: a deck is the branch `slides/<deck>` and the directory `slides/<deck>/`
  (`deck.json`, `project.json`; a deck made before `deck.json` holds `deck.html` and is
  read-only). It is published onto the default branch by `SlidesDecks.publish`
  (`POST /projects/{slug}/publish`, the agent's `publish_deck`). Theme overrides go under
  `assets/slides/theme/`. Nothing goes under `ontologies/`, which a module loads as
  ontologies.
- **The repository is made on the first deck** (`POST /projects`): as `api`, placed in the
  workspace in IAM, recorded as its default repository. Listing and reading make nothing.
- **`deck.json` is opaque here**: any JSON object. Its schema and checks are the deck
  contract's (#2202), applied by the write pipeline (#2206) on top of `write_document`.
- **No binaries in git.** Images are in the workspace drive under
  `operations/slides/<deck>/assets/`, by the Files rules (`PutFile`, `GetFile`,
  `ListFiles`); `GET /projects/{slug}/assets/{file}` and the tree read them there. A
  template's image files are written there when a deck is made from it.
- **Legacy decks** (before #2209) are branches of the platform repository
  (`settings.coding_repo_id`): `slides/<workspace>/<deck>`, or `slides/<deck>` whose
  `project.json` names the workspace. They are listed with `legacy` and `read_only`, read
  (deck, slides, tree, history, diff, version, assets from their git `assets/`), and every
  write answers 409. A new deck cannot take a legacy deck's slug. No migration.
- **The routes never call source control**: they go through `SlidesDecks` and the
  project layer port. A test parses the routes module for any source control call.
- **No Coder runtime.** The sidecar routes (`POST /projects/{slug}/runtime`), the sidecar
  reads and writes, and the `abi-slides` Coder template are gone; the agent's Slides
  tools commit to git only. Documents and Sheets keep their own runtime
  (`coding_environments.label` / `sidecar_base` / `sidecar_secret`, migration 0039, are
  theirs now; rows labelled `slides/...` are no longer read).

## Templates (#2204)

- A base template is a theme and the base layouts (`apps/nexus/slides`). ABI serves
  `abi/default`: the base layouts on the workspace's own theme (`theme.py`,
  `resolve_workspace_theme`), the built-in one without it. A deploy adds others with `slides_template_sources`:
  a directory of `<stem>/theme.json` folders, each with optional `<stem>/layouts/`, served
  as `<namespace>/<stem>` (`abi` is reserved). `slides_default_template_id` picks the
  template of a plain New (unknown: ABI's, with a warning); `slides_hidden_template_ids`
  leaves ids out of `GET /templates`, which flags the default (`is_default`). No template id
  is named in code, here or in the web app.
- `POST /projects` checks the new deck (a cover holding the title, on the template's theme)
  and writes `deck.json` and `project.json` in one commit; a title the cover cannot hold is
  refused with the report (422). `project.json` keeps `template_id` and `theme`.
- `POST /projects/{slug}/apply-template` sets the deck's theme in `deck.json` through the
  write path; a deck without `deck.json` answers 409, a legacy one 409; a deck that does not
  fit is refused with the report (422), nothing is committed.

## The write path (#2206)

Every write of `deck.json` (routes, the agent's tools) goes through
`SlidesWorkspace.save`: the agenda set to the sections, schema, structure and render
(`deck_check.check_deck`, on the deck's template and theme, its own layouts first, its
pictures from the drive; with `base` only the slides that changed are measured), then one
commit only if the deck's head is still `base`. 422 `{message, report}` when a check
fails, 409 `{message, base, conflict}` when the deck moved on, 503 without Chromium
(`slides_render_check: optional`, `SLIDES_RENDER_CHECK`, is for development only).
`deck.html` is never stored: `GET /deck` renders `deck.json`; a `deck.html` left from #2204
is deleted by the next write. ADRs:
[render check](../../../../../../../../../../docs/adr/20261223_nexus_slides_render_check.md),
[write path](../../../../../../../../../../docs/adr/20261223_nexus_slides_write_path.md).

| Route | What it does |
|---|---|
| `GET /projects/{slug}/document?workspace_id=&ref=` | `deck.json` and its `commit_sha` (the next save's `base`); at commit `ref`; 409 for a deck without one |
| `PUT /projects/{slug}/document` `{workspace_id, document, base, message}` | Save through the write path; answers the saved document (the agenda in step) and its `commit_sha` |
| `POST /projects/{slug}/publish` `{workspace_id}` | The deck onto the default branch (IAM `PublishProject`) |
| `GET /projects/{slug}/deck` | The HTML: `deck.json` rendered, or a deck made before's stored HTML (`read_only`) |
| `PUT /projects/{slug}/deck` | Always 409: no route takes raw HTML |
| `GET /projects/{slug}/slides`, `POST …/slides/insert\|delete\|duplicate\|reorder` | The outline of `deck.json`, and the editor's structure actions by index, through the write path |
| `GET /projects/{slug}/history/diff` | Files changed, and `slides`: per slide `added`, `removed`, `changed`, `moved` |

The agent's tools (`naas_abi/tools/slides_tools.py`) get their `SlidesWorkspace` from
`AgentSlides`, bound by the chat stream (`bind_agent_slides`): what needs the event loop
(the repository made on the first deck, the theme, IAM, the drive) runs there through
`LoopBridge`, with a database session of its own. The Chromium pool starts with the API (`main._startup`) and closes at
shutdown. Tests set `app.state.slides_browser` (`slides.testing.CleanBrowser`,
`MissingBrowser`); `conftest.py` measures every slide clean by default.
- The HTML seeds, their catalog and their image folders are gone (#2204); a deck made from
  one keeps its `deck.html`, read-only.

## Tests

```bash
uv run pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/slides \
  libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/iam/office_guards_test.py -q --no-cov
```

`slides__primary_adapter__FastAPI_repo_test.py` runs the routes on a real IAM and git on
disk: the repository made on the first deck and closed to another workspace, history,
diff (files and slides) and version per deck, two saves on one base (the second 409), no
route taking raw HTML, publish, legacy decks read-only, no Coder runtime, no source
control call in the routes. `agent_test.py`: the agent's tools through the chat binding,
as the user (a viewer's writes refused). `decks_test.py`: `deck.json` as an opaque document, publish, legacy.
`drive_assets_test.py`: the drive folder and the Files rules. `deck_check_test.py`: a new
deck checked before its one commit, a save refused with the report (schema, render), only
the changed slides measured, 503 without Chromium, `optional`.
