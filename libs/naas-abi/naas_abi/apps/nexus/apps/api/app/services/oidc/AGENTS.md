# Sign-in and credentials (Nexus as an OIDC relying party) - AGENTS.md

## Purpose

Nexus has **no login of its own**: no password, magic link, one-time code, reset, signup
or refresh token, and no token signed with `secret_key`. People sign in at an OIDC
identity provider the engine trusts (`identity.providers`: the built-in
[`libs/naas-abi-idp`](../../../../../../../../../naas-abi-idp/AGENTS.md) by default, or
Okta, Entra, Zitadel, Keycloak, ...), and Nexus is its relying party: authorization code
with PKCE, a server-held httpOnly session cookie with CSRF protection, nothing in
`localStorage`. The engine's side (verifying ID tokens, the `(issuer, sub)` to IAM user
mapping, the provider side of the PKCE flow) is
[`libs/naas-abi-core/.../services/identity/AGENTS.md`](../../../../../../../../../naas-abi-core/naas_abi_core/services/identity/AGENTS.md);
IAM, which authorizes, is [`.../services/iam/AGENTS.md`](../../../../../../../../../naas-abi-core/naas_abi_core/services/iam/AGENTS.md).
This file covers `services/oidc/` (the sign-in and the session) and `services/auth/`
(the account, and the credential every request presents).

## Files

| File | Role |
|---|---|
| `oidc/service.py` | `OidcSignInService`: `route`, `begin`, `complete`, `resolve` (the session a cookie names, refreshed when due), `logout`; the CSRF helpers; `PLACEHOLDER_EMAIL_DOMAIN` |
| `oidc/port.py` | `OidcSessionPersistencePort`, `IdentityGateway`, `PrincipalGateway`, the records (`OidcUser`, `SessionRecord`, `LoginRequest`) |
| `oidc/runtime.py` | `RUNTIME`: builds the service from the engine's identity and IAM; the cookie names (`session_cookie_name`, `binding_cookie_name`, `secure_cookies`), `session_secret` (a lenient parser: exactly one session cookie or none), `is_document_request`, the cookie-auth result; tests `configure` another |
| `oidc/adapters/primary/` | `/api/auth/oidc/{providers,route,login,callback,session,logout,web-pass}` |
| `oidc/web_pass.py` | The web app's pass: how the web app's own server routes know a browser is signed in (see "The web pass") |
| `oidc/adapters/secondary/engine.py` | The engine's identity and IAM, in process (`EngineIdentityGateway`; `EngineIAMPrincipals` caches "is the principal active" for 5 s) |
| `oidc/adapters/secondary/postgres.py` | `users`, `auth_sessions`, `oidc_login_requests`, `organization_domains` |
| `oidc/migration.py` | `migrate_users`: what `abi user migrate` runs (see "Accounts of the old login") |
| `oidc/sign_in_log.py` | The sign-ins Nexus refuses on its own and the sign-outs, in the event log (`identity:SignIn`, `identity:SignOut`), batched and best effort (see "What is recorded") |
| `oidc/auth_logs_migration.py` | `auth_events_v1`: the sign-ins, sign-outs and token revocations of the former `audit_logs` table, copied once into the event log |
| `auth/credentials.py` | Which credential kinds exist and where Nexus honours them (`accepted_kinds`, `bearer_credential`, `revoke_user_credentials`) |
| `auth/` (rest) | The signed-in user's account: `GET\|PATCH /api/auth/me`, the avatar. Nothing else of `/api/auth` |
| `identity_events/middleware.py` | `RequestIdentityMiddleware`: resolves the credential into the request's `CallContext` (`api` acting on behalf of the user) and leaves the session on `request.state.nexus_session` |
| `api_keys/` | Personal API keys (`/api/iam/api-keys`) |
| `apps/links.py`, `coding_environment/agent_credentials.py` | Links and the coding agent's key, as IAM keys |
| `secrets/migration.py`, `core/secret_key.py` | The key of workspace secrets (see "Keys") |

## Sign-in

