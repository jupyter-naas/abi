# naas-abi-idp - AGENTS.md

## Purpose

The built-in OIDC identity provider of ABI: the default provider of `abi dev up`
and of small installs, where nobody runs Okta or Zitadel. It keeps the flow
Nexus had: **register with just an email, sign in with a code** emailed to it.
The engine's side of the same flow (verifying its ID tokens, mapping `(issuer, sub)` to IAM users, the
provisioning port that calls this provider's admin app) is
[`libs/naas-abi-core/.../services/identity/AGENTS.md`](../naas-abi-core/naas_abi_core/services/identity/AGENTS.md);
Nexus's side, the relying party, is
[`libs/naas-abi/.../services/oidc/AGENTS.md`](../naas-abi/naas_abi/apps/nexus/apps/api/app/services/oidc/AGENTS.md).

It is an **SDK module** (`naas_abi_sdk.BaseModule`), `module_id = "idp"`, and
**core-free**: it depends on `naas-abi-sdk`, `naas-abi-proto`, `authlib`
(1.8 or later: its own loopback rule is what lets an http issuer on
localhost, 127.0.0.1 or [::1] work, with or without a port),
`cryptography` and `starlette`, never on `naas_abi_core` or Nexus (its Docker
image fails to build if core sneaks in). Out of scope: SAML, brokering other
IdPs, MFA policies.

**Provably separate from Nexus and the engine:**

- It runs as the service account `module/<project>/idp`, with the default
  permission manifest of `document`, `secret` and `email`: its own Document
  Service namespace (`idp`), its own secrets (`idp/...`) and `email:Send`.
- The engine **seals** that namespace and those secrets to this account (module
  id `idp`): not even `api` or `engine` reads them, whatever their policies say
  (`services/document/iam_catalog.py`, `services/secret/iam_catalog.py`,
  `secret_nats_contract.may_use`). Tests: `DocumentService_authorization_test.py`,
  `secret__primary_adapter__NATS_test.py`.
- It never uses Nexus's `secret_key`; Nexus never reads its data. Its signing
  keys (ES256) are secrets `idp/signing-keys/<kid>`, its HMAC keys for sign-in
  codes `idp/code-keys/<kid>` (an older release's single `idp/code-key` is read
  for its codes, then deleted).

## Files

| File | Role |
|---|---|
| `module.py` | `ABIModule`: wiring, the two apps, maintenance |
| `__main__.py` | `python -m naas_abi_idp`: `ABI_NATS_URL`, `ABI_SERVICE_KEY`, `ABI_DISCOVERY_PROJECT`, `ABI_IDP_*` |
| `configuration.py` | `IdPConfiguration` (also `from_environment`), `Branding`, `ClientConfiguration` |
| `ports.py` | `DocumentStore`, `SecretStore`, `Mailer` and the errors |
| `service.py` | `IdPService`: users, groups, clients, sign-in codes, sessions, refresh tokens |
| `limits.py` | `RateLimiter`: counters in documents, one compare-and-set per attempt |
| `keys.py` | `KeyRing`: ES256 keys, rotation, JWKS, the code HMAC keys, `purge` of retired keys |
| `oidc.py` | The authlib server: grants, token and ID-token generation, revocation |
| `web.py` | The public ASGI app (`idp` app): discovery, JWKS, `/authorize` (a valid `login_hint` is mailed a code at once, then 303 to `GET /login/code`), login pages, `/token`, `/revoke`, `/userinfo`, `/logout` |
| `admin.py` | The admin ASGI app (`admin` app): JSON API for the provisioning port |
| `pages.py` | The login pages and the sign-in mail, with branding |
| `adapters/sdk.py` | The ports over the SDK's `document`, `secret` and `email` services |
| `adapters/memory.py` | In-memory adapters (tests, the generic identity suite) |
| `models.py` | The records; `secrets_hash.py` scrypt (passwords), SHA-256 (client secrets, tokens) and HMAC helpers |
| `Dockerfile` | SDK-only image (named contexts `abi_proto`, `abi_sdk`) |
| `requirements.txt`, `build-requirements.txt` | What the image installs, with hashes: `uv export --frozen --no-dev --no-emit-project --no-emit-package naas-abi-proto --no-emit-package naas-abi-sdk --format requirements-txt -o requirements.txt` after any change to `uv.lock` (`tests/test_image.py` fails until then); hatchling for the local packages |

## Design

