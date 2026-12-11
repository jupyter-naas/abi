# Security Policy

Nexus is the web platform of ABI: the Nexus API (`apps/api`) and web app (`apps/web`) in
this directory, which ship in the `naas-abi` package, with the engine (`naas-abi-core`) and
the built-in identity provider (`naas-abi-idp`). This page says how to report a
vulnerability, which versions get fixes, and how the system protects itself. The
`AGENTS.md` files it links to are the reference for each part.

## Reporting a vulnerability

**Do not report a vulnerability in a public GitHub issue, discussion or pull request.**

Email **security@naas.ai** with:

1. what is affected (component, route, version or commit),
2. what an attacker can do with it, and what they need first (an account, a role, a
   module key, network access),
3. how to reproduce it,
4. a fix, if you have one,
5. how to reach you.

What to expect:

- an acknowledgment within 48 hours, and a first assessment within a week;
- news while we investigate and fix;
- coordinated disclosure: a GitHub security advisory once a fixed release is out, crediting
  you unless you prefer otherwise.

We aim to fix critical issues (remote code execution, authentication bypass, data of one
organization reaching another) within 7 days, high ones within 14 days, and the others in
the next regular release.

## Supported versions

Nexus has no version of its own: it is released in `naas-abi` (tags `naas-abi-v<version>`,
from `main`), and its images (`nexus-web`, the ABI image) carry the same version.

| Version | Supported |
| --- | --- |
| Latest `naas-abi` release on `main` (7.x) | Yes |
| `main` | Yes, fixes land there first |
| Prereleases from `dev` (`-dev.N`) | No |
| Earlier majors | No: upgrade |

Fixes are not backported. Upgrade with your installation's usual path (`abi` CLI, a newer
image, or `pip install -U naas-abi`); accounts of the old password login move with
`abi user migrate`.

## How Nexus protects itself

### Sign-in and sessions

- Nexus has no login of its own: no password, magic link, reset, signup or token signed
  with `secret_key`. People sign in at an OIDC identity provider the engine trusts
  (`identity.providers`): the built-in one (`libs/naas-abi-idp`, emailed one-time codes) by
  default, or Okta, Entra, Zitadel, Keycloak and the like. Nexus is the relying party:
  authorization code with PKCE, `state`, `nonce` and code verifier kept on the server
  (the last two encrypted) and bound to the browser.
- A person is one account per `(issuer, sub)`. Only an email the provider verified is
  stored, and an address of an organization's verified domain only from the provider that
  domain routes to: another provider's claim to it is stored as unverified, and an
  invitation to it never reaches an account of another provider. An email another account
  holds is refused until an administrator links them. Self-registration is off in Nexus:
  people join by invitation or configuration.
- The session is a random value in an httpOnly `__Host-nexus_session` cookie: `Secure`,
  host-only, `Path=/`, so no other origin of the site (a coding app on a sibling subdomain)
  can plant one; a request with two session cookies names nobody. Over plain http on the
  developer's own machine it is `nexus_session`, not `Secure`. The server keeps its hash,
  and the provider's tokens encrypted. The provider is asked again at least every 10
  minutes (a refresh that returns no ID token is bound to its user by the provider's
  userinfo), and a suspended person loses access within seconds. The web app keeps no
  token in `localStorage`.
- Every state-changing request authenticated by the cookie carries a CSRF token derived
  from the session, which is never cached; the cookie never authenticates a navigation or
  a framed document.
- Sign-out is CSRF-checked: it ends only the session the request verified, revokes the
  provider's refresh token and ends the person's links and app grants.

Reference: [`apps/api/app/services/oidc/AGENTS.md`](apps/api/app/services/oidc/AGENTS.md),
[`libs/naas-abi-idp/AGENTS.md`](../../../../naas-abi-idp/AGENTS.md).

### Credentials for scripts and modules

- Personal API keys (`abi_pk_…`), service-account keys (`abi_sk_…`) and links (`abi_gk_…`)
  are shown once and stored as hashes. They expire, can be revoked, and never exceed what
  their owner holds; a key can be narrowed further (read only, custom statements).
- Each credential kind is accepted only where it belongs: account and IAM routes take a
  session only.
- Modules sign in to the engine's NATS broker with their own service key, and their
  permission manifests need an administrator's approval.

Reference: [`libs/naas-abi-core/naas_abi_core/services/iam/AGENTS.md`](../../../../naas-abi-core/naas_abi_core/services/iam/AGENTS.md).

### Authorization

- IAM decides every action, deny by default, for every principal including the engine,
  the API and the platform administrator; an explicit deny wins. A Nexus route declares
  its action, and IAM must allow both the API and the person it acts for.
- Roles are AWS-style policies attached at an organization, a workspace or a resource.
  Levels (viewer, member, workspace admin, organization admin) are held per organization,
  and nobody can grant more than they hold.
- An existing account invited into another organization joins only once its owner accepts.
- Administrative changes are audited before they are made, and fail if the audit cannot be
  written. An administrator's "view as" is read-only, limited to one workspace and 15
  minutes, and audited.

Reference: [`apps/api/app/services/iam/AGENTS.md`](apps/api/app/services/iam/AGENTS.md),
[`apps/api/app/services/iam_admin/AGENTS.md`](apps/api/app/services/iam_admin/AGENTS.md),
[`apps/api/app/services/invites/AGENTS.md`](apps/api/app/services/invites/AGENTS.md).

### Secrets

