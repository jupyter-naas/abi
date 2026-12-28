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
- **Portal SSO.** `POST /api/apps/sso-token` mints a short-lived HMAC token (`pages_sso.py`) for the portal of
  one module app. `app_id` is required (without it, 422) and `module:OpenApp` on that app alone decides: the route
  asks nothing else. In order: a request made with a key that has a limit is a 403
  (`refuse_a_limited_credential`, as for a link: the portal's session would be a credential of its own); an id that
  is no app's is a 400; no OpenApp on it is a 403; an app the catalog of loaded modules lacks is a 400, a remote
  app's too (it opens at `/app-html/remote/`, with no portal host, and the web app never asks for it); an audience
  that is not that app's host (`pages_sso_audiences`, a hostname without its port) is a 400; an app with no secret
  is a 404 "This app has no portal sign-in". The secret is looked up after OpenApp, so the 404 tells nothing to
  someone who may not open the app.
  - **One secret per app, opt-in.** `pages_sso_secrets` (`PAGES_SSO_SECRETS` as JSON) maps an app id
    (`<module_path>:<app_dir>`, as `_scan_apps_catalog` sets it) to the secret that app's portal alone shares. An
    app that is not listed, or listed with an empty secret, gets no token. A value that is not a JSON object of
    strings (`PAGES_SSO_SECRETS=<bare secret>`, the likeliest slip while migrating) is read as no secrets with an
    error naming the shape, never the value (`read_portal_secrets`): it turns portal sign-in off, it never stops
    Nexus from starting. The old single `pages_sso_secret` signs nothing: `NexusConfig` still accepts the key (a
    project that sets it loads) and, when it is not empty, logs how to move it; the API logs the same at start while
    `PAGES_SSO_SECRET` is set where `Settings` reads (`config.settings_environment`: the process environment over
    `.env`).
  - **The token names its app.** Its claims are `app` (the app id), `aud` (the bare hostname), `email` (the
    signed-in user; the body cannot name another), `exp` and `scope`. `verify_pages_sso_token(..., app_id=)`
    checks `app` too; without `app_id` it checks what it always did, so a portal that ignores the claim still
    accepts the token.
  - **The dev origin.** On a local Nexus on loopback, the setting `nexus_dev_app_urls` (`NEXUS_DEV_APP_URLS`:
    `id=url`, comma-separated) may add the host of that app's dev origin (`pages_sso.dev_app_url`). The map has no
    built-in entries.
  - **The web app is told who has one.** `GET /api/apps/` sets `portal_sign_in` on an app with a secret (the fact,
    never the secret). For that app alone the Apps page opens a root address at `/login.html`
    (`appBaseEmbedUrl`) and asks for a token (`portalSsoTokenRequest`, always with `app_id`); on any error it opens
    the app without `?sso=`. Every other external app opens at the exact `url` of its manifest.
  - A view refuses the route.
- **How an app opens** is its manifest's `open_in`: `embed` (default, framed) or `new_tab`, for a site that refuses to
  be framed (`X-Frame-Options`, `frame-ancestors`): the Apps page makes no iframe and shows an "Open" button. The
  module says it because the page cannot find out: for any cross-origin frame, refused or loaded, `load` fires and
  `contentDocument` is `null`. An unknown value is logged and read as `embed`. A remote module's app is always
  `embed`: Nexus serves its page itself.
- **A remote app is installed while a READY module serves it** (`_remote_app_info`): the Apps pages and the
  workspace settings list only installed apps, as for a loaded module's.
- **Remote apps' WebSockets.** A page opens a WebSocket at a relative URL below its grant root:
  `/app-remote/<grant>/<module_id>/<app>/<path>` (`remote/http_routes.py`, `serve_remote_app_socket`). The
  catalog URL `/app-html/remote/…` takes none: a browser does not follow a redirect on a handshake. At the
  handshake Nexus reads the grant (`_granted`'s rule: 401 when IAM refuses it or it opens another app),
  refuses a link made in a view (403), forwards the headers through the HTTP allow-list (`_forwarded_headers`:
  the app's own cookies only) and keeps the Nexus credentials out of the query (`_query`). It opens the socket
  through `RemoteAppDirectory.open_socket` on a READY instance, with the call context of HTTP (a delegation for
  the grant's user, narrowed to the grant's scope), and on another instance when the first refuses before its
  app ran (`MODULE_UNAVAILABLE`, `LEASE_EXPIRED`, `UNAVAILABLE`, no responders). It accepts the browser's
  socket only after the module's app accepted, with the app's subprotocol (one the browser asked for) and
  the handshake headers through `_returned_headers`. A refusal is a denial response with its status (the
  app's refusal 403, not published 404, no instance 503) when the server can send one, else a close (1008 for
  401 and 403, 1011 otherwise). `Origin` is not checked: the page's origin is opaque (`null`), and the grant
  is the credential. While the socket is open the grant is read again every `GRANT_RECHECK_SECONDS` (60): a
  grant revoked or expired, or of a user now suspended, closes the socket with 1008 both ways. Limits: open
  sockets per module per API worker (`MAX_SOCKETS_PER_MODULE`, 256, 503 past it) and the message size
  (`MAX_SOCKET_MESSAGE_BYTES`, 1 MiB, 1009). When the browser leaves, the module gets its close code (1001
  for a browser gone without one) and Nexus stops pulling; when the module ends the socket, the browser gets
  its code (1006 is sent as 1011). uvicorn's WebSocket lines on `uvicorn.error` hold the path: they are
  redacted (`RedactWebSocketGrantFilter`, with `RedactGrantFilter` on `uvicorn.access`).
- **No per-workspace switch.** The app-config routes (`GET|POST /api/apps/{ws}`, `GET|PATCH|DELETE
  /api/apps/{ws}/{app_id}`) and `AppsService` are gone; `app_configs` is read by nothing here (the upgrade reads it
  once and drops it). The `nexus` actions they asked (`GetApp`, `InstallApp`, `UpdateApp`, `UninstallApp`) stay
  declared, deprecated (`../iam/catalog/apps.py`).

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

- **A portal token is for one app.** Decision: each portal app has its own secret, opt-in (`pages_sso_secrets`,
  app id to secret); a token names its app (`app`) and is signed with that app's secret; there is no form without
  `app_id` (it asked only `nexus:UseApp`, which every member holds, and took any hostname), removed without a
  deprecation period since no known caller used it. `aud` stays the bare hostname, so a portal's existing check
  still passes. Nexus signing with a key the portals can only verify (JWT + JWKS) was left out: with a secret per
  app, a portal's secret mints only its own sign-ins. Consequences: operators move `PAGES_SSO_SECRET` under the
  portal's app id (`pages_sso_secrets: {"<module_path>:<app_dir>": "{{ secret.X }}"}`, or the `PAGES_SSO_SECRETS`
  JSON) and give each portal its own secret; external apps that are not portals get no token and no email in
  their URL; a leaked portal secret mints only that portal's own sign-ins; two apps on one host, or every local
  portal, no longer accept each other's tokens once each has its own secret. `nexus:UseApp` stays declared,
  deprecated (`../iam/catalog/apps.py`), asked by no route.

- **WebSocket frames move as pulled batches (2026-12-01).** Decision: each side holds the frames it sends
  on a stream inbox of its own (`naas_abi_sdk.app_frames.FrameSource`), and the other side pulls them, one
  batch per pull with every queued frame up to one message's size, with the rules of the HTTP bodies
  (`app_streams.py`): sequence numbers, the same batch again for a lost reply, a keepalive, "peer gone",
  cancel. The queues are bounded and a reader with a full queue sends `hold` pulls. A push with a credit
  window was left out: it needs a second protocol beside the bodies' one, and its credits must survive a
  reconnect. `HttpRequest` is not reused: a socket is no request. Consequences: the latency of a frame is
  one pull's round trip when a pull waits; a slow side stops the other end to end (a slow app stops Nexus,
  which stops reading the browser); an idle socket costs a pull every keepalive in each direction; a socket
  outlives a reconnect of either side's NATS connection (an IAM kick), since a reader sends its pull again
  at once and the holder answers the same sequence again.

- **A socket is checked while it is open, and never opened from a view (2026-12-01).** Decision: Nexus
  reads the grant again every 60 s and closes the socket with 1008 when IAM no longer honours it (revoked,
  expired, its user suspended). A link made in a view opens no WebSocket (403), where HTTP allows GET and
  HEAD: a socket carries writes both ways, and Nexus cannot tell a read from a write in it. Consequences: a
  revoked grant or a suspended user keeps an open socket for at most a minute; each open socket asks IAM
  once a minute per API worker; an app opened in "view as" shows no live data that needs a socket.

## In a view

`access-token`, `remote-grant` and `app-projects/{slug}/preview-token` are reads sent by POST that a view allows
(`../view_as/reads_by_post.py`); `sso-token` is refused. A link made in a view (`links.mint_link`, which reads the view of
the request) is the person's and: ends no later than the view (`not_after`), is marked in its description
(`OpenedLink.view`), is revoked when the view ends (`links.revoke_view_links`, asked by `ViewAsService`), is audited as
`iam.view_as_open_app` (`view_as.runtime.audited_open`, fail-closed), and is forwarded by the remote proxy
(`remote/http_routes.py`, at `/app-remote/…` and `/app-html/remote/…`) for GET and HEAD only: any other method is
"Read-only: you are viewing as <name>" (403), it opens no WebSocket (the same 403), and the fresh grant the catalog URL makes stays the view's. Consequences: each open in a view mints a grant key for the person, which counts toward their link quota
(`LinkLimitReached`, 429); the links of a view are revoked with it, so the quota comes back. Details:
`../view_as/AGENTS.md`, "Apps opened in a view".

## Tests

```bash
uv run --frozen pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/apps -q --no-cov
```

`adapters/primary/apps__primary_adapter__FastAPI_iam_test.py`: who lists, opens and links apps, the listing exactly
what IAM allows (a Deny removes an app), an admin or owner with no policy listing and opening none.
The portal SSO route there too (`test_*sso*`, `test_a_dev_origin_*`, `test_an_app_without_a_secret_*`,
`test_two_apps_on_one_host_*`): who mints, for which email, app and audience, the 422 without `app_id`, the 404
without a secret, the dev origin's gate; `pages_sso_test.py`: the token and its `app` claim, the audiences, the
dev map, the loopback check, the secrets map (a malformed one included) and the start-up warning. The settings:
`../../core/config_test.py` (`PAGES_SSO_SECRETS` malformed or in `.env`, the old secret kept only in `.env`) and
`libs/naas-abi/naas_abi/ABIModule_test.py` (`pages_sso_secrets` from the YAML, the old `pages_sso_secret`).

Remote apps' WebSockets: `remote/http_routes_socket_test.py` (the grant at the handshake and every 60 s on a fake
clock, the 403 in a view, the header allow-lists both ways, the denial statuses, the close in both directions, the
1009 limit, the per-module cap, the log lines); `remote/adapters/discovery_test.py` (`open_socket`: the request,
frames both ways over a real broker, the retry elsewhere, the statuses, a refusal not retried). End to end, with a
real `nats-server`, an SDK module's FastAPI WebSocket route and the route on uvicorn, a reconnect of the module's
connection included: `remote/remote_sockets_integration_test.py` (marked `integration`).