- `GET /api/auth/oidc/login?provider=&email=&next=` starts it. `route(email)` answers
  the provider of the email's verified organization domain (`organization_domains.provider`;
  verified only with its DNS TXT proof `_nexus-verify.<domain>` or by a platform admin, and
  never a public mail domain, which routes nothing whatever an older row says; rows that
  differ only in case are one domain: `services/organizations/domain_proof.py`), else the
  engine's default provider; with neither `provider` nor `email` the default
  provider is used. The default provider never captures an email by itself (it would shut
  out every account it does not hold): it is a "Continue with ..." button and the target
  of a bare `/login`.
- The engine builds the authorization URL and **redeems the code** with the provider's
  client secret: Nexus never holds one. Nexus keeps the `state` (hashed), the `nonce` and the code
  verifier (both encrypted under `secrets_encryption_key`, migration `0076`) server-side
  (`oidc_login_requests`, single use, 10 minutes), bound to the browser by an httpOnly
  `__Host-nexus_oidc_binding` cookie (`Secure`, path `/`, `Lax`; `nexus_oidc_binding` over plain
  http on this machine) that the callback must present (`browser_mismatch` otherwise). A row
  stored before the upgrade, in plaintext, opens to nothing: `expired_request`. The binding
  cookie's old path (`/api/auth/oidc`) is cleared by `login` and the callback, so over plain http,
  where the name is the same, a sign-in begun before the upgrade leaves no second cookie. `next` is reduced to a
  path of the web app (`safe_next_path`: never another origin).
- Failures redirect to the web app's `/auth/login?sso_error=<code>` (`no_provider`,
  `unknown_provider`, `expired_request`, `browser_mismatch`, `sign_in_failed`,
  `token_rejected`, `suspended`, `email_in_use`, `provider_unavailable`).
- After the session exists, `on_signed_in` runs `invites.runtime.claimer`: the user's
  invitations are claimed (`services/invites/AGENTS.md`). Its failure never fails the
  sign-in.

### What is recorded (#1941)

Every sign-in, sign-out and token revocation is an event of the event log; nothing
writes the former `audit_logs` table (a test reads the code for it).

- **A sign-in** is core's `identity:SignIn`, published by the engine's identity service
  in the code exchange (`IdentityService.exchange_code`): signed in, failed (its OAuth or
  token-check code) or refused to a suspended user. Nexus does not record it again.
  Nexus records an `identity:SignIn` (`failed`, method `code`, the login page's code as
  `reason`) only for a refusal the identity service never saw: `expired_request` and
  `browser_mismatch` (before the exchange), `email_in_use` and the linked account's
  `suspended` (after it: the identity service recorded a sign-in that Nexus then
  refused), an unknown provider, an IAM refusal, an identity service that is not loaded
  (`OidcLoginError.recorded` says which). A provider's error on the redirect itself
  (`?error=`) is not recorded, as before.
- **A sign-out** (`POST /logout` with a session) is an `identity:SignOut`: the provider,
  the user's principal id, method `session`. A session that expires or that a refresh
  ends is not a sign-out.
- **A revocation of every token** (sign out everywhere, an account suspended or deleted)
  is IAM's `iam:TokenRevocation`, published by `IAMService.revoke_tokens`: Nexus records
  nothing more.
- `sign_in_log` queues each record in the request (stamped there: time, actor, trace) and
  a flusher thread appends them in batches as `api` (`EventService.publish_many`); an
  event log that is missing or failing never blocks, slows or fails a sign-in or a
  sign-out (the batch is logged and dropped). The app's shutdown sends what is left.
  Never a token, an email or an error's message.

## Users: one Nexus row per `(issuer, sub)`

- The row's `id` is the IAM principal id (`usr_...`, with `principal_id`, `idp_provider`,
  `idp_issuer`, `idp_subject`), so every place that keys a user by the call's id (the
  knowledge graph's `created_by`, the activity log, the kernel's personal resources) stays
  consistent. IAM resolves the real principal: its attachments, mapped groups and
  suspension apply on every kernel call Nexus makes for the user.
