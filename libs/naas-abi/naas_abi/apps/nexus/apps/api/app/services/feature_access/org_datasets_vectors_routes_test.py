"""Organization settings › Features › Datasets and Vectors (#1912): what "<O> access" closes
for every workspace of the organization, at ``/api/organizations/{id}/offer/datasets|vectors``,
which Platform settings edit too, the organization picked atop (ADR
``20261211_single_organization_access``). The organization's owners and admins close there,
never reopen (reopening lifts a Deny of the policy they hold: the platform admin's alone); a
member of one of its workspaces does neither; ``editable`` says whether IAM lets the caller
write."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access import runtime
from naas_abi.apps.nexus.apps.api.app.services.feature_access.adapters.primary.feature_access__primary_adapter__FastAPI import (  # noqa: E501
    org_router,
    platform_router,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access.default_org_offer_test import (  # noqa: F401
    _by_header,
    _closed,
    data,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import org_container

SECTIONS = [("datasets", "namespace", "hr"), ("vectors", "collection", "docs")]
OLIVIA, ROOT, BOB = {"x-user": "olivia"}, {"x-user": "root"}, {"x-user": "bob"}


@pytest.fixture
def api(nexus, acme, data):  # noqa: F811
    """``/api/organizations`` and ``/api/platform``'s offer routes, as the API mounts them."""
    previous = runtime.configure(lambda: data)
    app = FastAPI()
    app.include_router(org_router, prefix="/api/organizations")
    app.include_router(platform_router, prefix="/api/platform")
    app.dependency_overrides[get_current_user_required] = _by_header
    yield TestClient(app)
    runtime.configure(previous)


def _row(state: dict, key: str, name: str) -> dict:
    return next(row for row in state["rows"] if row[key] == name)


@pytest.mark.parametrize(("section", "key", "name"), SECTIONS)
def test_an_organizations_admins_close_one_for_its_workspaces(api, data, section, key, name):  # noqa: F811
    path = f"/api/organizations/acme/offer/{section}"
    read = api.get(path, headers=OLIVIA)  # Acme's owner
    assert read.status_code == 200, read.text
    assert read.json()["editable"] is True
    assert read.json()["policy"]["name"] == "Acme access"
    assert _closed(read.json(), key) == set()
    saved = api.put(path, json={"changes": {name: False}}, headers=OLIVIA)
    assert saved.status_code == 200, saved.text
    assert _closed(saved.json(), key) == {name}
    # The platform admin reads the same policy (Platform settings, Acme picked atop).
    platform = api.get(path, headers=ROOT).json()
    assert platform["policy"]["name"] == "Acme access" and _closed(platform, key) == {name}
    # Reopening lifts a Deny of the policy its admins hold: the platform admin's alone (IAM),
    # as in a workspace.
    assert api.put(path, json={"changes": {name: True}}, headers=OLIVIA).status_code == 403
    reopened = api.put(path, json={"changes": {name: True}}, headers=ROOT)
    assert reopened.status_code == 200, reopened.text
    assert _closed(reopened.json(), key) == set()


@pytest.mark.asyncio
@pytest.mark.parametrize(("section", "key", "name"), SECTIONS)
async def test_a_workspace_finds_closed_what_the_organization_closes(
    api,
    data,  # noqa: F811
    section,
    key,
    name,
):
    read, write = (
        (data.read_datasets, data.set_datasets)
        if section == "datasets"
        else (data.read_vectors, data.set_vectors)
    )
    acme = org_container("acme")
    # Its admins close it: its workspaces find it closed above them.
    await write("olivia", acme, {name: False})
    row = _row(await read("olivia", "alpha"), key, name)
    assert not row["offered"] and row["closed_above"] and not row["editable"]
    assert "Acme access" in row["reason"]
    # The platform admin reopens it, and gives it to Alpha (#1935: a workspace uses what its
    # offer gives): open below; closes it again: closed below.
    await write("root", acme, {name: True})
    await write("root", "alpha", {name: True})
    assert _row(await read("olivia", "alpha"), key, name)["offered"]
    await write("root", acme, {name: False})
    row = _row(await read("olivia", "alpha"), key, name)
    assert not row["offered"] and row["closed_above"] and not row["editable"]


@pytest.mark.parametrize(("section", "key", "name"), SECTIONS)
def test_the_organization_never_reopens_what_the_platform_closed(api, section, key, name):
    path = f"/api/organizations/acme/offer/{section}"
    closed = api.put(path, json={"changes": {name: False}}, headers=ROOT)
    assert closed.status_code == 200, closed.text
    assert closed.json()["policy"]["name"] == "Acme access"
    refused = api.put(path, json={"changes": {name: True}}, headers=OLIVIA)
    assert refused.status_code == 403, refused.text
    assert _closed(api.get(path, headers=OLIVIA).json(), key) == {name}


@pytest.mark.asyncio
@pytest.mark.parametrize("section", ["datasets", "vectors"])
async def test_editable_says_whether_the_caller_may_write(api, data, section):  # noqa: F811
    read = data.read_datasets if section == "datasets" else data.read_vectors
    acme = org_container("acme")
    assert (await read("olivia", acme))["editable"] is True
    assert (await read("root", acme))["editable"] is True
    assert (await read("bob", acme))["editable"] is False


@pytest.mark.parametrize("section", ["datasets", "vectors"])
def test_a_member_of_a_workspace_neither_reads_nor_changes_the_organizations(api, section):
    path = f"/api/organizations/acme/offer/{section}"
    assert api.get(path, headers=BOB).status_code == 403  # a member of Acme's Alpha
    assert api.put(path, json={"changes": {"x": False}}, headers=BOB).status_code in (403, 404)
    assert api.get(path).status_code == 401


def test_the_platform_has_no_routes_of_its_own_for_an_organization(api):
    assert (
        api.get("/api/platform/organizations/acme/offer/datasets", headers=ROOT).status_code == 404
    )
