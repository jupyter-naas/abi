"""Platform Settings > Users through its routes, on a real IAM and Nexus's tables
(SQLite), with the identity provider in memory: who sees the directory, the
lifecycle of an account and of an invitation, and the rules nobody gets around."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.models import (
    AuthSessionModel,
    InvitationModel,
    OrganizationModel,
    UserModel,
    WorkspaceModel,
)
from naas_abi.apps.nexus.apps.api.app.services.accounts import runtime as accounts_runtime
from naas_abi.apps.nexus.apps.api.app.services.accounts.adapters.primary.accounts__primary_adapter__FastAPI import (  # noqa: E501
    router,
)
from naas_abi.apps.nexus.apps.api.app.services.accounts.adapters.secondary.engine import (
    EngineAccessGateway as AccountsAccessGateway,
)
from naas_abi.apps.nexus.apps.api.app.services.accounts.adapters.secondary.invitations import (
    InvitationsAdapter,
)
from naas_abi.apps.nexus.apps.api.app.services.accounts.adapters.secondary.people import (
    PeopleAdapter,
)
from naas_abi.apps.nexus.apps.api.app.services.accounts.adapters.secondary.postgres import (
    AccountStorePostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.accounts.port import (
    IdentityGateway,
    Provider,
    ProviderAccount,
    ProviderManaged,
    ProviderUnreachable,
)
from naas_abi.apps.nexus.apps.api.app.services.accounts.service import AccountService
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.iam_admin.testing import MemoryAudit
from naas_abi.apps.nexus.apps.api.app.services.invites.adapters.secondary.engine import (
    EngineGrantsGateway,
)
from naas_abi.apps.nexus.apps.api.app.services.invites.adapters.secondary.postgres import (
    InvitationSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.invites.port import (
    Directory,
    DirectoryGateway,
    ProviderChoice,
    Provisioned,
)
from naas_abi.apps.nexus.apps.api.app.services.invites.service import InvitationService
from naas_abi.apps.nexus.apps.api.app.services.invites.service_test import Mailer
from naas_abi.apps.nexus.apps.api.app.services.people.adapters.secondary.engine import (
    EngineAccessGateway,
)
from naas_abi.apps.nexus.apps.api.app.services.people.adapters.secondary.postgres import (
    PeopleSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.people.port import (
    IdentityGateway as PeopleIdentityGateway,
)
from naas_abi.apps.nexus.apps.api.app.services.people.port import (
    ProviderInfo,
    ProvisioningFailedError,
)
from naas_abi.apps.nexus.apps.api.app.services.people.port import (
    Provisioned as PeopleProvisioned,
)
from naas_abi.apps.nexus.apps.api.app.services.people.service import PeopleService
from naas_abi.apps.nexus.apps.api.app.services.people.service_test import (
    Mailer as PeopleMailer,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.IAMService import LEGACY_NEXUS_ISSUER
from naas_abi_core.services.identity.IdentityPorts import (
    ProviderUnavailableError,
    ProvisioningError,
)

NOW = datetime(2026, 11, 4, 12, 0)
BUILTIN = ProviderChoice("builtin", "Built-in", "builtin")


@dataclass
class Person:
    subject: str
    name: str
    disabled: bool = False


class Idp(DirectoryGateway, IdentityGateway):
    """One identity provider in memory: invitations make people there, and the
    directory disables, renames and deletes them."""

    def __init__(self) -> None:
        self.people: dict[str, Person] = {}
        self.managed = False
        # What provisioning raises (a provider down, an address it refuses).
        self.provision_fails: Exception | None = None
        self.delete_fails = False
        # ABI's own provider (every account there is ABI's); False: a shared realm
        # (Keycloak, Zitadel) where ABI changes only the accounts it made.
        self.own = True
        # What a lookup at the provider raises (a provider briefly down).
        self.find_fails: Exception | None = None

    def subject_of(self, email: str) -> str:
        return self.people[email].subject

    def by_subject(self, subject: str) -> tuple[str, Person] | None:
        return next(((e, p) for e, p in self.people.items() if p.subject == subject), None)

    # -- invitations' side
    async def directory(self) -> Directory:
        return Directory(providers=(BUILTIN,), default="builtin")

    async def provision(self, provider, email, name, *, by=None):
        if self.provision_fails is not None:
            raise self.provision_fails
        created = email not in self.people
        if created:
            self.people[email] = Person(f"sub-{email.split('@')[0]}", name or email)
        return Provisioned(subject=self.people[email].subject, created=created)

    # -- the directory's side
    async def providers(self) -> list[Provider]:
        return [Provider("builtin", "Built-in", managed_in_provider=self.managed, own=self.own)]

    async def find(self, provider: str, email: str, *, by: str) -> ProviderAccount | None:
        if self.managed:
            raise ProviderManaged("managed")
        if self.find_fails is not None:
            raise self.find_fails
        person = self.people.get(email)
        if person is None:
            return None
        return ProviderAccount(provider, person.subject, person.name, person.disabled)

    async def update(self, provider, subject, *, name=None, disabled=None, by):
        found = self.by_subject(subject)
        if found is None:
            return None
        _, person = found
        if name is not None:
            person.name = name
        if disabled is not None:
            person.disabled = disabled
        return ProviderAccount(provider, subject, person.name, person.disabled)

    async def delete(self, provider, subject, *, by):
        if self.delete_fails:
            raise ProviderUnreachable("the provider is down")
        found = self.by_subject(subject)
        if found is None:
            return False
        del self.people[found[0]]
        return True


class PeopleIdp(PeopleIdentityGateway):
    """The same provider, as the people service asks it."""

    def __init__(self, idp: Idp) -> None:
        self.idp = idp

    async def providers(self):
        provisioning = "none" if self.idp.managed else "builtin"
        return [ProviderInfo("builtin", "Built-in", "https://idp", provisioning)], "builtin"

    async def provision(self, provider, email, name, *, by=None):
        if provider.managed_in_provider:
            return None
        try:
            made = await self.idp.provision(provider, email, name, by=by)
        except (ProviderUnavailableError, ProvisioningError) as exc:
            # As the engine's adapter answers them.
            raise ProvisioningFailedError(str(exc)) from exc
        return PeopleProvisioned(subject=made.subject, created=made.created)

    async def delete(self, provider, subject):
        await self.idp.delete(provider, subject, by="api")


USERS = ("root", "owner", "admin", "member", "viewer", "stranger", "operator")


def _operator(team, actions: list[str]) -> None:
    """``operator`` holds ``actions`` on every account and principal, at the platform,
    without being a platform admin."""
    with as_service_account("engine"):
        operator = team.iam.ensure_user(LEGACY_NEXUS_ISSUER, "operator", provider="nexus")
        policy = team.iam.create_policy(
            f"operator {len(actions)}",
            {
                "version": "2026-10-13",
                "statements": [
                    {
                        "effect": "Allow",
                        "actions": actions,
                        "resources": ["abi:nexus:user/*", "abi:iam:principal/*"],
                    }
                ],
            },
        )
        team.iam.attach_policy(policy.id, operator.id)


@pytest_asyncio.fixture
async def api(team, nexus_db):
    team.platform_admin("root")
    team.user("operator")
    async with nexus_db() as db:
        for user in USERS:
            signed_in = user not in ("viewer",)
            db.add(
                UserModel(
                    id=user,
                    email=f"{user}@example.com",
                    name=user.title(),
                    idp_provider="builtin" if signed_in else None,
                    idp_issuer="https://idp" if signed_in else None,
                    idp_subject=f"sub-{user}" if signed_in else None,
                    created_at=NOW,
                    updated_at=NOW,
                )
            )
        db.add(OrganizationModel(id="org-1", name="Acme", slug="acme", owner_id="owner"))
        await db.flush()
        db.add(
            WorkspaceModel(
                id="ws-1",
                name="Research",
                slug="research",
                owner_id="owner",
                organization_id="org-1",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        db.add(
            AuthSessionModel(
                id="s" * 64,
                user_id="member",
                principal_id="x",
                provider="builtin",
                refresh_at=NOW,
                expires_at=datetime.now() + timedelta(days=1),
                created_at=NOW,
            )
        )
        await db.commit()

    idp = Idp()
    for user in USERS:
        if user != "viewer":
            idp.people[f"{user}@example.com"] = Person(f"sub-{user}", user.title())
    audit = MemoryAudit()
    access = AccountsAccessGateway()

    def service(db) -> AccountService:
        # As in production: the accounts and the invitations share the request's session.
        invitations = InvitationService(
            InvitationSecondaryAdapterPostgres(db),
            idp,
            EngineGrantsGateway(lambda: team.iam),
            Mailer(),
            sign_in_url=lambda email, provider: f"https://web/login?email={email}",
            clock=lambda: NOW,
        )
        people = PeopleService(
            PeopleSecondaryAdapterPostgres(db),
            PeopleIdp(idp),
            EngineAccessGateway(lambda: team.iam),
            PeopleMailer(),
            clock=lambda: NOW,
        )
        return AccountService(
            AccountStorePostgres(db),
            access,
            idp,
            InvitationsAdapter(invitations),
            audit,
            people=PeopleAdapter(people),
            clock=lambda: NOW,
        )

    app = FastAPI()
    app.include_router(router, prefix="/api/admin/users")
    current: dict[str, Any] = {"id": "root"}

    async def session():
        async with nexus_db() as db:
            yield db
            await db.commit()

    app.dependency_overrides[get_db] = session

    async def account_service():
        async with nexus_db() as db:
            yield service(_one_at_a_time(db))

    app.dependency_overrides[accounts_runtime.get_account_service] = account_service
    app.dependency_overrides[get_current_user_required] = lambda: SimpleNamespace(
        id=current["id"], email=f"{current['id']}@example.com", name=current["id"].title()
    )

    def as_(user: str) -> AsyncClient:
        current["id"] = user
        return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")

    return SimpleNamespace(as_=as_, idp=idp, audit=audit, db=nexus_db)


def _one_at_a_time(db):
    """The request's session, refusing what Postgres (asyncpg) refuses: a second
    operation while one is running. SQLite would let it through."""
    running = {"now": False}
    execute = db.execute

    async def guarded(*args, **kwargs):
        if running["now"]:
            raise AssertionError("the session is used by two operations at once")
        running["now"] = True
        try:
            return await execute(*args, **kwargs)
        finally:
            running["now"] = False

    db.execute = guarded
    return db


def _status(team, user: str) -> str:
    with as_service_account("api"):
        record = team.iam.resolve_user(user)
    return record.status


def _phases(audit: MemoryAudit, operation: str) -> list[str]:
    return [r.phase for r in audit.records if r.action.operation == operation]


# -- the directory --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_platform_admin_lists_every_account(api, team):
    """The list reads Nexus's rows and invitations on one session, never at once."""
    async with api.as_("root") as http:
        await http.post("/api/admin/users/invite", json={"email": "erin@example.com"})
        response = await http.get("/api/admin/users")
    assert response.status_code == 200, response.text
    rows = {row["id"]: row for row in response.json()}
    assert set(rows) >= set(USERS)
    root, member, viewer = rows["root"], rows["member"], rows["viewer"]
    assert root["is_superadmin"] and not member["is_superadmin"]
    assert member["status"] == "signed_in" and viewer["status"] == "invited"
    assert member["principal_id"] == team.principal("member") != "member"
    assert member["organizations"] == [{"id": "org-1", "name": "Acme", "role": "member"}]
    assert not member["deactivated"] and member["kind"] == "account"


