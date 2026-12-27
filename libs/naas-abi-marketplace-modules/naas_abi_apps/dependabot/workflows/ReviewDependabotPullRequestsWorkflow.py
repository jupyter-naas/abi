"""Review the open Dependabot pull requests
(``workflow.review_dependabot_pull_requests_workflow``)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from naas_abi_apps.common.storage import ObjectStorage, archive_json
from naas_abi_apps.dependabot.integrations.DependabotIntegration import (
    DependabotIntegration,
)
from naas_abi_apps.dependabot.workflows.utils.notes import Note, load_notes
from naas_abi_apps.dependabot.workflows.utils.review import (
    CLOSE,
    REBASE,
    WAIT,
    Review,
    review_all,
)
from naas_abi_apps.github.integrations.GitHubIntegration import (
    GitHubIntegrationConfiguration,
)
from naas_abi_sdk.jobs import Cron, JobSettings
from naas_abi_sdk.workflow import Workflow, WorkflowConfiguration, WorkflowParameters
from pydantic import Field

REBASE_COMMAND = "@dependabot rebase"
# Dependabot may fail a rebase and leave the commit as it was: ask again on the
# next daily run, not on a retry of this one, and not for ever.
REBASE_REQUESTS = 3
REBASE_AGAIN_AFTER = timedelta(hours=20)


@dataclass
class ReviewDependabotPullRequestsWorkflowConfiguration(WorkflowConfiguration):
    integration: DependabotIntegration | None = None
    repositories: tuple[str, ...] = ()
    ignored: dict[str, frozenset[int]] = field(default_factory=dict)
    actions: frozenset[str] = frozenset()
    notes: tuple[Note, ...] = ()
    storage: ObjectStorage | None = None
    datastore_path: str = "dependabot"


class ReviewDependabotPullRequestsWorkflowParameters(WorkflowParameters):
    dry_run: bool = Field(
        True, description="Only report: write nothing on GitHub, whatever is allowed"
    )


class ReviewDependabotPullRequestsWorkflow(
    Workflow[ReviewDependabotPullRequestsWorkflowParameters]
):
    """Review every open Dependabot pull request of the configured repositories: a
    verdict (MERGE, REVIEW, FIX, REBASE, WAIT, HOLD, CLOSE) with its reasons, in
    merge order. Never merges."""

    # Working days, after the night's Dependabot run.
    job = JobSettings(
        triggers=(Cron("0 10 5 * * 1-5", time_zone="UTC", input={"dry_run": False}),),
        timeout=timedelta(minutes=10),
        max_attempts=3,
    )

    configuration: ReviewDependabotPullRequestsWorkflowConfiguration

    def __init__(
        self, configuration: ReviewDependabotPullRequestsWorkflowConfiguration
    ):
        super().__init__(configuration)
        self.configuration = configuration

    @classmethod
    async def New(cls, module: Any) -> ReviewDependabotPullRequestsWorkflow:
        settings = module.configuration
        repositories = settings.repository_list()
        token = await module.access_token()
        return cls(
            ReviewDependabotPullRequestsWorkflowConfiguration(
                integration=DependabotIntegration(
                    GitHubIntegrationConfiguration(
                        access_token=token, repositories=repositories
                    )
                )
                if token
                else None,
                repositories=tuple(repositories),
                ignored={name: settings.ignored(name) for name in repositories},
                actions=settings.allowed_actions(),
                notes=load_notes(),
                storage=module.engine.services.object_storage,
                datastore_path=settings.datastore_path,
            )
        )

    async def run(
        self, parameters: ReviewDependabotPullRequestsWorkflowParameters
    ) -> dict[str, Any]:
        settings = self.configuration
        if settings.integration is None or not settings.repositories:
            return {"repositories": [], "note": "no GitHub token or no repository set"}
        reports = []
        for repository in settings.repositories:
            pulls = await settings.integration.open_pull_requests(
                repository, settings.ignored.get(repository, frozenset())
            )
            pull_requests = []
            for done in review_all(pulls, settings.notes):
                action = (
                    None
                    if parameters.dry_run
                    else await self._act(settings.integration, repository, done)
                )
                pull_requests.append({**done.as_dict(), "action": action})
            report = {"repository": repository, "pull_requests": pull_requests}
            await archive_json(
                settings.storage,
                f"{settings.datastore_path}/{repository}",
                f"{datetime.now(UTC):%Y-%m-%dT%H%M%SZ}.json",
                report,
            )
            reports.append(report)
        return {"repositories": reports}

    async def _act(
        self, integration: DependabotIntegration, repository: str, done: Review
    ) -> str | None:
        """The one thing the configuration allows for this verdict, once per
        commit: a retried or repeated run finds its marker and writes nothing.
        Only a rebase is asked again (``REBASE_REQUESTS``)."""
        if done.verdict == WAIT:
            return None
        allowed = self.configuration.actions
        action = {REBASE: "rebase", CLOSE: "close"}.get(done.verdict, "comment")
        if action not in allowed:
            action = "comment"
        if action not in allowed:
            return None
        marker = f"<!-- abi-dependabot {done.head_sha} {done.verdict} -->"
        times = await integration.comments_with(repository, done.number, marker)
        said = bool(times)
        if times and action == "rebase" and len(times) < REBASE_REQUESTS:
            said = datetime.now(UTC) - max(times) < REBASE_AGAIN_AFTER
        if not said:
            text = REBASE_COMMAND if action == "rebase" else comment(done)
            await integration.create_issue_comment(
                repository, done.number, f"{text}\n\n{marker}"
            )
        if action == "close":
            # Also when the comment was left by a run that failed before closing.
            await integration.close(repository, done.number)
            return action
        return None if said else action


def comment(done: Review) -> str:
    lines = [f"**Dependency review: {done.verdict}**", ""]
    lines += [f"- {reason}" for reason in done.reasons]
    if done.security:
        lines.append("- The release notes name a security fix.")
    if done.shares_files_with:
        others = ", ".join(f"#{number}" for number in done.shares_files_with)
        lines.append(f"- Changes the same files as {others}: merge one at a time.")
    return "\n".join(lines)
