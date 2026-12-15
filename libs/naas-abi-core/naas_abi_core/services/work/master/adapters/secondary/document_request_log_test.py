import pytest

from naas_abi_core.services.work.master.adapters.contracts.request_log_contract import (
    T0,
    RequestLogContract,
    asked,
)
from naas_abi_core.services.work.master.adapters.secondary.document_request_log import (
    OUTPUTS,
    REQUESTS,
    DocumentRequestLog,
)
from naas_abi_core.services.work.master.domain.models import (
    Outcome,
    RequestState,
    person_key,
)

pytestmark = pytest.mark.anyio


class TestDocumentRequestLog(RequestLogContract):
    @pytest.fixture
    def requests(self, work_store):
        return DocumentRequestLog(work_store, "o1")


async def test_an_output_is_a_document_of_its_own_in_the_organisation_s_partition(
    work_store,
):
    requests = DocumentRequestLog(work_store, "o1")
    request = await requests.add(asked())
    decided = await requests.save(request.decided(RequestState.APPROVED, None, T0))

    await requests.save(decided.finished(Outcome(output="moved", status=200), T0))

    kept = work_store.documents.get(REQUESTS.name, f"o1:{request.id}").data
    assert ("output" in kept["outcome"], kept["has_output"], kept["_partition"]) == (
        False,
        True,
        "organisation:o1",
    )
    assert (
        work_store.documents.get(OUTPUTS.name, f"o1:{request.id}").data["output"]
        == "moved"
    )


async def test_each_organisation_counts_and_reads_its_own_requests(work_store):
    o1, o2 = DocumentRequestLog(work_store, "o1"), DocumentRequestLog(work_store, "o2")
    first = await o1.add(asked(why="o1's"))

    other = await o2.add(asked(why="o2's"))

    assert (first.id, other.id) == (1, 1)
    assert [r.why for r in await o2.latest(10)] == ["o2's"]
    assert [r.why for r in await o2.pending()] == ["o2's"]
    assert (await o2.get(1)).why == "o2's"


async def test_a_request_saved_before_shape_3_is_read_as_its_person_s(work_store):
    """A request stored with no `person` (shape 2), never saved since, is still in its person's latest, in order."""
    requests = DocumentRequestLog(work_store, "o1")
    old = await requests.add(asked(why="old"))
    stored = work_store.documents.get(REQUESTS.name, f"o1:{old.id}")
    work_store.documents.put(
        REQUESTS.name,
        f"o1:{old.id}",
        {**{k: v for k, v in stored.data.items() if k != "person"}, "_schema": 2},
    )
    new = await requests.add(asked(why="new"))
    await requests.add(asked(why="bob's", master=person_key("o1", "bob")))

    assert [r.why for r in await requests.latest_of("ann", 10)] == ["new", "old"]
    assert [r.why for r in await requests.latest_of("ann", 1)] == ["new"]
    assert await requests.latest_of("bob", 10) == [await requests.get(new.id + 1)]
    assert (await requests.get(old.id)).master == person_key("o1", "ann")


async def test_a_request_saved_before_shape_2_is_held_by_no_process(work_store):
    requests = DocumentRequestLog(work_store, "o1")
    request = await requests.add(asked())
    stored = work_store.documents.get(REQUESTS.name, f"o1:{request.id}")
    kept = {k: v for k, v in stored.data.items() if k != "running_until"}
    work_store.documents.put(
        REQUESTS.name,
        f"o1:{request.id}",
        {**kept, "state": RequestState.APPROVED.value, "_schema": 1},
    )

    read = await requests.get(request.id)

    assert (read.running_until, read.abandoned(T0)) == (None, True)