@pytest.mark.asyncio
async def test_the_list_comes_alone_and_the_roles_a_page_at_a_time(api, team):
    """Platform › Users reads its people first (``roles=false``), then their Role a page
    at a time (``GET /roles``), as the full list gives it; at most a hundred at once."""
    async with api.as_("root") as http:
        full = {row["id"]: row for row in (await http.get("/api/admin/users")).json()}
        index = (await http.get("/api/admin/users?roles=false")).json()
        assert {row["id"] for row in index} == set(full)
        assert all(row["roles"] == [] for row in index)
        principals = [row["principal_id"] for row in index if row["principal_id"]]
        query = "&".join(f"principal={quote(p)}" for p in principals)
        roles = await http.get(f"/api/admin/users/roles?{query}")
        too_many = "&".join(f"principal=p{i}" for i in range(101))
        refused = await http.get(f"/api/admin/users/roles?{too_many}")
    assert roles.status_code == 200, roles.text
    for row in full.values():
        if row["principal_id"]:
            assert roles.json().get(row["principal_id"], []) == row["roles"]
    assert refused.status_code == 422
    async with api.as_("member") as http:
        assert (await http.get(f"/api/admin/users/roles?{query}")).status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("user", ["owner", "admin", "member", "stranger"])
async def test_nobody_else_sees_the_directory(api, user):
    """An organization's owner or admin is no platform admin: no page, no answer."""
    async with api.as_(user) as http:
        assert (await http.get("/api/admin/users")).status_code == 403
        refused = await http.post("/api/admin/users/member/deactivate")
        assert refused.status_code == 403
        assert (await http.delete("/api/admin/users/member?confirm=x")).status_code == 403


