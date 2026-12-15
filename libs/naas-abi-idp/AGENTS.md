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
**core-free**: it depends on `naas-abi-sdk`, `naas-abi-proto`, `authlib`,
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
  keys (ES256) are secrets `idp/signing-keys/<kid>`, its HMAC key for sign-in
  codes `idp/code-key`.

## Files

| File | Role |
|---|---|
| `module.py` | `ABIModule`: wiring, the two apps, maintenance |
| `__main__.py` | `python -m naas_abi_idp`: `ABI_NATS_URL`, `ABI_SERVICE_KEY`, `ABI_DISCOVERY_PROJECT`, `ABI_IDP_*` |
| `configuration.py` | `IdPConfiguration` (also `from_environment`), `Branding`, `ClientConfiguration` |
| `ports.py` | `DocumentStore`, `SecretStore`, `Mailer` and the errors |
| `service.py` | `IdPService`: users, groups, clients, sign-in codes, sessions, refresh tokens |
| `limits.py` | `RateLimiter`: counters in documents, one compare-and-set per attempt |
| `keys.py` | `KeyRing`: ES256 keys, rotation, JWKS, the code HMAC key |
| `oidc.py` | The authlib server: grants, token and ID-token generation, revocation |
| `web.py` | The public ASGI app (`idp` app): discovery, JWKS, `/authorize` (a valid `login_hint` is mailed a code at once, then 303 to `GET /login/code`), login pages, `/token`, `/revoke`, `/userinfo`, `/logout` |
| `admin.py` | The admin ASGI app (`admin` app): JSON API for the provisioning port |
| `pages.py` | The login pages and the sign-in mail, with branding |
| `adapters/sdk.py` | The ports over the SDK's `document`, `secret` and `email` services |
| `adapters/memory.py` | In-memory adapters (tests, the generic identity suite) |
| `models.py` | The records; `secrets_hash.py` scrypt, SHA-256 and HMAC helpers |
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
  `idp/code-key`, so a copy of the documents alone yields nothing.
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
  100 a day) slow the address down instead: each code then takes one guess.
  Only a sign-in clears them. The counters are kept per address whether or not
  it is registered: the answer never says.
- Code mails per address: 5 per window from one client, 30 from every client
  together (`rate_limit_email_sends`, `rate_limit_email_sends_per_address`),
  and 20 a day from one client (`rate_limit_email_sends_per_window`).
- Limits per client IP: failures against a tight
  budget (wrong guesses, requests for unregistered addresses: 20 / window) and
  code requests against a loose one (`rate_limit_ip_sends`, 100 / window), so a
  peer many users share is not locked out by their ordinary sign-ins. The IP
  comes from `x-abi-client-ip`, which the trusted route sets from the connection
  as uvicorn resolved it (`FORWARDED_ALLOW_IPS`).
- The mail leaves in the background (`background_mail`) and an unregistered
  address costs the store what a registered one does, so neither the page nor
  its timing tells them apart.
- A new password or email ends the user's provider sessions and revokes their
  refresh tokens, as disabling does.
- Self-registration with just an email: `signup_enabled` (off; `abi dev up`
  turns it on). Otherwise a user exists because the admin API created them.
- Password sign-in is optional (`password_login_enabled`, off): scrypt hashes.
  A password has no code to void, so its guesses are also bounded for the
  address as a whole: `max_attempts` (5) per `rate_limit_window_seconds` from
  every client together, besides the per-client budgets.

### OIDC

- Authorization code + **PKCE S256, required of every client**; `redirect_uri`
  matched exactly; a code is spent when first presented, a second use revokes
  what it issued; ID tokens (ES256) carry `email` / `email_verified: true`
  (the provider mailed the address a code), `groups` (the **group names**) and
  `nonce`; access tokens are ES256 JWTs, **at most 10 minutes**; refresh tokens
  rotate on every use, a replayed one revokes its family; disabling a user ends
  their sessions and refresh tokens. A rotation keeps the successor first, then
  retires the token presented (compare-and-set), and discards the successor when
  the retirement fails or loses: a store that fails a write mid-refresh (a 5xx)
  leaves the presented token live, so the client's retry works and is never taken
  for a replay (#1789).
- Client credentials, for service accounts (confidential clients created by the
  admin API; the secret is shown once, kept hashed).
- Discovery (`/.well-known/openid-configuration`), JWKS (`/jwks.json`, the
  active key and the retired ones kept 24 h). **No introspection.**
- **`/logout`** (OIDC RP-Initiated Logout 1.0) ends the provider session and
  clears its cookie. It answers 302 to `post_logout_redirect_uri` (with `state`)
  only when `id_token_hint` is an ID token this provider signed for its issuer
  (an expired one too), its `aud` names an enabled client, a `client_id`, when
  sent, is that client, and the URI is an **exact** entry of the client's
  `post_logout_redirect_uris`; a repeated parameter redirects nowhere. Else it
  shows the "Signed out" page. That page links to the first entry of the hinted
  client's list, when that client is enabled (the `aud` is read without the
  signature when the key is gone, only to choose the client); never to a value
  of the request. There is no
  origin rule: the web app's login page is on another origin than the API's
  sign-in callback, and a sign-in redirect URI must not become a sign-out
  target, nor the reverse.
