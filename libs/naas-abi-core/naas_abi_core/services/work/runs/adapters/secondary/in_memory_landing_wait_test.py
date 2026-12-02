import pytest

from naas_abi_core.services.work.runs.adapters.secondary.in_memory_landing_wait import (
    InMemoryLandingWait,
)

pytestmark = pytest.mark.anyio


async def test_a_wait_goes_on_until_the_landing_ends():
    wait = InMemoryLandingWait()

    assert await wait.waiting(
        41, "https://example.com/pull/41", "Waiting for checks on PR #41"
    )
    assert await wait.resume()
    wait.ended = True
    assert not await wait.waiting(41, None, "Waiting for checks on PR #41")
    assert not await wait.resume()
    assert [text for _, _, text in wait.said] == ["Waiting for checks on PR #41"] * 2
