"""The ``CredentialDelivery`` contract: each adapter's test subclasses
``GenericCredentialDeliveryTest`` and gives a ``place``: the delivery, a session
with its owner, and what the session's agent holds now. The adapter for sandboxes
runs on the OpenShell gateway of the test process."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    CallContext,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.services.agent_session.adapters.secondary.CredentialDeliveryAdapters import (
    MCP_KEY_HEADER,
    CredentialDeliveryInMemoryAdapter,
    CredentialDeliveryLocalAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import Session
from naas_abi_core.services.agent_session.LoginPorts import (
    CLAUDE_CODE_TOKEN,
    LoginToken,
)
from naas_abi_core.services.agent_session.ProfilePorts import (
    CredentialDelivery,
    LoginLaunch,
    SecretNotAvailableError,
    SecretToMachineError,
)
from naas_abi_core.services.agent_session.tests.login_support import fake_token
from naas_abi_core.services.agent_session.tests.port_support import WORKSPACE, a_session
from naas_abi_core.services.agent_session.tests.support import FAKE
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    AccessDeniedError,
    SecretNotGivenError,
)
from naas_abi_core.services.iam.names import anywhere
from naas_abi_core.services.iam.tests.authorization_contract import contract_iam, wire
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness, statement
from naas_abi_core.services.secret.Secret import Secret
from naas_abi_core.services.secret.Secret_authorization_test import MemorySecrets

MODEL_KEY = "MODEL_API_KEY"
OTHER_KEY = "OTHER_API_KEY"  # stored, and nothing of it is the owner's
SEEN_KEY = "SEEN_API_KEY"  # the owner may read it, and may not use it
MISSING_KEY = "MISSING_API_KEY"  # the owner may use it, and it has no value
MODEL_ENV = "ANTHROPIC_API_KEY"
LOGIN_ENV = "CLAUDE_CODE_OAUTH_TOKEN"


def profile(*keys: str) -> Any:
    """A profile whose slots hold ``keys``: the first is the model's."""
    slots = (MODEL_ENV, "GITHUB_TOKEN")
    providers = ("abi-claude-code", "github")
    return replace(FAKE, secrets=tuple(zip(slots, providers, keys, strict=False)))


class Place:
    """A delivery, and one session of ``owner`` that it gives credentials to."""

    delivery: CredentialDelivery
    session: Session
    values: dict[str, str]  # each secret's value, made at run time

    def held(self) -> set[str]:
        """The variables that the session's agent has a credential in now."""
        raise NotImplementedError