- **Emails are never linked or trusted by default.** Only a *verified* email is stored, and
  an address of an organization's verified domain only from the provider that domain routes
  to (`may_assert`; see "Decision: an email is trusted from the provider entitled to it"). A
  verified email another account holds refuses the sign-in (`email_in_use`) until an
  administrator links the accounts (`iam:LinkUser`). An absent or unverified email is
  stored as `<principal id>@unverified.internal` (`.internal` is reserved and never
  delegated), so no lookup, invitation or sign-in link by email finds the account.
  `trust_email` (provider setting) lets a provider whose directory controls the addresses
  count them as verified. A profile edit (`PATCH /me`) never changes the email: invitations
  find an account by email, and an address nobody proved would let a user take an
  invitation meant for another.
- Every sign-in refreshes the name, and a verified email the row did not have yet, only
  through the row's own provider (`idp_provider`): an identity an administrator linked to it
  does not rewrite it.

## The session

- The cookie `__Host-nexus_session` (`__Host-` + `oidc_session_cookie`; `session_cookie_name()`)
  holds a random secret; Nexus stores its SHA-256 (`auth_sessions.id`), the user, the IdP groups,
  and the provider's refresh and ID tokens **encrypted** under `secrets_encryption_key`.
  httpOnly, `Secure`, `Path=/`, no `Domain`, `SameSite=lax` by default
  (`oidc_cookie_samesite`; a web app on another site than the API needs `none` and HTTPS on
  both, and the API's CORS allows `X-CSRF-Token`). It lasts `oidc_session_max_age_hours`
  (7 days) at most. Over plain http on this machine (`abi dev`, `secure_cookies()` false) a
  browser keeps no `Secure` cookie everywhere, so the cookies keep their bare names
  (`nexus_session`, `nexus_oidc_binding`), not `Secure`.
- **Cookie tossing (#904 A3).** A browser keeps a `__Host-` cookie only when the host itself
  set it (`Secure`, `Path=/`, no `Domain`), so another origin of the site (a coding app on
  `*.coder.<web host>`) cannot plant one in its place; the bare `nexus_session` such an origin
  can still set with `Domain=<parent>` is never read where the prefixed one is used. The
  `Cookie` header is parsed leniently (`cookie_values`: a malformed pair is skipped, never the
  end of the header), and a request carrying the session cookie twice names nobody. Only space
  and tab are trimmed around a name, and a name must be exactly ours: Starlette decodes the
  header as Latin-1, and Chrome keeps `\xa0__Host-nexus_session` (or `\x85…`) as an ordinary
  cookie a sibling may set with `Domain=`, which `str.strip()` read as ours (#906 security review).
  Such a look-alike is ignored, not counted as a duplicate, so planting one signs nobody out.
  Sessions of before the rename (cookie `nexus_session` on a Secure deployment) end: people
  sign in again once.
- **The provider vouches for the user again** at `refresh_at`: at most 10 minutes after each
  verification, earlier when the ID token expires sooner. A refresh whose answer has no ID
  token is bound to the session's user by the provider's userinfo (`sub`), never by the
  `principal_id` Nexus names (core `IdentityService.refresh`, #904 E5). A refresh the provider refuses ends
  the session; a provider that cannot be reached, or answers a 5xx (its storage failing under
  load), authenticates nothing until it answers, and ends nothing: the request that tried is
  answered **503 with `Retry-After`** (`refresh_unavailable`; the web app signs out on a 401
  only), the session stays due, and the next request refreshes it (#1789).
  The refresh is **claimed** with a compare-and-set on `refresh_at` (a 30 s lease): of the
  requests and workers that find a session due, one refreshes, the others carry on with the
  session, so a provider that rotates refresh tokens never sees one replayed, and a claim
  whose holder died lapses by itself.
- Each request also checks that the IAM principal is active (cached 5 s): a suspension ends
  the session within 5 s, and the kernel denies the user's calls at once.
- **Logout** (`POST /api/auth/oidc/logout`, CSRF-checked) ends the session the request
  verified (`request.state.nexus_session`), never on a cookie's raw value alone (#904 A4). A cookie
  whose session was not verified (its refresh is due and the provider cannot be reached, a lookup
  failed) is ended too, by its digest, when the request carries that cookie's CSRF token, which no
  other page can make; otherwise the web app would show the person signed out while the cookie signs
  the next person at the computer in once the provider is back. Without that token (a form another
  page posts) it is a 403. It revokes its refresh token at the provider, ends the user's remote-app grants, ends the session's view
  (below, recorded "sign-out"), records an `identity:SignOut` (above), also for a session ended by its
  digest, and returns the provider's `end_session_url` when it has one.
- **A view on the session** ([`view_as/AGENTS.md`](../view_as/AGENTS.md)): an administrator's cookie
  session can carry a read-only view of another person in one workspace, 15 minutes at most
  (`view_as_views`, one row per session). While it runs, `RequestIdentityMiddleware` makes the request's
  credential and `CallContext` the person's (user id, `on_behalf_of` and the recorded IdP groups together),
  with the workspace's container; `request.state.nexus_session` stays the **viewer's** (so CSRF and `GET
  /api/auth/oidc/session` are the viewer's; `/session` adds `view`, or null), and `nexus_view` and `nexus_viewer`
  are on the state. Only a cookie session carries a view: a bearer credential never does, and a view that cannot be
  verified names nobody. The WebSocket handshake of a session in a view is refused.
- The request then runs as `api` acting on behalf of the principal, with the mapped IAM
  group ids (`RequestIdentityMiddleware`). A session whose signature, expiry or principal
  fails names nobody: the request is `ANONYMOUS`, never `api`.

### CSRF and what a cookie never authenticates

- A cookie-authenticated request that changes state carries `X-CSRF-Token`: an HMAC of the
  session secret, never stored, derived again on every request. The web app reads it from
  `GET /api/auth/oidc/session` and keeps it **in memory only**. Without it the request names
  nobody and authenticated routes answer 403 (`request.state.nexus_csrf_failed`).
- `GET /api/auth/oidc/session` answers `Cache-Control: no-store`: no cache keeps the token.
- **The cookie never authenticates a page or a frame.** A request the browser marks as a
  navigation (`Sec-Fetch-Mode: navigate`) or as a document, iframe, embed or object
  (`Sec-Fetch-Dest`) names nobody, and `/session` gives it no CSRF token: a link to an API
  URL never acts as the signed-in user, whatever it serves. The web app's own requests are
  `fetch` calls and keep working.
- **User bytes never run on the API origin**, which holds the cookie
  (`core/user_content.py`): routes that serve uploads send `user_content_headers` (sandbox
  CSP, `nosniff`, active types such as SVG, HTML, XML and script as `attachment`), and the
  security-headers middleware applies the same to any other `/api` response of an active
  type. Sandboxed apps (`/app-*`) keep their own policy.
- The web app holds the cookie session only and keeps no token (`stores/auth.ts`): use
  `authFetch`, or `withAuth` / `getAuthHeader(method)` + `authCredentials()` for a raw
  `fetch`, and `selectSession` / `hasSession` to know whether someone is signed in. The
  WebSocket handshake carries the cookie too.

### The web pass

The session cookie stays on the API's host, and the web app runs on another one
(`PUBLIC_WEB_HOST`, `PUBLIC_API_HOST`), so the web app's own server routes that fetch for a page
(`/api/image-data`, `/api/link-preview`, `/api/maps/*`) never see it. Once the browser knows its
session, it asks `POST /api/auth/oidc/web-pass` (cookie session, CSRF-checked) for a **pass**, and hands
it to the web app's `POST /api/web-pass`, which keeps it in an httpOnly, `SameSite=Strict` cookie of
the web host (`nexus-web-pass`). Those routes ask `GET /api/auth/oidc/web-pass` (the pass in
`X-Web-Pass`) whose pass it is, and keep the answer 15 seconds at most (a pass revoked at the API stops working there within them; #904, Gn7); without a live pass they answer
401. The pass is a link (`apps/links.py`): an IAM grant of the user, audience `abi:delegated:app`, bound
to `web-pass` and narrowed to nothing, eight hours at most and never past its session's end
(`ActiveSession.expires_at`), revoked at sign-out with the remote app grants. It opens no app (the app routes take `/app-html/` and `app-remote/` resources only) and is never
a session: all it says is who its user is. The web side is `apps/web/src/lib/web-pass.ts` (browser) and
`web-pass-server.ts` (routes). Tests: `web_pass_test.py`.

## Decision: an email is trusted from the provider entitled to it (#904 A1)

Several providers can be configured, and a provider's `email_verified` only says what that
provider checked (another organization's IdP, a directory where people edit their own address,
a social provider). Invitations, the sign-in claim and `services/people` find an account by
email, so an address one provider vouches for must not take what another person was given.

Decision:

- **An address of an organization's verified domain** (`organization_domains`, DNS-proved or set
  by a platform admin; never a public mail domain) is trusted from the provider that domain
  routes to, and from no other: `OidcSignInService.may_assert`. Another provider's verified claim
  to it is as good as unverified: a new account gets the placeholder
  (`<principal id>@unverified.internal`), an existing one keeps its email, an invited or old-login
  row is not bound by it. Whichever organization verified the domain, as the login page routes.
  A domain is one name in every spelling (`organizations/domain_proof.domain_spellings`: as typed,
  IDNA ASCII `xn--` and Unicode, IDNA 2008 and 2003): domains are stored as typed and providers send
  either form, so `xn--exmple-cua.com` is `exämple.com` in both adapters' `provider_for_domain`.
- **Any other address** is trusted from any configured provider that verified it (or that
  `trust_email` covers), as before: no organization owns it.
- **The provider that vouched for a row's email is the row's provider** (`users.idp_provider`):
  an email is written from a sign-in through that provider only, or by an invitation made through
  it. No separate column is kept.
- **Invitations follow** (`services/people`): an email of such a domain is invited through the
  domain's provider (another one named is a 422, `NoProviderError`), and an existing account is
  linked to it only when its row's provider is the domain's; another one (stored before the domain
  was verified, or a row of the old login) gets no grant, no pending invitation and no mail, and
  the inviting person a 409 (`EmailOfAnotherProviderError`, an `EmailTakenError`) until an
  administrator links the accounts (`iam:LinkUser`).

Consequences:

- Verifying a domain changes who may assert its addresses from then on; rows stored before keep
  their email (nothing is rewritten), and an invitation to one of them is refused until an
  administrator links or fixes the account.
- An organization whose old accounts sign in through the built-in provider while its domain routes
  elsewhere names that provider on them (`users[].provider`), as before.
- IAM's pending grants (`abi iam invite`) already name their provider: unchanged.
- `add_existing` (by user id) refuses such an account the same way.
- Tests: `oidc_sign_in_test.py::TestEmailsBoundToTheDomainsProvider` (with both spellings of a
  domain), `people/service_test.py` (`test_an_account_of_another_provider_is_not_linked_to_an_email_of_the_domain`
  and the tests after it), `people/adapters/secondary/postgres_test.py`, `organizations/domain_proof_test.py`.

## Credentials: which kind goes where

Every credential has a kind, derived from its audience, and Nexus honours it only where it
belongs (`auth/credentials.py`, `accepted_kinds(path, method)`):

| Kind | Credential | Accepted by |
|---|---|---|
| `session` | the cookie of an identity-provider login, or a session token the engine issued (`abi:session`, ES256) | every route, and the WebSocket |
| `api-key` | a personal API key (`abi_pk_...`), or the `abi:delegated:api-key` token it is exchanged for | `/api/*` except the session-only prefixes `/api/auth/` and `/api/iam/` |
| `coding` | a coding environment's key (`abi_pk_...`, audience `abi:delegated:coding`) | the OpenAI gateway only, `/api/v1/*`, which also takes a session and an API key |
| `relying-app` | a person's token for a registered third-party app (`abi:delegated:relying-app`, #2046) | the OpenAI gateway, `/api/v1/*`, and the file reads `GET /api/files/` (list) and `GET /api/files/raw/*` (download); nothing else, not the WebSocket |

- `RequestIdentityMiddleware` resolves the credential and leaves it on
  `request.state.nexus_credential`. A real credential of a kind the route does not take is
  refused with a 403 that names it (`nexus_credential_refused`), never read as a session.
  Never decode a bearer token by hand: `bearer_credential` verifies it against the engine's
  IAM (keys, and `abi:session` tokens), and a token signed by Nexus does not exist.
- **Everything else is not a session**: a link to every app, a preview link, a remote-app
  grant (they open their own routes) and an agent delegation (it is for the kernel and the
  module hosts) are refused here. A delegation names an actor (`act`) and is never a user's
  own credential. A bundled app's grant (an `/app-html/` link locked to one app) is the `app`
  kind: accepted as its user on the `/api/` paths its manifest declares (`api_paths`) and
  nowhere else, read-only when a view made it (`credentials.accepts`, `apps/AGENTS.md`).
- A key's own limit (`abi_scope`) travels in the call's `CallContext`, so it bounds every
  Nexus decision as it bounds every kernel one: a key narrowed to reading files reads like its
  user and writes nothing. A credential made here has a reach of its own, so a request that
  carries a limited credential may not make another (`refuse_a_limited_credential`).
- **Links are IAM grants** (`apps/links.py`): `/app-html/` links, `/app-preview/` tokens and
  `/app-remote/` grants are `abi_gk_<id>_<secret>` keys of the user who opened them, audience
  `abi:delegated:app` or `abi:delegated:preview`, bound to what they open (`resource`) and
  narrowed to what opening needs (`scope`: `discovery:OpenApp` on that app, or nothing), stored
  hashed, eight hours at most (`MAX_MINUTES`), revocable, ended with their owner, and **checked
  again at every request**, so revocation is immediate. No secret of Nexus signs one; the
  `*_expire_minutes` settings above eight hours still load and are clamped. A user holds at most
  1000 live links (`LinkLimitReached`, answered 429).
- **A coding environment's agent** holds a personal key of its owner made for it
  (`coding_environment/agent_credentials.py`): audience `abi:delegated:coding`, bound to its
  sidecar (`resource`; the gateway finds the exec sidecar from it and the `coding_environments`
  row, never from a claim a client supplies), narrowed to its workspace, revoked with the
  environment, a year at most.
- **Personal API keys** (`api_keys/`, `GET|POST /api/iam/api-keys`, `DELETE
  /api/iam/api-keys/{id}`, session-only; the page is `app/account/api-keys`). IAM keeps them
  hashed (`abi_pk_<id>_<secret>`, shown once), five active per user, expiry a year at most
  (the default), revocable. A key is *full access*, *read only* (every action IAM classes `read`
  or `list`) or *custom* (statements of the owner's writing), and never exceeds the owner's
  policies. Scripts present it as the bearer, or exchange it at `POST /api/iam/token`
  (`client_credentials`, ten-minute token). A key carries no IdP groups (it is not a session), so
  what a user holds only through a group claim does not reach their keys until it is a stored
  membership. A key replaces the shared deployment key, which Nexus neither reads nor
  accepts: a script calls agents at `/api/v1/chat/completions` and workflows at
  `/api/workflows` or `/api/workspaces/{id}/workflows` with its key, and opens a remote app
  (`/app-html/remote/...`) with an `abi_gk_` link that a full-access key makes at
  `POST /api/apps/access-token`; a request to a remote app with no user is refused (403). Keys
  are not accepted on the engine's own HTTP routes (`/agents`, `/pipelines`, `/workflows`,
  `/tools`), which the engine removes.
- **Relying apps** (`relying_apps/`, #2046, ADR `docs/adr/20261217_third_party_app_tokens.md`):
  a third-party web app registered in the settings (`relying_apps`: id, provider, client_id,
  redirect_uris, service_account, scope, admits) signs a person in at one of the engine's
  providers with its own client there (code + PKCE), then exchanges the person's **ID token**
  at `POST /api/iam/token` (RFC 8693 `token-exchange`, `subject_token_type=...:id_token`),
  authenticated by its service key (`abi_sk_`, as `client_secret` or HTTP Basic). Nexus
  verifies the ID token for the app's client (identity service, no side effect), finds the
  account by `(idp_issuer, idp_subject)` (never creates one: unknown, invited, deleted or
  suspended gets `invalid_grant`), checks the person may one of the app's admissions within
  its scope, and has IAM issue the person's token: audience `abi:delegated:relying-app`,
  `resource` the app's id, `abi_scope` the app's scope, until the ID token expires and ten
  minutes at most. The app renews with a fresh ID token. Disabling or removing the app ends its
  tokens at once; failed exchanges count against the caller like the key exchange; the activity
  log names the app (`relying_app`) beside the person (the actor). The built-in IdP's route
  (`/idp`) lets the app's redirect URIs sign in, exactly those for its client.
- **Revocation.** `revoke_all_user_tokens` calls `revoke_user_credentials` (IAM's
  `revoke_tokens`): every token of the user issued so far is refused, their grants and coding
  keys are revoked, their personal API keys stay (`include_keys` removes them too).
- **Calls Nexus makes over NATS for the signed-in user** carry a delegation
  (`engine_credentials.api_delegate`): IAM signs it in process, naming `api`, or for a module host
  that module (`api_host_token`), and the user. There is no `Abi-On-Behalf-Of` header.
- Settings-cache keys are the verified user (`RequestIdentityMiddleware`'s credential). Only a plain
  session is cached (`kind == session`, no `scope`), apart per set of IdP groups; a key, a coding key or
  a narrowed credential is answered live and never reads or fills a session's entries. A request in a view
  ([`view_as/AGENTS.md`](../view_as/AGENTS.md)) neither reads nor fills the cache.

## Accounts of the old login

Before the login moved out, Nexus had its own users (a password hash, `urn:abi:nexus` as
their IAM issuer). They keep their roles, groups, keys and data by being **linked at their
first sign-in**:

1. `abi user migrate` (a dry run until `--apply`; `oidc/migration.py`) makes each account no provider
   signs in yet exist at the **built-in** provider with the same email and a new `sub`
   (`ProvisioningBuiltinIdP`): nobody twice, no password moved (the provider signs in with a mailed
   code). The API logs a reminder at start while accounts are unlinked.
2. At the first sign-in, when the built-in provider verified that address, `_link_legacy_user`
   links the identity to the account's IAM user with `iam.link_user` (`iam:LinkUser`: the user the
   old login made gets the provider's `(issuer, sub)` as one more identity, `find_user` answers the
   link first; the user the sign-in made a moment earlier is merged into it, roles and groups move,
   and one that holds keys refuses the link) and records the identity on the Nexus row, which keeps
   its id, its email and every row that points at it: nothing is re-keyed. A suspended account is
   not opened by linking it.

**Which provider binds a row no provider signs in yet** (`OidcService._may_bind`), always with the
email verified:

- **A row that names its provider** (`idp_provider`) is bound through **that** provider, whatever it
  is (Zitadel, Keycloak, `none`): the trust IAM's pending grants have (a verified email at the provider
  they name). These rows are an invited, unbound person (`services/people`: an invitation through a
  provider that made no account, a pending invitation the upgrade moved, `services/invites/migration.py`)
  and the configuration's people (`core/org_seed.py`, `core/users_import.py`: `users[].provider`, else the
  default provider, else the built-in one). An invited row binds there only.
- **A row of the old login** is also bound through the **built-in** provider, which proves an address by
  mailing a code (`provisioning: builtin`); one that names no provider only through it: an external
  provider's verified email is not enough ("email already belongs to another account" stays its
  answer).

Accounts are never linked across providers otherwise. The same `_link_legacy_user` keeps the roles
the invitation or the configuration attached. **Activation:** a row is `invited` from its invitation
(or the configuration) until the first sign-in makes it `active` (`users.status`, `activated_at`,
migration `0074`). An organization whose domain routes to an external provider links its old accounts
by naming that provider on them (`users[].provider`), else its people sign in as new accounts, or an
administrator links them with `iam.link_user`.
`iam.link_user` and `iam.identity_at` run in the engine that holds IAM: Nexus calls them in
process, `api` holds `iam:LinkUser`.

**Seeding goes through the provider.** `users:` in the configuration makes the Nexus account
(`invited`, no password, the roles configured, naming the provider it signs in through) and also makes
the person exist at that provider when it can (`org_seed.provision_configured_users`, through
`PeopleService.provision`, as `api`, retried while the module comes up; only while no provider signs them in yet); the first verified sign-in
there binds it like any other. No admin password is generated by `abi new project`, `abi dev up` or
`abi deploy local`; `abi dev code` prints the code the provider mailed.

The legacy `urn:abi:nexus` naming stays for every account that has not signed in through a
provider yet, and for the linked ones too (their Nexus id is still the id every row and every
call names).

## Keys

`secret_key` signs nothing and encrypts nothing. Workspace secrets and the provider tokens of
sessions are encrypted (Fernet) under `secrets_encryption_key`, generated into the engine's secret
store as `NEXUS_SECRETS_KEY` when unset (`core/secret_key.py`). At start everything still under an
old key (the old `secret_key` as configured or persisted as `SECRET_KEY`, and the published
defaults) is re-encrypted under the current one (`secrets/migration.py`, called from
`main._move_secrets_to_the_secrets_key`): idempotent; a value no known key opens is left as it is,
counted and logged, and setting the old `SECRET_KEY` again moves it at the next start.
`credentials_test.py::test_the_secret_key_signs_and_reads_no_token` scans the application for a JWT
signer or a `secret_key` use.

Consequences for operators: a deployment with several replicas whose secret store is per replica
must set `NEXUS_SECRETS_KEY` (or `secrets_encryption_key`) **before** upgrading, else each replica
generates its own and re-encrypts the shared database under it; `SECRET_KEY` stays set until every
replica has started once; losing `NEXUS_SECRETS_KEY` loses the workspace secrets. The settings of the
removed login (`auth_password_enabled`, `magic_link_*`, `otp_*`, ...) are accepted and ignored with a
warning by `NexusConfig` so an older configuration loads; an old `NEXUS_USER_*_PASSWORD` in `.env`
can be deleted.

## What was removed from the database

Migration `0058_oidc_identity.sql` adds `users.principal_id`, `idp_provider`, `idp_issuer`,
`idp_subject`, `organization_domains.provider`, `auth_sessions` and `oidc_login_requests`.
`0059_iam_role_data.sql` marks the one-time move of memberships into IAM (`iam_migrations`);
`0060`/`0062` create `invitations`; `0061_remove_builtin_login.sql` drops `refresh_tokens`,
`revoked_tokens`, `password_changes`, `password_reset_tokens`, `magic_link_tokens`, the unused
`api_keys` mock and `users.hashed_password`. Sessions and tokens signed before the upgrade end:
people sign in again, links are reopened, coding environments get a new key.

## Limits, and what is not done

- No SCIM and no token introspection: group changes and offboarding reach ABI within ten minutes
  (token expiry and the session's `refresh_at`), or at once through an IAM suspension.
- A provider that cannot be reached authenticates nobody once `refresh_at` passes.
- The invitation of someone with no account needs a provider (400 otherwise); an existing
  account is added directly (`services/invites/AGENTS.md`).

## Tests

```bash
uv run pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/oidc --import-mode=importlib --no-cov -q
uv run pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/auth --import-mode=importlib --no-cov -q
uv run pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/api_keys --import-mode=importlib --no-cov -q
```

`oidc_sign_in_test.py` runs the whole sign-in against an in-process provider and against the
built-in IdP (`-k BuiltinIdP`); `credential_boundaries_test.py` proves that nothing that is not a
session can be one (a coding key, an app-html link, a preview link, a remote-app grant and an agent
delegation on `/api/*` and on the WebSocket).
