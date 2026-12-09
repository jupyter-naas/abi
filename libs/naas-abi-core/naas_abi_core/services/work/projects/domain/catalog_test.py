import asyncio
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.projects.adapters.secondary.in_memory_branch_lister import (
    InMemoryBranchLister,
)
from naas_abi_core.services.work.projects.adapters.secondary.in_memory_forge_detector import (
    InMemoryForgeDetector,
)
from naas_abi_core.services.work.projects.adapters.secondary.in_memory_project_repository import (
    InMemoryProjectRepository,
    InMemoryProjectStorage,
)
from naas_abi_core.services.work.projects.adapters.secondary.in_memory_workflow_defaults import (
    InMemoryWorkflowDefaults,
)
from naas_abi_core.services.work.projects.domain.catalog import ProjectCatalog
from naas_abi_core.services.work.projects.domain.models import (
    Branch,
    BranchChoice,
    ForgeDetected,
    InstructionLayer,
    InstructionLevel,
    InvalidProject,
    ProjectForge,
    ProjectNotFound,
    SettingsChanged,
)

pytestmark = pytest.mark.anyio


@pytest.fixture
def catalog():
    return ProjectCatalog(InMemoryProjectRepository(), workspace_name="Acme")


async def test_projects_are_named_and_listed(catalog):
    web = await catalog.add_project("  web ")

    assert web.name == "web"
    assert (web.workspace, await catalog.projects()) == ("w1", [web])


@pytest.mark.parametrize("name", ["", "   ", "x" * 81])
async def test_project_names_are_validated(catalog, name):
    with pytest.raises(InvalidProject):
        await catalog.add_project(name)


async def test_project_names_are_unique_in_a_workspace_ignoring_case():
    storage = InMemoryProjectStorage()
    acme = ProjectCatalog(InMemoryProjectRepository("w1", storage=storage))
    demo = ProjectCatalog(InMemoryProjectRepository("w2", storage=storage))
    await acme.add_project("web")
    api = await acme.add_project("api")

    await demo.add_project("web")
    with pytest.raises(InvalidProject, match="already exists"):
        await acme.add_project("Web")
    with pytest.raises(InvalidProject, match="already exists"):
        await acme.update_project(api.id, name="WEB")
    assert (await acme.update_project(api.id, name="API")).name == "API"


async def test_a_project_of_another_workspace_is_not_found():
    storage = InMemoryProjectStorage()
    acme = ProjectCatalog(InMemoryProjectRepository("w1", storage=storage))
    other = await ProjectCatalog(
        InMemoryProjectRepository("w2", storage=storage)
    ).add_project("web")

    with pytest.raises(ProjectNotFound):
        await acme.project(other.id)
    with pytest.raises(ProjectNotFound):
        await acme.update_project(other.id, name="mine")
    with pytest.raises(ProjectNotFound):
        await acme.instructions_for(42)


async def test_a_deleted_project_is_gone_and_its_listeners_hear_it(catalog):
    heard = []
    catalog.on_change(lambda: heard.append("changed"))
    web = await catalog.add_project("web")
    heard.clear()

    deleted = await catalog.delete_project(web.id)

    assert deleted == web
    assert await catalog.projects() == []
    assert heard == ["changed"]
    with pytest.raises(ProjectNotFound):
        await catalog.delete_project(web.id)


async def test_listeners_hear_about_every_change(catalog):
    changes = []
    catalog.on_change(lambda: changes.append(1))

    project = await catalog.add_project("web")
    await catalog.update_project(project.id, name="site")
    await catalog.update_workspace(instructions="Never push.", use_organisation=False)
    await catalog.update_project(project.id, use_workspace=False)
    await catalog.set_organisation_instructions("Python with uv.")

    assert len(changes) == 5


