from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.master.domain.models import (
    GitResult,
    GitRun,
    GitUnavailable,
    Place,
    PlaceRefused,
)


class InMemoryMasterGit:
    """git answered from memory: `answers[argv]` for each argv, else `default`. Records each run with its place. A place
    whose project is not in `projects` is refused; with `available` False, every run is unavailable. `acting_as`: the
    approver each run was given (None for a read). The sandboxes of the agent sessions bind the port where they run
    (`SandboxMasterGit`)."""

    def __init__(
        self,
        projects: tuple[int, ...] = (1, 2),
        answers: dict[tuple[str, ...], GitResult] | None = None,
        default: GitResult = GitResult(0),
    ) -> None:
        self.projects = set(projects)
        self.answers = dict(answers or {})
        self.default = default
        self.available = True
        self.runs: list[tuple[Place, GitRun]] = []
        self.acting_as: list[Actor | None] = []

    async def run(
        self, place: Place, run: GitRun, *, by: Actor | None = None
    ) -> GitResult:
        if place.project_id not in self.projects:
            raise PlaceRefused(f"Project {place.project_id} has no checkout here.")
        if not self.available:
            raise GitUnavailable(
                f"The sandbox of {place.label or 'that place'} can't run git now."
            )
        self.runs.append((place, run))
        self.acting_as.append(by)
        return self.answers.get(run.argv, self.default)
