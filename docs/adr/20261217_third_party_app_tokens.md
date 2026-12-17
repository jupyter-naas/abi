# Third-party app tokens: a relying app calls Nexus as the person it signed in

- **Status:** Accepted
- **Date:** 2026-12-17
- **Issues:** jupyter-naas/abi#2046; the first user is the Bob client portal (ForvisMazarsAI/bob#2208)

## Context

A client portal (a third-party web app with its own server) signs people in at the
deployment's identity provider (the built-in IdP, or another one the engine trusts) and
wants to call Nexus's OpenAI gateway, and read workspace files, **as the person signed
in**: with that person's rights, never wider, and only within what the portal is for.

Nexus had three credentials (`auth/credentials.py`): a session (every route), a personal
API key (`/api/*` but the account and IAM routes) and a coding environment's key (the
gateway). None fits. A session is Nexus's own sign-in and opens everything; an API key
is made by its owner and lives a year; a coding key is bound to a sidecar. The portal
has no Nexus session of the person and must not hold one.

## Decision

1. **The app is registered in the configuration**, not at run time: `relying_apps` in
   the Nexus settings, next to `idp_client_origins` (`services/relying_apps/registry.py`).
   An app names its id, its provider (`identity.providers[].name`) and its client there
   (`client_id`, the id by default), its redirect URIs, the IAM service account whose
   key (`abi_sk_`) authenticates it, its **scope** (Allow statements: the most it ever
   reaches) and its **admissions** (what a person must be allowed, within the scope, to
   get a token at all; by default every pair of the scope without patterns). The
   configuration is validated when it loads: no Deny, no empty scope, an admission
   inside the scope, https redirect URIs (http on localhost), and no two apps sharing an
   id, a client or an account. At Nexus's start (and at each exchange) an app must
   name one of the engine's providers and a client there that is not Nexus's own. The
   provider registers the client itself (the built-in
   IdP from its configuration's `clients` or its admin API): authorization code with
   PKCE, exact redirect URIs. Nexus's `/idp` route lets the app's redirect origins sign
   in and, for the app's client, takes only its listed redirect URIs.
2. **The app exchanges the person's ID token** at `POST /api/iam/token` (RFC 8693:
   `grant_type=urn:ietf:params:oauth:grant-type:token-exchange`,
   `subject_token_type=urn:ietf:params:oauth:token-type:id_token`), authenticated by its
   service key (`client_secret` or HTTP Basic, the app's id as `client_id`). An **ID
   token**, not the provider's access token: it is the one token OIDC makes verifiable by
   any relying party (a signed JWT whose `aud`/`azp` name the client it was issued to),
   where an access token may be opaque or meant for another API. The identity service
   verifies it for the **app's** client (`verify_token(..., client_id=)`, new; it has no
   side effect, so nobody is created): a token Nexus or any other app was given is
   refused. Nexus checks `aud`/`azp` again itself, so an engine that predates the
   override (and verifies for Nexus's own client) fails closed: Nexus's ID tokens, such
   as the `id_token_hint` of a sign-out, are never the app's.
3. **The person is the Nexus account of the token's `(issuer, sub)`**, as the sign-in
   recorded it. Unknown, invited but never signed in, deleted, or suspended in IAM gets
   `invalid_grant`, one answer for every cause; the log says which, never a token or a
   key. The person must be allowed at least one admission, decided as every request of
   the token will be (`api` for the person, narrowed to the app's scope).
4. **IAM issues the person's token** for `api` vouching for them: audience
   `abi:delegated:relying-app` (new), `resource` the app's id, `abi_scope` the app's
   scope, no IdP groups, until the ID token expires and ten minutes at most. IAM refuses
   this audience to any subject but a first-party vouching (`_check_relying_app`), and
   without a resource or a scope. The app renews with a fresh ID token, so revocation
   (suspension, deletion, a revoked key, a disabled app) takes effect at the next
   exchange; suspension, a disabled app and a change of the app's scope also end the live tokens at
   once (a token must carry the app's current scope).
5. **Where the token goes.** It is a credential kind of its own, `relying-app`, accepted
   on the OpenAI gateway (`/api/v1/*`) and the file reads (`GET /api/files/`, the list,
   and `GET /api/files/raw/*`, the download) only; refused (403, naming the kind) on
   `/api/iam/*`, `/api/auth/*` and every other route, and by the WebSocket. Its
   authorization is the person's narrowed by the scope (rights = person ∩ app). It must
   name a registered, enabled app. The kernel accepts it nowhere: it is in no verifier's
   audiences but Nexus's, and not among the audiences a session may exchange into.
6. **Audit.** The activity log's actor stays the person; each request also records
   `relying_app` (the token's resource). Failed exchanges are rate-limited with the key
   exchange, per caller address.

## Rejected

- **A personal API key per visitor**, made by the portal for each person: keys are made
  by their owner, live a year, are listed on the person's account, and would put
  long-lived secrets of every client in the portal's database.
- **Accepting delegated actor tokens** (an `act` claim naming the portal, the person as
  subject) on Nexus routes: every route then has to reason about actors, and Nexus
  refuses delegations by design (`_credential_of`). The token here names the person
  alone; the app is its bound resource and its scope.
- **The service account at the gateway**, calling with its own key and naming the person
  in a header or a body: the account's rights would be the reach (wider than any one
  person), and the person would be a claim of the caller, not a verified identity.

## Consequences

- A portal reaches exactly what its registration says, as the person, for ten minutes at
  a time; operators register it in the configuration and seed its client at the provider.
- The identity verifier takes a client override (`client_id`, proto field 4 of
  `VerifyTokenRequest`), used by Nexus only; the SDK client is unchanged.
- `accepted_kinds` takes the request's method: a kind can be let in for reads only. A
  route that names no kind refuses a relying app's token by default.
- A new route the portal needs must be added to `accepted_kinds` deliberately, with
  tests; the default stays closed.
- The OpenAI gateway's agent thread is bound to its caller (`openai-<chat id>-<hash of
  the user id>`): a chat id is sent back by the client and proves nothing, so a portal
  holding several people's replies cannot resume one person's thread as another.
  Gateway chats started before this change start a fresh agent memory.
- Refused grants are counted per person (the verified `(issuer, sub)`, hashed), else per
  app with ten times the per-address limit, once the app is authenticated; only the
  unauthenticated failures (`invalid_client`, `invalid_request`) count against the
  caller's address. All of a portal's exchanges come from its server: one refused
  person (suspended, never signed in) must not lock the others out. Only an ID token
  that verifies names a person: an expired or otherwise unverifiable one is counted per
  app. So a session that keeps retrying with an expired ID token spends the app's
  allowance, and enough of them lock all its people out for the window. The app must
  refresh the person's ID token at the provider (or sign them in again) before it
  exchanges it, and must not retry an `invalid_grant`: it is final for that ID token.
- Once gateway turns are recorded as Nexus conversations (#2050), that write is decided
  within the token's scope too: an app whose scope does not include `nexus:SendMessage`
  on the workspace's conversations has its people's turns answered but not listed in
  Nexus. Give the app that action when its chats must appear in Nexus.