async def test_projects_carry_instructions_and_a_setup_command_for_their_agents(
    catalog,
):
    project = await catalog.add_project("web", instructions="Use pnpm.")

    updated = await catalog.update_project(
        project.id, instructions="Use pnpm. Never push.", setup=" pnpm install "
    )

    assert (project.instructions, updated.instructions, updated.setup) == (
        "Use pnpm.",
        "Use pnpm. Never push.",
        "pnpm install",
    )
    with pytest.raises(InvalidProject):
        await catalog.update_project(project.id, instructions="x" * 20_001)
    with pytest.raises(InvalidProject, match="setup"):
        await catalog.add_project("api", setup="x" * 4_001)


async def test_a_project_s_default_branch_is_the_remote_s_until_one_is_chosen_and_is_checked_like_a_task_s_target(
    catalog,
):
    """Where its tasks with no branch chosen land. The repository isn't asked: it may be out of reach."""
    project = await catalog.add_project("web", default_branch=" dev ")
    assert project.default_branch == "dev"
    assert (await catalog.add_project("api")).default_branch is None

    assert (
        await catalog.update_project(project.id, default_branch="release/2.3")
    ).default_branch == "release/2.3"
    assert (
        await catalog.update_project(project.id, name="site")
    ).default_branch == "release/2.3"  # None: unchanged
    assert (
        await catalog.update_project(project.id, default_branch="  ")
    ).default_branch is None  # empty: the remote's
    with pytest.raises(
        InvalidProject, match=r"^'a b' isn't a branch a task can land on: use letters"
    ):
        await catalog.update_project(project.id, default_branch="a b")
    with pytest.raises(
        InvalidProject,
        match="^work/4-fix belongs to a task, and goes when that task lands",
    ):
        await catalog.add_project("docs", default_branch="work/4-fix")


def names(layers):
    return [layer.name or "the organisation" for layer in layers]


@pytest.fixture
async def web(catalog):
    """A project with instructions, in a workspace with instructions, under the organisation's."""
    await catalog.set_organisation_instructions("Python with uv.")
    await catalog.update_workspace(instructions="Never push to main.")
    return await catalog.add_project("web", instructions="Use pnpm.")


async def test_agents_get_every_level_of_instructions_most_general_first(catalog, web):
    assert await catalog.instructions_for(web.id) == [
        InstructionLayer(InstructionLevel.ORGANISATION, "", "Python with uv."),
        InstructionLayer(InstructionLevel.WORKSPACE, "Acme", "Never push to main."),
        InstructionLayer(InstructionLevel.PROJECT, "web", "Use pnpm."),
    ]


async def test_a_new_project_gets_the_levels_above_it_with_nothing_to_fill_in(
    catalog, web
):
    api = await catalog.add_project("api")

    assert names(await catalog.instructions_for(api.id)) == ["the organisation", "Acme"]


async def test_editing_a_level_reaches_every_project_below_it(catalog, web):
    api = await catalog.add_project("api")

    await catalog.update_workspace(instructions="Push to staging only.")
    await catalog.set_organisation_instructions("Tests first.")

    for project in (web, api):
        assert (await catalog.instructions_for(project.id))[:2] == [
            InstructionLayer(InstructionLevel.ORGANISATION, "", "Tests first."),
            InstructionLayer(
                InstructionLevel.WORKSPACE, "Acme", "Push to staging only."
            ),
        ]


async def test_a_workspace_can_turn_the_organisation_s_instructions_off_for_all_its_projects(
    catalog, web
):
    storage = InMemoryProjectStorage()
    other = ProjectCatalog(
        InMemoryProjectRepository("w2", storage=storage), workspace_name="Demo"
    )
    await other.set_organisation_instructions("Python with uv.")
    docs = await other.add_project("docs")

    await catalog.update_workspace(use_organisation=False)

    assert names(await catalog.instructions_for(web.id)) == ["Acme", "web"]
    assert names(await other.instructions_for(docs.id)) == ["the organisation"]


