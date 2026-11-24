"""The built-in IdP's secrets are sealed to its account in the platform's
project only (finding D10)."""

from collections.abc import Iterator

import pytest
from naas_abi_core.engine.call_context import CallContext, Principal
from naas_abi_core.services.iam import modules
from naas_abi_core.services.iam.evaluator import _owns
from naas_abi_core.services.iam.IAMPorts import Seal
from naas_abi_core.services.secret.adaptors.secret_nats_contract import (
    is_idp,
    may_use,
)


@pytest.fixture
def project() -> Iterator[None]:
    before = modules.platform_project()
    yield
    modules.set_platform_project(before)


def test_the_idp_is_the_module_of_the_platforms_project_only(project):
    assert is_idp("idp")
    assert is_idp("module/default/idp")
    assert not is_idp("module/other/idp")
    assert not may_use("service_account", "module/other/idp", "idp/signing")
    assert may_use("service_account", "module/default/idp", "idp/signing")

    modules.set_platform_project("acme")
    assert is_idp("module/acme/idp")
    assert not is_idp("module/default/idp")


def test_an_idp_seal_admits_the_platforms_idp_account_only(project):
    seal = Seal("abi:secret:secret/idp%2F*", "idp", module_id="idp")

    def account(name: str) -> CallContext:
        return CallContext(principal=Principal("sa_x", "service_account", name))

    assert _owns(seal, account("idp"))
    assert _owns(seal, account("module/default/idp"))
    assert not _owns(seal, account("module/other/idp"))
    modules.set_platform_project("acme")
    assert _owns(seal, account("module/acme/idp"))
    assert not _owns(seal, account("module/default/idp"))


def test_a_project_name_is_checked():
    with pytest.raises(ValueError):
        modules.set_platform_project("not a project")