**Synchronous domain, async edges.** Authlib is synchronous, so the HTTP layer
runs `IdPService` and the OIDC server in worker threads, and the SDK adapters
(`adapters/sdk.py`) schedule the async engine services on the module's loop.
Build the service with `asyncio.to_thread` (`module.py`): an adapter called
on the loop's own thread would wait on itself.

**The document is the unit of atomicity** (Document Service: no transactions).
A sign-in challenge, a refresh token, a counter: one document each, changed with
`replace(doc, ...)` (compare-and-set), so replicas and parallel requests agree.

### Sign-in codes

- 8 digits (`code_length`), emailed, valid 15 minutes; stored as an HMAC under
  a code key (`idp/code-keys/<kid>`, named by the code), so a copy of the
  documents alone yields nothing.
- **A code belongs to the sign-in that asked for it** (the pending login's
  cookie, in the web flow): only that sign-in's guesses reach it, so nobody
  else's failures void it or lock its owner out. At most 2 are live per
  sign-in (`max_active_codes`: a new code replaces the oldest).
- **Each code takes `max_attempts` (5) wrong guesses**, counted *before* a
  guess is judged (parallel guesses spend one budget), across every live code
  of the sign-in; the guess that spends them voids the code.
- **Failures add up across windows, per client**: one client's wrong guesses
  for an address (`max_failures`, 10 in `failure_window_seconds`, a day) end in
  a refusal for that client only, logged as a warning with a tag of the
  address (not the address). Every client's together (`max_failures_per_address`,
  100 a day) slow the address down instead: each code then takes one guess,
  except for a known browser (throttling model, below). Only a sign-in clears them. The counters
  are kept per address whether or not it is registered: the answer never says.

- A new password or email ends the user's provider sessions and revokes their
  refresh tokens, as disabling does.
- Self-registration with just an email: `signup_enabled` (off; `abi dev up`
  turns it on on a loopback bind only, `ABI_DEV_IDP_SIGNUP=1` to force it).
  The user is made when the code mailed to the address is verified, never by a
  GET or a code request. Otherwise a user exists because the admin API created
  them.
- **Stored addresses follow the rules of this release.** At start the module
  rewrites each user's stored email to the form `normalize_email` gives now
  (`migrate_emails`: `bob@exämple.com` becomes `bob@xn--exmple-cua.com`, so
  the user is still found). An address the rules refuse (a non-ASCII local
  part, `_` in a domain label, comments, brackets), or whose new form another
  user holds, is left as it is and logged as a warning with the user's id and a
  tag of the address: that user cannot sign in until an admin changes the
  address (`PATCH /users/{id}`).
- Password sign-in is optional (`password_login_enabled`, off): scrypt hashes.
  A password has no code to void, so its guesses are also bounded for the
  address as a whole: `max_attempts` (5) per `rate_limit_window_seconds` from
  every client together but known browsers, besides the per-client budgets.
