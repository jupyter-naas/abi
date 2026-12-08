"""Organization settings › Features › Datasets and Vectors (#1912): what "<O> offer" closes
for every workspace of the organization, at ``/api/organizations/{id}/offer/datasets|vectors``;
and the platform's limit on the organization, "<O> access", at
``/api/platform/organizations/{id}/offer/datasets|vectors`` (ADR
``20261208_organization_offer_layer``). The organization's owners and admins (and the platform's)
close in its offer, never reopen what the platform closed; a member of one of its
workspaces does neither; reopening lifts a Deny, the platform admin's alone; ``editable`` says
whether IAM lets the caller write."""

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
from naas_abi.apps.nexus.apps.api.app.services.feature_access.service import org_limit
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
    assert read.json()["policy"]["name"] == "Acme offer"
    assert _closed(read.json(), key) == set()
    saved = api.put(path, json={"changes": {name: False}}, headers=OLIVIA)
    assert saved.status_code == 200, saved.text
    assert _closed(saved.json(), key) == {name}
    # The platform's limit closes nothing.
    limit = api.get(f"/api/platform/organizations/acme/offer/{section}", headers=ROOT).json()
    assert limit["policy"]["name"] == "Acme access" and _closed(limit, key) == set()
    # Reopening lifts a Deny of the policies its admins hold: the platform admin's alone (IAM),
    # as in a workspace.
    assert api.put(path, json={"changes": {name: True}}, headers=OLIVIA).status_code == 403
    reopened = api.put(path, json={"changes": {name: True}}, headers=ROOT)
    assert reopened.status_code == 200, reopened.text
    assert _closed(reopened.json(), key) == set()


@pytest.mark.asyncio
@pytest.mark.parametrize(("section", "key", "name"), SECTIONS)
async def test_a_workspace_finds_closed_what_either_layer_closes(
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
    # The organization closes it: its workspaces find it closed above them.
    await write("olivia", acme, {name: False})
    row = _row(await read("olivia", "alpha"), key, name)
    assert not row["offered"] and row["closed_above"] and not row["editable"]
    # The platform admin reopens it there and closes it in the limit: still closed below.
    await write("root", acme, {name: True})
    await write("root", org_limit(acme), {name: False})
    row = _row(await read("olivia", "alpha"), key, name)
    assert not row["offered"] and row["closed_above"] and not row["editable"]
    row = _row(await read("olivia", acme), key, name)
    assert not row["offered"] and row["closed_above"] and not row["editable"]


@pytest.mark.parametrize(("section", "key", "name"), SECTIONS)
def test_the_organization_never_reopens_what_the_platform_closed(api, section, key, name):
    limit = f"/api/platform/organizations/acme/offer/{section}"
    closed = api.put(limit, json={"changes": {name: False}}, headers=ROOT)
    assert closed.status_code == 200, closed.text
    assert closed.json()["policy"]["name"] == "Acme access"
    path = f"/api/organizations/acme/offer/{section}"
    refused = api.put(path, json={"changes": {name: True}}, headers=OLIVIA)
    assert refused.status_code == 422, refused.text
    assert "Acme access" in refused.json()["detail"]
    # The platform's limit is the platform admin's alone.
    assert api.get(limit, headers=OLIVIA).status_code == 403
    assert api.put(limit, json={"changes": {name: True}}, headers=OLIVIA).status_code in (
        403,
        404,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("section", ["datasets", "vectors"])
async def test_editable_says_whether_the_caller_may_write(api, data, section):  # noqa: F811
    read = data.read_datasets if section == "datasets" else data.read_vectors
    acme = org_container("acme")
    assert (await read("olivia", acme))["editable"] is True
    # The platform's limit: read for her (as the service reads it), never hers to change.
    assert (await read("olivia", org_limit(acme)))["editable"] is False
    assert (await read("root", org_limit(acme)))["editable"] is True


@pytest.mark.parametrize("section", ["datasets", "vectors"])
def test_a_member_of_a_workspace_neither_reads_nor_changes_the_organizations(api, section):
    for path in (
        f"/api/organizations/acme/offer/{section}",
        f"/api/platform/organizations/acme/offer/{section}",
    ):
        assert api.get(path, headers=BOB).status_code == 403  # a member of Acme's Alpha
        assert api.put(path, json={"changes": {"x": False}}, headers=BOB).status_code in (
            403,
            404,
        )
        assert api.get(path).status_code == 401
