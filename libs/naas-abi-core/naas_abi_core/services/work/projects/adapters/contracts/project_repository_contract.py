"""Generic tests every ProjectRepository adapter must pass. Subclass and provide a `repository_of` fixture: a function
taking a workspace id and an organisation id (default `o1`) and giving that workspace's repository, all of them on the
same storage."""

import dataclasses
from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.projects.domain.models import (
    InvalidProject,
    OrganisationSettings,
    Project,
    ProjectChanged,
    ProjectForge,
    ProjectNotFound,
    SettingsChanged,
    WorkspaceSettings,
)


class ProjectRepositoryContract:
    @pytest.fixture
    def repository(self, repository_of):
        return repository_of("w1")

    async def test_projects_are_stored_in_their_workspace_with_ids_unique_on_the_platform(
        self, repository, repository_of
    ):
        project = await repository.add_project("web")
        other = await repository_of("w2").add_project("web")

        assert project == Project(project.id, "w1", "web")
        assert other.id != project.id
        assert await repository.projects() == [project]
        assert await repository.project(project.id) == project
        assert await repository.project(other.id) is None
        assert await repository.project(9999) is None

    async def test_projects_can_be_updated_and_come_back_with_their_new_version(
        self, repository
    ):
        project = await repository.add_project("web")

        renamed = await repository.update_project(
            dataclasses.replace(project, name="site", setup="pnpm install")
        )

        assert renamed.version > project.version
        assert await repository.project(project.id) == renamed
        assert (await repository.project(project.id)).version == renamed.version

    async def test_a_project_saved_since_it_was_read_is_not_saved_over(
        self, repository
    ):
        read = await repository.add_project("web")
        await repository.update_project(
            dataclasses.replace(read, instructions="First.")
        )

        with pytest.raises(ProjectChanged):
            await repository.update_project(
                dataclasses.replace(read, instructions="Second.")
            )

        assert (await repository.project(read.id)).instructions == "First."

    async def test_a_project_of_another_workspace_is_not_updated_here(
        self, repository, repository_of
    ):
        other = await repository_of("w2").add_project("web")

        with pytest.raises(ProjectNotFound):
            await repository.update_project(dataclasses.replace(other, name="mine"))
        with pytest.raises(ProjectNotFound):
            await repository.update_project(dataclasses.replace(other, workspace="w1"))

    async def test_a_deleted_project_is_gone_and_frees_its_name(self, repository):
        project = await repository.add_project("web")
        kept = await repository.add_project("api")

        await repository.delete_project(project)

        assert await repository.project(project.id) is None
        assert await repository.projects() == [kept]
        again = await repository.add_project("Web")
        assert again.id != project.id

    async def test_a_project_saved_since_it_was_read_is_not_deleted(
        self, repository, repository_of
    ):
        read = await repository.add_project("web")
        saved = await repository.update_project(
            dataclasses.replace(read, instructions="First.")
        )
        other = await repository_of("w2").add_project("api")

        with pytest.raises(ProjectChanged):
            await repository.delete_project(read)
        with pytest.raises(ProjectNotFound):
            await repository.delete_project(other)
        assert await repository.project(saved.id) == saved
        assert await repository_of("w2").project(other.id) == other

    async def test_names_are_unique_in_a_workspace_ignoring_case(
        self, repository, repository_of
    ):
        project = await repository.add_project("web")
        api = await repository.add_project("api")
        await repository_of("w2").add_project("WEB")

        with pytest.raises(InvalidProject):
            await repository.add_project("Web")
        with pytest.raises(InvalidProject):
            await repository.update_project(dataclasses.replace(api, name="WEB"))
        assert [p.name for p in await repository.projects()] == [project.name, "api"]

    async def test_projects_keep_their_instructions_and_which_levels_above_them_they_use(
        self, repository
    ):
        project = await repository.add_project(
            "web", "Run `just test`.", use_workspace=False
        )
        assert (
            project.instructions,
            project.use_workspace,
            project.use_organisation,
        ) == ("Run `just test`.", False, True)

        changed = await repository.update_project(
            dataclasses.replace(project, use_workspace=True, use_organisation=False)
        )

        assert await repository.project(project.id) == changed
        assert await repository.projects() == [changed]

    async def test_a_workspace_keeps_its_instructions_and_whether_its_projects_get_the_organisation_s(
        self, repository, repository_of
    ):
        assert await repository.workspace_settings() == WorkspaceSettings("w1")

        await repository.update_workspace_settings(
            WorkspaceSettings("w1", "Never push to main.", use_organisation=False)
        )

        assert await repository.workspace_settings() == WorkspaceSettings(
            "w1", "Never push to main.", False
        )
        assert await repository_of("w2").workspace_settings() == WorkspaceSettings("w2")

    async def test_the_organisation_s_instructions_start_empty_and_are_kept_for_its_workspaces(
        self, repository, repository_of
    ):
        assert await repository.organisation_settings() == OrganisationSettings("o1")

        first = await repository.update_organisation_settings(
            OrganisationSettings("o1", "Python with uv.")
        )
        await repository.update_organisation_settings(
            dataclasses.replace(first, instructions="Python with uv. Tests first.")
        )

        assert (
            await repository_of("w2").organisation_settings()
        ).instructions == "Python with uv. Tests first."
        assert await repository_of(
            "w3", "o2"
        ).organisation_settings() == OrganisationSettings("o2")

    async def test_settings_saved_since_they_were_read_are_not_saved_over(
        self, repository
    ):
        workspace = await repository.workspace_settings()
        organisation = await repository.organisation_settings()
        await repository.update_workspace_settings(
            dataclasses.replace(workspace, instructions="First.")
        )
        await repository.update_organisation_settings(
            dataclasses.replace(organisation, instructions="First.")
        )

        with pytest.raises(SettingsChanged):
            await repository.update_workspace_settings(
                dataclasses.replace(workspace, instructions="Second.")
            )
        with pytest.raises(SettingsChanged):
            await repository.update_organisation_settings(
                dataclasses.replace(organisation, instructions="Second.")
            )

        assert (await repository.workspace_settings()).instructions == "First."
        assert (await repository.organisation_settings()).instructions == "First."

    async def test_projects_keep_the_workflow_they_follow(self, repository):
        project = await repository.add_project("web", workflow_id=3)
        unplaced = await repository.add_project("api")
        assert (project.workflow_id, unplaced.workflow_id) == (3, None)

        await repository.update_project(dataclasses.replace(unplaced, workflow_id=4))

        assert [(p.name, p.workflow_id) for p in await repository.projects()] == [
            ("web", 3),
            ("api", 4),
        ]

    async def test_projects_get_pull_requests_unless_turned_off_and_start_without_a_forge(
        self, repository
    ):
        project = await repository.add_project("web")
        off = await repository.add_project("api", pull_requests=False)

        assert (
            project.pull_requests,
            project.forge,
            project.forge_reason,
            project.forge_detected_at,
            project.forge_trusted,
        ) == (True, None, None, None, None)
        assert (await repository.project(off.id)).pull_requests is False

    async def test_issues_become_tasks_is_off_until_turned_on_and_kept(
        self, repository
    ):
        project = await repository.add_project("web")
        assert project.issues is False

        await repository.update_project(dataclasses.replace(project, issues=True))

        assert (await repository.project(project.id)).issues is True

    async def test_projects_keep_the_forge_detected_or_why_there_is_none_and_the_origin_confirmed(
        self, repository
    ):
        project = await repository.add_project("web")
        at = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)

        found = await repository.update_project(
            dataclasses.replace(
                project,
                forge=ProjectForge(
                    "gitlab", "git.example.com:8443", "acme/platform", "web", "http"
                ),
                forge_detected_at=at,
                forge_trusted="http://git.example.com:8443",
                pull_requests=False,
            )
        )
        assert await repository.project(project.id) == found

        none = await repository.update_project(
            dataclasses.replace(
                found,
                forge=None,
                forge_trusted=None,
                forge_reason="web has no git remote.",
            )
        )
        assert await repository.project(project.id) == none
        assert none.forge_detected_at == at

    async def test_projects_keep_their_default_branch(self, repository):
        project = await repository.add_project("web", default_branch="dev")
        other = await repository.add_project("api")
        assert (project.default_branch, other.default_branch) == ("dev", None)
        assert await repository.project(project.id) == project

        await repository.update_project(
            dataclasses.replace(project, default_branch=None)
        )
        await repository.update_project(
            dataclasses.replace(other, default_branch="release/2.3")
        )

        assert [(p.name, p.default_branch) for p in await repository.projects()] == [
            ("web", None),
            ("api", "release/2.3"),
        ]