async def test_a_project_can_turn_off_each_level_above_it_separately(catalog, web):
    api = await catalog.add_project("api")

    await catalog.update_project(web.id, use_workspace=False)
    await catalog.update_project(api.id, use_organisation=False)

    assert names(await catalog.instructions_for(web.id)) == ["the organisation", "web"]
    assert names(await catalog.instructions_for(api.id)) == ["Acme"]


async def test_a_project_turning_the_organisation_s_instructions_back_on_still_follows_its_workspace(
    catalog, web
):
    await catalog.update_workspace(use_organisation=False)

    await catalog.update_project(web.id, use_organisation=True)

    assert names(await catalog.instructions_for(web.id)) == ["Acme", "web"]


async def test_empty_levels_add_nothing(catalog):
    web = await catalog.add_project("web")
    assert await catalog.instructions_for(web.id) == []

    await catalog.set_organisation_instructions("  \n ")
    await catalog.update_workspace(instructions="\n")

    assert await catalog.instructions_for(web.id) == []


async def test_every_level_is_limited_to_20000_characters(catalog, web):
    await catalog.set_organisation_instructions("x" * 20_000)
    await catalog.update_workspace(instructions="x" * 20_000)
    with pytest.raises(InvalidProject):
        await catalog.set_organisation_instructions("x" * 20_001)
    with pytest.raises(InvalidProject):
        await catalog.update_workspace(instructions="x" * 20_001)
    assert await catalog.organisation_instructions() == "x" * 20_000


async def test_new_projects_can_start_without_the_levels_above_them(catalog, web):
    api = await catalog.add_project("api", use_workspace=False, use_organisation=False)

    assert (api.use_workspace, api.use_organisation) == (False, False)
    assert await catalog.instructions_for(api.id) == []


async def test_saving_what_is_already_there_changes_nothing(catalog, web):
    changes = []
    catalog.on_change(lambda: changes.append(1))

    await catalog.update_workspace()
    await catalog.update_workspace(
        instructions="Never push to main.", use_organisation=True
    )
    await catalog.update_project(web.id, name="web", use_workspace=True)
    await catalog.set_organisation_instructions("Python with uv.")

    assert changes == []


# Branches a project's tasks can land on

WEB_BRANCHES = (
    Branch("origin/release-2.3", remote="origin"),
    Branch("work/4-fix-login"),
    Branch("develop"),
    Branch("origin/work/7-docs", remote="origin"),
    Branch("my/fork/work/9-x", remote="my/fork"),
    Branch("team/work/infra"),
    Branch("main", checked_out=True),
    Branch("feature/über"),
    Branch("hotfix"),
)


async def branch_catalog(
    lister: InMemoryBranchLister | None,
) -> tuple[ProjectCatalog, int]:
    catalog = ProjectCatalog(InMemoryProjectRepository(), branches=lister)
    return catalog, (await catalog.add_project("web")).id


async def test_a_project_offers_its_branches_checked_out_first_then_local_then_remote_ones():
    catalog, web = await branch_catalog(InMemoryBranchLister({1: WEB_BRANCHES}))

    # Task branches go when their task lands, and a name git would need quoting for can't be chosen. A branch of
    # yours that only has work/ in its middle is yours.
    assert await catalog.branches(web) == BranchChoice(
        (
            Branch("main", checked_out=True),
            Branch("develop"),
            Branch("hotfix"),
            Branch("team/work/infra"),
            Branch("origin/release-2.3", remote="origin"),
        )
    )


async def test_a_repository_that_can_t_say_gives_no_branches_and_the_reason():
    catalog, web = await branch_catalog(InMemoryBranchLister({}, unreachable=(1,)))
    nowhere, gone = await branch_catalog(InMemoryBranchLister({}))
    unlisted, unknown = await branch_catalog(None)

    assert await catalog.branches(web) == BranchChoice(
        (), "The repository of web did not answer."
    )
    assert await nowhere.branches(gone) == BranchChoice(
        (), "web has no git repository."
    )
    assert await unlisted.branches(unknown) == BranchChoice(
        (), "Branches aren't listed here."
    )
    assert await unlisted.fetch_branches(unknown) == BranchChoice(
        (), "Branches aren't listed here."
    )