@pytest.mark.asyncio
async def test_a_persons_access_is_read_from_their_groups(api, team):
    """Platform › Users › person: "Platform access (automatic)" (#1589)."""
    team.grant("member", "member", "abi:nexus:organization/org-1/nexus:workspace/ws-1")
    async with api.as_("root") as http:
        access = await http.get("/api/admin/users/member/access")
        root = await http.get("/api/admin/users/root/access")
        unknown = await http.get("/api/admin/users/nobody/access")
    async with api.as_("member") as http:
        refused = await http.get("/api/admin/users/member/access")
    assert access.status_code == 200, access.text
    body = access.json()
    assert body["user_id"] == "member" and body["platform_admin"] is False
    # Each workspace names the level of its organization (#905): none in a container
    # recorded before #1585, whose role is an attachment.
    assert {
        "id": "ws-1",
        "name": "Research",
        "organization_id": "org-1",
        "admin": False,
        "level": None,
    } in body["workspaces"]
    assert root.json()["platform_admin"] is True
    assert unknown.status_code == 404
    assert refused.status_code == 403


@pytest.mark.asyncio
async def test_a_persons_access_is_read_by_their_iam_id_without_the_directory(api, team):
    """The person's page is opened by their IAM id (#1608): their access is read with
    it, one request, never the whole directory to find their account first."""
    team.grant("member", "member", "abi:nexus:organization/org-1/nexus:workspace/ws-1")
    principal = team.principal("member")
    assert principal != "member"  # an account linked from the old login
    async with api.as_("root") as http:
        by_account = await http.get("/api/admin/users/member/access")
        by_principal = await http.get(f"/api/admin/users/{quote(principal)}/access")
        unknown = await http.get("/api/admin/users/usr_00000000000000000000000000/access")
    async with api.as_("member") as http:
        refused = await http.get(f"/api/admin/users/{quote(principal)}/access")
    assert by_principal.status_code == 200, by_principal.text
    assert by_principal.json() == by_account.json()
    assert by_principal.json()["user_id"] == "member"
    assert by_principal.json()["principal_id"] == principal
    # Who it is, from the account: their IAM principal may carry no name or email.
    assert by_principal.json()["name"] == "Member"
    assert by_principal.json()["email"] == "member@example.com"
    assert unknown.status_code == 404
    assert refused.status_code == 403


