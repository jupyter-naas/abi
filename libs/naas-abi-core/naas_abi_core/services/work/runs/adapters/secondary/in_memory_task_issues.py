class InMemoryTaskIssues:
    """The issue each task was made from, by task: (host, owner, repo, number). For tests."""

    def __init__(
        self, made: dict[int, tuple[str, str, str, int]] | None = None
    ) -> None:
        self.made = dict(made or {})

    async def closes(
        self, task_id: int, host: str, owner: str, repo: str
    ) -> int | None:
        found = self.made.get(task_id)
        return found[3] if found and found[:3] == (host, owner, repo) else None