- A client document stores `post_logout_redirect_uris` only when the list is
  not empty (`Client.to_doc`). An IdP older than the field fails to read a
  client that has it (`from_doc` is `cls(**data)`): before a downgrade, remove
  the field from those clients. Clients without a list need nothing.
- The provider's own session (`abi_idp_session`, 8 h) signs a user in again
  without a code; `prompt=login` and `max_age` force it. So does a `login_hint`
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

### The two apps

| App | Reached by | Authorized by |
|---|---|---|
| `idp` | browsers and relying parties, through Nexus at `/idp` (a dedicated trusted route) | nobody: a login page has no user yet |
| `admin` | services over NATS (`abi.app.v1` requests to the app, as every module app) | discovery's `discovery:OpenApp` on `abi:discovery:app/<project>/idp/admin`, **and the app itself**: only the engine's own accounts (`api`, `engine`: `admin.ADMIN_ACCOUNTS`) acting for nobody; a user, a module account or a CI account is refused whatever discovery allowed |

The admin API (JSON): `GET/POST /users`, `GET /users/{id}`, `GET /users/by-email`,
`PATCH /users/{id}`, `DELETE /users/{id}` (204: their sessions end and their refresh
tokens are revoked first; the address is free again), `POST /users/{id}/disable|enable`
(disabling ends their sessions and refresh tokens too), `GET/POST /groups`,
`DELETE /groups/{id}`, `PUT/DELETE /groups/{group}/members/{user_id}`,
`GET/POST /clients` (`post_logout_redirect_uris` is set on create only),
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
| `ABI_IDP_ISSUER` | the public issuer URL, `https://<host>/idp` (required; http on localhost only) |
| `ABI_IDP_CLIENT_ID`, `ABI_IDP_CLIENT_SECRET`, `ABI_IDP_REDIRECT_URIS` | the client ABI signs in as; seeded at start, the secret hashed |
| `ABI_IDP_POST_LOGOUT_REDIRECT_URIS` | that client's `post_logout_redirect_uris` (comma-separated): where `/logout` may send the browser, exact strings. For Nexus: its `frontend_url` without a trailing slash, plus `/auth/login`. The `abi dev`, `abi deploy local` and `abi deploy dokploy` stacks set it from the scaffold's `frontend_url`: a project that changes `frontend_url` (another host, a path prefix) or sets `nexus_config.frontend_url` in its dev `config.yaml` sets this value itself. Unset: sign-out ends on the "Signed out" page. https (http on localhost only), no fragment; a bad value stops the start. `ABI_IDP_CONFIG` sets the field on any client |
| `ABI_IDP_SIGNUP`, `ABI_IDP_PASSWORD_LOGIN` | `1` to enable |
| `ABI_IDP_FROM_EMAIL`, `ABI_IDP_FROM_NAME`, `ABI_IDP_APP_NAME` | the sender and the name on the page. No `ABI_IDP_FROM_EMAIL` (the default): the engine's email adapter sends from its own configured sender (Outlook's `user`, the `from_email` of SMTP / SES / SendGrid), the mailbox the deployment already set up. A refused mail is logged with the provider's answer (`EMAIL_DELIVERY_FAILED`) and its code dropped |
| `ABI_IDP_MAILBOX_URL` | a local stack's catch-all mailbox (Mailpit: `http://localhost:8025`); the code page links to it. http(s) only. Leave unset in production |

Branding (`branding`, and `domain_branding` by email domain) in the JSON file:
colors (`primary_color`, `accent_color` on hover, `background_color`,
`card_color`, `input_color`, `text_color`), `border_radius`, logo URL,
`favicon_url` (the tab icon: an https URL or a path), footer, tab title; the page
loads no script and no font, only the logo and the tab icon. The defaults
and the layout are those of the Nexus login page (square corners, borderless
fields): give the provider the same values as the Nexus `tenant` block so the
two pages look alike.

## Running it

| Where | How |
|---|---|
| `abi dev up` | automatic in NATS mode when the project names no other provider, or names `provisioning: builtin` (`dev_modules.with_builtin_idp`); the overlay configures the provider; mail goes to the local email adapter (`storage/email/`) |
| Docker (`abi deploy local`, `abi deploy dokploy`) | the `idp` service of `docker-compose.yml`, its own SDK-only container. `abi deploy` generates its key into `.env` (`IDP_SERVICE_KEY`); the engine registers it at boot and approves the manifest of its own copy of `naas_abi_idp` (`IAMService.provision_first_party_module`), so it starts with nothing to do by hand. A manifest that differs waits for `abi iam module approve module/<project>/idp` |
| By hand | `ABI_NATS_URL=... ABI_SERVICE_KEY=abi_sk_... ABI_DISCOVERY_PROJECT=... ABI_IDP_ISSUER=... python -m naas_abi_idp` |

Module id `idp` is reserved to this module: the seals and the secret endpoint
treat any account `module/<project>/idp` as the IdP, and only an admin creates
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