@pytest.mark.asyncio
async def test_a_deleted_account_has_no_access_page(api, team):
    """As it is not in the directory the page used to search: "no account yet"."""
    principal = team.principal("member")
    async with api.as_("root") as http:
        deleted = await http.delete("/api/admin/users/member?confirm=member@example.com")
        assert deleted.status_code == 200, deleted.text
        assert (await http.get("/api/admin/users/member/access")).status_code == 404
        assert (await http.get(f"/api/admin/users/{quote(principal)}/access")).status_code == 404


# -- invitations ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_invitation_may_make_a_platform_admin(api):
    async with api.as_("root") as http:
        invited = await http.post(
            "/api/admin/users/invite",
            json={"email": "dana@example.com", "platform_admin": True},
        )
        plain = await http.post("/api/admin/users/invite", json={"email": "eve@example.com"})
    assert invited.status_code == plain.status_code == 200, (invited.text, plain.text)
    assert invited.json()["user"]["is_superadmin"] is True
    assert plain.json()["user"]["is_superadmin"] is False


@pytest.mark.asyncio
async def test_an_invitation_makes_an_invited_account_deactivated_at_the_provider(api, team):
    """The account exists from the invitation (its IAM user, its row, ``invited``),
    before any sign-in."""
    async with api.as_("root") as http:
        invited = await http.post(
            "/api/admin/users/invite", json={"email": "Carl@Example.com", "name": "Carl"}
        )
        assert invited.status_code == 200, invited.text
        body = invited.json()
        user = body["user"]
        assert body["user_created"] and user["kind"] == "account"
        assert user["id"].startswith("usr_") and user["principal_id"] == user["id"]
        assert user["status"] == "invited" and user["email"] == "carl@example.com"
        rows = {row["id"]: row for row in (await http.get("/api/admin/users")).json()}
        assert rows[user["id"]]["name"] == "Carl" and rows[user["id"]]["status"] == "invited"
        assert not any(row["id"].startswith("invited:") for row in rows.values())

        account = quote(user["id"], safe="")
        off = await http.post(f"/api/admin/users/{account}/deactivate")
        assert off.status_code == 200, off.text
        assert off.json()["deactivated"] is True
        assert api.idp.people["carl@example.com"].disabled  # sign-in refused there
        on = await http.post(f"/api/admin/users/{account}/reactivate")
        assert on.json()["deactivated"] is False
        assert not api.idp.people["carl@example.com"].disabled
    assert _phases(api.audit, "invite_user") == ["requested", "succeeded"]
    assert _phases(api.audit, "suspend_user") == ["requested", "succeeded"]


