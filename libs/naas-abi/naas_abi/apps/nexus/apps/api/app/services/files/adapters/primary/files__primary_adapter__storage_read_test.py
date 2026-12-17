"""A route that serves a file a record names (a graph's or an instance's logo_path)
reads it as Files would: the key names a file, it does not give it.

The real Files decision over a real IAM (``team``: ``ws-1`` of ``org-1`` with an
owner, an admin, a member and a viewer, plus a stranger).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from naas_abi.apps.nexus.apps.api.app.services.files import placement
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__dependencies import (  # noqa: E501
    authorize_storage_read,
)

WS1 = "naas_abi/workspace-drive/ws-1"
WS2 = "naas_abi/workspace-drive/ws-2"


@pytest.fixture(autouse=True)
def _nothing_placed(team) -> None:
    placement._PLACED.clear()  # each test has its own IAM: nothing is placed in it yet


def _as(user_id: str) -> SimpleNamespace:
    return SimpleNamespace(id=user_id)


async def _status(user_id: str, key: str) -> int:
    try:
        await authorize_storage_read(_as(user_id), key, "ws-1")
    except HTTPException as exc:
        return exc.status_code
    return 200


@pytest.mark.asyncio
async def test_a_file_of_the_workspace_drive_is_read_by_its_people_alone() -> None:
    key = f"{WS1}/logos/acme.png"
    assert await authorize_storage_read(_as("viewer"), key, "ws-1") == key
    assert await _status("member", key) == 200
    assert await _status("stranger", key) == 403


@pytest.mark.asyncio
async def test_another_workspaces_file_is_not_read_through_a_key_naming_it() -> None:
    # ws-2 is unknown to IAM: nobody of ws-1 holds anything there.
    assert await _status("owner", f"{WS2}/logos/secret.png") == 403


@pytest.mark.asyncio
async def test_someone_elses_my_files_are_never_reached() -> None:
    assert await _status("member", "naas_abi/my-drive/viewer/me.png") == 404
    assert await _status("member", "naas_abi/my-drive/member/me.png") == 200


@pytest.mark.asyncio
async def test_platform_files_and_the_rest_of_the_storage_need_their_own_grant() -> None:
    assert await _status("owner", "naas_abi/platform-drive/logos/a.png") == 403
    assert await _status("owner", "naas_abi/elsewhere/a.png") == 403
    assert await _status("owner", "src/module/assets/a.png") == 403


@pytest.mark.asyncio
async def test_a_key_that_climbs_out_is_refused_before_iam() -> None:
    assert await _status("owner", f"{WS1}/../ws-2/secret.png") == 400
