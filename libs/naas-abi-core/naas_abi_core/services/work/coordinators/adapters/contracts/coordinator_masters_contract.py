"""Generic tests every CoordinatorMasters adapter must pass. Provide `masters`, `make_live` (an async function of a
coordinator's key: its Master started, it reports live), `typed` (a function of a key: what was typed into its Master,
in order) and `refusing` (an adapter whose every start is refused, as with no Master project chosen)."""

import pytest

from naas_abi_core.services.work.coordinators.domain.models import (
    NotDelivered,
    Place,
    ScopeProject,
    ScopeWorkspace,
    StartRefused,
    organisation_key,
    project_key,
    workspace_key,
)

WEB = Place(
    project_key(3, "ann"), "w1", "acme", "web", (ScopeProject(3, "web", "acme", "w1"),)
)
ACME = Place(workspace_key("w1", "ann"), "w1", "acme", None, WEB.projects)
ORG = Place(
    organisation_key("o1", "ann"),
    None,
    "",
    None,
    WEB.projects,
    workspaces=(ScopeWorkspace("w1", "acme"),),
    organisation_id="o1",
)
WHY = "The database says task 44 landed twice: « look at landings » 🚀"


class CoordinatorMastersContract:
    async def test_no_coordinator_has_one_at_first(self, masters):
        assert await masters.master(WEB.key) is None
        with pytest.raises(NotDelivered):
            await masters.tell(WEB.key, "Hello")

    async def test_a_start_is_a_fresh_master_for_its_request(self, masters):
        started = await masters.start(WEB, 12, WHY)

        assert (started.request_id, started.running, started.live) == (12, True, False)
        assert (started.ended, started.outcome) == (None, None)
        assert await masters.master(WEB.key) == started

    async def test_one_at_a_time_per_coordinator(self, masters, make_live):
        await masters.start(WEB, 12, WHY)
        with pytest.raises(StartRefused, match="has a Master already"):
            await masters.start(WEB, 13, WHY)
        await make_live(WEB.key)
        with pytest.raises(StartRefused, match="has a Master already"):
            await masters.start(WEB, 13, WHY)

        assert (await masters.master(WEB.key)).request_id == 12

    async def test_every_coordinator_kind_has_its_own(self, masters, make_live):
        for request_id, place in enumerate((WEB, ACME, ORG), start=1):
            await masters.start(place, request_id, WHY)
            await make_live(place.key)

        views = [await masters.master(p.key) for p in (WEB, ACME, ORG)]
        assert [(v.request_id, v.live) for v in views] == [
            (1, True),
            (2, True),
            (3, True),
        ]

    async def test_text_is_typed_into_its_live_master_only(
        self, masters, make_live, typed
    ):
        await masters.start(WEB, 12, WHY)
        with pytest.raises(NotDelivered):
            await masters.tell(WEB.key, "Too early.")
        await make_live(WEB.key)

        text = "From the acme/web coordinator:\n\nLook at task 44."
        assert await masters.tell(WEB.key, text) is True

        live = await masters.master(WEB.key)
        assert (live.live, live.starting, live.session_id is not None) == (
            True,
            False,
            True,
        )
        assert typed(WEB.key) == [text]
        with pytest.raises(NotDelivered):
            await masters.tell(ACME.key, "Not this one's.")

    async def test_a_start_refused_starts_nothing_and_says_why(self, refusing):
        with pytest.raises(StartRefused) as refused:
            await refusing.start(WEB, 12, WHY)

        assert str(refused.value)
        assert await refusing.master(WEB.key) is None
