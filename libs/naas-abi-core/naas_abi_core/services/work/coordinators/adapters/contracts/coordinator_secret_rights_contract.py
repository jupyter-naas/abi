"""Generic tests every CoordinatorSecretRights adapter must pass.

Provide a `rights` fixture whose project 3's and workspace "w1"'s owners see every secret of their scope (until owners
and their `secret` rules decide, every coordinator may use every secret of its scope)."""

import pytest

from naas_abi_core.services.work.coordinators.domain.models import (
    Kind,
    organisation_key,
    project_key,
    workspace_key,
)
from naas_abi_core.services.work.coordinators.domain.secret_models import ScopeSecret

WEB = project_key(3, "ann")
ACME = workspace_key("w1", "ann")
ORG = organisation_key("o1", "ann")


class CoordinatorSecretRightsContract:
    @pytest.mark.parametrize("key", [WEB, ACME, ORG])
    @pytest.mark.parametrize(
        "secret",
        [
            ScopeSecret("TOKEN", "organisation", None),
            ScopeSecret("TOKEN", "workspace", "w1"),
            ScopeSecret("TOKEN", "project", 3),
        ],
    )
    async def test_every_level_is_answered_with_a_yes_or_a_no(
        self, rights, key, secret
    ):
        [answer] = await rights.usable(key, [secret])
        assert answer in (True, False)

    @pytest.mark.parametrize("key", [WEB, ACME])
    async def test_a_secret_of_its_own_scope_its_owners_see_is_one_it_may_use(
        self, rights, key
    ):
        level = "project" if key.kind is Kind.PROJECT else "workspace"
        assert await rights.usable(key, [ScopeSecret("TOKEN", level, key.id)]) == [True]

    async def test_it_answers_each_secret_in_order_and_none_for_none(self, rights):
        secrets = [
            ScopeSecret("A", "project", 3),
            ScopeSecret("B", "organisation", None),
            ScopeSecret("C", "project", 3),
        ]
        alone = [
            answer
            for secret in secrets
            for answer in await rights.usable(WEB, [secret])
        ]
        assert await rights.usable(WEB, secrets) == alone
        assert await rights.usable(WEB, []) == []
