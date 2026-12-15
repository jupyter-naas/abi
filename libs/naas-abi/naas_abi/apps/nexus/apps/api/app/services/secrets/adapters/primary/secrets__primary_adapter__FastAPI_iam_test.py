"""Workspace secrets: admins list them masked and change them; viewers and members
reach none of them (#904, B8)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from naas_abi.apps.nexus.apps.api.app.core.config import FeatureFlagsConfig
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.secrets.adapters.primary import (
    secrets__primary_adapter__FastAPI as adapter,
)
from naas_abi.apps.nexus.apps.api.app.services.secrets.port import SecretRecord
from naas_abi.apps.nexus.apps.api.app.services.secrets.service import SecretsService


class MemorySecrets:
    """The persistence port, in memory."""

    def __init__(self, *records: SecretRecord) -> None:
        self.rows = {r.id: r for r in records}

    async def list_all(self):
        return list(self.rows.values())

    async def list_by_workspace(self, workspace_id):
        return [r for r in self.rows.values() if r.workspace_id == workspace_id]

    async def get_by_workspace_key(self, workspace_id, key):
        return next((r for r in await self.list_by_workspace(workspace_id) if r.key == key), None)

    async def get_by_id(self, secret_id):
        return self.rows.get(secret_id)

    async def create(self, record):
        self.rows[record.id] = record
        return record

    async def save(self, record):
        self.rows[record.id] = record

    async def delete(self, secret_id):
        return self.rows.pop(secret_id, None) is not None

    async def commit(self):
        return None


def _secret(secret_id: str, workspace: str, key: str, value: str = "sk-123456789") -> SecretRecord:
    return SecretRecord(
        id=secret_id,
        workspace_id=workspace,
        key=key,
        encrypted_value=SecretsService.encrypt(value),
        description="",
        category="api_keys",
    )


@pytest.fixture
def world():
    # Every role holds the settings section, so only the action's level decides.
    everything = ["settings", "chat"]
    flags = FeatureFlagsConfig(
        enabled_features=everything,
        role_baseline=dict.fromkeys(("owner", "admin", "member", "viewer"), everything),
    )
    nexus = NexusIam(flags)
    scope = nexus.workspace("org-1", "ws-1")
    nexus.workspace("org-1", "ws-2")
    for user in ("owner", "admin", "member", "viewer"):
        nexus.grant(user, user, scope)
    nexus.user("stranger")
    store = MemorySecrets(_secret("s1", "ws-1", "OPENAI_API_KEY"), _secret("s2", "ws-2", "OTHER"))
    app = FastAPI()
    app.include_router(adapter.router, prefix="/api/secrets")
    app.dependency_overrides[adapter.get_secrets_service] = lambda: SecretsService(adapter=store)
    user = {"id": "member"}
    app.dependency_overrides[get_current_user_required] = lambda: SimpleNamespace(**user)

    def as_(user_id: str) -> AsyncClient:
        user["id"] = user_id
        return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")

    with nexus.installed():
        yield SimpleNamespace(as_=as_, store=store)


NEW = {"workspace_id": "ws-1", "key": "NEW_KEY", "value": "a-long-secret-value"}
IMPORT = {"workspace_id": "ws-1", "env_content": "A=1\nB=2"}


@pytest.mark.asyncio
async def test_only_admins_list_secrets_and_never_their_values(world) -> None:
    """Masking showed 8 characters of every secret, to every viewer (#904, B8)."""
    world.store.rows["s3"] = _secret("s3", "ws-1", "LONG_TOKEN", "tok-0123456789abcdefWXYZ")
    for role in ("viewer", "member"):
        async with world.as_(role) as http:
            assert (await http.get("/api/secrets/ws-1")).status_code == 403, role
    for role in ("admin", "owner"):
        async with world.as_(role) as http:
            response = await http.get("/api/secrets/ws-1")
            assert response.status_code == 200, role
            masked = {row["key"]: row["masked_value"] for row in response.json()}
            # A short secret shows nothing; a long one its last 4 characters at most.
            assert masked == {"OPENAI_API_KEY": "****", "LONG_TOKEN": "****WXYZ"}
            assert "sk-1" not in response.text and "tok-" not in response.text


@pytest.mark.asyncio
async def test_an_import_checks_each_key_and_value_as_create_does(world) -> None:
    """``/import`` stored keys and values that ``POST /api/secrets`` refuses (#904, Bn3)."""
    async with world.as_("admin") as http:
        for content in (
            "GOOD=1\nBAD/KEY=2",
            "GOOD=1\nBAD$KEY=2",
            f"{'K' * 201}=1",
            f"BIG={'v' * 50_001}",
            "GOOD=1\nBAD KEY!=",
        ):
            body = {"workspace_id": "ws-1", "env_content": content}
            refused = await http.post("/api/secrets/import", json=body)
            assert refused.status_code == 400, (content[:20], refused.text)
        assert {r.key for r in world.store.rows.values()} == {"OPENAI_API_KEY", "OTHER"}
        ok = {"workspace_id": "ws-1", "env_content": "# comment\nA.B-C D=1\n\nE_F='two'"}
        assert (await http.post("/api/secrets/import", json=ok)).json() == {
            "imported": 2,
            "updated": 0,
            "skipped": [],
        }
        # An empty value (``OPTIONAL=``, ``X=""``) is a usual .env line: skipped and
        # named, never a reason to refuse the rest (review of #920).
        usual = {"workspace_id": "ws-1", "env_content": 'G_H=3\nOPTIONAL=\nX=""'}
        assert (await http.post("/api/secrets/import", json=usual)).json() == {
            "imported": 1,
            "updated": 0,
            "skipped": ["OPTIONAL", "X"],
        }
        assert "OPTIONAL" not in {r.key for r in world.store.rows.values()}


@pytest.mark.asyncio
async def test_only_admins_and_owners_change_secrets(world) -> None:
    for role in ("viewer", "member"):
        async with world.as_(role) as http:
            posted = await http.post("/api/secrets", json=NEW)
            assert posted.status_code == 403, role
            assert posted.json()["detail"] == "Only admins and owners can manage secrets"
            assert (
                await http.put("/api/secrets/s1", json={"value": "changed-value"})
            ).status_code == 403
            assert (await http.delete("/api/secrets/s1")).status_code == 403
            assert (await http.post("/api/secrets/import", json=IMPORT)).status_code == 403
    assert set(world.store.rows) == {"s1", "s2"}
    for role in ("admin", "owner"):
        async with world.as_(role) as http:
            assert (
                await http.post("/api/secrets", json={**NEW, "key": f"K_{role}"})
            ).status_code == 200
            assert (
                await http.put("/api/secrets/s1", json={"description": role})
            ).status_code == 200
            assert (await http.post("/api/secrets/import", json=IMPORT)).json() == {
                "imported": 2 if role == "admin" else 0,
                "updated": 0 if role == "admin" else 2,
                "skipped": [],
            }
    async with world.as_("admin") as http:
        assert (await http.delete("/api/secrets/s1")).json() == {"status": "deleted"}


@pytest.mark.asyncio
async def test_a_stranger_and_another_workspace_get_nothing(world) -> None:
    async with world.as_("stranger") as http:
        assert (await http.get("/api/secrets/ws-1")).status_code == 403
        assert (await http.post("/api/secrets", json=NEW)).status_code == 403
        assert (await http.put("/api/secrets/s1", json={"value": "x"})).status_code == 403
    async with world.as_("owner") as http:
        # The owner of ws-1 holds nothing in ws-2, whatever the secret's id.
        assert (await http.get("/api/secrets/ws-2")).status_code == 403
        assert (await http.put("/api/secrets/s2", json={"value": "changed"})).status_code == 403
        assert (await http.delete("/api/secrets/s2")).status_code == 403
        assert (
            await http.post("/api/secrets", json={**NEW, "workspace_id": "ws-2"})
        ).status_code == 403
        assert (await http.put("/api/secrets/missing", json={"value": "x"})).status_code == 404
    assert "s2" in world.store.rows


@pytest.mark.asyncio
async def test_the_settings_section_must_be_on_for_the_role() -> None:
    flags = FeatureFlagsConfig(
        enabled_features=["settings", "chat"],
        role_baseline={"owner": ["settings", "chat"], "admin": ["chat"]},
    )
    nexus = NexusIam(flags)
    scope = nexus.workspace("org-1", "ws-1")
    nexus.grant("admin", "admin", scope)
    app = FastAPI()
    app.include_router(adapter.router, prefix="/api/secrets")
    app.dependency_overrides[adapter.get_secrets_service] = lambda: SecretsService(
        adapter=MemorySecrets()
    )
    app.dependency_overrides[get_current_user_required] = lambda: SimpleNamespace(id="admin")
    with nexus.installed():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as http:
            assert (await http.get("/api/secrets/ws-1")).status_code == 403
            assert (await http.post("/api/secrets", json=NEW)).status_code == 403


@pytest.mark.asyncio
async def test_the_runtime_resolves_a_secret_without_a_user(world) -> None:
    service = SecretsService(adapter=world.store)
    assert await service.resolve_runtime_secret("ws-1", "OPENAI_API_KEY") == "sk-123456789"
    assert await service.resolve_runtime_secret("ws-2", "OPENAI_API_KEY") is None


@pytest.mark.asyncio
async def test_a_secret_copied_into_another_row_reads_as_nothing(world) -> None:
    """A value is sealed to its workspace and row: whoever can write the table cannot
    move one secret into another row, or workspace, and have it used there (#904, Bn7)."""
    async with world.as_("admin") as http:
        made = (await http.post("/api/secrets", json=NEW)).json()
    service = SecretsService(adapter=world.store)
    assert await service.resolve_runtime_secret("ws-1", "NEW_KEY") == "a-long-secret-value"
    world.store.rows["s1"].encrypted_value = world.store.rows[made["id"]].encrypted_value
    world.store.rows["s2"].encrypted_value = world.store.rows[made["id"]].encrypted_value
    assert await service.resolve_runtime_secret("ws-1", "OPENAI_API_KEY") is None
    assert await service.resolve_runtime_secret("ws-2", "OTHER") is None


# -- each change is a configuration change of the settings (#1868) -------------------


@pytest.mark.asyncio
async def test_each_change_is_recorded_as_a_configuration_change_never_its_value(
    world, admin_changes
) -> None:
    async with world.as_("admin") as http:
        assert (await http.post("/api/secrets", json=NEW)).status_code == 200
        assert (
            await http.put("/api/secrets/s1", json={"value": "rotated-value"})
        ).status_code == 200
        assert (await http.post("/api/secrets/import", json=IMPORT)).status_code == 200
        assert (await http.delete("/api/secrets/s1")).status_code == 200
    records = [
        (r.action.operation, r.action.resource_id, r.phase, r.action.actor_id)
        for r in admin_changes.records
    ]
    assert records == [
        ("create_secret", "NEW_KEY", "requested", "admin"),
        ("create_secret", "NEW_KEY", "succeeded", "admin"),
        ("update_secret", "s1", "requested", "admin"),
        ("update_secret", "s1", "succeeded", "admin"),
        ("import_secrets", "ws-1", "requested", "admin"),
        ("import_secrets", "ws-1", "succeeded", "admin"),
        ("delete_secret", "s1", "requested", "admin"),
        ("delete_secret", "s1", "succeeded", "admin"),
    ]
    assert {r.action.service for r in admin_changes.records} == {"secrets"}
    update = admin_changes.records[2].action
    assert update.detail == "OPENAI_API_KEY in ws-1: value"
    written = " ".join(f"{r.action.resource_id} {r.action.detail}" for r in admin_changes.records)
    assert "a-long-secret-value" not in written and "rotated-value" not in written


@pytest.mark.asyncio
async def test_no_record_no_change(world, admin_changes) -> None:
    admin_changes.fail = "no event log"
    async with world.as_("admin") as http:
        refused = await http.post("/api/secrets", json=NEW)
        assert refused.status_code == 503
        assert refused.json()["detail"] == "The audit log is unavailable: nothing was changed"
        assert (await http.delete("/api/secrets/s1")).status_code == 503
    assert set(world.store.rows) == {"s1", "s2"}


@pytest.mark.asyncio
async def test_a_refused_change_is_recorded_failed(world, admin_changes) -> None:
    async with world.as_("admin") as http:
        taken = {**NEW, "key": "OPENAI_API_KEY"}
        assert (await http.post("/api/secrets", json=taken)).status_code == 409
    assert [(r.phase, r.error) for r in admin_changes.records] == [
        ("requested", ""),
        ("failed", "SecretAlreadyExistsError"),
    ]