async def test_a_fetch_fetches_then_lists_the_branches_again():
    lister = InMemoryBranchLister(
        {1: (Branch("main", checked_out=True),)},
        fetched={1: (Branch("origin/release-2.4", remote="origin"),)},
    )
    catalog, web = await branch_catalog(lister)
    assert await catalog.branches(web) == BranchChoice(
        (Branch("main", checked_out=True),)
    )

    choice = await catalog.fetch_branches(web)

    assert lister.fetches == [web]
    assert choice == BranchChoice(
        (
            Branch("main", checked_out=True),
            Branch("origin/release-2.4", remote="origin"),
        )
    )


async def test_a_fetch_that_fails_lists_the_branches_all_the_same_with_the_reason():
    lister = InMemoryBranchLister(
        {1: WEB_BRANCHES},
        failing={1: "unable to access 'https://forge.example.com/web.git/'"},
    )
    catalog, web = await branch_catalog(lister)
    far = await catalog.add_project("far")
    lister.unreachable.add(far.id)

    # git fetched and pruned the remotes it reached before it failed on the others: what it knows is listed.
    failed = await catalog.fetch_branches(web)
    assert failed.reason == "unable to access 'https://forge.example.com/web.git/'"
    assert failed.branches == (await catalog.branches(web)).branches != ()
    assert await catalog.fetch_branches(far.id) == BranchChoice(
        (), "The repository of far did not answer."
    )


async def test_branches_and_fetches_of_an_unknown_project():
    catalog, _ = await branch_catalog(InMemoryBranchLister({1: WEB_BRANCHES}))

    with pytest.raises(ProjectNotFound):
        await catalog.branches(99)
    with pytest.raises(ProjectNotFound):
        await catalog.fetch_branches(99)


# Workflows


async def test_new_projects_follow_the_default_workflow_and_can_follow_another():
    workflows = InMemoryWorkflowDefaults(1)
    catalog = ProjectCatalog(InMemoryProjectRepository(), workflows=workflows)
    web = await catalog.add_project("web")
    workflows.workflow_id = 2
    api = await catalog.add_project("api")
    changes = []
    catalog.on_change(lambda: changes.append(1))

    assert (web.workflow_id, api.workflow_id) == (1, 2)
    assert (await catalog.update_project(web.id, workflow_id=5)).workflow_id == 5
    assert (await catalog.update_project(web.id, name="web")).workflow_id == 5
    assert changes == [1]


async def test_without_workflows_new_projects_follow_none_yet(catalog):
    assert (await catalog.add_project("web")).workflow_id is None


# Forges

GITHUB = ProjectForge("github", "github.com", "acme", "web")
GITEA = ProjectForge("gitea", "git.example.com", "acme", "api", "http")
NOW = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)


@pytest.fixture
def detector():
    """Projects 1 and 3 are on GitHub, 2 on a self-hosted Gitea, the others have no remote."""
    return InMemoryForgeDetector(
        {1: ForgeDetected(GITHUB), 2: ForgeDetected(GITEA), 3: ForgeDetected(GITHUB)}
    )


@pytest.fixture
def forges(detector):
    return ProjectCatalog(
        InMemoryProjectRepository(), forges=detector, clock=lambda: NOW
    )


async def test_a_new_project_has_pull_requests_on_and_its_forge_detected_and_confirmed(
    forges,
):
    project = await forges.add_project("web")
    assert (project.pull_requests, project.forge) == (
        True,
        None,
    )  # detection runs in the background
    await forges.settled()

    detected = await forges.project(project.id)
    assert (detected.forge, detected.forge_reason, detected.forge_detected_at) == (
        GITHUB,
        None,
        NOW,
    )
    assert detected.forge_trusted == "https://github.com"
    assert (await forges.add_project("api", pull_requests=False)).pull_requests is False


