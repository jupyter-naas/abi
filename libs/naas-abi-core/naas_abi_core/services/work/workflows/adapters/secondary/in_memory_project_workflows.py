class InMemoryProjectWorkflows:
    def __init__(self, project_ids: tuple[int, ...] = ()) -> None:
        self._workflows: dict[int, int | None] = dict.fromkeys(project_ids)

    def add_project(self, project_id: int, workflow_id: int | None = None) -> None:
        self._workflows[project_id] = workflow_id

    async def workflow_ids(self) -> dict[int, int | None]:
        return dict(self._workflows)

    async def assign(self, project_id: int, workflow_id: int) -> None:
        if project_id not in self._workflows:
            raise LookupError(f"no project {project_id}")
        self._workflows[project_id] = workflow_id
