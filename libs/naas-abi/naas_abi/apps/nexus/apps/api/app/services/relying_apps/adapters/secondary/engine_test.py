"""The engine adapter of the relying apps' exchange, where no serving engine is in
process: a client-role Nexus checks the app's key where modules exchange theirs."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.services.relying_apps.adapters.secondary.engine import (
    EngineRelyingApps,
)
from naas_abi.apps.nexus.apps.api.app.services.relying_apps.port import (
    ClientAccount,
    InvalidClient,
    InvalidGrant,
    RelyingAppsUnavailable,
)
from naas_abi_core.engine import nats_credentials
from naas_abi_core.engine.nats_auth import InvalidServiceTokenError, IssuedToken
from naas_abi_core.services.identity.IdentityPorts import (
    ProviderUnavailableError,
    TokenRejectedError,
)

KEY = "abi_sk_aaaaaaaaaaaaaaaa_secret"


class ClientIAM:
    """An IAM over NATS: no ``authenticate_key``."""


def adapter(nats_url="nats://engine:4222", identity=None):
    return EngineRelyingApps(lambda: ClientIAM(), lambda: identity, lambda: nats_url)


def test_the_key_is_exchanged_at_the_engine_and_names_its_account(monkeypatch):
    asked = []

    def exchange_key(url, key):
        asked.append(url)
        return IssuedToken("t", 0.0, principal_id="sa_1", name="relying-app/portal")

    monkeypatch.setattr(nats_credentials, "exchange_key", exchange_key)
    assert adapter().authenticate_client(KEY) == ClientAccount("sa_1", "relying-app/portal")
    assert asked == ["nats://engine:4222"]


def test_a_refused_key_is_an_invalid_client_and_an_engine_away_is_unavailable(monkeypatch):
    def refused(url, key):
        raise InvalidServiceTokenError("key exchange refused (UNAUTHENTICATED)")

    monkeypatch.setattr(nats_credentials, "exchange_key", refused)
    with pytest.raises(InvalidClient):
        adapter().authenticate_client(KEY)

    def away(url, key):
        try:
            raise TimeoutError("no responders")
        except TimeoutError as exc:
            raise InvalidServiceTokenError("cannot exchange the service key") from exc

    monkeypatch.setattr(nats_credentials, "exchange_key", away)
    with pytest.raises(RelyingAppsUnavailable):
        adapter().authenticate_client(KEY)

    def nameless(url, key):
        return IssuedToken("t", 0.0)

    monkeypatch.setattr(nats_credentials, "exchange_key", nameless)
    with pytest.raises(InvalidClient):
        adapter().authenticate_client(KEY)


def test_without_an_engine_nothing_is_decided():
    with pytest.raises(RelyingAppsUnavailable):
        adapter(nats_url=None).authenticate_client(KEY)
    with pytest.raises(RelyingAppsUnavailable):
        EngineRelyingApps(lambda: None, lambda: None).authenticate_client(KEY)
    with pytest.raises(RelyingAppsUnavailable):
        adapter().verify_id_token("t", client_id="portal")


def test_a_refused_id_token_is_an_invalid_grant_and_a_provider_away_is_unavailable():
    class Identity:
        def __init__(self, error):
            self.error = error

        def verify_token(self, token, *, nonce=None, client_id=None):
            raise self.error

    with pytest.raises(InvalidGrant):
        adapter(identity=Identity(TokenRejectedError("wrong_audience"))).verify_id_token(
            "t", client_id="portal"
        )
    with pytest.raises(RelyingAppsUnavailable):
        adapter(identity=Identity(ProviderUnavailableError("down"))).verify_id_token(
            "t", client_id="portal"
        )
