"""A sign-in never blocks the API's event loop (#1785).

The engine's identity and IAM services are blocking: the code exchange (a round
trip to the identity provider), the session refresh, IAM's suspension check and
the link of a user. Run on the event loop, one sign-in would freeze every other
request for as long as the provider takes. Each call must run in a worker
thread while the loop keeps answering.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

from naas_abi.apps.nexus.apps.api.app.services.oidc.adapters.secondary.engine import (
    EngineIAMPrincipals,
    EngineIdentityGateway,
)

SLOW = 0.4  # what a provider or a busy store takes


class SlowIdentity:
    default_provider = "builtin"

    def list_providers(self):
        time.sleep(SLOW)
        return []

    def authorization_url(self, provider, **_):
        time.sleep(SLOW)
        return "https://idp.example.org/authorize"

    def exchange_code(self, provider, **_):
        time.sleep(SLOW)
        return "signed-in"

    def refresh(self, provider, **_):
        time.sleep(SLOW)
        return "refreshed"


class SlowIam:
    def get_principal(self, principal_id):
        time.sleep(SLOW)
        return SimpleNamespace(status="active")

    def resolve_user(self, user_id):
        time.sleep(SLOW)
        return SimpleNamespace(id="usr-1", status="active")

    def link_user(self, principal_id, *args, **kwargs):
        time.sleep(SLOW)
        return SimpleNamespace(id=principal_id)


async def _longest_stall(work) -> tuple[float, object]:
    """Run ``work`` and a 10 ms ticker beside it: the longest the ticker waited."""
    done = asyncio.Event()
    longest = 0.0

    async def ticker() -> None:
        nonlocal longest
        while not done.is_set():
            started = time.perf_counter()
            await asyncio.sleep(0.01)
            longest = max(longest, time.perf_counter() - started)

    tick = asyncio.create_task(ticker())
    try:
        result = await work
    finally:
        done.set()
        await tick
    return longest, result


def test_the_code_exchange_and_refresh_run_off_the_event_loop() -> None:
    identity = EngineIdentityGateway(lambda: SlowIdentity())

    async def scenario():
        return await asyncio.gather(
            _longest_stall(
                identity.authorization_url(
                    "builtin",
                    redirect_uri="https://nexus.example.org/cb",
                    state="s",
                    nonce="n",
                    code_challenge="c",
                    login_hint=None,
                )
            ),
            _longest_stall(
                identity.exchange_code(
                    "builtin",
                    code="c",
                    code_verifier="v",
                    redirect_uri="https://nexus.example.org/cb",
                    nonce="n",
                )
            ),
            _longest_stall(identity.refresh("builtin", refresh_token="r", principal_id="usr-1")),
        )

    results = asyncio.run(scenario())
    assert [r for _, r in results] == [
        "https://idp.example.org/authorize",
        "signed-in",
        "refreshed",
    ]
    assert max(stall for stall, _ in results) < SLOW / 2


def test_iam_checks_of_a_sign_in_run_off_the_event_loop() -> None:
    principals = EngineIAMPrincipals(lambda: SlowIam())

    async def scenario():
        active = await _longest_stall(principals.is_active("usr-1"))
        linked = await _longest_stall(
            principals.link(
                "usr-1",
                provider="builtin",
                issuer="https://idp.example.org",
                subject="sub-1",
                email="ada@example.org",
                display_name="Ada",
            )
        )
        return active, linked

    (stall_active, active), (stall_link, linked) = asyncio.run(scenario())
    assert active is True and linked == "usr-1"
    assert max(stall_active, stall_link) < SLOW / 2