class GenericCredentialDeliveryTest:
    # Whether the adapter keeps what it gave until ``revoke`` (else the agent's
    # process holds it, and it ends with the process).
    KEEPS = True
    REFUSALS: tuple[type[Exception], ...] = (PermissionError, AccessDeniedError)

    @pytest.fixture
    def place(self) -> Place:
        raise NotImplementedError

    @contextmanager
    def calling(self, place: Place) -> Iterator[None]:
        """As the runner calls it: the engine, for the session's owner."""
        context = CallContext(
            principal=service_account("engine"),
            on_behalf_of=user(place.session.owner),
            container=place.session.container,
        )
        with use_call_context(context):
            yield

    def test_the_keys_that_the_owner_may_use(self, place):
        with self.calling(place):
            for other in (OTHER_KEY, SEEN_KEY, MISSING_KEY):
                asked = profile(MODEL_KEY, other)
                usable = place.delivery.usable(place.session, asked)
                assert tuple(usable) == (MODEL_KEY,), other
            assert tuple(place.delivery.usable(place.session, profile())) == ()

    def test_a_launch_gives_each_slot(self, place):
        with self.calling(place):
            env = place.delivery.launch(place.session, profile(MODEL_KEY))
        assert set(env) <= {MODEL_ENV}
        if self.KEEPS:
            assert place.held() == {MODEL_ENV}

    def test_a_launch_with_no_secret_gives_nothing(self, place):
        with self.calling(place):
            assert place.delivery.launch(place.session, profile()) == {}

    @pytest.mark.parametrize("key", [OTHER_KEY, SEEN_KEY, MISSING_KEY])
    def test_a_key_that_is_not_the_owner_s_to_use_ends_the_launch(self, place, key):
        """With the key's name, which the runner reads to say what to do."""
        with self.calling(place), pytest.raises(SecretNotAvailableError) as refused:
            place.delivery.launch(place.session, profile(key))
        assert refused.value.key == key
        assert place.values.get(key, "no value") not in str(refused.value)

    @pytest.mark.parametrize("key", [OTHER_KEY, SEEN_KEY, MISSING_KEY])
    def test_the_same_beside_a_login(self, place, key):
        if not place.delivery.takes_logins:
            pytest.skip("this adapter gives no login")
        with self.calling(place), pytest.raises(SecretNotAvailableError) as refused:
            place.delivery.launch_login(
                place.session, profile(MODEL_KEY, key), self.login(place)
            )
        assert refused.value.key == key

    def test_what_an_earlier_start_left_goes_first(self, place):
        if not self.KEEPS:
            pytest.skip("this adapter keeps nothing between two starts")
        with self.calling(place):
            place.delivery.launch(place.session, profile(MODEL_KEY))
            place.delivery.launch(place.session, profile())
            assert place.held() == set()

    def test_the_header_of_the_session_s_key(self, place):
        with self.calling(place):
            assert place.delivery.mcp_headers(place.session, None) == {}
            headers = place.delivery.mcp_headers(place.session, "key-1")
        assert set(headers) == {MCP_KEY_HEADER}
        assert headers[MCP_KEY_HEADER].startswith("Bearer ")

    def test_a_rotation_says_whether_the_live_agent_has_the_new_key(self, place):
        with self.calling(place):
            place.delivery.mcp_headers(place.session, "key-1")
            rotated = place.delivery.rotate(place.session, "key-2")
        assert rotated is place.delivery.rotates_live

    def test_a_revoke_takes_all_and_can_be_done_again(self, place):
        with self.calling(place):
            place.delivery.launch(place.session, profile(MODEL_KEY))
            place.delivery.mcp_headers(place.session, "key-1")
            place.delivery.revoke(place.session)
            place.delivery.revoke(place.session)
        if self.KEEPS:
            assert place.held() == set()

    def test_a_login_takes_the_place_of_the_key(self, place):
        launch = self.login(place)
        with self.calling(place):
            if not place.delivery.takes_logins:
                with pytest.raises(NotImplementedError):
                    place.delivery.launch_login(
                        place.session, profile(MODEL_KEY), launch
                    )
                return
            place.delivery.launch(place.session, profile(MODEL_KEY))
            env = place.delivery.launch_login(place.session, profile(MODEL_KEY), launch)
        assert place.held() == {LOGIN_ENV}
        assert launch.token.reveal() not in repr(env)

    def test_a_login_of_someone_else_is_refused(self, place):
        if not place.delivery.takes_logins:
            pytest.skip("this adapter gives no login")
        theirs = replace(self.login(place), owner="usr_other")
        with self.calling(place), pytest.raises(self.REFUSALS):
            place.delivery.launch_login(place.session, profile(MODEL_KEY), theirs)
        assert LOGIN_ENV not in place.held()

    @staticmethod
    def login(place: Place) -> LoginLaunch:
        return LoginLaunch(
            login_id="login-1",
            kind=CLAUDE_CODE_TOKEN,
            owner=place.session.owner,
            env=LOGIN_ENV,
            provider="abi-claude-code-subscription",
            replaces=MODEL_ENV,
            token=LoginToken(fake_token()),
        )

    def test_nothing_goes_to_an_enrolled_machine(self, place):
        there = replace(place.session, machine_id="m-1")
        with self.calling(place):
            for give in (
                lambda: place.delivery.launch(there, profile(MODEL_KEY)),
                lambda: place.delivery.mcp_headers(there, "key-1"),
                lambda: place.delivery.rotate(there, "key-1"),
            ):
                with pytest.raises(SecretToMachineError):
                    give()
        if self.KEEPS:
            assert place.held() == set()

    def test_no_value_is_in_a_log_line(self, place):
        lines: list[str] = []
        sink = logger.add(lambda message: lines.append(str(message)), level=0)
        try:
            with self.calling(place):
                place.delivery.launch(place.session, profile(MODEL_KEY))
                headers = place.delivery.mcp_headers(place.session, "the-session-key")
                assert headers
                place.delivery.revoke(place.session)
        finally:
            logger.remove(sink)
        text = "".join(lines)
        assert place.values[MODEL_KEY] not in text and "the-session-key" not in text


def _values() -> dict[str, str]:
    return {
        key: f"value-of-{key}-" + "z" * 12 for key in (MODEL_KEY, OTHER_KEY, SEEN_KEY)
    }


