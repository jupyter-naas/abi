"""Generic tests every CoordinatorSecrets adapter must pass.

Provide a `secrets` fixture over workspace "w1" (acme), with projects 3 (web) and 4 (api), and workspace "w2"
(globex), with project 5 (docs), holding:

- for the organisation: TOKEN "every_token_value" ("Every project's token") and SENTRY_DSN "https://sentry.example/1";
- for acme: TOKEN "acme_token_value" and DEPLOY_TOKEN "deploy_token_value" ("Deploys");
- for web: TOKEN "web_token_value"; for api: API_ONLY "api_only_value";
- for globex: GLOBEX_KEY "globex_key_value".

And a `recorded` fixture: an async callable giving every use recorded so far as (name, level, coordinator, session)."""

import pytest

from naas_abi_core.services.work.coordinators.domain.models import InvalidRequest
from naas_abi_core.services.work.coordinators.domain.secret_models import (
    ScopeSecret,
    SecretsScope,
)

WEB = SecretsScope("w1", 3, "acme/web")
API = SecretsScope("w1", 4, "acme/api")
ACME = SecretsScope("w1", None, "acme")
GLOBEX = SecretsScope("w2", None, "globex")
DOCS = SecretsScope("w2", 5, "globex/docs")
GONE = SecretsScope("w9", 99, "gone/gone")


class CoordinatorSecretsContract:
    async def test_a_project_gets_what_its_task_agents_get_its_own_winning(
        self, secrets
    ):
        assert await secrets.available(WEB) == [
            ScopeSecret("DEPLOY_TOKEN", "workspace", "w1", "Deploys"),
            ScopeSecret("SENTRY_DSN", "organisation", None, ""),
            ScopeSecret("TOKEN", "project", 3, ""),
        ]
        assert await secrets.values(WEB, ["TOKEN", "DEPLOY_TOKEN"]) == {
            "TOKEN": "web_token_value",
            "DEPLOY_TOKEN": "deploy_token_value",
        }

    async def test_a_workspace_alone_gets_its_own_and_the_organisation_s_never_a_project_s(
        self, secrets
    ):
        assert [s.name for s in await secrets.available(ACME)] == [
            "DEPLOY_TOKEN",
            "SENTRY_DSN",
            "TOKEN",
        ]
        assert await secrets.values(ACME, ["TOKEN"]) == {"TOKEN": "acme_token_value"}
        assert await secrets.values(GLOBEX, ["TOKEN", "GLOBEX_KEY"]) == {
            "TOKEN": "every_token_value",
            "GLOBEX_KEY": "globex_key_value",
        }

    async def test_a_name_the_scope_lacks_is_refused_naming_the_names_it_has_and_never_a_value(
        self, secrets
    ):
        with pytest.raises(InvalidRequest) as refused:
            await secrets.values(ACME, ["API_ONLY", "TOKEN"])

        message = str(refused.value)
        assert "API_ONLY" in message and "DEPLOY_TOKEN, SENTRY_DSN, TOKEN" in message
        assert "_value" not in message

    async def test_an_unknown_scope_has_no_secrets(self, secrets):
        assert await secrets.available(GONE) == []

    async def test_a_use_names_the_coordinator_and_the_agent_session(
        self, secrets, recorded
    ):
        await secrets.record_use(
            ACME, ["TOKEN", "SENTRY_DSN", "TOKEN"], "the coordinator of acme", "s1"
        )

        assert sorted(await recorded()) == [
            ("SENTRY_DSN", "organisation", "the coordinator of acme", "s1"),
            ("TOKEN", "workspace", "the coordinator of acme", "s1"),
        ]
        with pytest.raises(InvalidRequest, match="NOPE"):
            await secrets.record_use(ACME, ["NOPE"], "the coordinator of acme", "s1")

    async def test_the_masks_of_several_scopes_hold_each_value_they_get(self, secrets):
        masks = await secrets.masks([WEB, API, ACME])

        held = {mask for secret in masks for mask in secret.masks}
        assert held == {
            "web_token_value",
            "acme_token_value",
            "deploy_token_value",
            "https://sentry.example/1",
            "api_only_value",
        }
        assert {s.name for s in masks} == {
            "TOKEN",
            "DEPLOY_TOKEN",
            "SENTRY_DSN",
            "API_ONLY",
        }

    async def test_the_masks_of_every_scope_hold_every_value(self, secrets):
        held = {mask for secret in await secrets.masks(None) for mask in secret.masks}

        assert held == {
            "every_token_value",
            "https://sentry.example/1",
            "acme_token_value",
            "deploy_token_value",
            "web_token_value",
            "api_only_value",
            "globex_key_value",
        }
        assert await secrets.masks([]) == []
