class InMemoryTaskIssues:
    """The issue each task was made from, by task: (repository, number), the repository by its `source_control` id.
    For tests."""

    def __init__(self, made: dict[int, tuple[str, int]] | None = None) -> None:
        self.made = dict(made or {})

    async def closes(self, task_id: int, repository: str) -> int | None:
        found = self.made.get(task_id)
        return found[1] if found and found[0] == repository else None
