import pytest

from naas_abi_core.services.work.board.adapters.contracts.board_settings_contract import (
    BoardSettingsContract,
)
from naas_abi_core.services.work.board.adapters.secondary.document_board_settings import (
    SETTINGS,
    DocumentBoardSettings,
)
from naas_abi_core.services.work.board.domain.models import WorkflowSettings

pytestmark = pytest.mark.anyio


class TestDocumentBoardSettings(BoardSettingsContract):
    @pytest.fixture
    def settings(self, work_store):
        return DocumentBoardSettings(work_store, "acme")


async def test_each_workspace_has_its_own_settings_over_the_platform_s(work_store):
    acme, demo = (
        DocumentBoardSettings(work_store, "acme"),
        DocumentBoardSettings(work_store, "demo"),
    )
    await acme.save_defaults(WorkflowSettings(usage_threshold=70))
    await acme.save(WorkflowSettings(archive_after_days=30))

    assert (await acme.load(), await demo.load()) == (
        WorkflowSettings(archive_after_days=30),
        WorkflowSettings(usage_threshold=70),
    )
    stored = {
        s.id: work_store.documents.get(SETTINGS.name, s.id).data["_partition"]
        for s in await work_store.all(SETTINGS)
    }
    assert stored == {"acme": "workspace:acme", "platform": "platform"}
