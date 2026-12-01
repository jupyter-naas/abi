import pytest

from naas_abi_core.services.work.projects.adapters.contracts.forge_detector_contract import (
    PROJECT,
    ForgeDetectorContract,
)
from naas_abi_core.services.work.projects.adapters.secondary.in_memory_forge_detector import (
    InMemoryForgeDetector,
)
from naas_abi_core.services.work.projects.domain.models import (
    ForgeDetected,
    ProjectForge,
)

pytestmark = pytest.mark.anyio


class TestInMemoryForgeDetector(ForgeDetectorContract):
    @pytest.fixture
    def detector(self):
        known = {
            "git@github.com:acme/web.git": ProjectForge(
                "github", "github.com", "acme", "web"
            ),
            "https://gitlab.com/acme/platform/web.git": ProjectForge(
                "gitlab", "gitlab.com", "acme/platform", "web"
            ),
        }

        async def make(remote, answers=True):
            if remote in known and answers:
                return InMemoryForgeDetector({PROJECT.id: ForgeDetected(known[remote])})
            return InMemoryForgeDetector(unanswering=() if answers else (PROJECT.id,))

        return make


async def test_it_remembers_what_it_was_asked():
    detector = InMemoryForgeDetector()

    await detector.detect(PROJECT)

    assert detector.asked == [PROJECT.id]