class TestCredentialDeliveryInMemory(GenericCredentialDeliveryTest):
    @pytest.fixture
    def place(self) -> Place:
        place = Place()
        place.values = _values()
        delivery = CredentialDeliveryInMemoryAdapter(place.values)
        # It has no secret service: a key is usable unless it is told otherwise.
        delivery.unusable = {OTHER_KEY, SEEN_KEY, MISSING_KEY}
        place.delivery, place.session = delivery, a_session()
        place.held = lambda: set(delivery.held.get(place.session.id, {}))  # type: ignore[method-assign]
        return place


def _people(place: Place) -> tuple[IAMHarness, Secret, str]:
    """An IAM, its secret service, and the owner, who may use two keys."""
    iam = contract_iam()
    iam._register_catalog(NEXUS)
    h = IAMHarness(iam)
    h.register("ws-1")
    memory = MemorySecrets()
    memory.values.update(place.values)
    owner = h.user("alice")
    h.grant(
        owner.id,
        statement(
            "Allow",
            ["secret:Use"],
            [f"abi:secret:secret/{key}" for key in (MODEL_KEY, MISSING_KEY)],
        ),
        statement("Allow", ["secret:Get"], [f"abi:secret:secret/{SEEN_KEY}"]),
        statement(
            "Allow",
            ["coding_environment:*"],
            anywhere(f"coding_environment:environment/{owner.id}/*"),
        ),
    )
    return h, wire(Secret([memory]), iam), owner.id


class TestCredentialDeliveryLocal(GenericCredentialDeliveryTest):
    """For one person's development only: the agent gets the real values."""

    KEEPS = False

    @pytest.fixture
    def place(self) -> Place:
        place = Place()
        place.values = _values()
        _h, secret, owner = _people(place)
        delivery = CredentialDeliveryLocalAdapter(single_user_development=True)
        delivery.wire_services(
            SimpleNamespace(secret_available=lambda: True, secret=secret)
        )
        place.delivery, place.session = delivery, a_session(owner=owner)
        return place


class TestCredentialDeliveryOpenShell(GenericCredentialDeliveryTest):
    @pytest.fixture
    def place(self) -> Iterator[Place]:
        pytest.importorskip("openshell")
        from naas_abi_sdk.openshell.fake_gateway import fake_gateway

        from naas_abi_core.services.agent_session.adapters.secondary.OpenShellSandboxAdapters import (
            CredentialDeliveryOpenShellAdapter,
        )
        from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter_test import (
            _adapter,
        )
        from naas_abi_core.services.coding_environment.CodingEnvironmentService import (
            CodingEnvironmentService,
        )

        with fake_gateway() as (address, state):
            place = Place()
            place.values = _values()
            h, secret, owner = _people(place)
            service = wire(
                CodingEnvironmentService(_adapter(address)), h.iam, secret=secret
            )
            service.use_mcp_endpoint("https://api.example.com/api/agent-sessions/mcp")
            delivery = CredentialDeliveryOpenShellAdapter()
            delivery.wire_services(
                SimpleNamespace(
                    coding_environment_available=lambda: True,
                    coding_environment=service,
                )
            )
            place.delivery = delivery
            place.session = a_session(owner=owner, container=WORKSPACE)
            with self.calling(place):
                made = service.provision(template_id="agents", name="agent-s-1")
            place.session = replace(place.session, environment_id=made.id)
            workspace, sandbox = made.id.split(".")

            def held() -> set[str]:
                attached = state.attached.get((workspace, sandbox), ())
                return {
                    variable
                    for (where, name), provider in state.providers.items()
                    if where == workspace and name in attached
                    for variable in provider.credentials
                }

            place.held = held  # type: ignore[method-assign]
            self.sandboxes = service._adapter
            yield place

    @pytest.mark.parametrize("code", ["UNAUTHENTICATED", "PERMISSION_DENIED"])
    @pytest.mark.parametrize("beside_a_login", [False, True])
    def test_a_refusal_of_the_gateway_is_not_a_missing_secret(
        self, place, monkeypatch, code, beside_a_login
    ):
        """Its own reason comes through: a new secret would not help."""
        from naas_abi_sdk.openshell.client import OpenShellError

        from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter import (
            _port_error_of,
        )

        def refused(**_: Any) -> None:
            raise _port_error_of(OpenShellError(f"{code}: not this caller", code))

        monkeypatch.setattr(self.sandboxes, "grant_credential", refused)
        asked = profile(MODEL_KEY, MODEL_KEY)
        with (
            self.calling(place),
            pytest.raises(AccessDeniedError, match=code) as said,
        ):
            if beside_a_login:
                place.delivery.launch_login(place.session, asked, self.login(place))
            else:
                place.delivery.launch(place.session, asked)
        assert not isinstance(said.value, SecretNotGivenError)
