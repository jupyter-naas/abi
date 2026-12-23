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
| `drive_assets.py` | A deck's images in the workspace drive: `save_deck_asset`, `read_deck_asset`, `list_deck_assets` |
| `templates.py` | Base templates: `abi/default` and those of `slides_template_sources`, the default and hidden ones (settings), the starter deck and its files |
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
`drive_assets_test.py`: the drive folder and the Files rules.
