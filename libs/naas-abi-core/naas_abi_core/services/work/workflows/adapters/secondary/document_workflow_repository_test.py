import pytest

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
    """The document service of a process that stops after `puts` puts."""

    def __init__(self, documents, puts: int) -> None:
        self._documents, self._left = documents, puts

    def __getattr__(self, name):
        return getattr(self._documents, name)

    def put(self, *args, **kwargs):
        if self._left == 0:
            raise ConnectionError("stopped")
        self._left -= 1
        return self._documents.put(*args, **kwargs)


@pytest.mark.parametrize("puts", [1, 2, 3])
async def test_a_seed_that_stopped_before_its_marker_is_written_again_the_same(
    work_store, puts
):
    stopping = DocumentWorkflowRepository(
        WorkStore(StopsAfter(work_store.documents, puts)), "w1"
    )
    with pytest.raises(ConnectionError):
        await stopping.seed(
            [STANDARD, SUBTASKS]
        )  # the counter, then Standard, then its subtasks, then the marker

    repository = DocumentWorkflowRepository(work_store, "w1")
    assert await repository.seeded() is False
    assert await repository.seed([STANDARD, SUBTASKS]) is True

    assert await repository.workflows() == [STANDARD, SUBTASKS]
    assert (await repository.add(Workflow(0, "Lean", STANDARD.columns[-1:]))).id == 3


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
