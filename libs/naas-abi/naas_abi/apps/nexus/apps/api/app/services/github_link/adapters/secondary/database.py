"""The link on the workspace's row, the token as a workspace secret.

``workspaces.github_repo`` / ``github_folder`` (migration 0090); the token is the
secret ``GITHUB_PUBLISH_TOKEN`` of the workspace, encrypted by the secrets
service like every other one, and read back only for the publisher.
"""

from __future__ import annotations

from datetime import datetime

from naas_abi.apps.nexus.apps.api.app.core.datetime_compat import UTC
from naas_abi.apps.nexus.apps.api.app.models import WorkspaceModel
from naas_abi.apps.nexus.apps.api.app.services.github_link.port import (
    TOKEN_SECRET,
    GitHubLink,
    GitHubLinkError,
    GitHubLinkStorePort,
)
from naas_abi.apps.nexus.apps.api.app.services.secrets.adapters.secondary.postgres import (
    SecretsSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.secrets.secrets__schema import (
    SecretCreateInput,
    SecretUpdateInput,
)
from naas_abi.apps.nexus.apps.api.app.services.secrets.service import SecretsService
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

_DESCRIPTION = "Publishes the workspace's module to its linked GitHub repository."


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class GitHubLinkStoreDatabase(GitHubLinkStorePort):
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.secrets = SecretsService(adapter=SecretsSecondaryAdapterPostgres(db=db))

    async def _row(self, workspace_id: str) -> WorkspaceModel | None:
        return (
            await self.db.execute(select(WorkspaceModel).where(WorkspaceModel.id == workspace_id))
        ).scalar_one_or_none()

    async def read(self, workspace_id: str) -> GitHubLink | None:
        row = await self._row(workspace_id)
        if row is None or not row.github_repo or not row.github_folder:
            return None
        secret = await self.secrets.adapter.get_by_workspace_key(workspace_id, TOKEN_SECRET)
        return GitHubLink(repo=row.github_repo, folder=row.github_folder, token_set=bool(secret))

    async def save(self, workspace_id: str, *, repo: str, folder: str, token: str | None) -> None:
        row = await self._row(workspace_id)
        if row is None:
            raise GitHubLinkError("Workspace not found.")
        if token:
            existing = await self.secrets.adapter.get_by_workspace_key(workspace_id, TOKEN_SECRET)
            if existing is None:
                await self.secrets.create_secret(
                    SecretCreateInput(
                        workspace_id=workspace_id,
                        key=TOKEN_SECRET,
                        value=token,
                        description=_DESCRIPTION,
                        category="tokens",
                    ),
                    now=_now(),
                )
            else:
                await self.secrets.update_secret(
                    existing.id, SecretUpdateInput(value=token), now=_now()
                )
        row.github_repo, row.github_folder = repo, folder
        await self.db.commit()

    async def clear(self, workspace_id: str) -> None:
        row = await self._row(workspace_id)
        if row is not None:
            row.github_repo = row.github_folder = None
        existing = await self.secrets.adapter.get_by_workspace_key(workspace_id, TOKEN_SECRET)
        if existing is not None:
            await self.secrets.adapter.delete(existing.id)
        await self.db.commit()

    async def token(self, workspace_id: str) -> str | None:
        return await self.secrets.resolve_runtime_secret(workspace_id, TOKEN_SECRET)
