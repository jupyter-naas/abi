import pytest

from naas_abi_core.services.work.master.adapters.contracts.master_settings_contract import (
    MasterSettingsContract,
)
from naas_abi_core.services.work.master.adapters.secondary.document_master_settings import (
    SETTINGS,
    DocumentMasterSettings,
)
from naas_abi_core.services.work.master.domain.models import MasterSettings

pytestmark = pytest.mark.anyio


class TestDocumentMasterSettings(MasterSettingsContract):
    @pytest.fixture
    def settings(self, work_store):
        return DocumentMasterSettings(work_store, "o1")


async def test_each_organisation_has_its_own_settings(work_store):
    o1, o2 = (
        DocumentMasterSettings(work_store, "o1"),
        DocumentMasterSettings(work_store, "o2"),
    )

    await o1.save(MasterSettings(4, "codex", "gpt-5.5", "high"))

    assert (await o1.get(), await o2.get()) == (
        MasterSettings(4, "codex", "gpt-5.5", "high"),
        MasterSettings(),
    )
    assert (
        work_store.documents.get(SETTINGS.name, "o1").data["_partition"]
        == "organisation:o1"
    )
