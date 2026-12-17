"""The relying apps' registration: what loads, and what does not."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.services.relying_apps.registry import (
    RelyingAppConfig,
    app_named,
    app_of_account,
    app_of_client,
    redirect_origins,
    validate_relying_apps,
)
from pydantic import ValidationError

CHAT = "abi:nexus:organization/org-1/nexus:workspace/ws-1/nexus:feature/chat"


def app(**fields) -> dict:
    return {
        "id": "portal",
        "provider": "builtin",
        "redirect_uris": ["https://portal.example/callback"],
        "service_account": "relying-app/portal",
        "scope": [{"actions": ["nexus:UseFeature"], "resources": [CHAT]}],
        **fields,
    }


def test_an_app_names_its_client_origins_scope_and_admission():
    portal = RelyingAppConfig.model_validate(
        app(redirect_uris=["https://portal.example/cb", "https://portal.example/cb2"])
    )
    assert portal.idp_client_id == "portal"  # its client at the provider by default
    assert portal.origins == ("https://portal.example",)
    assert portal.scope_claim() == [
        {"effect": "Allow", "actions": ["nexus:UseFeature"], "resources": [CHAT]}
    ]
    # By default, whoever may one thing of the scope that names no pattern.
    assert portal.admission() == (("nexus:UseFeature", CHAT),)
    assert RelyingAppConfig.model_validate(app(client_id="portal-web")).idp_client_id == (
        "portal-web"
    )


@pytest.mark.parametrize(
    "fields",
    [
        {"id": "Portal"},
        {"id": "portal/x"},
        {"provider": "Built In"},
        {"client_id": "a b"},
        {"redirect_uris": []},
        {"redirect_uris": ["http://portal.example/cb"]},  # http off localhost
        {"redirect_uris": ["https://portal.example/cb#x"]},
        {"redirect_uris": ["/relative"]},
        {"service_account": ""},
        {"scope": []},
        {"scope": [{"effect": "Deny", "actions": ["*"], "resources": ["*"]}]},
        {"scope": [{"actions": [], "resources": ["*"]}]},
        # Patterns only, and no admission: it would admit nobody (or anybody).
        {"scope": [{"actions": ["nexus:*"], "resources": ["*"]}]},
        # Admitting on what the app does not reach.
        {"admits": [{"action": "nexus:ManageMembers", "resource": CHAT}]},
        {"unknown": True},
    ],
)
def test_a_registration_that_says_too_little_or_too_much_does_not_load(fields):
    with pytest.raises(ValidationError):
        RelyingAppConfig.model_validate(app(**fields))


def test_a_scope_of_patterns_loads_with_its_admission():
    portal = RelyingAppConfig.model_validate(
        app(
            scope=[{"actions": ["module:UseAgent"], "resources": ["*/module:agent/acme/*"]}],
            admits=[{"action": "module:UseAgent", "resource": "ws/module:agent/acme/Bot"}],
        )
    )
    assert portal.admission() == (("module:UseAgent", "ws/module:agent/acme/Bot"),)
    local = RelyingAppConfig.model_validate(app(redirect_uris=["http://localhost:3000/cb"]))
    assert local.origins == ("http://localhost:3000",)


@pytest.mark.parametrize(
    "other",
    [
        app(),  # the same id
        app(id="other", client_id="portal"),  # the same client at the same provider
        app(id="other", client_id="other"),  # the same service account
    ],
)
def test_two_apps_never_share_an_id_a_client_or_an_account(other):
    with pytest.raises(ValueError):
        validate_relying_apps([app(), other])


def test_the_lookups_see_enabled_apps_only():
    portal, off = validate_relying_apps(
        [
            app(),
            app(
                id="old",
                service_account="relying-app/old",
                redirect_uris=["https://old.example/cb"],
                enabled=False,
            ),
        ]
    )
    apps = [portal, off]
    assert app_named("portal", apps) is portal and app_named("old", apps) is None
    assert app_named(None, apps) is None and app_named("", apps) is None
    assert app_of_account("relying-app/portal", apps) is portal
    assert app_of_account("relying-app/old", apps) is None
    assert app_of_client("portal", apps) is portal and app_of_client("old", apps) is None
    assert redirect_origins(apps) == ["https://portal.example"]


def test_the_settings_check_the_apps_they_load(monkeypatch):
    from naas_abi.apps.nexus.apps.api.app.core.config import Settings

    loaded = Settings(relying_apps=[app()])
    assert [a.id for a in loaded.relying_apps] == ["portal"]
    with pytest.raises(ValidationError):
        Settings(relying_apps=[app(), app()])
    assert Settings().relying_apps == []


class Provider:
    def __init__(self, name: str, client_id: str) -> None:
        self.name, self.client_id = name, client_id


def test_with_the_engines_providers_an_app_names_one_and_a_client_of_its_own():
    nexus = [Provider("builtin", "abi")]
    assert [a.id for a in validate_relying_apps([app()], providers=nexus)] == ["portal"]
    with pytest.raises(ValueError, match="no identity provider"):
        validate_relying_apps([app(provider="other")], providers=nexus)
    with pytest.raises(ValueError, match="Nexus's own"):
        validate_relying_apps([app(client_id="abi")], providers=nexus)
    # Another provider's client of the same name is not Nexus's there.
    validate_relying_apps([app(client_id="abi")], providers=[Provider("builtin", "nexus")])


def test_nexus_refuses_to_start_with_an_app_on_its_own_client(monkeypatch):
    from naas_abi.apps.nexus.apps.api.app.core.config import settings
    from naas_abi.apps.nexus.apps.api.app.services.oidc.adapters.secondary import engine
    from naas_abi.apps.nexus.apps.api.app.services.relying_apps import runtime

    class Identity:
        def __init__(self, client_id):
            self.client_id = client_id

        def list_providers(self):
            return [Provider("builtin", self.client_id)]

    monkeypatch.setattr(settings, "relying_apps", validate_relying_apps([app()]), raising=False)
    monkeypatch.setattr(engine, "default_identity", lambda: Identity("abi"))
    runtime.check_registered_apps()  # fine
    monkeypatch.setattr(engine, "default_identity", lambda: Identity("portal"))
    with pytest.raises(ValueError, match="Nexus's own"):
        runtime.check_registered_apps()
    # No identity service yet: each exchange checks it.
    monkeypatch.setattr(engine, "default_identity", lambda: None)
    runtime.check_registered_apps()


@pytest.mark.parametrize(
    "audience, azp, issued",
    [
        (("portal",), None, True),
        (("portal",), "portal", True),
        (("abi",), None, False),  # Nexus's own
        (("abi",), "portal", False),
        (("portal", "abi"), "portal", True),
        (("portal", "abi"), "abi", False),  # both, issued to Nexus
        (("portal", "abi"), None, False),  # several audiences need an azp
        (("portal",), "abi", False),
    ],
)
def test_a_token_is_the_apps_when_issued_to_its_client(audience, azp, issued):
    from naas_abi.apps.nexus.apps.api.app.services.relying_apps.service import issued_to
    from naas_abi_core.services.identity.IdentityPorts import VerifiedToken

    claims = {"azp": azp} if azp is not None else {}
    token = VerifiedToken(
        provider="builtin",
        issuer="https://idp",
        subject="s",
        audience=audience,
        issued_at=0,
        expires_at=1,
        claims=claims,
    )
    assert issued_to(token, "portal") is issued
