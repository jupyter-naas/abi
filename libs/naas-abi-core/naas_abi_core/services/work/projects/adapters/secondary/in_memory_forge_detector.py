from collections.abc import Collection, Mapping

from naas_abi_core.services.work.projects.domain.models import ForgeDetected, Project


class InMemoryForgeDetector:
    """Forges by project id, for tests; a project it knows nothing of has no forge."""

    def __init__(
        self,
        found: Mapping[int, ForgeDetected] | None = None,
        unanswering: Collection[int] = (),
    ) -> None:
        self.found = dict(found or {})
        self.unanswering = set(unanswering)  # projects whose repository doesn't answer
        self.asked: list[int] = []

    async def detect(self, project: Project) -> ForgeDetected:
        self.asked.append(project.id)
        if project.id in self.unanswering:
            return ForgeDetected(
                reason=f"The repository of {project.name} didn't answer.",
                unanswered=True,
            )
        return self.found.get(
            project.id, ForgeDetected(reason=f"{project.name} has no git remote.")
        )
