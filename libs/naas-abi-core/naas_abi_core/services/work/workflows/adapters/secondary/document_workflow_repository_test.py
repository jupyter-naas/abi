import pytest

from naas_abi_core.services.document.DocumentPort import DocumentStorageError
from naas_abi_core.services.document.DocumentPort import Put as PortPut
from naas_abi_core.services.work.store.documents import WorkStore
from naas_abi_core.services.work.workflows.adapters.contracts.workflow_repository_contract import (
    STANDARD,
    SUBTASKS,
    WorkflowRepositoryContract,
)
from naas_abi_core.services.work.workflows.adapters.secondary.document_workflow_repository import (
    WORKFLOWS,
    WORKSPACE_WORKFLOWS,
    DocumentWorkflowRepository,
)
from naas_abi_core.services.work.workflows.domain.models import Workflow

pytestmark = pytest.mark.anyio


class TestDocumentWorkflowRepository(WorkflowRepositoryContract):
    @pytest.fixture
    def repository(self, work_store):
        return DocumentWorkflowRepository(work_store, "w1")

    @pytest.fixture
    def repository_of(self, work_store):
        return lambda workspace: DocumentWorkflowRepository(work_store, workspace)


class StopsAfter:
    """The document service of a process that stops after `puts` puts. A batch is all or none: the process stops
    before it when no put is left; else it commits, and the process stops before its reply when it took the last
    puts."""

    def __init__(self, documents, puts: int) -> None:
        self._documents, self._left = documents, puts

    def __getattr__(self, name):
        return getattr(self._documents, name)

    def put(self, *args, **kwargs):
        if self._left == 0:
            raise ConnectionError("stopped")
        self._left -= 1
        return self._documents.put(*args, **kwargs)

    def batch(self, partition, operations, **kwargs):
        if self._left == 0:
            raise ConnectionError("stopped")
        documents = self._documents.batch(partition, operations, **kwargs)
        if self._left < len(operations):
            self._left = 0
            raise ConnectionError("stopped before the reply")
        self._left -= len(operations)
        return documents


# The counter, then one batch: Standard, its subtasks and the marker.
@pytest.mark.parametrize("puts", [0, 1], ids=["before the counter", "before the batch"])
async def test_a_seed_that_stopped_before_its_marker_is_written_again_the_same(
    work_store, puts
):
    stopping = DocumentWorkflowRepository(
        WorkStore(StopsAfter(work_store.documents, puts)), "w1"
    )
    with pytest.raises(ConnectionError):
        await stopping.seed([STANDARD, SUBTASKS])

    repository = DocumentWorkflowRepository(work_store, "w1")
    assert await repository.seeded() is False
    assert await work_store.all(WORKFLOWS) == []
    assert await repository.seed([STANDARD, SUBTASKS]) is True

    assert await repository.workflows() == [STANDARD, SUBTASKS]
    assert (await repository.add(Workflow(0, "Lean", STANDARD.columns[-1:]))).id == 3


async def test_a_seed_whose_reply_was_lost_is_done(work_store):
    stopping = DocumentWorkflowRepository(
        WorkStore(StopsAfter(work_store.documents, 2)), "w1"
    )
    with pytest.raises(ConnectionError):
        await stopping.seed([STANDARD, SUBTASKS])

    repository = DocumentWorkflowRepository(work_store, "w1")
    assert await repository.seeded() is True
    assert await repository.seed([STANDARD, SUBTASKS]) is False
    assert await repository.workflows() == [STANDARD, SUBTASKS]


async def test_taking_the_default_over_is_one_write_of_the_workspace_document(
    work_store,
):
    repository = DocumentWorkflowRepository(work_store, "w1")
    await repository.seed([STANDARD, SUBTASKS])
    before = {doc.id: doc.version for doc in await work_store.all(WORKFLOWS)}
    settings = (await work_store.get(WORKSPACE_WORKFLOWS, "w1")).version

    standard, subtasks = await repository.workflows()
    await repository.save(
        [
            subtasks.__class__(**{**subtasks.__dict__, "default": True}),
            standard.__class__(**{**standard.__dict__, "default": False}),
        ]
    )

    assert {doc.id: doc.version for doc in await work_store.all(WORKFLOWS)} == before
    assert (await work_store.get(WORKSPACE_WORKFLOWS, "w1")).version == settings + 1
    assert [w.default for w in await repository.workflows()] == [False, True]


class Interrupts:
    """A document service where `on_put(collection, document_id)` runs before each put, and before a batch for each
    of its puts."""

    def __init__(self, documents, on_put) -> None:
        self._documents, self._on_put = documents, on_put

    def __getattr__(self, name):
        return getattr(self._documents, name)

    def put(self, collection, document_id, *args, **kwargs):
        self._on_put(collection, document_id)
        return self._documents.put(collection, document_id, *args, **kwargs)

    def batch(self, partition, operations, **kwargs):
        for operation in operations:
            if isinstance(operation, PortPut):
                self._on_put(operation.collection, operation.id)
        return self._documents.batch(partition, operations, **kwargs)


async def test_an_add_as_the_default_reads_the_workspace_document_again_when_another_writer_changed_it(
    work_store,
):
    documents = work_store.documents
    changed = []

    def another_writer(collection, document_id):
        if collection == WORKSPACE_WORKFLOWS.name and not changed:
            changed.append(True)
            documents.put(
                collection,
                document_id,
                {
                    "default": None,
                    "seeded": False,
                    "workspace": "w1",
                    "_partition": "workspace:w1",
                    "_schema": 1,
                },
            )

    repository = DocumentWorkflowRepository(
        WorkStore(Interrupts(documents, another_writer)), "w1"
    )

    lean = await repository.add(
        Workflow(0, "Lean", STANDARD.columns[-1:], default=True)
    )

    assert changed == [True]
    assert [(w.id, w.default) for w in await repository.workflows()] == [
        (lean.id, True)
    ]


async def test_an_add_whose_default_cannot_be_written_leaves_no_workflow_and_a_repeat_works(
    work_store,
):
    def down(collection, document_id):
        if collection == WORKSPACE_WORKFLOWS.name:
            raise DocumentStorageError("the database went away")

    failing = DocumentWorkflowRepository(
        WorkStore(Interrupts(work_store.documents, down)), "w1"
    )
    lean = Workflow(0, "Lean", STANDARD.columns[-1:], default=True)

    with pytest.raises(DocumentStorageError):
        await failing.add(lean)

    repository = DocumentWorkflowRepository(work_store, "w1")
    assert await repository.workflows() == []
    added = await repository.add(lean)
    assert [(w.id, w.name, w.default) for w in await repository.workflows()] == [
        (added.id, "Lean", True)
    ]
