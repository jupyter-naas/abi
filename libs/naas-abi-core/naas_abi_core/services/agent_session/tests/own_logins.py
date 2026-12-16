"""Work agents in a test world. A coordinator, a thread's agent or a Master
runs on its person's own login, never on the organisation's key
(``SessionCredentials``): a world that runs them gives its programs a slot that
a person's login fills (``login_catalog``), a credential delivery that gives
logins and a store for them (``login_services``), and each person a login
(``own_login``). Any other session of those programs runs on the
organisation's key, as before."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from naas_abi_core.services.agent_session.adapters.secondary.CredentialDeliveryAdapters import (
    CredentialDeliveryInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.LoginSealerAdapters import (
    LoginSealerAesGcmAdapter,
    SealingKeyInMemory,
)
from naas_abi_core.services.agent_session.adapters.secondary.LoginStoreInMemoryAdapter import (
    LoginStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.LoginUsageReaderAdapters import (
    LoginUsageReaderStaticAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import Profile
from naas_abi_core.services.agent_session.LoginPorts import (
    ACKNOWLEDGEMENT_VERSION,
    CLAUDE_CODE_TOKEN,
    Login,
)
from naas_abi_core.services.agent_session.ProfilePorts import LoginSource, SecretSlot
from naas_abi_core.services.agent_session.ProfileService import ProfileCatalog
from naas_abi_core.services.agent_session.tests.login_support import fake_token
from naas_abi_core.services.agent_session.tests.machine_support import as_user
from naas_abi_core.services.agent_session.tests.support import program_of, spec_of
from naas_abi_core.services.iam.IAMPorts import PrincipalRecord

ORG_KEY = "ORGANISATION_KEY"
KEY_ENV = "FAKE_API_KEY"
LOGIN = LoginSource(
    kind=CLAUDE_CODE_TOKEN, env="FAKE_OAUTH_TOKEN", provider="fake-login"
)


def login_catalog(*profiles: Profile, store: Any = None) -> ProfileCatalog:
    """Built-in profiles, each its own program, whose one slot is the
    organisation's key or its person's own login."""
    slot = SecretSlot(
        name="model_key", env=KEY_ENV, provider="fake-key", logins=(LOGIN,)
    )
    return ProfileCatalog(
        programs=[program_of(p, secrets=(slot,)) for p in profiles],
        builtins=[(p.id, spec_of(p, secrets={"model_key": ORG_KEY})) for p in profiles],
        store=store,
    )


def login_services(now: Callable[[], datetime]) -> dict[str, Any]:
    """``build``'s arguments for logins: a delivery that gives them, and their
    store, sealer and usage reader (``now``: the world's clock)."""
    return {
        "credentials": CredentialDeliveryInMemoryAdapter({ORG_KEY: "org-" + "value"}),
        "login_store": LoginStoreInMemoryAdapter(),
        "login_sealer": LoginSealerAesGcmAdapter(SealingKeyInMemory()),
        "login_usage": LoginUsageReaderStaticAdapter(clock=now),
    }


def add_login(service: Any) -> Login:
    """The caller, a person in person, adds a login of their own."""
    return service.logins.add_login(
        CLAUDE_CODE_TOKEN, "Mine", fake_token(), acknowledged=ACKNOWLEDGEMENT_VERSION
    )


def own_login(service: Any, person: PrincipalRecord) -> Login:
    """``person`` adds a login of their own, in person."""
    with as_user(person):
        return add_login(service)
