import pytest

from naas_abi_core.services.work.board.adapters.contracts.task_note_repository_contract import (
    TaskNoteRepositoryContract,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_note_repository import (
    InMemoryTaskNoteRepository,
)

pytestmark = pytest.mark.anyio


class TestInMemoryTaskNoteRepository(TaskNoteRepositoryContract):
    @pytest.fixture
    def repository(self):
        return InMemoryTaskNoteRepository()
