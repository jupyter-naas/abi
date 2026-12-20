"""Generic tests every OpenItems adapter must pass. Provide an `items` fixture with nothing open."""

from naas_abi_core.services.work.coordinators.domain.models import (
    LogTally,
    project_key,
    workspace_key,
)


class OpenItemsContract:
    async def test_a_coordinator_with_nothing_to_do_has_no_open_item(self, items):
        assert await items.count(project_key(3, "ann")) == 0
        assert await items.count(workspace_key("w1", "ann")) == 0

    async def test_every_coordinator_is_counted_at_once(self, items):
        keys = [project_key(3, "ann"), workspace_key("w1", "ann")]

        assert await items.count_all(keys) == {
            key: await items.count(key) for key in keys
        }
        assert await items.count_all([]) == {}

    async def test_tallies_given_are_used_for_every_coordinator(self, items):
        keys = [project_key(3, "ann")]

        assert set(await items.count_all(keys, tallies={keys[0]: LogTally()})) == set(
            keys
        )

    async def test_a_thread_with_nothing_to_do_has_no_open_item(self, items):
        assert await items.count_thread(project_key(3, "ann"), 7) == 0
