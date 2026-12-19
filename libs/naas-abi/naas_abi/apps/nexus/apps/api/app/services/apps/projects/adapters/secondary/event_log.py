"""Secondary adapter that records a project sent for review in the engine's event log.

Each submission is one ``apps:AppProjectSubmitted`` (``AppProjectEventOntology``),
the event the nexus ``SubmitAppProject`` action names (#1868). It is emitted as
the engine's own record of the call (``EventService.emit``): stamped with the
call's user and workspace, never raising, since the review branch it records is
already open.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.apps.ontologies.modules.AppProjectEventOntology import (  # noqa: E501
    AppProjectSubmitted,
)
from naas_abi.apps.nexus.apps.api.app.services.apps.projects.port import (
    AppProjectKey,
    AppSubmission,
    AppSubmissionLogPort,
)


class AppSubmissionLogEvents(AppSubmissionLogPort):
    def __init__(self, events: Callable[[], Any | None]) -> None:
        # The engine's event log when there is one, read at each submission.
        self._events = events

    def submitted(self, key: AppProjectKey, submission: AppSubmission) -> None:
        events = self._events()
        if events is None:
            return
        events.emit(
            AppProjectSubmitted(
                label=f"{key.slug} submitted for review",
                workspace_id=key.workspace_id,
                app_slug=key.slug,
                review_branch=submission.branch,
                target_path=submission.target_path,
                commit_sha=submission.commit_sha,
                review_url=submission.pull_request_url or submission.url,
            )
        )
