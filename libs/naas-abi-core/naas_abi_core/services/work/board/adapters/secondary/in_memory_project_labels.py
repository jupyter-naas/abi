class InMemoryProjectLabels:
    """ProjectLabels from a fixed list of projects: (id, workspace, name)."""

    def __init__(self, projects: list[tuple[int, str, str]] | None = None) -> None:
        self._projects = list(projects or [])

    async def labels(self) -> dict[int, str]:
        return {
            project_id: f"{workspace} / {name}"
            for project_id, workspace, name in self._projects
        }