async def test_a_self_hosted_forge_found_when_the_project_is_made_is_the_host_its_token_may_go_to(
    forges,
):
    await forges.add_project("web")
    project = await forges.add_project("api")
    await forges.settled()

    assert (await forges.project(project.id)).forge_trusted == "http://git.example.com"


async def test_detecting_again_never_confirms_a_host(forges, detector):
    project = await forges.add_project("web")
    await forges.settled()
    detector.found[project.id] = ForgeDetected(
        ProjectForge("gitea", "other.example", "acme", "web")
    )

    again = await forges.detect_forge(project.id)

    assert again.forge.host == "other.example"
    assert again.forge_trusted == "https://github.com"
    confirmed = await forges.update_project(project.id, confirm_forge=True)
    assert confirmed.forge_trusted == "https://other.example"
    assert (
        await forges.update_project(project.id, confirm_forge=False)
    ).forge_trusted is None


async def test_confirming_needs_a_forge(forges):
    for name in ("web", "api", "docs"):
        await forges.add_project(name)
    none = await forges.add_project("none")
    await forges.settled()

    with pytest.raises(InvalidProject, match="No forge was detected"):
        await forges.update_project(none.id, confirm_forge=True)


async def test_a_project_without_a_remote_keeps_why_there_is_no_forge(forges):
    for name in ("web", "api", "docs"):
        await forges.add_project(name)
    project = await forges.add_project("none")
    await forges.settled()

    detected = await forges.project(project.id)

    assert (detected.forge, detected.forge_reason, detected.forge_detected_at) == (
        None,
        "none has no git remote.",
        NOW,
    )


async def test_a_repository_that_does_not_answer_detects_nothing_until_asked_again(
    forges, detector
):
    detector.unanswering = {1}
    project = await forges.add_project("web")
    await forges.settled()

    timed_out = await forges.project(project.id)

    assert (timed_out.forge, timed_out.forge_detected_at, timed_out.forge_reason) == (
        None,
        None,
        "The repository of web didn't answer.",
    )
    detector.unanswering = set()
    answered = await forges.detect_forge(project.id)
    assert (answered.forge, answered.forge_detected_at, answered.forge_reason) == (
        GITHUB,
        NOW,
        None,
    )


async def test_a_detection_with_no_answer_keeps_the_forge_known(forges, detector):
    project = await forges.add_project("web")
    await forges.settled()
    detector.unanswering = {project.id}

    again = await forges.detect_forge(project.id)

    assert (again.forge, again.forge_detected_at, again.forge_trusted) == (
        GITHUB,
        NOW,
        "https://github.com",
    )
    assert again.forge_reason == "The repository of web didn't answer."


class EditedOnce(InMemoryProjectRepository):
    """Another editor saves the project once, between the detection's read and its write."""

    edited = False

    async def update_project(self, project):
        if project.forge is not None and not self.edited:
            self.edited = True
            there = await self.project(project.id)
            await super().update_project(
                replace(there, instructions="Edited meanwhile.")
            )
        return await super().update_project(project)


async def test_a_project_edited_between_the_detection_s_read_and_write_keeps_both():
    detector = InMemoryForgeDetector({1: ForgeDetected(GITHUB)})
    catalog = ProjectCatalog(EditedOnce(), forges=detector, clock=lambda: NOW)
    project = await catalog.add_project("web")
    await catalog.settled()

    detected = await catalog.detect_forge(project.id)

    assert (detected.forge, detected.instructions) == (GITHUB, "Edited meanwhile.")
    assert await catalog.project(project.id) == detected


