"""``naas_abi_sdk.drives``: what an app request's user may do with Platform Files and
Organization Files in its workspace, read from Nexus's decision on the request."""

from types import SimpleNamespace

import pytest

from naas_abi_sdk import drives


def _scope(files=None, *, user_id="u-7", workspace_id="ws-1") -> dict:
    abi = {"user_id": user_id, "workspace_id": workspace_id, "container": "abi:ws"}
    if files is not None:
        abi["files"] = files
    return {"type": "http", "abi": abi}


def test_read_lets_the_user_read_and_not_write():
    scope = _scope({"platform_files": "read", "org_files": "off"})
    assert drives.drive_mode(scope, drives.PLATFORM_FILES) == "read"
    assert drives.may_use_platform_files(scope) is True
    assert drives.may_use_platform_files(scope, write=True) is False
    assert drives.may_use_org_files(scope) is False


def test_write_lets_the_user_write():
    scope = _scope({"platform_files": "write", "org_files": "write"})
    assert drives.may_use_platform_files(scope, write=True) is True
    assert drives.may_use_org_files(scope, write=True) is True


def test_a_starlette_request_is_read_through_its_scope():
    request = SimpleNamespace(
        scope=_scope({"platform_files": "write", "org_files": "read"})
    )
    assert drives.may_use_platform_files(request, write=True) is True
    assert drives.may_use_org_files(request) is True
    assert drives.may_use_org_files(request, write=True) is False


@pytest.mark.parametrize(
    "scope",
    [
        # An older Nexus said nothing.
        _scope(None),
        _scope({}),
        # A mode Nexus does not use.
        _scope({"platform_files": "admin"}),
        _scope("write"),
        # No verified user, or no workspace: nothing is given.
        _scope({"platform_files": "write"}, user_id=""),
        _scope({"platform_files": "write"}, workspace_id=""),
        # Not an app request at all.
        {"type": "http"},
        object(),
    ],
)
def test_anything_else_is_off(scope):
    assert drives.drive_mode(scope, drives.PLATFORM_FILES) == "off"
    assert drives.may_use_platform_files(scope) is False


def test_an_unknown_drive_is_an_error():
    with pytest.raises(ValueError):
        drives.drive_mode(_scope({}), "system_files")


def test_the_host_s_facts_read_unknown_modes_as_off():
    assert drives.drive_facts("read", "") == {
        "platform_files": "read",
        "org_files": "off",
    }
    assert drives.drive_facts("write", "all") == {
        "platform_files": "write",
        "org_files": "off",
    }