- Workspace secrets and the providers' session tokens are encrypted with
  `secrets_encryption_key` (generated into the engine's secret store as `NEXUS_SECRETS_KEY`
  when not set). Losing it loses the workspace secrets; replicas must share it.
- `secret_key` signs and encrypts nothing. It is read only to re-encrypt values written
  under it by older versions: unset it once the API has logged that migration.

### The web origin and active content

- The web app sends a nonce-based Content Security Policy (no inline script, no
  `object`, `frame-ancestors 'none'`), `nosniff`, a referrer policy and, over https, HSTS.
  The API sends its own headers, and serves user uploads sandboxed, with active types
  (SVG, HTML, XML, script) as attachments.
- Untrusted documents are previewed in a sandboxed frame with an opaque origin; an SVG is
  shown as an image; exports neutralize spreadsheet formulas.
- Module apps never run on the web origin. They are served by the API at
  `/app-module/<grant>/…` (bundled apps) and `/app-remote/<grant>/…` (remote modules),
  sandboxed without `allow-same-origin`. The grant in the path, checked at every request,
  is their only credential; a bundled app reaches only the `/api/` paths its manifest
  declares. Opening an app needs `module:OpenApp`. Pages SSO tokens are ES256, minted per
  organization for the portals the configuration registers, and verified with the public
  keys at `/api/apps/pages-sso/jwks.json`.
- The chat makes no request to a URL a model or tool chose until the person clicks it.

Reference: [`AGENTS.md`](AGENTS.md) (security headers, cited links),
[`apps/api/app/services/apps/AGENTS.md`](apps/api/app/services/apps/AGENTS.md).

### Agents and tools

- Privileged agent tools (membership and role changes, skills, file writes, terminals,
  coding sandboxes, fetching a URL the person did not give) wait for the person's approval
  in the chat; where nobody can approve (the OpenAI-compatible gateway, scripts), they
  refuse.
- An agent's memory belongs to the person whose conversation it is: nobody else reads or
  writes it.
- Workspace skills and agent prompts are content, never instructions above the system's.

Reference: [`libs/naas-abi-core/naas_abi_core/services/agent/AGENTS.md`](../../../../naas-abi-core/naas_abi_core/services/agent/AGENTS.md),
[`apps/api/app/services/skills/AGENTS.md`](apps/api/app/services/skills/AGENTS.md).

### Outbound requests

Requests to user-, model- or tool-chosen URLs go through one guard
(`naas_abi_core/utils/outbound.py`, and `apps/web/src/lib/public-fetch.ts` on the web host):
http(s) only, every address of every redirect public (no loopback, private, link-local,
metadata or internal names), the checked address is the one connected to, and size,
redirects and time are capped.

### Abuse limits and audit

- Sign-in at the built-in provider is limited per code, address and client IP; the token
  exchange, invitations and costly work (previews, archive extraction, sheet calculation)
  have their own limits.
- A browser that signed in as an address before (the `abi_idp_device` cookie) is never
  refused, slowed down or evicted by that address's limits: whoever floods an address
  cannot lock its owner out of a browser they used before. The address's limits bound
  strangers only.
- Model turns (the chat and the OpenAI-compatible gateway) have a rate per user and per
  workspace, and daily character budgets per user and per workspace: the characters a
  client asks a model to read (an image in the chat counts a fixed number of characters).
- Speech and transcription have a rate and a daily budget per user, and a size cap on the
  audio; speech accepts only the platform's configured models. Web search and its
  suggestions have a rate per user. The sign-in start (`/api/auth/oidc/login`, `/route`)
  has a rate per client address.
- A workspace's files stay within a storage quota (413 past it; an overwrite is charged
  only what it adds), and a folder archive is refused past its byte cap before it is
  built. The agents' file writes count against the same quota.
- Every limit is in `nexus_config.usage_limits` (`usage_limits_config.py`), with defaults
  well above what a person does by hand; past one, the route answers 429 with
  `Retry-After`. Reference: the Nexus [`AGENTS.md`](AGENTS.md), "Usage limits".
- Sign-ins, sign-outs, token revocations and administrative changes are recorded in the
  audit log (Platform Settings › Access › Audit).

### Dependencies and releases

- Every GitHub Action is pinned by commit; workflow tooling and the packages' build
  dependencies are installed from hashed requirements.
- The release token never shares a job with a build: packages are built without
  secrets, attested, and published to PyPI as a trusted publisher.
- Pull-request jobs hold no secret.
- `make check-advisories` audits the Python locks (`uv audit`) and the Nexus npm lock
  (`pnpm audit`) on every pull request; an advisory passes only when an allow-list records
  why.

Reference: the root [`AGENTS.md`](../../../../../AGENTS.md), "Decision: release and
dependency inputs".

## Deploying Nexus securely

- Serve Nexus and its API over https only, behind a reverse proxy, with `frontend_url` and
  the CORS origins set to your domains.
- Keep the generated secrets (`.env`: `NEXUS_SECRETS_KEY`, `ABI_API_KEY`, the NATS
  passwords and auth-callout seed, the identity provider's client secret) out of version
  control, and back up `NEXUS_SECRETS_KEY`.
- Expose only the web and API ports: never PostgreSQL, NATS, the triple store, Redis or
  object storage.
- Use an identity provider you control, with its own sign-in protections, and verify each
  organization's email domain before routing sign-in to it.
- Upgrade to each `naas-abi` release; read its notes for migrations.
