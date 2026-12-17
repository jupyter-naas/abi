# AGENTS - cockpit

Lightweight example. Prefer editing demo JSON / SPARQL stubs over growing the UI.

## Configuration

`config.yaml` is the source of truth for brand identity, default page, page
URL/order/enabled state/public access, banners, CSS variables, BFO colours, and
graph defaults. Do not duplicate those values in HTML or JavaScript.

Page components remain registered in `web/lib/registry.js`; configuration can
reorder, rename, disable, or change the URL of a registered page, but cannot
create a component. Page access is the `public` permission only; dataset
routes enforce it. Every `/api/personnel-cockpit` route (config included)
needs, in Nexus, the signed-in user and their membership of the workspace the
cockpit is opened in (`?workspace_id=`, `api/access.py`), with a session or a
personal key (`abi_pk_`); without Nexus, no one (401): there is no shared
deployment key. The browser sends both through `web/lib/nexus.js`
(`cockpitFetch`). The local dev server (127.0.0.1) overrides that check.
Missing-dataset errors name the storage key, never a path on the server.

Configuration ownership:

- `brand` - browser/app identity, rail mark, favicon, and font stylesheet
- `app.default_page` - landing page
- `app.pages` - `page_id`, URL segment, label, order, enabled state,
  permissions, icon, and banner
- `theme.css_variables` - all shared CSS design tokens
- `app.banner_restore_label` / `theme.banner_icons` - dismiss and restore controls
- `theme.bfo_buckets` / `theme.process_slide` - graph and process colours
- `graph` - initial focus/distance/view, canvas dimensions, and every control
  shown in the graph parameters panel
- `logs` - graph mutation operation, human/agent owners, and target named graph used when
  exporting the demo audit ledger

`config_loader.py` validates the YAML. The browser receives a safe subset from
`GET /api/personnel-cockpit/config`; `web/lib/config.js` applies it, and
`web/js/shell.js` creates navigation and page sections dynamically.

Entities are generated data, not application configuration. The default entity
comes from `data/globals/entities.json`: an organization with
`"is_default": true`, or otherwise the first organization. Do not add
`app.default_entity` to `config.yaml`. `config_loader.load_default_entity()`
provides the same selection to Python and injects it into the public browser
payload.

Do not add page metadata back to `index.html`, `shell.js`, CSS `:root`, or a
parallel JavaScript pages constant. `web/lib/pages.js` is only a config-backed
compatibility shim for browser tabs that cached the old module graph; it must
not contain page definitions.

### Adding or changing a page

1. Add/edit the page entry in `config.yaml`. `order` values and URL segments
   must be unique.
2. For a new `page_id`, add its component under
   `web/components/pages/<page_id>/` and register the mount function in
   `web/lib/registry.js`.
3. Add its dataset mapping to the exporter's `page_datasets` in
   `domains/personnel/apps/cockpit/scripts/export_demo_apps_from_graph.py`.
4. Regenerate data so `data/entities/<id>/manifest.json` contains the page.

Configuration controls the UI and access; the entity manifest controls which
datasets a page loads. Keep both aligned. Changing a page URL does not rename
its dataset folder or `page_id`.

### Permissions

Permissions are enforced by `api/routes.py`, not only by hiding navigation.
Without an authentication adapter, `public` is the only granted permission;
pages with any other permission are omitted from public config/manifests and
their datasets return HTTP 403. Do not claim role-based security until an
authenticated session is implemented server-side.

The configured `logs.owner` is only a demo export default. A production audit
must take the human and software-agent owners and timestamps from the authenticated graph-write request
and the triple-store adapter, rather than trusting browser-provided values.

## Naming

- Python package: `cockpit`
- Catalog id / kebab: `personnel-cockpit`
- Object-storage prefix (personnel module datastore): `personnel/apps/cockpit/`
- Entity ids mirror url slugs with hyphens → underscores (``demo`` → ``demo``)

## Data

Committed datasets live under ``data/`` and are served to the UI through
``api/`` (``GET /api/personnel-cockpit/entities/demo/...``).

- ``data/entities/<id>/manifest.json`` - page → dataset paths for that entity
- ``data/entities/<id>/<page>/`` - page-ready aggregates the UI reads
- ``data/globals/entities.json`` - sidebar entity dropdown (organization perimeters)
- Build input graph: ``domains/personnel/data/graph/personnel_demo.ttl``

The queries and the shaping of their rows live in ``graph_query.py``; the
exporter calls them to write the datasets. It reads both query files (people
and personnel) and hands the graph page builder HR roster rows through
``graph_page_roster``.

The graph page itself is not the cockpit's: ``GraphPage.js``, its payload
builder and ``graph-page.css`` belong to the people module
(``intelligence/modules/people/apps/people/graph_page/`` and
``scripts/graph_payload.py``). The cockpit loads the page from
``/api/personnel-cockpit/graph-page/`` (mounted by the personnel module and
the dev server). Change the page there, and keep ``css/app.css`` in step for
the cockpit shell.

Regenerate with ``make demo-data`` (from ``domains/personnel``). Dev server:
``make app-personnel-cockpit``. Do not invent manager hierarchies - not in the ontology.

## Web layout

Mirrors Financial Cockpit conventions (Next.js-style folders, vanilla ES modules):

```text
web/
├── app/[entitySlug]/[pageId]/page.js   # route contract
├── components/pages/<pageId>/          # one module per manifest page
├── lib/{api,config,routes,registry}.js
└── js/shell.js                         # bootstrap + nav
```

URLs: ``/{entity_url_slug}/{configured_page_url}`` (e.g.
``/demo/graph``). API reads ``entity_id`` and stable `page_id` paths.

## Pages

| page_id | SPARQL tools / content |
| --- | --- |
| workforce | `find_active_employees`, `find_employees_by_status`, `find_headcount_by_job_family` |
| graph | person search + distance 1–3 hop filter on process graph |
| processes | BFO 7-buckets process docs (`processes/processes.json`) |
| logs | demo graph mutation audit → `logs/ledger.json`, one aggregated graph-mutation row per imported person (process, start/end, owner, server IP/site, type, status, triples, graph); labels expand to URIs and triples open as Turtle in a dialog |

## Verification

Run from the ABI repository root:

```bash
uv run pytest libs/naas-abi-marketplace/naas_abi_marketplace/domains/personnel/apps/cockpit/config_loader_test.py -q
uv run ruff check libs/naas-abi-marketplace/naas_abi_marketplace/domains/personnel/apps/cockpit
node --check libs/naas-abi-marketplace/naas_abi_marketplace/domains/personnel/apps/cockpit/web/js/shell.js
```

After changing config, restart `make app-personnel-cockpit`: the config API
reloads YAML per request, but the development server reads permitted SPA URL
segments at startup.