@pytest.mark.asyncio
async def test_an_address_with_an_account_is_not_invited_again(api):
    async with api.as_("root") as http:
        response = await http.post("/api/admin/users/invite", json={"email": "member@example.com"})
    assert response.status_code == 409
    assert "already has an account" in response.json()["detail"]


@pytest.mark.asyncio
async def test_an_invited_account_is_deleted_with_its_account_at_the_provider(api):
    async with api.as_("root") as http:
        made = await http.post("/api/admin/users/invite", json={"email": "dana@example.com"})
        user_id = made.json()["user"]["id"]
        account = quote(user_id, safe="")
        plan = (await http.get(f"/api/admin/users/{account}/deletion")).json()
        assert plan["blocked"] is None and plan["goes"]["invitations"] == 0
        assert plan["goes"]["provider_account"]["provider"] == "builtin"
        gone = await http.delete(f"/api/admin/users/{account}?confirm=dana@example.com")
        assert gone.status_code == 200, gone.text
        ids = {row["id"] for row in (await http.get("/api/admin/users")).json()}
    assert user_id not in ids
    assert "dana@example.com" not in api.idp.people


@pytest.mark.asyncio
async def test_a_pending_invitation_of_before_is_still_listed_as_one(api, team):
    """Invitations made before the account was (``services/invites``) stay listed,
    by email, until they are moved (#1570)."""
    async with api.db() as db:
        db.add(
            InvitationModel(
                id="inv-1",
                email="old@example.com",
                provider="builtin",
                status="pending",
                grant_ids="[]",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        await db.commit()
    async with api.as_("root") as http:
        rows = {row["id"]: row for row in (await http.get("/api/admin/users")).json()}
    assert rows["invited:old@example.com"]["kind"] == "invitation"
    assert rows["invited:old@example.com"]["status"] == "invited"


# -- deactivating and reactivating ------------------------------------------------------------


@pytest.mark.asyncio
async def test_deactivating_suspends_in_iam_disables_at_the_provider_and_ends_sessions(api, team):
    async with api.as_("root") as http:
        off = await http.post("/api/admin/users/member/deactivate")
        assert off.status_code == 200, off.text
        assert off.json()["deactivated"] is True
        assert _status(team, "member") == "suspended"
        assert api.idp.people["member@example.com"].disabled
        async with api.db() as db:
            session = await db.get(AuthSessionModel, "s" * 64)
            assert session.revoked_at is not None
        # Data and memberships stay.
        rows = {row["id"]: row for row in (await http.get("/api/admin/users")).json()}
        assert rows["member"]["organizations"] and rows["member"]["deactivated"]

        on = await http.post("/api/admin/users/member/reactivate")
        assert on.json()["deactivated"] is False
    assert _status(team, "member") == "active"
    assert not api.idp.people["member@example.com"].disabled
    assert _phases(api.audit, "resume_user") == ["requested", "succeeded"]


@pytest.mark.asyncio
async def test_nothing_is_done_to_yourself(api):
    async with api.as_("root") as http:
        for response in (
            await http.post("/api/admin/users/root/deactivate"),
            await http.patch("/api/admin/users/root", json={"is_superadmin": False}),
            await http.patch("/api/admin/users/root", json={"name": "Me"}),
            await http.delete("/api/admin/users/root?confirm=root@example.com"),
        ):
            assert response.status_code in (400, 409), response.text
        plan = (await http.get("/api/admin/users/root/deletion")).json()
    assert plan["blocked"].startswith("You cannot do this to your own account")
    assert _phases(api.audit, "suspend_user") == []


@pytest.mark.asyncio
async def test_the_last_active_platform_admin_is_never_taken_away(api, team):
    """Someone a policy lets manage accounts, who is no platform admin, still cannot
    deactivate, demote or delete the only one."""
    _operator(
        team,
        [
            "nexus:SuspendUser",
            "nexus:UpdateUser",
            "nexus:DeleteUser",
            "iam:SuspendPrincipal",
            "iam:DeletePrincipal",
        ],
    )
    async with api.as_("operator") as http:
        off = await http.post("/api/admin/users/root/deactivate")
        assert off.status_code == 400
        assert "at least one active platform admin" in off.json()["detail"]
        demoted = await http.patch("/api/admin/users/root", json={"is_superadmin": False})
        assert demoted.status_code == 400
        plan = (await http.get("/api/admin/users/root/deletion")).json()
        assert "at least one active platform admin" in plan["blocked"]
    assert _status(team, "root") == "active"


@pytest.mark.asyncio
async def test_iam_decides_the_change_inside_and_a_refusal_changes_nothing(api, team):
    """The route's action is not enough: IAM's own (``iam:SuspendPrincipal``) is asked as
    the caller, and its refusal is audited and leaves the account as it was."""
    _operator(team, ["nexus:SuspendUser"])
    async with api.as_("operator") as http:
        refused = await http.post("/api/admin/users/member/deactivate")
    assert refused.status_code == 403, refused.text
    assert _status(team, "member") == "active"
    assert not api.idp.people["member@example.com"].disabled
    assert _phases(api.audit, "suspend_user") == ["requested", "failed"]


# -- editing ------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rename_and_superadmin(api, team):
    async with api.as_("root") as http:
        renamed = await http.patch("/api/admin/users/member", json={"name": "Mia Member"})
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["name"] == "Mia Member"
        # Sign-in refreshes the name from the provider: it is renamed there too.
        assert api.idp.people["member@example.com"].name == "Mia Member"
        promoted = await http.patch("/api/admin/users/member", json={"is_superadmin": True})
        assert promoted.json()["is_superadmin"] is True
        demoted = await http.patch("/api/admin/users/member", json={"is_superadmin": False})
        assert demoted.json()["is_superadmin"] is False
    assert _phases(api.audit, "grant_platform_admin") == ["requested", "succeeded"]
    assert _phases(api.audit, "rename_user") == ["requested", "succeeded"]


# -- deleting -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_deletion_says_what_goes_and_what_stays(api, team):
    async with api.as_("root") as http:
        plan = (await http.get("/api/admin/users/member/deletion")).json()
    assert plan["blocked"] is None
    goes = plan["goes"]
    assert goes["iam_user"] == team.principal("member")
    assert goes["provider_account"]["provider"] == "builtin"
    assert {(m["label"], m["role"]) for m in goes["memberships"]} == {
        ("Organization Acme", "member"),
        ("Workspace Research", "member"),
    }
    assert goes["attachments"] >= 2 and goes["sessions"] == 1
    assert plan["stays"]["workspaces"] == [{"id": "ws-1", "name": "Research"}]


@pytest.mark.asyncio
async def test_an_organizations_only_owner_is_not_deleted(api):
    async with api.as_("root") as http:
        plan = (await http.get("/api/admin/users/owner/deletion")).json()
        refused = await http.delete("/api/admin/users/owner?confirm=owner@example.com")
    assert "only owner of Organization Acme" in plan["blocked"]
    assert refused.status_code == 409


@pytest.mark.asyncio
async def test_deleting_needs_the_email_and_takes_the_account_away(api, team):
    async with api.as_("root") as http:
        wrong = await http.delete("/api/admin/users/member?confirm=someone@example.com")
        assert wrong.status_code == 400
        assert _status(team, "member") == "active"

        gone = await http.delete("/api/admin/users/member?confirm=MEMBER@example.com")
        assert gone.status_code == 200, gone.text
        ids = {row["id"] for row in (await http.get("/api/admin/users")).json()}
    assert "member" not in ids
    assert _status(team, "member") == "deleted"
    with as_service_account("api"):
        assert team.iam.list_attachments(principal_id=team.principal("member")) == []
    assert "member@example.com" not in api.idp.people
    async with api.db() as db:
        row = await db.get(UserModel, "member")
        # The row stays as the author of what they wrote, its email released.
        assert row.deleted_at is not None and row.email == "member@deleted.internal"
        assert await db.get(AuthSessionModel, "s" * 64) is None
    assert _phases(api.audit, "delete_user") == ["requested", "succeeded"]


# -- the review's cases -------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "status"),
    [
        (ProviderUnavailableError("down"), 502),
        (ProvisioningError("refused"), 502),
        (ValueError("not an address it takes"), 400),
    ],
)
async def test_a_provider_failing_the_invitation_is_answered_not_a_500(api, failure, status):
    api.idp.provision_fails = failure
    async with api.as_("root") as http:
        response = await http.post("/api/admin/users/invite", json={"email": "fay@example.com"})
        ids = {row["id"] for row in (await http.get("/api/admin/users")).json()}
    assert response.status_code == status, response.text
    assert ids == set(USERS)  # nothing was made


@pytest.mark.asyncio
async def test_an_invitee_at_a_provider_that_manages_its_people_is_deleted(api):
    """No account is made there: the row waits, unbound, for their first sign-in;
    deleting it has nothing to delete at the provider."""
    api.idp.managed = True
    async with api.as_("root") as http:
        made = await http.post("/api/admin/users/invite", json={"email": "gus@example.com"})
        assert made.status_code == 200, made.text
        user = made.json()["user"]
        assert user["status"] == "invited" and not user["id"].startswith("usr_")
        assert "gus@example.com" not in api.idp.people
        account = quote(user["id"], safe="")
        plan = await http.get(f"/api/admin/users/{account}/deletion")
        assert plan.status_code == 200 and plan.json()["blocked"] is None
        gone = await http.delete(f"/api/admin/users/{account}?confirm=gus@example.com")
        assert gone.status_code == 200, gone.text
        ids = {row["id"] for row in (await http.get("/api/admin/users")).json()}
    assert user["id"] not in ids


@pytest.mark.asyncio
async def test_a_deletion_that_failed_after_iam_finishes_on_retry(api, team):
    """IAM deleted the principal, then retiring the row failed: deleting again retires it."""
    with as_service_account("engine"):
        team.iam.delete_principal(team.principal("member"))
    async with api.as_("root") as http:
        gone = await http.delete("/api/admin/users/member?confirm=member@example.com")
        assert gone.status_code == 200, gone.text
        ids = {row["id"] for row in (await http.get("/api/admin/users")).json()}
    assert "member" not in ids


@pytest.mark.asyncio
async def test_a_provider_that_keeps_the_account_is_said_and_blocks_a_reinvitation(api):
    async with api.as_("root") as http:
        api.idp.managed = True
        plan = (await http.get("/api/admin/users/viewer/deletion")).json()
        assert plan["warning"] is None  # never signed in: no identity to keep
        plan = (await http.get("/api/admin/users/member/deletion")).json()
        assert "keeps their account" in plan["warning"]
        api.idp.managed = False

        api.idp.delete_fails = True
        gone = await http.delete("/api/admin/users/member?confirm=member@example.com")
        assert gone.status_code == 200, gone.text
        assert "keeps their account" in gone.json()["warning"]
        again = await http.post("/api/admin/users/invite", json={"email": "member@example.com"})
    assert again.status_code == 409, again.text
    assert "delete it at the provider first" in again.json()["detail"]


@pytest.mark.asyncio
async def test_a_refused_superadmin_change_leaves_the_name_as_it_was(api, team):
    _operator(team, ["nexus:UpdateUser"])
    async with api.as_("operator") as http:
        refused = await http.patch(
            "/api/admin/users/root", json={"name": "Renamed", "is_superadmin": False}
        )
    assert refused.status_code == 400
    assert "at least one active platform admin" in refused.json()["detail"]
    async with api.db() as db:
        assert (await db.get(UserModel, "root")).name == "Root"
    assert api.idp.people["root@example.com"].name == "Root"
    assert _phases(api.audit, "rename_user") == []


# -- a shared realm: only what ABI made is ABI's ------------------------------------------------


@pytest.mark.asyncio
async def test_at_a_shared_realm_an_account_abi_did_not_make_stays_the_persons(api, team):
    """Eve's account existed in the realm when she was invited (the provider found it,
    created nothing): deactivating or deleting her invited account ends her access to
    ABI and never touches it. Member signed in with an account ABI never made: the
    same."""
    api.idp.own = False
    api.idp.people["eve@example.com"] = Person("sub-eve", "Eve")
    async with api.as_("root") as http:
        invited = await http.post("/api/admin/users/invite", json={"email": "eve@example.com"})
        assert invited.status_code == 200, invited.text
        assert invited.json()["user_created"] is False
        eve_id = invited.json()["user"]["id"]
        eve = quote(eve_id, safe="")
        off = await http.post(f"/api/admin/users/{eve}/deactivate")
        assert off.status_code == 200, off.text
        assert off.json()["deactivated"] is True and _status(team, eve_id) == "suspended"
        assert "theirs, not ABI's" in off.json()["warning"]
        assert not api.idp.people["eve@example.com"].disabled
        plan = (await http.get(f"/api/admin/users/{eve}/deletion")).json()
        assert plan["goes"]["provider_account"] is None
        gone = await http.delete(f"/api/admin/users/{eve}?confirm=eve@example.com")
        assert gone.status_code == 200, gone.text
        assert "eve@example.com" in api.idp.people
        assert "theirs, not ABI's" in gone.json()["warning"]

        off = await http.post("/api/admin/users/member/deactivate")
        assert off.status_code == 200, off.text
        assert off.json()["deactivated"] is True and _status(team, "member") == "suspended"
        assert not api.idp.people["member@example.com"].disabled
        assert "theirs, not ABI's" in off.json()["warning"]
        plan = (await http.get("/api/admin/users/member/deletion")).json()
        assert plan["goes"]["provider_account"] is None
        assert "could not sign in with it" in plan["warning"]
        gone = await http.delete("/api/admin/users/member?confirm=member@example.com")
        assert gone.status_code == 200, gone.text
    assert _status(team, "member") == "deleted"
    assert "member@example.com" in api.idp.people


@pytest.mark.asyncio
async def test_at_a_shared_realm_an_account_abi_made_is_disabled_and_deleted(api):
    """Carl had no account in the realm: the invitation made it, so it is ABI's to
    disable and to delete, as at ABI's own provider."""
    api.idp.own = False
    async with api.as_("root") as http:
        invited = await http.post("/api/admin/users/invite", json={"email": "carl@example.com"})
        assert invited.json()["user_created"] is True
        carl = quote(invited.json()["user"]["id"], safe="")
        off = await http.post(f"/api/admin/users/{carl}/deactivate")
        assert off.status_code == 200, off.text
        assert api.idp.people["carl@example.com"].disabled
        plan = (await http.get(f"/api/admin/users/{carl}/deletion")).json()
        assert plan["goes"]["provider_account"]["provider"] == "builtin"
        gone = await http.delete(f"/api/admin/users/{carl}?confirm=carl@example.com")
        assert gone.status_code == 200, gone.text
    assert "carl@example.com" not in api.idp.people


@pytest.mark.asyncio
async def test_a_lookup_that_failed_is_said_on_delete_and_rename(api, team):
    """Viewer never signed in (no subject): their account is looked up by email. The
    provider is down for the lookup: the change goes on in ABI, and says it."""
    api.idp.find_fails = ProviderUnreachable("the provider is down")
    async with api.as_("root") as http:
        renamed = await http.patch("/api/admin/users/viewer", json={"name": "Vera"})
        assert renamed.status_code == 200, renamed.text
        assert "could not be asked" in renamed.json()["warning"]
        gone = await http.delete("/api/admin/users/viewer?confirm=viewer@example.com")
        assert gone.status_code == 200, gone.text
        assert "could not be asked" in gone.json()["warning"]
    assert _status(team, "viewer") == "deleted"


@pytest.mark.asyncio
async def test_a_superadmin_change_made_before_a_failed_rename_is_answered(api, team, monkeypatch):
    """The superadmin change is made, the rename fails after it: the answer is the
    account as it now is, saying the name is not changed, never a "nothing changed"."""
    from naas_abi.apps.nexus.apps.api.app.services.accounts.adapters.secondary import (
        postgres as store,
    )

    async def failing(self, user_id, name, *, now):
        raise RuntimeError("the store went away")

    monkeypatch.setattr(store.AccountStorePostgres, "rename", failing)
    async with api.as_("root") as http:
        answer = await http.patch(
            "/api/admin/users/member", json={"name": "Mia", "is_superadmin": True}
        )
        assert answer.status_code == 200, answer.text
        body = answer.json()
        assert body["is_superadmin"] is True
        assert "the name is not changed" in body["warning"]


@pytest.mark.asyncio
async def test_deactivating_and_deleting_end_what_follows_the_persons_access(
    api, team, monkeypatch
):
    """The forge's collaborations and git tokens (coding_environment
    ``forge_access``) end with the account: no mint of theirs comes again."""
    from naas_abi.apps.nexus.apps.api.app.services.accounts import service as accounts

    ended: list[str] = []
    monkeypatch.setattr(accounts, "ACCESS_ENDED_FOLLOWERS", [ended.append])
    async with api.as_("root") as http:
        off = await http.post("/api/admin/users/member/deactivate")
        assert off.status_code == 200, off.text
        assert ended == [team.principal("member")]
        gone = await http.delete("/api/admin/users/admin?confirm=admin@example.com")
        assert gone.status_code == 200, gone.text
    assert ended == [team.principal("member"), team.principal("admin")]