- **Email verification.** `User.email_verified_at` is set when a code mailed
  to the user's current address opens the account, and cleared when the
  address changes; `email_verified` (ID token, userinfo) says whether it is
  set. A password sign-in or an admin's change proves nothing, so an account
  that never signed in with a code carries `email_verified: false`. Nexus
  links an account of the old login only on `true`, and an invitation's
  pending grants attach only on `true` (`invites/runtime.py`): a person who
  signs in by password waits for one code sign-in before either happens. That
  is the intent (D7 of audit #904).

### Throttling model

Every limit counts either **the client** or **the address**, never something
an attacker can choose for free.

- **The client** (`service.client_key`) is the browser's IP address as Nexus's
  trusted route saw it, an IPv6 address **by its /64** (one subscriber's
  prefix: a fresh address in it is no fresh client), an IPv4-mapped one as its
  IPv4. Only the route says where a browser is: the `x-abi-client-ip` header
  counts when the caller (`scope["abi"]`, set by the app host from discovery)
  is the service account `api` acting for nobody. Any other caller of the `idp`
  app over NATS (a module that depends on `idp`, `engine`, a service acting for
  a user) is its own client, `principal:<id>[:<user>]`, whatever header it
  sends; outside an app host (a test server), the connection's peer. Per-client
  limits always apply: there is no "no IP, no limit".
- **Per client**: code mails for an address, 5 per window and 20 a day
  (`rate_limit_email_sends`, `rate_limit_email_sends_per_window`); code
  requests, 100 per window (`rate_limit_ip_sends`, loose: a proxy's address is
  every user's when it is not trusted); wrong guesses, 20 per window
  (`rate_limit_ip_attempts`); sign-ins started (`/authorize` saving a request),
  100 per window (`rate_limit_authorize`, as loose as the request budget for
  the same shared-proxy reason: past it, 429 and nothing is written); failed
  client authentications at `/token` and `/revoke`, 20 per window
  (`rate_limit_client_auth_failures`: past it, 429 before any secret is
  checked; tight on purpose, since only failures count and clients are
  servers holding a secret).
- **Per address**, every browser the address does not know together: code
  mails, 10 per window and 50 a day (`rate_limit_email_sends_per_address`,
  `..._per_address_per_day`), which bound what a mailbox can be sent; password
  guesses, `max_attempts` per window; the slow-down above.
- **Known browsers.** A browser that signed in as an address gets the cookie
  `abi_idp_device` (`device_days`, 90; a document per browser holding tags of
  the addresses, never the addresses). The per-address limits never refuse or
  slow it down, and a flood of other sign-ins never evicts its live code (past
  `_MAX_LIVE_CODES` the codes of unknown browsers go first): whoever hammers an
  address cannot lock its owner out of a browser they used before, from any
  network. A browser holding a live provider session is made known at its next
  `/authorize` (a browser signed in before this cookie existed, for one).
- **What a flood still does, plainly.** The day cap is spent by about 50 code
  requests for the address from 10 clients (5 each): from then on **every
  browser the address does not know is refused for up to 24 hours** (until the
  oldest of the 50 leaves `failure_window_seconds`). Right after the upgrade
  that brought `abi_idp_device`, no browser is known but those with a live
  provider session (8 h), so for a while this covers every account. Before,
  the same lockout needed about 30 requests every 5 minutes, all day, and the
  mailbox got them all. The remedy is an admin's: `POST /users/{id}/unlock`
  (admin API) starts the address's own budgets again; per-client budgets stay.
- **The same budget, registered or not.** A request for an unregistered,
  disabled or registered address spends the same counters, keeps a code (one
  read, one write) and answers the same 303 or the same 429; a guess judges the
  sign-in's codes whatever the address. Only whether a mail leaves differs, in
  the background.
- **A busy counter.** A counter everyone shares (`failures:<address>`) that is
  changed on every try lets the attempt through uncounted (`busy_allows`)
  rather than refuse the next caller, who did nothing; a client's own counters
  still refuse.
- The mail leaves in the background (`background_mail`) and an unregistered
  address costs the store what a registered one does, so neither the page nor
  its timing tells them apart.
- **Another site's link mails nothing.** `/authorize` mails a hinted address at
  once only when the browser's `Sec-Fetch-Site` (which Nexus forwards) is not
  `cross-site`; a cross-site GET shows the email page filled with the hint, and
  the person sends the code. Without the header (older browsers, scripts) the
  code is mailed, as before.
### OIDC

- Authorization code + **PKCE S256, required of every client**; `redirect_uri`
  matched exactly; a code is spent when first presented, a second use revokes
  what it issued; ID tokens (ES256) carry `email` / `email_verified` (above),
  `groups` (the **group names**) and `nonce`; access tokens are ES256 JWTs,
  **at most 10 minutes**; disabling a user ends their sessions and refresh
  tokens. Every authorization response, an error redirect too, carries `iss`
  (RFC 9207; discovery says `authorization_response_iss_parameter_supported`).
- **Refresh tokens** (RFC 9700 §4.14): rotated on every use, and a refresh that
  gets no new one (the client dropped `offline_access`) still retires the one
  it used; a used token that comes back revokes its family. A token lives
  `refresh_token_days` (30) and a family never outlives `refresh_token_max_days`
  (90) after its sign-in (`family_created_at`), however often it rotates. A
  refreshed ID token keeps the sign-in's `auth_time` and `amr`. A refresh
  token stored by an older release kept neither: its refreshed ID tokens carry
  no `auth_time` (a relying party's `max_age` check fails, as it should, rather
  than pass on the time of a refresh), and its family's cap runs from that
  token's own creation. A rotation keeps the successor first, then retires the
  token presented (compare-and-set), and discards the successor when the
  retirement fails or loses: a store that fails a write mid-refresh (a 5xx)
  leaves the presented token live, so the client's retry works and is never
  taken for a replay (#1789).
- Client credentials, for service accounts (confidential clients created by the
  admin API; the secret is shown once). Client secrets are random, so they are
  kept as SHA-256 (`sha256$`), checked in microseconds before anyone is
  authenticated; an older release's scrypt hash is still read and replaced
  once its secret is shown (a failure to store the new hash is logged, never a
  failed request). Passwords stay scrypt.
- Discovery (`/.well-known/openid-configuration`), JWKS (`/jwks.json`, the
  active key and the retired ones kept 24 h; after that the retired key's
  private half and document are deleted). The code HMAC key rotates every
  `code_key_rotation_days` (30): each code names its key, the old key opens its
  codes until they expire and every replica has seen its successor
  (`code_ttl_seconds` + `REFRESH_SECONDS`), then it is deleted (`KeyRing.purge`,
  from the module's maintenance). **No introspection.**
- The provider's own session (`abi_idp_session`, 8 h; at most
  `max_sessions_per_user`, 10, the oldest ends first; listed and ended through
  the admin API) signs a user in again without a code; `prompt=login` and
  `max_age` force it. So does a `login_hint`
  that is not the session user's address: the browser is never signed in as
  someone else than the application asked for (a hint equal to it signs in at
  once, with no code), and the new session's cookie replaces the old one.
- **`login_hint`: the address is typed once.** Nexus passes the address of its
  login form as `login_hint`. When it is an address (`normalize_email`), no
  session is usable and `prompt` is not `none`, `/authorize` validates the
  request as always (client, exact `redirect_uri`, PKCE), saves it, sets
  `abi_idp_login`, mails the code (`request_code`, the same limits and errors
  as `POST /login/email`: past a limit, the 429 "Too many attempts" page), and
  answers **303** to `{issuer}/login/code`. `GET /login/code` shows the code
  page for the hinted address and never sends a code, so a reload sends
  nothing. `GET /login` ("Use another address, or send a new code") and
  `GET /login/password` pre-fill the hint, editable. No hint, an invalid one or
  `prompt=none`: the empty email page, no code sent. A registered, unregistered
  or disabled address gets the same 303 and the same page, and the address is
  never logged. The pages stay script-free: the code is sent on the server.
- **Logout** (`/logout`): a GET with an `id_token_hint` this provider signed,
  for the session's user (or with no session left), ends the session and
  returns to `post_logout_redirect_uri` only when the hint's client registered
  it, **exactly** (`post_logout_redirect_uris`, `ABI_IDP_POST_LOGOUT_REDIRECT_URIS`).
  Without a valid hint the GET ends nothing: the page asks, and its form POSTs
  a token bound to the session cookie (an HMAC of it), which another site
  cannot make. That confirmation ends on the "Signed out" page: with no
  verified hint there is no client whose registered URI could be checked, so
  `post_logout_redirect_uri` and `state` are not followed.

### The two apps

| App | Reached by | Authorized by |
|---|---|---|
| `idp` | browsers and relying parties, through Nexus at `/idp` (a dedicated trusted route) | nobody: a login page has no user yet. Only Nexus's route (`api` acting for nobody) says where a browser is; any other caller is limited as itself (throttling model above) |
| `admin` | services over NATS (`abi.app.v1` requests to the app, as every module app) | discovery's `discovery:OpenApp` on `abi:discovery:app/<project>/idp/admin`, **and the app itself**: only the engine's own accounts (`api`, `engine`: `admin.ADMIN_ACCOUNTS`) acting for nobody; a user, a module account or a CI account is refused whatever discovery allowed |

The admin API (JSON): `GET/POST /users`, `GET /users/{id}`, `GET /users/by-email`,
`PATCH /users/{id}`, `DELETE /users/{id}` (204: their sessions end and their refresh
tokens are revoked first; the address is free again), `POST /users/{id}/disable|enable`
(disabling ends their sessions and refresh tokens too), `GET/POST /groups`,
`DELETE /groups/{id}`, `PUT/DELETE /groups/{group}/members/{user_id}`,
`GET/DELETE /users/{id}/sessions` (the user's provider sessions: id, sign-in
time, methods, expiry; `DELETE` ends them all),
`DELETE /users/{id}/sessions/{session_id}`, `POST /users/{id}/unlock` (lift the
limits of the user's address after a flood; per-client limits stay),
`GET/POST /clients` (with `post_logout_redirect_uris`),
`POST /clients/{id}/disable|enable`, `POST /keys/rotate`.
Errors are `{"error": <code>, "message": ...}` (400, 404, 409). `OpenApp` is a
read-level action, which a service account holds once it holds a workspace role
(`builtin.platform.viewer`), so discovery's answer is not enough: the app host hands
the app the verified actor (`scope["abi"]["principal"]`: `id`, `kind`, `name`, from
discovery's `AuthorizeApp`), and `admin.py` checks it itself. Test:
`tests/test_admin.py` (a module account that holds `viewer` gets 403). The default
manifest of a module that depends on `idp` also denies the admin app
(`naas_abi_sdk.permissions`). Its caller is the provisioning port of the engine's
identity service (`ProvisioningBuiltinIdP`).

### The trusted route and the engine

- **Nexus** (`apps/nexus/.../services/idp/`): `/idp/...` is the issuer
  (`https://<host>/idp`). Only the instance running as `module/<project>/idp`
  answers (`binding.py`: the account's subject token is compared with the
  instance's), only while a provider has `provisioning: builtin`, only an
  allow-list of paths, only `abi_idp_*` cookies on path `/idp`, no Domain, always
  `HttpOnly` and `SameSite=Lax`, Nexus's own CSP (no script, no framing), no
  Nexus session cookie ever reaches the module, `Secure` wherever the issuer is
  https. It serves Nexus as the relying party (its redirect URI's origin and the
  web app's) and the origins in `idp_client_origins`; `/authorize` refuses any
  other `redirect_uri`, which would end in a blocked redirect (a CSP
  `form-action` applies to the redirect after a post). The module is hidden from the
  apps catalog and no generic route opens it (`INTERNAL_MODULES`).
- **The engine** reads the issuer's discovery document, JWKS and token endpoint
  over NATS, through the `idp` app (`IdPAppNATS`, `OIDCHttpBuiltinIdP` in core's
  identity service), never over HTTP; the discovery document may name only
  endpoints below the issuer.
- **The client address is Nexus's word.** Every per-client limit trusts the
  `x-abi-client-ip` the route sets from `request.client.host`, which the engine
  API takes from `X-Forwarded-For` only for the proxies in `FORWARDED_ALLOW_IPS`
  (the deploy templates name theirs: `caddy`, `dokploy-traefik`; see
  `naas_abi_core/apps/api/AGENTS.md`).
  A deployment that trusts every hop (`*`) lets a browser name any address and
  spend anyone's budget; one that trusts none behind a proxy puts every user
  behind the proxy's single address (the loose request budget is sized for
  that). The production default of that setting is Nexus's, not the IdP's.
- **The engine is a full IdP admin.** `engine` acting for nobody passes the
  admin app's check (`admin.ADMIN_ACCOUNTS`), as `api` does: whatever holds the
  engine's credential can create users, add them to groups and rotate keys
  here. That is the provisioning port's design (the engine checks the rights
  of whoever it acts for before it calls); protect the engine's credential as
  an IdP admin's.
- **Cookie scope, residual risk.** The `abi_idp_*` cookies are host-only with
  `Path=/idp`, so they cannot carry the `__Host-` prefix (it requires
  `Path=/`). A host under the web host (with `--coding`, `*.coder.<web host>`
  runs user code) could set a parent-domain cookie of the same name for
  `/idp` and plant its own provider session in a victim's browser (login
  CSRF). Nexus's sign-in always sends `login_hint`, and a session whose
  address is not the hint is never used, which blunts it; a relying party that
  sends no hint is exposed. Moving the cookies to `Path=/` and `__Host-` would
  send them with every Nexus request: not done.

## Decisions

- **The engine and Nexus are not identity providers.** They verify the tokens of OIDC providers configured
  engine-wide under `identity.providers`; Nexus is an OIDC client (authorization code + PKCE, a server-held
  session cookie, nothing in `localStorage`). Providers are not per organization; `organization_domains.provider`
  routes the logins of a verified email domain to one, else the default provider is used. A user is
  `(issuer, sub)`, never an email; accounts are never linked across providers.
- **This provider is a core-free SDK module** (this package), running over NATS, so that `abi dev up` and a
  small install need no Okta, Zitadel or Docker: register with an email, sign in with a code. SAML, brokering
  other IdPs and MFA policies are out of scope. It is the one provider whose verified email may take over an
  account of the old Nexus login, because it proves an address by mailing a code (`provisioning: builtin`).
- **It runs as a module account** `module/<project>/idp` like every remote module: it submits its permission
  manifest (the default one for `document`, `secret` and `email`), an admin approves it (`abi dev up` does), the
  broker confines it, and discovery binds the module id to that account. The built-in account `idp`
  (policy `builtin.idp`, covering only its own namespace, secrets and sender) stays for a deployment that prefers
  it. **Module id `idp` is reserved**: the seals of its namespace (`document`) and secrets (`secret`, `idp/`) name
  the account `idp` **and** the module id (`Seal.module_id`), and the secret endpoint's allow-list treats a module
  account of that id as the IdP (`secret_nats_contract.is_idp`); only an admin creates its account.
- **Its data and keys are private**: its own Document Service namespace `idp` and its secrets under `idp/`, sealed
  to its principal (not even `api` or `engine` reads them). It never uses Nexus's `secret_key`, and Nexus never
  reads its data.
- **It gets a dedicated trusted route** (`/idp` on Nexus's host, forwarded over `abi.app.v1`), because the
  sandboxed `/app-remote/<grant>/` path of remote apps forbids what a login page needs: access before sign-in,
  cookies and form posts. Only the module running as `module/<project>/idp` may answer there, and the route is
  configured, never discovered.
- **The admin RPCs are a second app** (`admin`, JSON over `abi.app.v1`), never on the public route. Discovery's
  `OpenApp` is read-level and any service account holding a workspace role has it, so the app refuses any caller
  but `api` and `engine` acting for nobody. A module that depends on `idp` has the admin app denied in its default
  manifest, and the platform viewer/member policies Deny it too.
- **Throttling counts the client or the address, and a known browser is exempt
  from the address's limits** (audit #904, D1 to D5). Refusing every requester
  of an address once it is flooded let one attacker lock anyone out; not
  bounding the address let them flood its mailbox. The address's limits now
  bound strangers only: a browser that signed in as the address before
  (`abi_idp_device`) is never refused, slowed down or evicted by them. Clients
  are IPv6 /64s, the address comes only from Nexus's route, and registered and
  unregistered addresses spend the same budgets.
  *Consequences:* about 50 requests for an address (10 clients, 5 each) refuse
  every browser it does not know for up to 24 hours, which right after the
  upgrade means every account but those with a live provider session; an admin
  lifts it (`POST /users/{id}/unlock`). The mail strangers can have one address
  sent is 50 a day. `abi_idp_device` is a long-lived cookie (90 days) that
  says nothing but "this browser signed in as these address tags".
- **Revocation.** Access tokens live 10 minutes at most (`configuration.MAX_TOKEN_SECONDS`), and an IAM
  suspension takes effect at once. There is no SCIM and no token introspection.
- **No external IdP is bundled.** Okta, Entra, Zitadel and Keycloak are documented at https://docs.naas.ai.
  Zitadel, a single pinned native binary the test helper downloads (as `nats-server`), is the external reference
  provider of the generic identity suite in core (`services/identity/tests/identity_contract.py`), which runs the
  same tests against this provider.

**Consequences.** A person whose email already belongs to a Nexus account of the old login cannot sign in until
the accounts are linked (`abi user migrate`). A deployment outside Docker or `abi dev` creates the
`module/<project>/idp` account and key itself (`abi iam service-account create ... --key`, `abi iam module
approve`). Group changes and offboarding reach ABI within ten minutes through token expiry, or at once through an
IAM suspension.

## Configuration

`IdPConfiguration` (JSON file via `ABI_IDP_CONFIG`, or the environment):

| Environment | Meaning |
|---|---|
| `ABI_IDP_ISSUER` | the public issuer URL, `https://<host>/idp` (required; http on localhost only, which authlib accepts by itself: `AUTHLIB_INSECURE_TRANSPORT` is never set) |
| `ABI_IDP_CLIENT_ID`, `ABI_IDP_CLIENT_SECRET`, `ABI_IDP_REDIRECT_URIS` | the client ABI signs in as; seeded at start, the secret hashed; each URI https (http on localhost only), as for admin-made clients |
| `ABI_IDP_POST_LOGOUT_REDIRECT_URIS` | where Nexus's sign-out may return, exactly (`<frontend_url>/auth/login`; `abi dev up` and the deploy templates set it) |
| `ABI_IDP_SIGNUP`, `ABI_IDP_PASSWORD_LOGIN` | `1` to enable (`abi dev up` sets `ABI_IDP_SIGNUP` on a loopback bind only, or with `ABI_DEV_IDP_SIGNUP=1`) |
| `ABI_IDP_FROM_EMAIL`, `ABI_IDP_FROM_NAME`, `ABI_IDP_APP_NAME` | the sender and the name on the page. No `ABI_IDP_FROM_EMAIL` (the default): the engine's email adapter sends from its own configured sender (Outlook's `user`, the `from_email` of SMTP / SES / SendGrid), the mailbox the deployment already set up. A refused mail is logged with the provider's answer (`EMAIL_DELIVERY_FAILED`) and its code dropped |
| `ABI_IDP_MAILBOX_URL` | a local stack's catch-all mailbox (Mailpit: `http://localhost:8025`); the code page links to it. http(s) only. Leave unset in production |

Branding (`branding`, and `domain_branding` by email domain) in the JSON file:
colors (`primary_color`, `accent_color` on hover, `background_color`,
`card_color`, `input_color`, `text_color`), `border_radius`, logo URL (an
https URL or a path: the mail has no CSP to block an http one; an http logo,
which older releases accepted, is left out with a warning and the provider
still starts),
`favicon_url` (the tab icon: an https URL or a path), footer, tab title; the page
loads no script and no font, only the logo and the tab icon. The defaults
and the layout are those of the Nexus login page (square corners, borderless
fields): give the provider the same values as the Nexus `tenant` block so the
two pages look alike.

## Running it

| Where | How |
|---|---|
| `abi dev up` | automatic in NATS mode when the project names no other provider, or names `provisioning: builtin` (`dev_modules.with_builtin_idp`); the overlay configures the provider; mail goes to the local email adapter (`storage/email/`) |
| Docker (`abi deploy local`, `abi deploy dokploy`) | the `idp` service of `docker-compose.yml`, its own SDK-only container. `abi deploy` generates its key into `.env` (`IDP_SERVICE_KEY`); the engine registers it at boot and approves the manifest of its own copy of `naas_abi_idp` (`IAMService.provision_first_party_module`), so it starts with nothing to do by hand. A manifest that differs waits for `abi iam module approve module/<project>/idp`. The key expires in a year (the engine logs a warning naming it 30 days before, then every six hours): replace it with `abi iam key rotate module/<project>/idp --overlap`, put the new value in `IDP_SERVICE_KEY`, restart `idp`, then run the `abi iam key revoke ...` it printed. Once it has expired, nobody signs in to Nexus. |
| By hand | `ABI_NATS_URL=... ABI_SERVICE_KEY=abi_sk_... ABI_DISCOVERY_PROJECT=... ABI_IDP_ISSUER=... python -m naas_abi_idp` |

Module id `idp` is reserved to this module: the seals and the secret endpoint
treat the account `module/<project>/idp` of the platform's project
(`nats.discovery.project`, the one Nexus binds) as the IdP, and only an admin creates
accounts.

**Accounts of the old Nexus login** move here (`abi user migrate`; the Nexus side is in `services/oidc/AGENTS.md`, "Accounts of the old login"):
`abi user migrate --apply` makes each of them exist as an IdP user with the same email
(`ProvisioningBuiltinIdP`), and at their first sign-in, with the address verified by the
code mailed to it, Nexus links the identity to the existing account and IAM user
(`iam.link_user`), which keep their roles and data. This is the only provider whose
verified email links an existing account; another provider's gets "email already belongs
to another account". Configured users (`users:`) are made here by the API at start.

## Tests

```bash
uv run pytest libs/naas-abi-idp/tests -q          # the provider, in memory
# The generic identity suite and Nexus's sign-in, against the built-in IdP:
uv run pytest libs/naas-abi-core/naas_abi_core/services/identity/tests/builtin_idp_contract_test.py --import-mode=importlib -q
uv run pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/oidc/oidc_sign_in_test.py -k BuiltinIdP --import-mode=importlib -q
```

`tests/` sits outside the package (as the SDK's). `adapters/memory.py` keeps the
semantics of the document service (create-only puts, versions, unique groups).

## Adding to it

- A new endpoint: a route in `web.py` (public) or `admin.py`, and for `web.py`
  the path in Nexus's allow-list (`services/idp/http_routes.py: ROUTES`): a path
  absent there is not served.
- A new stored record: a collection in `models.COLLECTIONS`, one document per
  atomic unit, `replace` for every change.
- Never import `naas_abi_core` or Nexus here.
