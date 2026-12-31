"""A task lands from end to end on live forges: the scenarios of `tests/landing_world.py` (the work host with IAM, the
`agent_session` service with the fake ACP agent, and `source_control`, wired as the engine wires them), with the
repository of the project on a live scratch repository:

- Forgejo, as the default forge (`<owner>/<name>`);
- GitHub, as the named forge `github` beside an in-memory default forge (`github:<owner>/<name>`), as a GitHub App;
- gitlab.com, as the named forge `gitlab` beside an in-memory default forge (`gitlab:<group>/<name>`), with a token
  (`repo_tokens: false`).

Each runs only when its variables are set, and is skipped otherwise. They are the variables of the adapters' own live
tests (`source_control/adapters/secondary/*_live_test.py`), with the same scratch repositories:

- Forgejo: `SOURCE_CONTROL_LIVE_FORGEJO_URL`, `SOURCE_CONTROL_LIVE_FORGEJO_TOKEN`, `SOURCE_CONTROL_LIVE_FORGEJO_REPO`;
- GitHub: `SOURCE_CONTROL_LIVE_GITHUB_APP_ID`, `SOURCE_CONTROL_LIVE_GITHUB_APP_KEY`, `SOURCE_CONTROL_LIVE_GITHUB_REPO`,
  and `SOURCE_CONTROL_LIVE_GITHUB_API_URL` (optional);
- GitLab: `SOURCE_CONTROL_LIVE_GITLAB_TOKEN`, `SOURCE_CONTROL_LIVE_GITLAB_PROJECT`, and
  `SOURCE_CONTROL_LIVE_GITLAB_API_URL` (optional, `https://gitlab.com/api/v4` by default).

On Forgejo, the test of who landed a task makes a forge user, so it needs an administrator's token. The test of a default
branch that changes makes another branch the default one for a time, on Forgejo only.

The repository has a `main` branch, its default one, and no protection that stops the bot. The scenarios merge into `main`: never point
them at a repository that matters. Each run writes its own file (`landing-live/<run>.py`) on a branch of its own (the
task's title has the run's id), and closes its pull request and deletes its branch when it fails.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator

import pytest

from naas_abi_core.services.source_control.adapters.secondary.ForgejoAdapter import (
    ForgejoAdapter,
)
from naas_abi_core.services.source_control.adapters.secondary.GitHubAdapter import (
    GitHubAdapter,
)
from naas_abi_core.services.source_control.adapters.secondary.GitLabAdapter import (
    GitLabAdapter,
)
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    ISourceControlAdapter,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)
from naas_abi_core.services.work.tests.landing_world import (
    LIVE_TIMES,
    LiveForge,
    World,
    a_new_branch_task_with_a_push_after_the_review_merges_nothing,
    a_push_after_the_read_merges_nothing,
    a_push_after_the_review_merges_nothing,
    a_split_task_lands_through_its_family_branch,
    landing_world,
    lands_after_a_review_round,
    lands_once_the_qa_helper_stopped,
    lands_where_it_was_built_after_the_default_changes,
    the_forge_shows_who_opened_and_who_merged_it,
)


def _variables(*names: str) -> dict[str, str]:
    """The named variables, stripped (a secret's value can end with a line break); a skip when one is missing."""
    values = {name: os.environ.get(name, "").strip() for name in names}
    missing = [name for name, value in values.items() if not value]
    if missing:
        pytest.skip(f"live landing: set {', '.join(missing)}")
    return values


def _forgejo() -> tuple[str, dict[str, ISourceControlAdapter]]:
    live = _variables(
        "SOURCE_CONTROL_LIVE_FORGEJO_URL",
        "SOURCE_CONTROL_LIVE_FORGEJO_TOKEN",
        "SOURCE_CONTROL_LIVE_FORGEJO_REPO",
    )
    adapter = ForgejoAdapter(
        base_url=live["SOURCE_CONTROL_LIVE_FORGEJO_URL"],
        admin_token=live["SOURCE_CONTROL_LIVE_FORGEJO_TOKEN"],
    )
    return live["SOURCE_CONTROL_LIVE_FORGEJO_REPO"], {"": adapter}


def _github() -> tuple[str, dict[str, ISourceControlAdapter]]:
    live = _variables(
        "SOURCE_CONTROL_LIVE_GITHUB_APP_ID",
        "SOURCE_CONTROL_LIVE_GITHUB_APP_KEY",
        "SOURCE_CONTROL_LIVE_GITHUB_REPO",
    )
    repo = live["SOURCE_CONTROL_LIVE_GITHUB_REPO"]
    adapter = GitHubAdapter(
        api_url=os.environ.get("SOURCE_CONTROL_LIVE_GITHUB_API_URL", "").strip()
        or "https://api.github.com",
        auth="app",
        app_id=live["SOURCE_CONTROL_LIVE_GITHUB_APP_ID"],
        private_key=live["SOURCE_CONTROL_LIVE_GITHUB_APP_KEY"],
        organization=repo.split("/", 1)[0],
    )
    return f"github:{repo}", {"": InMemoryAdapter(), "github": adapter}


def _gitlab() -> tuple[str, dict[str, ISourceControlAdapter]]:
    live = _variables(
        "SOURCE_CONTROL_LIVE_GITLAB_TOKEN", "SOURCE_CONTROL_LIVE_GITLAB_PROJECT"
    )
    adapter = GitLabAdapter(
        api_url=os.environ.get("SOURCE_CONTROL_LIVE_GITLAB_API_URL", "").strip()
        or "https://gitlab.com/api/v4",
        token=live["SOURCE_CONTROL_LIVE_GITLAB_TOKEN"],
    )
    project = live["SOURCE_CONTROL_LIVE_GITLAB_PROJECT"]
    return f"gitlab:{project}", {"": InMemoryAdapter(), "gitlab": adapter}


FORGES: dict[str, Callable[[], tuple[str, dict[str, ISourceControlAdapter]]]] = {
    "forgejo": _forgejo,
    "github": _github,
    "gitlab": _gitlab,
}


@pytest.fixture(params=sorted(FORGES))
def live(request) -> tuple[str, dict[str, ISourceControlAdapter]]:
    """The repository id of the project, and the adapters of its service by forge name."""
    return FORGES[request.param]()


@pytest.fixture
def world(live, work_store, object_storage, tmp_path) -> Iterator[World]:
    # `live` first: a case skipped for want of its variables makes no store.
    _, adapters = live
    named = {name: adapter for name, adapter in adapters.items() if name}
    sc = SourceControlService(adapters[""], forges=named or None)
    run = uuid.uuid4().hex[:10]
    with landing_world(
        work_store,
        object_storage,
        tmp_path,
        sc,
        LiveForge(adapters),
        times=LIVE_TIMES,
        title=f"Live landing {run}",
        path=f"landing-live/{run}.py",
    ) as world:
        yield world


def test_live_a_task_lands_through_its_pull_request_after_a_review_round(
    world: World, live
):
    lands_after_a_review_round(world, live[0])


@pytest.mark.parametrize("forge_user", [True, False], ids=["a user", "no user"])
def test_live_the_forge_shows_who_opened_and_who_merged_a_task(
    world: World, live, forge_user: bool
):
    the_forge_shows_who_opened_and_who_merged_it(world, live[0], forge_user)


def test_live_a_qa_helper_still_working_at_done_stops_and_the_task_lands(
    world: World, live
):
    lands_once_the_qa_helper_stopped(world, live[0])


def test_live_a_push_after_the_head_was_read_merges_nothing_and_the_task_says_why(
    world: World, live
):
    a_push_after_the_read_merges_nothing(world, live[0])


def test_live_a_push_after_the_review_merges_nothing_until_the_task_goes_through_qa_again(
    world: World, live
):
    a_push_after_the_review_merges_nothing(world, live[0])


def test_live_a_new_branch_task_with_a_push_after_the_review_merges_nothing_until_it_goes_through_qa_again(
    world: World, live
):
    a_new_branch_task_with_a_push_after_the_review_merges_nothing(world, live[0])


@pytest.mark.parametrize("new_branch", [False, True], ids=["on main", "on a new one"])
def test_live_a_split_task_lands_through_its_family_branch(
    world: World, live, new_branch: bool
):
    a_split_task_lands_through_its_family_branch(world, live[0], new_branch)


def test_live_a_task_of_a_project_that_names_no_branch_lands_on_the_default_one(
    world: World, live
):
    world.names_branch = False
    lands_after_a_review_round(world, live[0])


@pytest.mark.parametrize("new_branch", [False, True], ids=["on main", "on a new one"])
def test_live_a_split_task_of_a_project_that_names_no_branch_lands(
    world: World, live, new_branch: bool
):
    world.names_branch = False
    a_split_task_lands_through_its_family_branch(world, live[0], new_branch)


def test_live_a_task_lands_where_it_was_built_after_the_default_branch_changes(
    world: World, live
):
    if ":" in live[0]:
        pytest.skip("the default branch is only changed on Forgejo")
    lands_where_it_was_built_after_the_default_changes(world, live[0])
