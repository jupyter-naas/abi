# Slides - AGENTS.md

## Purpose

Business slide decks of a workspace (epic #2201). This scope stores them: where a deck
lives, its history, and its images. The deck contract (`deck.json`), the write pipeline
and the agent's operation tools, the editor and the exports are #2202, #2206, #2207 and
#2208.

## Files

| File | Role |
|---|---|
| `decks.py` | `DeckKey` / `LegacyDeckKey`, `SlidesDecks`: list, find, create, commit, `read_document` / `write_document` (`deck.json`), history, diff, publish; legacy decks read-only |
| `factory.py` | `slides_decks` (the workspace's repository, then the platform's legacy decks), `open_decks` (from a request, the repository made on the first deck) |
| `drive_assets.py` | A deck's images in the workspace drive: `save_deck_asset`, `read_deck_asset`, `list_deck_assets`, `read_drive_file`; `authorize` and `storage_path` (the Files rules) |
| `exports.py` | A deck's exports (#2208): `WorkspaceDeckExports` (`export`, `store`, `manifest`, `pictures`), `DeckExportService` (#2206's port shape), the versions (`DeckState`, `bump`), `SealedOfficeRenderer` (the parity gate's LibreOffice, sealed as the Files previews) |
| `templates.py` | Base templates: `abi/default` and those of `slides_template_sources`, the default and hidden ones (settings), the starter deck and its files |
| `deck_check.py` | The deck contract on a save (#2205): `require_valid_deck` (levels 1 to 3 on the template's theme and layouts; 422 with the report, 503 without Chromium), `check_deck`, `deck_contract`, the capacities store (`storage/slides/capacities/`), `start_render_pool` / `stop_render_pool` (API start and shutdown) |
| `theme.py` | A workspace's deck theme (#2203): `workspace_theme`, `resolve_workspace_theme`, from its organization's branding with the workspace's overrides; `GET /api/slides/theme?workspace_id=`. See the shared package's AGENTS.md (Theme) |
| `adapters/primary/slides__primary_adapter__FastAPI.py` | The routes (`/api/slides/...`) and the HTML slide mutations |

## Storage (#2209)

- **One Code repository per workspace** (`git_projects/workspace_repo.py`), shaped like an
  ABI module: a deck is the branch `slides/<deck>` and the directory `slides/<deck>/`
  (`deck.json`, `project.json`; a deck made before `deck.json` holds `deck.html`). It is
  published onto the default branch by `SlidesDecks.publish`. Theme overrides go under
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
  files to `versions/<previous>/` first.
- **Routes**: `POST /projects/{slug}/export?workspace_id=&format=html|pptx|pdf` (`ExportProject`,
  a write) answers `{"status": "ready", "export": {path, version, size, sha256, parity, ...}}`;
  a deck of more than `LONG_DECK_SLIDES` (20) slides answers 202 with a `job_id`, the export run in
  this process as an asyncio task, polled at `GET /projects/{slug}/export/jobs/{job_id}`. Both
  run under `BoundedWork("slides exports")` (2 at once, 20 a minute per caller). `GET
  /projects/{slug}/exports` is `exports.json`; `GET /projects/{slug}/exports/{file}` downloads one.
  Without Chromium 503; a deck without `deck.json` 409 (the editor downloads its HTML as it is).
- **#2206's port** (`slides/export_port.py`, `export(deck_ref, format) -> stored path`) is
  `DeckExportService.export(deck_ref, format)` (async), built for a caller and a workspace by
  `deck_export_service(request, db, user, workspace_id)` in the routes: it reads the deck as the
  export route does (`_export_source`), then `WorkspaceDeckExports.export` makes and keeps it.

## Templates (#2204)

- A base template is a theme and the base layouts (`apps/nexus/slides`). ABI serves
  `abi/default`: the base layouts on the workspace's own theme (`theme.py`,
  `resolve_workspace_theme`), the built-in one without it. A deploy adds others with `slides_template_sources`:
  a directory of `<stem>/theme.json` folders, each with optional `<stem>/layouts/`, served
  as `<namespace>/<stem>` (`abi` is reserved). `slides_default_template_id` picks the
  template of a plain New (unknown: ABI's, with a warning); `slides_hidden_template_ids`
  leaves ids out of `GET /templates`, which flags the default (`is_default`). No template id
  is named in code, here or in the web app.
- `POST /projects` writes `deck.json` (a cover holding the title, on the template's theme)
  and `deck.html`, its render (`apps/nexus/slides/render.py`), which the HTML tools edit until
  #2206. `project.json` keeps `template_id` and `theme`.
- `POST /projects/{slug}/apply-template` sets the deck's theme in `deck.json` and renders
  `deck.html` again, in one commit; a deck without `deck.json` answers 409, a legacy one 409.
  It checks the deck on its new theme first (`deck_check.require_valid_deck`, #2205): a deck
  that does not fit is refused with the report (422), nothing is committed.

## Render check (#2205)

Every route that writes `deck.json` checks it first: schema, structure and render
(`apps/nexus/slides`, [docs/adr/20261223_nexus_slides_render_check.md](../../../../../../../../../../docs/adr/20261223_nexus_slides_render_check.md)).
Today that is `apply-template`; #2206 routes every write through `require_valid_deck`
(with `base=` the saved document, so only the changed slides are measured). Without
Chromium a save answers 503; `slides_render_check: optional` (`SLIDES_RENDER_CHECK`) is for
development only. The Chromium pool starts with the API (`main._startup`) and closes at
shutdown. Tests set `app.state.slides_browser` (`slides.testing.CleanBrowser`,
`MissingBrowser`); `conftest.py` measures every slide clean by default.
- The HTML seeds, their catalog and their image folders are gone (#2204); a deck made from
  one keeps its `deck.html`.

## Tests

```bash
uv run pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/slides \
  libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/iam/office_guards_test.py -q --no-cov
```

`slides__primary_adapter__FastAPI_repo_test.py` runs the routes on a real IAM and git on
disk: the repository made on the first deck and closed to another workspace, history,
diff and version per deck, legacy decks read-only, no Coder runtime, no source control
call in the routes. `decks_test.py`: `deck.json` as an opaque document, publish, legacy.
`drive_assets_test.py`: the drive folder and the Files rules. `exports_test.py`: exports under
`operations/slides/<deck>/` through the drive port, the versions, a reader refused. `deck_check_test.py`: a save
refused with the report (schema, render), 503 without Chromium, `optional`.
