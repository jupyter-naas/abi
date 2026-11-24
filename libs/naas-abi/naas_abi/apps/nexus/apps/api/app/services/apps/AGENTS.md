# Apps domain - AGENTS.md

## Purpose

The apps of the modules (engine modules' `apps/<name>/manifest.json`, remote modules' apps from
discovery) as a workspace lists and opens them. Who may open an app is its module scope (`scopes.py`,
`module:OpenApp`, `../iam/AGENTS.md` "Module scopes"), IAM's decision alone: a workspace keeps no
on/off state of its own for an app.

## Files

| File | Role |
|---|---|
| `port.py` | `AppInfo`, `AppsResponse`: the catalog's HTTP schemas |
| `adapters/primary/apps__primary_adapter__FastAPI.py` | The catalog discovery and the routes (its docstring lists them) |
| `scopes.py` | `app_scope(app_id)`: `<module path>:<app>` or `remote/<module id>:<app>` to `app/<module>/<name>` |
| `links.py`, `app_html_access.py`, `remote/` | Links to `/app-html/`, remote apps' grants and the workspace they open in |
| `module_app_routes.py` | `/app-module/<grant>/…` (a bundled app, sandboxed), `/app-html/…` (the catalog URL), `AppApiFromSandbox` (CORS of its page on its `api_paths`) |
| `sandbox.py` | The sandbox CSP and headers of `/app-module/` and `/app-remote/`; `planted_link` (a `?token=` from another site) |
| `assets.py` | The browser files of an app: what `/app-html/` serves and an import copies |
| `projects/import_access.py` | Who may copy a module app into a project: the route's and the agent tool's one check |
| `pages_sso.py`, `adapters/secondary/workspace_organization.py` | ES256 tokens for the Pages portals of an organization; the organization of a workspace |

## Rules

- **IAM alone lists and opens.** `GET /api/apps/?workspace_id=` lists exactly the apps of the loaded modules and of
  READY remote modules the caller may open there and the workspace offers (`authz.filter_scopes`), the platform
  admin included; no role holds an app by itself. `access-token`, `remote-grant` and the workspace a remote app opens in (`remote/access.py`) ask
  the same scope (`authz.require_scope`). A workspace that should not offer an app denies it in a policy.
- **A remote app is installed while a READY module serves it** (`_remote_app_info`): the Apps pages and the
  workspace settings list only installed apps, as for a loaded module's.
- **No per-workspace switch.** The app-config routes (`GET|POST /api/apps/{ws}`, `GET|PATCH|DELETE
  /api/apps/{ws}/{app_id}`) and `AppsService` are gone; `app_configs` is read by nothing here (the upgrade reads it
  once and drops it). The `nexus` actions they asked (`GetApp`, `InstallApp`, `UpdateApp`, `UninstallApp`) stay
  declared, deprecated (`../iam/catalog/apps.py`).

## Decision: a module's app never runs on the Nexus web origin (#904 G2, Gn4, C7, C13)

Bundled apps (`html:` in a manifest) were served at `/app-html/` on the web host too, framed with `allow-same-origin`:
any DOM XSS in any installed app ran with the web origin's authority (its session cookie, its CSRF token).

- **Served like remote apps.** `/app-module/<grant>/<module/path>/<app>/<file>` on the API origin, under a `sandbox`
  CSP without `allow-same-origin` or `allow-popups-to-escape-sandbox` (`sandbox.py`), `Referrer-Policy: no-referrer`,
  browser files only (`assets.py`). The grant in the path (an `/app-html/` link locked to the app's folder, minted by
  `POST /api/apps/access-token`, which returns the `path`) is its only credential, checked at every request. The web
  app frames that URL with the same sandbox and `?workspace=<id>`; the web host routes no path to the API.
- **`/app-html/` is the catalog URL.** The deployment's `ABI_API_KEY` gets the file, sandboxed. A user's link to one
  app is sent (307) to a fresh grant URL no longer than the link, unless the link came in the query of a request from
  another site (`Sec-Fetch-Site: cross-site`, 403): a crafted link would sign its victim into someone else's app. The
  query decides even when the same value is the bearer: the web host's proxy copies `?token=` into `Authorization`
  and forwards both, with `Sec-Fetch-*` (`sandbox.planted_link`). A link to every app (resource `/app-html/`) is
  refused there: re-minted, it would become a grant acting on an app's `api_paths` with no `module:OpenApp` asked.
  No cookie is set or read (the `abi_app_html_token` cookie was planted from any `?token=`); the guard is ASGI and
  covers WebSockets.
