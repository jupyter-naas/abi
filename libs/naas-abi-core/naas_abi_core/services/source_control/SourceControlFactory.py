from __future__ import annotations

from naas_abi_core.services.source_control.adapters.secondary.ForgejoAdapter import (
    ForgejoAdapter,
)
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)


class SourceControlFactory:
    @staticmethod
    def SourceControlServiceForgejo(
        *,
        base_url: str,
        admin_token: str,
        organization: str = "",
        timeout: int = 30,
    ) -> SourceControlService:
        return SourceControlService(
            ForgejoAdapter(
                base_url=base_url,
                admin_token=admin_token,
                organization=organization,
                timeout=timeout,
            )
        )

    @staticmethod
    def SourceControlServiceGitLab(
        *,
        token: str,
        api_url: str = "https://gitlab.com/api/v4",
        group: str = "",
        repo_tokens: bool = False,
        timeout: int = 30,
    ) -> SourceControlService:
        from naas_abi_core.services.source_control.adapters.secondary.GitLabAdapter import (
            GitLabAdapter,
        )

        return SourceControlService(
            GitLabAdapter(
                api_url=api_url,
                token=token,
                group=group,
                repo_tokens=repo_tokens,
                timeout=timeout,
            )
        )

    @staticmethod
    def SourceControlServiceInMemory() -> SourceControlService:
        return SourceControlService(InMemoryAdapter())

    @staticmethod
    def SourceControlServiceLocalGit(*, repos_root: str) -> SourceControlService:
        from naas_abi_core.services.source_control.adapters.secondary.LocalGitAdapter import (
            LocalGitAdapter,
        )

        return SourceControlService(LocalGitAdapter(repos_root=repos_root))