class EditedBetween(InMemoryProjectRepository):
    """Another editor saves the workspace's settings once, between the catalog's read and its write."""

    edited = False

    async def update_workspace_settings(self, settings):
        if not self.edited:
            self.edited = True
            there = await self.workspace_settings()
            await super().update_workspace_settings(
                replace(there, instructions="Theirs.")
            )
        return await super().update_workspace_settings(settings)


async def test_a_settings_edit_saved_in_between_is_not_lost():
    catalog = ProjectCatalog(EditedBetween())

    with pytest.raises(SettingsChanged):
        await catalog.update_workspace(use_organisation=False)

    assert (await catalog.workspace_settings()).instructions == "Theirs."


async def test_without_a_detector_nothing_is_detected(catalog):
    project = await catalog.add_project("web")

    detected = await catalog.detect_forge(project.id)

    assert (detected.forge, detected.forge_reason, detected.forge_detected_at) == (
        None,
        "Forges aren't detected here.",
        None,
    )


async def test_a_detection_that_ends_leaves_no_request_behind_and_the_next_one_starts_afresh(
    forges, detector
):
    project = await forges.add_project("web")
    await forges.update_project(project.id, name="web 2")
    forges._detect_later(project.id, trust=True)
    forges._detect_later(
        project.id, trust=False
    )  # asked while the first runs: once more, trusting if either asked to
    await forges.settled()

    assert (forges._again, forges._detecting) == ({}, {})
    forges._detect_later(project.id, trust=False)
    await forges.settled()
    assert len(detector.asked) == 3


async def test_a_project_edited_while_its_forge_is_being_detected_keeps_the_edit(
    forges, detector
):
    gate = asyncio.Event()
    original = detector.detect

    async def slow(project):
        found = await original(project)
        await gate.wait()
        return found

    detector.detect = slow
    project = await forges.add_project("web")
    await asyncio.sleep(0)

    await forges.update_project(project.id, instructions="Use pnpm.")
    gate.set()
    await forges.settled()

    detected = await forges.project(project.id)
    assert (detected.forge, detected.instructions) == (GITHUB, "Use pnpm.")


async def test_the_switch_changes_without_detecting_again(forges, detector):
    project = await forges.add_project("web")
    await forges.settled()
    asked = len(detector.asked)

    off = await forges.update_project(project.id, pull_requests=False)
    await forges.settled()

    assert (off.pull_requests, off.forge) == (False, GITHUB)
    assert len(detector.asked) == asked


async def test_issues_become_tasks_is_off_by_default_and_update_listeners_hear_each_change_you_make_that_changes_something(
    forges, detector
):
    project = await forges.add_project("web")
    await forges.settled()
    asked = len(detector.asked)
    heard = []
    forges.on_update(
        lambda project, before: heard.append((before.issues, project.issues))
    )

    on = await forges.update_project(project.id, issues=True)
    await forges.update_project(
        project.id, issues=True
    )  # nothing changes: nobody hears
    await forges.update_project(project.id, name="Web", issues=None)
    await forges.settled()

    assert (project.issues, on.issues, (await forges.project(project.id)).issues) == (
        False,
        True,
        True,
    )
    assert heard == [(False, True), (True, True)]
    assert len(detector.asked) == asked


async def test_update_listeners_hear_a_detection_that_found_another_forge(
    forges, detector
):
    heard = []
    forges.on_update(
        lambda project, before: heard.append((before.forge, project.forge))
    )
    project = await forges.add_project("web")
    await forges.settled()

    detector.found[project.id] = ForgeDetected(GITEA)
    await forges.detect_forge(project.id)
    await forges.detect_forge(project.id)  # the same forge: nobody hears

    assert heard == [(None, GITHUB), (GITHUB, GITEA)]


async def test_listeners_hear_when_a_forge_is_detected(forges):
    changes = []
    forges.on_change(lambda: changes.append(1))

    await forges.add_project("web")
    await forges.settled()

    assert len(changes) == 2  # the project, the forge
