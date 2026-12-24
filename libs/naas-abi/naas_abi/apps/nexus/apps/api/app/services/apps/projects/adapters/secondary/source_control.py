"""App projects on git: one branch per project in the Nexus coding repo.

Branch ``apps/<workspace>/<slug>``; the app's files under
``apps/<workspace>/<slug>/``; project settings in
``apps/<workspace>/<slug>.project.json``. The repository is the deployment's
shared one, which belongs to the platform: no workspace role reaches it, and
users get no repo-wide write grant. Nexus works in it as itself (``api``),
after its routes authorized the user for the project (``GetAppProject``,
``UpdateAppProject``...). The git work is the shared project layer's
(``services/git_projects``).
"""

from __future__ import annotations

from naas_abi.apps.nexus.apps.api.app.services.apps.projects.port import (
    BRANCH_PREFIX,
    AppProjectExistsError,
    AppProjectKey,
    AppProjectNotFoundError,
    AppProjectRepositoryPort,
    workspace_segment,
)
from naas_abi.apps.nexus.apps.api.app.services.git_projects.adapters.secondary.source_control import (  # noqa: E501
    GitProjectRepository,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)


def _workspace_prefix(workspace_id: str) -> str:
    return f"{BRANCH_PREFIX}{workspace_segment(workspace_id)}/"


class AppProjectRepositoryGit(GitProjectRepository[AppProjectKey], AppProjectRepositoryPort):
    noun = "App project"
    exists_error = AppProjectExistsError
    not_found_error = AppProjectNotFoundError

    def __init__(self, source_control: SourceControlService, repo_id: str) -> None:
        super().__init__(source_control, repo_id, branch_prefix=_workspace_prefix)
