# Invitations - AGENTS.md

## Purpose

**Since the people directory (epic #1566), an invitation is a person.** The organization, workspace and
platform invite routes, the agent tools and the CLI create or link a `users` row (`invited` until the first
sign-in) through `services/people` (`PeopleService.create_or_link`), which attaches the roles directly: no
`invitations` row is made any more. The upgrade moves every pending invitation into such a person once
(`migration.py`, "Moving the pending invitations" below; ADR `docs/adr/20261119_platform_user_directory.md`).
What stays here, for the transition and for what is not a person: the `invitations` table and its routes
(list, resend, revoke what the move left pending), the sign-in claim (`runtime.claimer`) of those and of the
pending grants `abi iam invite` makes, the provider list (`/api/invitations/providers`), the mail texts and the
IdP group bindings.

What follows is how an invitation worked before, which the pending ones still do until they are moved.
Admins give access to people who do not exist yet. An invitation to an
email, through one identity provider, does three things:

1. **IAM keeps the roles** as pending grants (`builtin.<role>` at the organization's container,
   `abi:nexus:organization/<org>`, for the org's own role, at the workspace's,
   `…/nexus:workspace/<workspace>`, for a workspace's) that attach to whoever first
   signs in through that provider with the email verified (core's `services/iam/AGENTS.md`),
   and the **policies the invitation carries** (`policy_ids`: customer policies, `pol_…`)
   beside them, at its workspace, else its organization. No role brings a feature, so this
   is how a newcomer gets a workspace's "Features of member".
2. **The provider makes the person exist**: the engine's provisioning port (`builtin`,
   `zitadel`, `keycloak`; `none` makes nobody, the provider manages its people).
3. **Nexus records the invitation** (`invitations` table: `pending`, `accepted`,
   `revoked`) so admins list, resend and revoke it, mails the invitee a sign-in link (no
   code, no secret), and, at the first sign-in, makes the memberships Nexus still stores
   (`claim`).

An invitation to the **platform alone** (Platform Settings › Users, `services/accounts`) names no organization,
no workspace and no role: no grant, no policy; the provider makes the person exist and the mail says where to
sign in, and their access is attached once they have an account. It is the same `invite`, the one invite path.

IdP group bindings are the same idea for a whole group of a provider: the members of
`group` hold `role` at a scope (`IAMService.bind_idp_group`).

## Files

| File | Role |
|---|---|
| `port.py` | Records (`Invitation`, `ProviderChoice`, `Directory`), `InvitationPersistencePort`, `DirectoryGateway` (providers, provisioning), `GrantsGateway` (IAM), `InvitationMailer` |
| `service.py` | `InvitationService`: `choose` a provider, `invite`, `resend`, `revoke`, `claim`, group bindings |
| `names.py` | Scopes of orgs and workspaces: their container names (`services/iam/names.py`; a workspace with no org at the platform, `abi:nexus:workspace/<ws>`) |
| `invitation_email.py` | The invitation mail's text |
| `email_layout.py` | The look of Nexus's mails (invitation, "added"): the platform's branding (`tenant:`), laid out as the IdP's sign-in code mail |
| `views.py` | The answers of the routes (no service behind them, so the org and workspace routers can import them) |
| `runtime.py` | `RUNTIME`: builds the service from the engine's, `claimer` (the sign-in hook), `get_invitation_service` (the route dependency); tests `configure` another. The move's runner: `migrate_pending_invitations` (lock, record), `migrate_when_ready` (the start's, retried while a provider does not answer), `migrate_from_cli` |
| `migration.py` | `InvitationMigration`: each pending invitation becomes an invited person (`MigrationGateway`: the engine's identity and IAM as `api`; `MigrationReport`) |
| `adapters/primary/invites__primary_adapter__FastAPI.py` | `/api/invitations/...` and `/api/idp-groups/...` |
| `adapters/secondary/postgres.py` | The `invitations` table (`migrations/0060_add_invitations.sql`) |
| `adapters/secondary/engine.py` | The engine's identity and IAM: grants and bindings as `api` on behalf of the inviting person, reads, withdrawals and an authorized invitation's provisioning as `api` for nobody; `EngineMigrationGateway` for the move |
| `adapters/secondary/mailer.py` | The invitation mail through the engine's email service |
| `mail.py` | The email service, the dev-frontend subject mark, and the notice mailed to someone who already had an account (`send_added_notice`) |

## Routes

- The member invite routes below are `services/people`'s now (S2, `services/workspaces`, `services/organizations`):
  they answer `{status: "added", user, member, ...}` the same way whether the person was created or linked. What
  this bullet says of them is how they answered before. Since #1589 they take a level and groups (`level`,
  `org_admin`, `workspaces: [{id, admin}]`, `capabilities`; `services/people/AGENTS.md`), never `policy_ids` (400)
  nor owner (400).
- `POST /api/organizations/{org}/members/invite` and
  `POST /api/workspaces/{ws}/members/invite` (optional `provider`, optional `policy_ids`: at most
  20 customer policies, attached at the invite's workspace, else the organization; a `builtin.*`
  one is a 400, the role is chosen as the role). For an email with no
  Nexus account they answer `{"status": "invited", "invitation", "provider", "user_created",
  "sign_in_email_sent", "renewed"}`; someone who already has an account is added directly and
  mailed a notice with a sign-in link (`sign_in_email_sent`); the policies are attached to them as the
  inviting person **before** the membership is made (`InvitationService.attach_policies`), so a refused one
  (400 not a customer policy, 403 not held, 404 not one they may see) leaves no membership behind, and a
  refused membership takes back what was attached (`detach_policies`); with no provider configured an invite of
  someone with no account answers 400: Nexus has no login of its own to fall back to.
- `GET /api/invitations/received`, `POST /api/invitations/received/{id}/accept`, `POST .../decline` (#905): the
  signed-in person's invitations waiting for their consent (an existing account invited to an organization it does
  not belong to: `services/people`, "Consent"), each with the organization, workspaces, level, org admin and who
  asked. Accepting applies the grant as the inviting person (403 when they may no longer give it), then writes the
  membership's files in the person's drive; declining gives nothing; 404 for none of theirs. About the caller's own
  invitations only, so the route matrix lists them among the account routes. These are `membership_invitations`
  rows, not the `invitations` table of before: no IAM pending grant is made, since a pending grant is claimed at the
  next sign-in, which is no consent.
- `GET /api/invitations/providers` → `{enabled, default_provider, providers:[{name,
  display_name, provisioning, managed_in_provider}]}`; `managed_in_provider` is
  `provisioning: none`, which the UI explains.
- `GET /api/invitations/organizations/{id}`, `/workspaces/{id}` (pending), `POST
  /api/invitations/{id}/resend`, `DELETE /api/invitations/{id}` (also withdraws the pending
  grants). A resend counts against the invite routes' limits (per inviting user, per address),
  once a window per invitation, and, like every invitation mail, against the organization's
  `invitation_mails_per_day` (`rate_limit.check_invitation_mail_quota`). The mail's subject names
  the platform only; names its people chose are quoted in the body.
- `GET|PUT|DELETE /api/idp-groups/organizations/{id}` and `/workspaces/{id}`: the bound
  groups, `{provider, group, role}`.

## Rules

- **The route authorizes the inviting person, the service never does.** The check is IAM's
  (`InviteOrganizationMember` / `InviteWorkspaceMember`, an admin's level: `declares(...)` on each
  route, so the route matrix sees it). The pending grants and IdP bindings are then written as `api` on behalf of
  the inviting person (`by`), so IAM also checks that they may attach the role there and hold what it grants
  ("Grant only what you hold" in core's `services/iam/AGENTS.md`: `GrantNotHeldError`, a 403 naming what they lack);
  reads and withdrawals are Nexus's own (`as_service_account("api")`, no user). The owner rule is also kept here
  (`may_grant_owner`). The claimed attachments are the memberships: Nexus keeps no membership row.
- **The authorized invitation is the warrant to make the person at the provider.** Once the route authorized the
  invitation (`InviteOrganizationMember` / `InviteWorkspaceMember` at its scope) and IAM accepted its pending grants
  on the inviting person's behalf ("Grant only what you hold", the owner rule), Nexus calls the provider's admin API
  as `api` for nobody: `builtin.api` holds `identity:ProvisionUser`, the inviting person needs no right of their own
  there. So an organization admin or a workspace owner onboards people, and the account exists before the first
  sign-in, which a provider without self-signup (no `ABI_IDP_SIGNUP`, as production runs) needs to mail a code.
  Never call `provision` for nobody outside such an invitation: a refused route or grant makes nobody (grants come
  first), and `api` refused (the deployment withholds the right) fails the invitation and takes back its grants
  (502, `PROVIDER_FAILURES`). An invitation to the platform alone (`services/accounts`, no grant, no warrant) is
  still made on behalf of the inviting user, who needs `identity:ProvisionUser`: without it nothing is made, the
  answer says `provisioning_skipped` and the mail promises no code. `provisioning_skipped` stays in the answers for
  compatibility and is false for an organization's or a workspace's invitation. A provider whose people are
  managed there (`provisioning: none`) is never called.
- **Authorize an invitation at the scope of its roles.** One with an `org_role` is the organization
  administrators' (`require_invitation_admin`), and a workspace-only invite never rewrites it
  (`OrgInvitationExistsError`).
- **Grants first, then the provider.** A failed grant or provisioning call takes back what
  the call made; the email is last and never fails the invitation.
- **Claim only a verified email.** `runtime.claimer` runs after the sign-in resolved the
  user and checks that the provider verified the address Nexus stored; IAM's own claim
  checks the same on its side.
- **Only an owner invites an owner** (this service's invitations; the member routes no longer assign owner, #1589).
  IAM refuses an owner's grant to anyone else; the route also passes
  `may_grant_owner` (the caller is an org owner) and the service refuses `owner` otherwise
  (`OwnerGrantRefusedError`, 403) before anything is written, a system invitation (no `by`) included.
- **Grants are shared, so they are counted.** IAM keeps one pending grant per provider, email, role
  and scope, so invitations of one person to two workspaces share the org-level grant. Revoking an
  invitation, renewing it, or rolling a failed one back withdraws only grants that no other pending
  invitation of that person lists, and a failed call takes back only the grants it made
  (`GrantMade.created`). The invitation row and the grants are written together or not at all.
- Re-inviting the same email at the same place renews the invitation (roles and policies may
  change; the grants it no longer needs are withdrawn). A policy it carries already at a scope of its
  own (an organization's "Features of <role>" the move of the role features carried org-wide, for an
  invitation pending then) keeps that grant where it is (`_kept_carried`).
- **Policies are checked like roles.** Each carried policy is a pending grant written as `api` on behalf
  of the inviting person: IAM refuses one they may not attach at the scope or whose grants they do not
  hold (`GrantNotHeldError`, a 403 naming it). The invitation stores them (`invitations.policy_ids`,
  `migrations/0065_invitation_policies.sql`); the web's invite forms offer what the inviter may attach
  there (`attachable-policies`).

## Moving the pending invitations

`migration.py`, run once at start in the background (`main._migrate_pending_invitations`, after the moves of IAM's
names: the grants are named in container paths), under an advisory lock (`MIGRATION_LOCK`, PostgreSQL), recorded
in `iam_migrations` (`invitations_to_people_v1`) once a run left nothing to retry; `abi user migrate-invitations`
(a dry run until `--apply`) runs it again whatever the record says. Every step is idempotent: a run that stopped
half-way is finished by the next, a second run changes nothing. The invitations of one person at one provider move
together (they share grants). For each:

1. **The person.** A row that holds the email is linked (never a duplicate). Else `find_provisioned_user`: an
   account the built-in provider proves at every sign-in, or one Nexus made (`provisioned_identities`), is bound
   now (`iam.ensure_user`; the row's id is that principal); anything else (`provisioning: none`, a Zitadel or
   Keycloak account someone else made, no account) is an unbound row (`user-<hex>`) naming the invitation's
   provider, bound by the first sign-in through it with the email verified (`services/oidc` `_may_bind`): no more
   trust than the pending grant had. The row is `invited`.
2. **The access.** What the pending grants still hold is attached as `api` for no user (authorized when the
   invitation was made): a role through `MEMBERSHIPS.grant`, never lowering one held at the scope (the org-wide
   mirror and the default groups follow), a customer policy with `attach_policy`.
3. **The rest.** The grants are revoked, the invitation's organization profile is written, the invitation is marked
   `migrated` (`accepted_user_id` the row).

A provider that does not answer keeps its invitations pending (they keep working: claimed at sign-in), retried
every `MIGRATION_RETRY_SECONDS` during that start, then at the next. One whose provider is gone from the
configuration, or whose account belongs to a deleted user, is reported and left (it would never move). Revoked and
accepted invitations are left alone.

## Decisions

- **An invitation is a pending grant, not an account.** A person is `(issuer, sub)` and their account exists at
  their provider, so an admin cannot create it in Nexus, and roles cannot attach to an account that does not exist
  yet. IAM holds the roles as **pending grants**: a policy at a scope for an email on one provider
  (`create_pending_grant`, `list_pending_grants`, `revoke_pending_grant`). It becomes an attachment of the first
  user of that provider whose record has that email **verified**, claimed by `claim_pending_grants` inside
  `identity.authenticate` from the user's own record (never from a supplied address), once per grant. Creating and
  revoking one is authorized as the attachment it stands for (`iam:AttachPolicy` / `iam:DetachPolicy` on the
  invitee's name at the scope), so a workspace admin invites to their workspace and cannot make an owner. Details:
  [`services/iam/AGENTS.md`](../../../../../../../../../naas-abi-core/naas_abi_core/services/iam/AGENTS.md) and
  [`services/identity/AGENTS.md`](../../../../../../../../../naas-abi-core/naas_abi_core/services/identity/AGENTS.md).
- **A provisioning port makes the person exist at their provider.** One adapter per provider's `provisioning`
  setting (`ProvisioningPort`: `ensure_user`, `find_user`; `abi.identity.v1.provision_user` and
  `find_provisioned_user`, `identity:ProvisionUser` and `FindProvisionedUser`): `builtin` calls the IdP's admin
  app over NATS, `zitadel` and `keycloak` their admin APIs (credentials in `identity.providers[].admin`), `none`
  raises `NotImplementedError` and the UI says the provider manages its people (an invitation is then a pending grant
  only: the invitee must have an account there before they sign in). New users have an unverified email that the
  provider's own mail verifies (the built-in IdP verifies at every sign-in with a code), so a mistyped address gives
  access to nobody.
- **The IdP's admin app checks the verified actor itself.** Discovery's `OpenApp` is read-level and held by any
  service account with a workspace role; the app host passes the verified principal to the app and the admin app
  serves `api` and `engine` only (`libs/naas-abi-idp/AGENTS.md`).
- **Nexus records the invitation** (`invitations`) for the people-management UI (pending list, resend, revoke), and
  at the first sign-in makes the memberships it still stores; the claimed attachments are the memberships. The mail
  carries a link and no secret.
- **IdP group bindings** (`bind_idp_group`): IAM finds or creates the ABI group `idp:<provider>:<claim value>`, maps
  the claim to it and attaches the role at the scope. The caller is authorized for the attachment alone and must hold
  what the role grants there; a refused binding makes no group. `abi iam group bind` and `abi iam invite` are the
  lower levels.
- **Who authorizes the inviting person.** The route's IAM check (`InviteOrganizationMember` /
  `InviteWorkspaceMember`); then the grants are written as `api` on behalf of the inviting person, whom IAM checks
  for the attachment and for holding what it grants (the owner rule is kept here too). That authorized invitation
  is the warrant: the provisioning call is made as `api` for nobody, so organization admins and workspace owners
  need no `identity:ProvisionUser` (#1520: with the provider's self-signup off, the people they invited could never
  sign in). *Consequences:* whoever may invite at a scope makes accounts at the provider for the addresses they
  invite; every platform member may create an organization and invite from it, so the bounds are the invite routes'
  rate limits and the organization's `invitation_mails_per_day`. An account the invitation made has an unverified
  email that only a code mailed to the address proves, so it gives the inviter no access to it. The platform-level
  invite (Platform Settings › Users) keeps to the inviter's own `identity:ProvisionUser`. ADR:
  `docs/adr/20261118_invitation_provisions_the_account.md`.
- Withdrawing an invitation withdraws its pending grants, but not a membership already made. An invitee who
  already has a Nexus account is added directly; a person whose verified email another Nexus account holds is still
  refused at sign-in (accounts are never linked across providers: `services/oidc/AGENTS.md`).

## Tests

```bash
uv run pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/invites --import-mode=importlib --no-cov -q
```

`migration_test.py` drives the move with fakes (bound, unbound, linked, deferred, twice);
`migration_engine_test.py` runs it on a real IAM and SQLite (roles held after it, grants gone, recorded, run again
changes nothing). `invitation_demo_test.py` is the demo end to end (invite Bob, the IdP creates him, he signs in with a code, he is a member of the workspace): Nexus's migrations on SQLite, its
middleware and routers, the engine's identity service and IAM, the built-in IdP over real HTTP
and the filesystem email adapter. `service_test.py` drives the service with fakes.
`adapters/secondary/engine_test.py` and `adapters/primary/invites__primary_adapter__FastAPI_test.py`
check, on a real IAM, that an invitation or a binding to a role the inviting person does not
hold is refused: at the gateway, and through the routes as a 403 naming what they lack.
