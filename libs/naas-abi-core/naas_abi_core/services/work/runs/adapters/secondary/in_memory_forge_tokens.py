from naas_abi_core.services.work.runs.domain.models import TokenUnreadable


class InMemoryForgeTokens:
    """Tokens by (project, secret name), for tests; `unreadable` names those that can't be opened."""

    def __init__(
        self,
        tokens: dict[tuple[int, str], str] | None = None,
        unreadable: tuple[str, ...] = (),
    ) -> None:
        self.tokens = (
            tokens if tokens is not None else {}
        )  # kept, not copied: a test sets more later
        self.unreadable = set(unreadable)
        self.uses: list[tuple[int, str, int, str]] = []

    async def has(self, project_id: int, name: str) -> bool:
        return (project_id, name) in self.tokens

    async def value(self, project_id: int, name: str) -> str | None:
        if name in self.unreadable and (project_id, name) in self.tokens:
            raise TokenUnreadable(
                f"{name} can't be opened by the secret service: set it again."
            )
        return self.tokens.get((project_id, name))

    async def record_use(
        self, project_id: int, name: str, task_id: int, stage: str
    ) -> None:
        if (
            project_id,
            name,
        ) in self.tokens:  # a project without the secret hands nothing out
            self.uses.append((project_id, name, task_id, stage))
