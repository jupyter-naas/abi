# Slides - AGENTS.md

## Purpose

Business slide decks of a workspace (epic #2201). This scope stores them (where a deck
lives, its history, its images) and writes them: the one write path of the agent, the
editor and the CLI (#2206). The deck contract (`deck.json`) is the shared package's
(`apps/nexus/slides`); the editor and the exports are #2207
([docs/adr/20261223_nexus_slides_editor.md](../../../../../../../../../../docs/adr/20261223_nexus_slides_editor.md))
and #2208. Decision:
[docs/adr/20261223_nexus_slides_write_path.md](../../../../../../../../../../docs/adr/20261223_nexus_slides_write_path.md).

## Files

| File | Role |
|---|---|
| `decks.py` | `DeckKey` / `LegacyDeckKey`, `SlidesDecks`: list, find, create, commit (on `base`: a conditional commit of source control, `DeckConflictError`, also across API replicas), `read_document` / `read_document_at` / `write_document` (`deck.json`), history, diff, publish; legacy decks read-only |
| `workspace.py` | `SlidesWorkspace`: **the one write path** (`save`: agenda in step, schema, structure, render, one commit on `base`; `apply` an operation; `create` checked, one commit; `publish`, `rename` on the head read), reads (`document`, `outline`, `layouts`, `layout_brief`, `render_html`: `deck.html` derived on every read), `DeckRejected` (the report) |
| `factory.py` | `slides_decks` (the workspace's repository, then the platform's legacy decks), `open_decks` (from a request, the repository made on the first deck), `open_workspace` (the routes' `SlidesWorkspace`), `LoopBridge` (a coroutine on the API's loop from a worker thread), `picture_loader` (the deck's pictures from the drive and the theme's logos, as `data:` URIs) |
| `agent.py` | `AgentSlides`, `bind_agent_slides`: the Slides tools' session, bound by the chat stream for the signed-in user (IAM checked per operation, the loop reached through `LoopBridge`). `WorkspaceDeckExporter`, `register_deck_exporter`: the export port (`slides/export_port.py`) on `deck_export_service`, registered at the API's start (`ExportProject`, then the export as the user) |
| `drive_assets.py` | A deck's images in the workspace drive: `save_deck_asset`, `read_deck_asset`, `list_deck_assets`, `read_drive_file`, `deck_assets` (its pictures as `data:` URIs, read as the user, for the render, the check and the exports); `authorize` and `storage_path` (the Files rules) |
| `exports.py` | A deck's exports (#2208): `WorkspaceDeckExports` (`export`, `store`, `manifest`, `pictures`), `DeckExportService` (the port's shape), the versions (`DeckState`, `bump`), `SealedOfficeRenderer` (the parity gate's LibreOffice, sealed as the Files previews) |
| `templates.py` | Base templates: `abi/default` and those of `slides_template_sources`, the default and hidden ones (settings), the starter deck and its files |
| `deck_check.py` | The deck contract on a save (#2205): `check_deck` (levels 1 to 3 on the template's theme and layouts; `SlidesWorkspace.save` answers 422 with the report, 503 without Chromium), `render_stamp`, `deck_contract`, the capacities store (`capacity_store`: the engine's object storage, `ObjectStorageCapacityStore`; `storage/slides/capacities/` on disk without an engine), `start_render_pool` / `stop_render_pool` (API start and shutdown) |
| `theme.py` | A workspace's deck theme (#2203): `workspace_theme`, `resolve_workspace_theme`, from its organization's branding with the workspace's overrides; `GET /api/slides/theme?workspace_id=`. `theme_logo_pictures`: the theme's logos (organization logo URLs) read from the object storage as `data:` URIs, for every render (editor, check, Insert gallery, exports): a render fetches nothing. See the shared package's AGENTS.md (Theme) |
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

## Exports (#2208)

- **Made on the server** by `slides.export.DeckExporter` from `deck.json` and the deck's template on
  the workspace's theme: HTML, native PPTX (with its parity report), PDF
  ([docs/adr/20261223_nexus_slides_exports.md](../../../../../../../../../../docs/adr/20261223_nexus_slides_exports.md)).
  The deck's pictures are read from its drive folder and the organization's logos from its drive
  first (`WorkspaceDeckExports.pictures`); the render fetches nothing.
- **Kept** in the workspace drive by the Files rules, as the caller: `operations/slides/<deck>/`
  holds the latest version's `<deck>.<ext>` (and `<deck>.pptx.parity.json`), `exports.json` (the
  manifest) and `versions/<semver>/` (the previous versions'). A version is a state of the deck,
  shared by its formats: 1.0.0 first; the same deck keeps it; major when the slides' sequence
  changed, minor when a layout or the theme did, patch otherwise. A new version moves the root's
  files to `versions/<previous>/` first. `exports.json` is trusted only as the deck's own
  (`Manifest.is_own`: a semver version, each entry at `<deck>.<format>` of the deck's folder);
  another one is logged and set aside, and the versions start afresh.
- **Routes**: `POST /projects/{slug}/export?workspace_id=&format=html|pptx|pdf` (`ExportProject`,
  a write) answers `{"status": "ready", "export": {path, version, size, sha256, parity, ...}}`;
  a deck of more than `LONG_DECK_SLIDES` (20) slides answers 202 with a `job_id`, the export run in
  this process as an asyncio task, polled at `GET /projects/{slug}/export/jobs/{job_id}`. Both
  run under `BoundedWork("slides exports")` (2 at once, 20 a minute per caller). `GET
  /projects/{slug}/exports` is `exports.json`; `GET /projects/{slug}/exports/{file}` downloads one.
  Without Chromium 503; a deck without `deck.json` 409 (the editor downloads its HTML as it is).
  The route reads the deck as the document route does (`_workspace_deck`): `deck.json` from the
  workspace's repository, at `commit=` when one is given.
- **The agent's port** (`slides/export_port.py`, `export(DeckRef, format) -> drive path`, sync) is
  `agent.WorkspaceDeckExporter`, registered at the API's start (`register_deck_exporter`, reset
  at shutdown): from the agent's thread it runs on the API's loop (`LoopBridge`), checks
  `ExportProject` as `DeckRef.actor`, then `deck_export_service(request, db, user, workspace_id,
  commit=)` (async `DeckExportService.export`): the route's source (`_export_source`), then
  `WorkspaceDeckExports.export` makes and keeps it in the deck's workspace drive, as the user.

## Templates (#2204)

- A base template is a theme and the base layouts (`apps/nexus/slides`). ABI serves
  `abi/default`: the base layouts on the workspace's own theme (`theme.py`,
  `resolve_workspace_theme`), the built-in one without it. A deploy adds others with `slides_template_sources`:
  a directory of `<stem>/theme.json` folders, each with optional `<stem>/layouts/`, served
  as `<namespace>/<stem>` (`abi` is reserved). `slides_default_template_id` picks the
  template of a plain New (unknown: ABI's, with a warning); `slides_hidden_template_ids`
  leaves ids out of `GET /templates`, which flags the default (`is_default`). No template id
  is named in code, here or in the web app.
- `POST /projects` checks the new deck (a cover holding the title, on the template's theme,
  then the `slides` given: the editor's starter sequence, agenda, section, content, closing)
  and writes `deck.json` and `project.json` in one commit; a title the cover cannot hold is
  refused with the report (422). `project.json` keeps `template_id` and `theme`.
- `POST /projects/{slug}/apply-template` sets the deck's theme in `deck.json` through the
  write path; a deck without `deck.json` answers 409, a legacy one 409; a deck that does not
  fit is refused with the report (422), nothing is committed.

## The write path (#2206)

Every write of `deck.json` (routes, the agent's tools) goes through
`SlidesWorkspace.save`: the agenda set to the sections, schema, structure and render
(`deck_check.check_deck`, on the deck's template and theme, its own layouts first, its
pictures from the drive; with `base` only the slides that changed are measured, when `base`
was saved here on the same stamp: `project.json` › `render_check`, `deck_check.render_stamp`,
else the whole deck), then one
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
| `POST /projects/{slug}/slides/change-layout` `{workspace_id, index, layout, preview}` | `preview`: what `operations.change_layout` would move and drop, nothing saved; else the slide on `layout` through the write path (#2207) |
| `GET /projects/{slug}/deck?editing=true`, `POST /projects/{slug}/preview` `{workspace_id, document}` | The editor's render (`RenderOptions(editing=True)`: empty slots drawn as `data-empty` boxes), of the saved deck or of a draft, unsaved and unchecked (`EditProject`) |
| `GET /projects/{slug}/layouts` | The deck's catalogue (`layout_catalogue`) and one sample slide per layout on its theme (`gallery.layout_samples`): the Insert gallery |
| `POST /projects/{slug}/assets` (multipart `workspace_id`, `file`) | A picture into `operations/slides/<deck>/assets/` (`PutFile`); its `path` is an image slot's `src` |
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
route taking raw HTML, publish, legacy decks read-only, an export kept in the drive, no
Coder runtime, no source control call in the routes. `workspace_test.py`: two replica
processes on one local git repository, no lock in common, saving on one base inside the
commit at once: one lands, the other gets the 409. `agent_test.py`: the agent's tools
through the chat binding, as the user (a viewer's writes refused), and `export_deck` on
the registered port (the file under `operations/slides/<deck>/`, a viewer refused,
`ExportUnavailable` without it). `decks_test.py`: `deck.json` as an opaque document,
publish, legacy. `drive_assets_test.py`: the drive folder and the Files rules.
`exports_test.py`: exports under `operations/slides/<deck>/` through the drive port, the
versions, a reader refused. `deck_check_test.py`: a new deck checked before its one
commit, a save refused with the report (schema, render), only the changed slides
measured, 503 without Chromium, `optional`.
