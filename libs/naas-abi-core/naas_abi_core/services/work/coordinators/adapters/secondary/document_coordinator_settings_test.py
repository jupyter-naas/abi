import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.coordinator_settings_contract import (
    ACME,
    WEB,
    CoordinatorSettingsContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_coordinator_settings import (
    CONFIGS,
    SETTINGS,
    DocumentCoordinatorSettings,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorConfig,
    CoordinatorSettings,
    Recipe,
)

pytestmark = pytest.mark.anyio


class TestDocumentCoordinatorSettings(CoordinatorSettingsContract):
    @pytest.fixture
    def store(self, work_store):
        return DocumentCoordinatorSettings(work_store, "o1")


async def test_settings_are_one_document_of_the_organisation_and_configs_live_with_their_coordinator(
    work_store,
):
    store = DocumentCoordinatorSettings(work_store, "o1")
    await store.save_settings(CoordinatorSettings(quiet_minutes=0))
    await store.save_config(CoordinatorConfig(ACME, True, Recipe("codex")))

    settings = work_store.documents.get(SETTINGS.name, "o1").data
    config = work_store.documents.get(CONFIGS.name, "workspace:w1:ann").data
    assert (settings["_partition"], settings["_schema"], settings["organisation"]) == (
        "organisation:o1",
        1,
        "o1",
    )
    assert (config["_partition"], config["_schema"], config["organisation"]) == (
        "workspace:w1",
        1,
        "o1",
    )
    assert (await store.settings()).version == 1


async def test_another_adapter_reads_them_and_another_organisation_does_not(
    work_store,
):
    await DocumentCoordinatorSettings(work_store, "o1").save_settings(
        CoordinatorSettings(quiet_minutes=0)
    )
    await DocumentCoordinatorSettings(work_store, "o1").save_config(
        CoordinatorConfig(WEB, True)
    )

    again = DocumentCoordinatorSettings(work_store, "o1")
    assert (await again.settings()).quiet_minutes == 0
    assert (await again.config(WEB)).enabled is True
    other = DocumentCoordinatorSettings(work_store, "o2")
    assert await other.settings() == CoordinatorSettings()
    assert (await other.config(WEB), await other.configs()) == (
        CoordinatorConfig(WEB),
        [],
    )
