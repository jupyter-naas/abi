"""The workspaces' offers as the core ``agent_session`` service reads them: the
feature and the models of the offer, read on Nexus's loop from another thread;
nothing outside a workspace; an offer that cannot be read raises."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions import offer_check
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.offer_check import (
    FEATURE,
    WorkspaceOfferCheck,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import Offer

WS = workspace_container("org-1", "ws-1")


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    """Nexus's loop, in a thread of its own: the check waits on it."""
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    thread.join(5)
    loop.close()


@pytest.fixture
def offers(monkeypatch) -> dict[str, Any]:
    """The offer of each container, as ``Authz.offer_of`` gives it."""
    held: dict[str, Any] = {}

    async def offer_of(container: str) -> Any:
        value = held.get(container)
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(authz.AUTHZ, "offer_of", offer_of)
    monkeypatch.setattr(authz, "feature_exists", lambda key: key == FEATURE)
    return held


def test_the_feature_and_the_models_come_from_the_offer(loop, offers):
    check = WorkspaceOfferCheck(loop)
    offers[WS] = Offer(
        features=frozenset({FEATURE}), models=frozenset({"m-1"}), default_model="m-1"
    )
    assert check.feature_offered(WS) is True
    assert check.model_offered(WS, "m-1") is True
    assert check.model_offered(WS, "m-2") is False
    assert check.default_model(WS) == "m-1"
    offers[WS] = Offer(features=frozenset({"chat"}), models=frozenset({"*"}))
    assert check.feature_offered(WS) is False
    assert check.model_offered(WS, "m-2") is True  # every model


def test_a_workspace_with_no_allow_list_yet_narrows_nothing(loop, offers):
    check = WorkspaceOfferCheck(loop)
    assert check.feature_offered(WS) is True
    assert check.model_offered(WS, "m-2") is True


def test_nothing_is_offered_outside_a_workspace_or_when_the_deployment_has_no_feature(
    loop, offers, monkeypatch
):
    check = WorkspaceOfferCheck(loop)
    for container in (None, "", "abi:", "abi:nexus:organization/org-1"):
        assert check.feature_offered(container) is False
        assert check.model_offered(container, "m-1") is False
    monkeypatch.setattr(authz, "feature_exists", lambda key: False)
    assert check.feature_offered(WS) is False


def test_an_offer_that_cannot_be_read_raises(loop, offers):
    check = WorkspaceOfferCheck(loop)
    offers[WS] = RuntimeError("IAM is away")
    with pytest.raises(RuntimeError):
        check.model_offered(WS, "m-1")


def test_on_the_loops_own_thread_only_a_cached_offer_is_read(loop, offers):
    check = WorkspaceOfferCheck(loop)

    async def on_the_loop() -> Any:
        try:
            return check.model_offered(WS, "m-1")
        except offer_check.OfferNotReadError as exc:
            return exc

    found = asyncio.run_coroutine_threadsafe(on_the_loop(), loop).result(5)
    assert isinstance(found, offer_check.OfferNotReadError)


def test_on_the_loops_own_thread_an_expired_offer_is_not_read(loop, offers, monkeypatch):
    check = WorkspaceOfferCheck(loop)
    allows = Offer(features=frozenset({FEATURE}), models=frozenset({"m-1"}))
    cache: dict[str, Any] = {WS: (allows, time.monotonic() + 60)}
    monkeypatch.setattr(authz.AUTHZ, "_offers", cache)

    async def on_the_loop() -> Any:
        try:
            return check.model_offered(WS, "m-1")
        except offer_check.OfferNotReadError as exc:
            return exc

    assert asyncio.run_coroutine_threadsafe(on_the_loop(), loop).result(5) is True
    cache[WS] = (allows, time.monotonic() - 1)  # expired: it may have changed since
    found = asyncio.run_coroutine_threadsafe(on_the_loop(), loop).result(5)
    assert isinstance(found, offer_check.OfferNotReadError)


def test_install_registers_the_check_with_an_in_process_service(loop):
    class Service:
        offers = None

        def register_offer_check(self, offers: Any) -> None:
            self.offers = offers

    service = Service()
    offer_check.install(service, loop)
    assert isinstance(service.offers, WorkspaceOfferCheck)


def test_a_nexus_that_is_a_nats_client_refuses_to_start_with_the_check_on(loop):
    # Its service is a NATS client: the serving engine is another process,
    # which cannot read the offers.
    with pytest.raises(RuntimeError, match="serving engine"):
        offer_check.install(object(), loop)
    offer_check.install(object(), loop, offer_check=False)  # development: nothing to do


PROJECT = f"{WS}/work:project/7"


def test_a_work_project_s_session_uses_the_offer_of_its_workspace(loop, offers):
    """A work run's session starts in its project's container, inside the workspace:
    the workspace's offer applies, read with the workspace's container."""
    assert offer_check.workspace_container_of(PROJECT) == WS
    assert offer_check.workspace_container_of(WS) == WS
    check = WorkspaceOfferCheck(loop)
    offers[WS] = Offer(
        features=frozenset({FEATURE}), models=frozenset({"m-1"}), default_model="m-1"
    )
    assert check.feature_offered(PROJECT) is True
    assert check.model_offered(PROJECT, "m-1") is True
    assert check.model_offered(PROJECT, "m-2") is False
    assert check.default_model(PROJECT) == "m-1"
    offers[WS] = Offer(features=frozenset({"chat"}), models=frozenset({"*"}))
    assert check.feature_offered(PROJECT) is False


def test_no_other_container_in_a_workspace_takes_its_offer(loop, offers):
    check = WorkspaceOfferCheck(loop)
    for container in (
        f"{WS}/*",  # a scope, not a container
        f"{PROJECT}/*",
        f"{WS}/nexus:folder/f-1",  # a type that is no work project
        f"{WS}/work:project/7/work:project/8/other:thing/9",
        "abi:work:project/7",  # a project in no workspace
        "abi:nexus:organization/org-1",
    ):
        assert offer_check.workspace_container_of(container) is None, container
        assert check.feature_offered(container) is False
        assert check.model_offered(container, "m-1") is False
        assert check.caller_may_use(container) is False