- **An app's own API.** A sandboxed page holds no session. Its grant is the `app` credential kind
  (`../auth/credentials.py`): accepted as its user on the `/api/` paths its manifest declares in `api_paths`, which
  may name no Nexus route (`valid_app_api_path`), read-only when a view made the link. Which module mounts a declared
  path is not checked: a manifest is a loaded module's code, trusted as that code is. The engine's guard of module
  routes takes the grant there too, as a bearer (`app_html_access.validate_app_api_grant`), so a guarded module route
  and one with its own caller check (`unguarded_api_paths` + `get_current_user_required`) both answer the page; the
  request runs for the grant's user. `AppApiFromSandbox` answers the page's `Origin: null` on those paths only, `*` and
  never credentials, an unhandled error included (a 500 the page can read). A sign-out ends these links with the
  remote apps' grants (`links.revoke_app_links`).
- **The page reads its own URL**: the workspace from `?workspace=`, the grant from its path; never `window.parent`.
- **Import** (#904 C7): one check, `projects/import_access.authorize_module_app_import`, which the route
  (`POST /api/app-projects/import`) and the App Builder agent's `edit_module_app` both make: `CreateAppProject`, the
  catalog app named by its exact id (`catalog_app`; `module_app_dir` finds no folder for any other id, so `a:b/c` for
  module `a.b`'s app `c`, allowed by an offer of module `a` whole, copies nothing), then `module:OpenApp` on that app.
  The copy holds the app's browser files alone.
- **Pages SSO** (`pages_sso.py`, #904 C13): a token is minted only for a hostname the configuration registers to the
  organization of the workspace (`pages_sso_portals`), names that organization (`org`) and hostname (`aud`), and is
  signed with ES256 by `pages_sso_signing_key`; portals verify with `GET /api/apps/pages-sso/jwks.json` (public) and
  hold no secret. The HMAC `pages_sso_secret` is retired (ignored, with a warning).
- **No credentials in a listing**: the apps and modules APIs return no `demo_login` / `demo_password` (#904 Cn2).

Consequences:

- An app that reached `window.parent` (its location, its storage) no longer can: it reads `?workspace=` and sends its
  grant (People, Personnel Cockpit: `web/lib/nexus.js`). An app that calls an API declares it in `api_paths`; one
  that mounted routes under `/app-html/<module>/<app>/` for its page moves them under `/api/` and declares them.
- A link sent in an email still opens when the user clicks it from Nexus or types it; from another site it is refused.
- A Pages portal moves from the shared secret to the JWKS and checks `org` and `aud`; a deployment sets
  `pages_sso_signing_key` (a P-256 private key in PEM) and its `pages_sso_portals` (YAML, or `PAGES_SSO_PORTALS` as JSON).
- **Accepted residual: a grant URL itself can be sent to someone.** `/app-module/<grant>/…` and `/app-remote/<grant>/…`
  carry their grant in the path, so a link to one, mailed by its owner, opens the owner's app session (the page then
  calls its `api_paths` as the owner). It is not refused by `Sec-Fetch-*`: every navigation inside the sandbox comes
  from an opaque origin (`Sec-Fetch-Site: cross-site`), user-activated links in an app opened in a new tab included,
  and the Nexus web and API hosts may be different sites. What bounds it: the grant opens one app, for one user,
  eight hours at most, revocable; the page runs sandboxed and acts on nothing but that app's own paths; the victim is
  in a session of the attacker's, not the reverse (no data of the victim's is reachable through it).

## In a view

`access-token`, `remote-grant` and `app-projects/{slug}/preview-token` are reads sent by POST that a view allows
(`../view_as/reads_by_post.py`); `sso-token` is refused. A link made in a view (`links.mint_link`, which reads the view of
the request) is the person's and: ends no later than the view (`not_after`), is marked in its description
(`OpenedLink.view`), is revoked when the view ends (`links.revoke_view_links`, asked by `ViewAsService`), is audited as
`iam.view_as_open_app` (`view_as.runtime.audited_open`, fail-closed), and is forwarded by the remote proxy
(`remote/http_routes.py`, at `/app-remote/…` and `/app-html/remote/…`) for GET and HEAD only: any other method is
"Read-only: you are viewing as <name>" (403), and the fresh grant the catalog URL makes stays the view's. Consequences: each open in a view mints a grant key for the person, which counts toward their link quota
(`LinkLimitReached`, 429); the links of a view are revoked with it, so the quota comes back. Details:
`../view_as/AGENTS.md`, "Apps opened in a view".

## Tests

```bash
uv run --frozen pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/apps -q --no-cov
```

`adapters/primary/apps__primary_adapter__FastAPI_iam_test.py`: who lists, opens and links apps, the listing exactly
what IAM allows (a Deny removes an app), an admin or owner with no policy listing and opening none, the grant `path`, no
demo credentials, Pages SSO per organization. `module_app_routes_test.py`: the sandbox of `/app-module/` and
`/app-html/`, the redirect and the cross-site refusal, the CORS of an app's API. `pages_sso_test.py`: ES256, `org` and
`aud`. `../auth/credential_boundaries_test.py`: the `app` credential's reach.
