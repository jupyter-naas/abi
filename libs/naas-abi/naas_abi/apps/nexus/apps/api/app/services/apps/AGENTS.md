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
- **A remote app is told what the user may do with the drives outside the workspace** (#1988). With each request
  it forwards for a user in a workspace, `remote/http_routes.py` sends Nexus's decision for Platform Files and the
  workspace's Organization Files (`AppRequest.drives`, `HttpRequest.platform_files` and `org_files`: `off`, `read`
  or `write`; `files/drive_access.py`: IAM for the user **and** the workspace's offer), at most `read` for a link
  made in a view, `off` while IAM is not there. The SDK's app host keeps it only from Nexus: its service account, or
  the delegation for the user that names the host's own account as the actor (how Nexus calls an app), and gives it to the app as `request.scope["abi"]["files"]` (`naas_abi_sdk.drives`). A module reads it there instead
  of asking IAM `explain` for the user alone (ADR `20261211_workspace_drives_double_check`).
- **Portal SSO.** `POST /api/apps/sso-token` mints a short-lived ES256 token (`pages_sso.py`) for the portal of
  one module app, in the workspace's organization. `app_id` is required (without it, 422) and `module:OpenApp` on
  that app decides who may ask. In order: a request made with a key that has a limit is a 403
  (`refuse_a_limited_credential`, as for a link: the portal's session would be a credential of its own); an audience
  that is not a bare hostname is a 400; an id that is no app's is a 400; no OpenApp on it is a 403; an app the
  catalog of loaded modules lacks is a 400, a remote app's too (it opens at `/app-html/remote/`, with no portal
  host, and the web app never asks for it); an audience that is not that app's host (`pages_sso_audiences`, a
  hostname without its port) is a 400; no `pages_sso_signing_key` is a 503; a hostname that `pages_sso_portals`
  does not register to the workspace's organization is a 403. The last two come after OpenApp, so they tell
  nothing to someone who may not open the app.
  - **Signed by Nexus alone.** `pages_sso_signing_key` (`PAGES_SSO_SIGNING_KEY`) is a P-256 private key in PEM;
    portals verify with `GET /api/apps/pages-sso/jwks.json` (public) and hold no secret, so no portal can mint a
    sign-in, for itself or for another. The HMAC secrets sign nothing: the shared `pages_sso_secret`, and
    `pages_sso_secrets` (one per app, from main before the merge of #904). `NexusConfig` still accepts both keys
    (a project that sets them loads) and, when one is not empty, logs how to move to the signing key; the API logs
    the same at start while `PAGES_SSO_SECRET` or `PAGES_SSO_SECRETS` is set where `Settings` reads
    (`config.settings_environment`: the process environment over `.env`, `retired_secret_warning`).
  - **The token names its app and its organization.** Its claims are `iss`, `aud` (the bare hostname), `app` (the
    app id), `org`, `sub` (the user's id), `email` (the signed-in user; the body cannot name another), `scope`,
    `iat`, `exp` and `jti`. `verify_pages_sso_token(..., organization_id=, app_id=)` checks `org`, and `app` when
    given; a portal that does not name the app still accepts the token.
  - **The dev origin.** On a local Nexus on loopback, the setting `nexus_dev_app_urls` (`NEXUS_DEV_APP_URLS`:
    `id=url`, comma-separated) may add the host of that app's dev origin (`pages_sso.dev_app_url`). The map has no
    built-in entries. That host must be registered to the organization too.
  - **The web app needs nothing.** The Apps page always sends `app_id` (`portalSsoTokenRequest`), and on any error
    it frames the app without `?sso=`.
  - A view refuses the route.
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
- **Pages SSO** (`pages_sso.py`, #904 C13): a token is minted only for an app the caller may open, for its host,
  when the configuration registers that hostname to the organization of the workspace (`pages_sso_portals`); it
  names the app (`app`), that organization (`org`) and hostname (`aud`), and is signed with ES256 by
  `pages_sso_signing_key`; portals verify with `GET /api/apps/pages-sso/jwks.json` (public) and hold no secret. The
  HMAC secrets are retired (ignored, with a warning). See "A portal token is for one app" below.
- **No credentials in a listing**: the apps and modules APIs return no `demo_login` / `demo_password` (#904 Cn2).

Consequences:

- An app that reached `window.parent` (its location, its storage) no longer can: it reads `?workspace=` and sends its
  grant (People, Personnel Cockpit: `web/lib/nexus.js`). An app that calls an API declares it in `api_paths`; one
  that mounted routes under `/app-html/<module>/<app>/` for its page moves them under `/api/` and declares them.
- A link sent in an email still opens when the user clicks it from Nexus or types it; from another site it is refused.
- A Pages portal moves from its HMAC secret to the JWKS and checks `org` and `aud`; a deployment sets
  `pages_sso_signing_key` (a P-256 private key in PEM) and its `pages_sso_portals` (YAML, or `PAGES_SSO_PORTALS` as JSON).
- **Accepted residual: a grant URL itself can be sent to someone.** `/app-module/<grant>/…` and `/app-remote/<grant>/…`
  carry their grant in the path, so a link to one, mailed by its owner, opens the owner's app session (the page then
  calls its `api_paths` as the owner). It is not refused by `Sec-Fetch-*`: every navigation inside the sandbox comes
  from an opaque origin (`Sec-Fetch-Site: cross-site`), user-activated links in an app opened in a new tab included,
  and the Nexus web and API hosts may be different sites. What bounds it: the grant opens one app, for one user,
  eight hours at most, revocable; the page runs sandboxed and acts on nothing but that app's own paths; the victim is
  in a session of the attacker's, not the reverse (no data of the victim's is reachable through it).

## Decisions

- **A dev origin is an audience on a local Nexus on loopback only.** Decision: the SSO route takes the host of an
  app's `nexus_dev_app_urls` entry as an audience while `nexus_env` is `local` and `frontend_url` is on a loopback
  host (`localhost`, `*.localhost`, a loopback address); the map is a `Settings` field, read like every other
  setting. Consequences: `nexus_env` defaults to `local` and no deploy template sets it for the API, so it alone
  would honour the map on a deployed Nexus; `frontend_url` is the web app's public origin there, so a forgotten
  `NEXUS_DEV_APP_URLS` adds nothing. `abi dev up` (`http://localhost:<port>`) and `abi deploy local`
  (`https://nexus.localhost` by default) keep it. A deployment that leaves `frontend_url` at its loopback default would count
  as local, but its sign-in already sends people to that origin. The web app gates the iframe separately
  (`next dev` only, `applyDevAppUrl`).

- **A portal token is for one app, of one organization, signed by Nexus alone (#904 C13, merged with main's
  per-app tokens).** Decision: a token names its app (`app`, asked with `module:OpenApp`), its hostname (`aud`,
  that app's host) and the workspace's organization (`org`, the hostname registered to it in `pages_sso_portals`),
  and is signed with ES256; portals verify with the JWKS. Main had moved, before this merge, from one shared HMAC
  secret to one HMAC secret per app (`pages_sso_secrets`) and had left JWT + JWKS out, since a per-app secret mints
  only that portal's sign-ins. The audit (C13) asked for asymmetric signing and an organization binding: with any
  HMAC secret the portal holds what signs, so a leaked or hostile portal mints sign-ins for any user it names, and
  nothing tied a portal to one organization. The merge keeps main's checks on the app and the ES256 signing and the
  organization binding of #904; the per-app secrets are retired. There is no form without `app_id` (it asked only
  `nexus:UseApp`, which every member holds, and took any hostname). Consequences: operators set
  `pages_sso_signing_key` and register each portal's hostnames to its organization; a deployment that had
  `pages_sso_secrets` gets no token until then, with a warning at start; portals move from HMAC to the JWKS and
  check `org` (and `app` if they want); external apps that are not portals get no token and no email in their URL;
  two apps on one host no longer accept each other's tokens when the portal checks `app`. `nexus:UseApp` stays
  declared, deprecated (`../iam/catalog/apps.py`), asked by no route.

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
demo credentials. The portal SSO route there too (`test_*sso*`, `test_a_dev_origin_*`, `test_two_apps_on_one_host_*`,
`test_a_pages_sso_token_is_for_a_portal_of_the_workspaces_organization`): who mints, for which email, app,
organization and audience, the 422 without `app_id`, the 503 without a signing key, the dev origin's gate.
`module_app_routes_test.py`: the sandbox of `/app-module/` and `/app-html/`, the redirect and the cross-site refusal,
the CORS of an app's API. `pages_sso_test.py`: ES256, `app`, `org` and `aud`, the audiences, the dev map, the loopback
check and the start-up warning of the retired secrets. The settings: `../../core/config_test.py` (a retired secret in
the environment or `.env`) and `libs/naas-abi/naas_abi/ABIModule_test.py` (the retired keys in the YAML).
`../auth/credential_boundaries_test.py`: the `app` credential's reach.
