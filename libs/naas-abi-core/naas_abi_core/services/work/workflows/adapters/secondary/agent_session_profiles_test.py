import pytest

from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    OfferCheckStaticAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import Profile
from naas_abi_core.services.agent_session.ProfileService import ProfileCatalog
from naas_abi_core.services.agent_session.tests.support import (
    FAKE_MODEL,
    build,
    program_of,
    spec_of,
)
from naas_abi_core.services.work.workflows.adapters.contracts.agent_profiles_contract import (
    NOT_OFFERED,
    USABLE,
    AgentProfilesContract,
)
from naas_abi_core.services.work.workflows.adapters.secondary.agent_session_profiles import (
    AgentSessionProfiles,
)
from naas_abi_core.services.work.workflows.domain.models import ProfilesUnavailable
from naas_abi_core.services.work.WorkPorts import WorkNotFound

pytestmark = pytest.mark.anyio

OTHER_MODEL = "other-model"


def _service(tmp_path):
    usable = Profile(id=USABLE, command="fake-acp-agent", name="Usable")
    other = Profile(id=NOT_OFFERED, command="fake-acp-agent", name="Not offered")
    catalog = ProfileCatalog(
        programs=[
            program_of(usable),
            program_of(other, models={OTHER_MODEL: "other-own-model"}),
        ],
        builtins=[
            (USABLE, spec_of(usable)),
            (NOT_OFFERED, spec_of(other, model=OTHER_MODEL)),
        ],
    )
    return build(
        tmp_path, profiles=catalog, offers=OfferCheckStaticAdapter(models=[FAKE_MODEL])
    )


class TestAgentSessionProfiles(AgentProfilesContract):
    @pytest.fixture
    def profiles(self, tmp_path):
        return AgentSessionProfiles(_service(tmp_path), "ws-1", lambda w: f"c/{w}")


async def test_each_read_is_made_in_the_workspace_s_container(tmp_path):
    seen: list[str] = []

    def container_of(workspace: str) -> str:
        seen.append(workspace)
        return f"c/{workspace}"

    profiles = AgentSessionProfiles(_service(tmp_path), "ws-1", container_of)
    choice = await profiles.profile(USABLE)

    assert seen == ["ws-1"]
    assert choice is not None and choice.model == FAKE_MODEL
    assert choice.program == USABLE and choice.name == "Usable"


class Failing:
    def __init__(self, error: BaseException) -> None:
        self.error = error

    def get_profile(self, *args, **kwargs):
        raise self.error

    def list_profiles(self, *args, **kwargs):
        raise self.error


async def test_a_read_that_fails_is_unavailable_never_a_profile_that_is_not_there():
    profiles = AgentSessionProfiles(
        Failing(ConnectionError("down")), "ws-1", lambda w: w
    )

    with pytest.raises(ProfilesUnavailable):
        await profiles.profile(USABLE)
    with pytest.raises(ProfilesUnavailable):
        await profiles.profiles()


async def test_a_workspace_that_iam_does_not_know_stays_the_work_service_s_refusal():
    def unknown(workspace: str) -> str:
        raise WorkNotFound(f"No workspace {workspace}")

    profiles = AgentSessionProfiles(Failing(AssertionError()), "ws-9", unknown)

    with pytest.raises(WorkNotFound):
        await profiles.profile(USABLE)
