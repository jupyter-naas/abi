"""Generic tests every MasterCoordinators adapter must pass. Provide a `coordinators` fixture: the person ann's
organisation coordinator (on), her coordinator of the workspace acme (on), and of its projects web (on) and api (off),
with nothing said yet. Another person (bob) has none of them."""

import pytest

from naas_abi_core.services.work.master.domain.models import (
    InvalidRequest,
    MasterError,
    MasterSession,
    person_key,
)

ANN = MasterSession(person_key("o1", "ann"), 4, "claude", live=True)
BOB = MasterSession(person_key("o1", "bob"), 4, "claude", live=True)


class MasterCoordinatorsContract:
    async def test_the_overview_has_every_coordinator(self, coordinators):
        listed = {c["name"]: c for c in await coordinators.overview("ann")}

        assert set(listed) == {"organisation", "workspace:acme", "acme/web", "acme/api"}
        assert listed["organisation"]["label"] == "Organisation coordinator"
        assert (listed["acme/web"]["enabled"], listed["acme/api"]["enabled"]) == (
            True,
            False,
        )
        assert listed["acme/web"]["counts"] == {
            "unread": 0, "escalations": 0, "open_items": 0, "proposals": 0, "requests": 0, "thread_unread": 0,
        }  # fmt: skip
        assert listed["acme/web"]["label"] == "Coordinator · acme/web"
        assert all(
            c["master"] is None for c in listed.values()
        )  # no coordinator's Master runs

    async def test_an_instruction_lands_in_its_chat_as_the_master_s(self, coordinators):
        sent = await coordinators.send("web", "Hold task 44 until api lands.", ANN)

        assert sent["coordinator"] == "Coordinator · acme/web"
        entry = sent["entry"]
        assert (entry["kind"], entry["author"], entry["text"]) == (
            "message",
            "the Master",
            "Hold task 44 until api lands.",
        )
        chat = await coordinators.log("acme/web", None, 50, "ann")
        assert chat["coordinator"] == "Coordinator · acme/web"
        assert [e["id"] for e in chat["entries"]] == [entry["id"]] and chat[
            "more"
        ] is False

    async def test_the_organisation_coordinator_is_found_as_organisation(
        self, coordinators
    ):
        sent = await coordinators.send(
            "organisation", "Tell acme to hold task 57.", ANN
        )

        assert (
            sent["coordinator"] == "Organisation coordinator"
            and sent["entry"]["author"] == "the Master"
        )
        chat = await coordinators.log("organisation", None, 50, "ann")
        assert (chat["coordinator"], [e["id"] for e in chat["entries"]]) == (
            "Organisation coordinator",
            [sent["entry"]["id"]],
        )

    async def test_an_instruction_to_a_coordinator_that_is_off_is_refused(
        self, coordinators
    ):
        with pytest.raises(MasterError, match="off"):
            await coordinators.send("api", "Hello", ANN)

        assert (await coordinators.log("api", None, 50, "ann"))["entries"] == []

    async def test_an_unknown_coordinator_or_an_empty_instruction_is_invalid(
        self, coordinators
    ):
        with pytest.raises(InvalidRequest):
            await coordinators.send("nowhere", "Hello", ANN)
        with pytest.raises(InvalidRequest):
            await coordinators.log("nowhere", None, 50, "ann")
        with pytest.raises(InvalidRequest):
            await coordinators.send("web", "  ", ANN)

    async def test_another_person_s_master_neither_sees_nor_writes_to_them(
        self, coordinators
    ):
        """bob's chain is his own: none of ann's is on for him, and none of what ann's Master said is his to read."""
        await coordinators.send("web", "Hold task 44.", ANN)

        assert not any(c["enabled"] for c in await coordinators.overview("bob"))
        with pytest.raises((InvalidRequest, MasterError)):
            await coordinators.send("web", "Hello", BOB)
        try:
            theirs = (await coordinators.log("acme/web", None, 50, "bob"))["entries"]
        except InvalidRequest:
            theirs = []
        assert theirs == []
        assert (
            len((await coordinators.log("acme/web", None, 50, "ann"))["entries"]) == 1
        )
