from __future__ import annotations

from collections.abc import Mapping

from naas_abi_core.services.source_control.adapters.secondary.ForgejoAdapter import (
    ForgejoAdapter,
)
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    ISourceControlAdapter,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)

# Each helper builds the default forge; ``forges`` adds named forges
# (``{"github": GitHubAdapter(...)}``), whose repositories have ids such as
# ``github:acme/app``.
Forges = Mapping[str, ISourceControlAdapter] | None


class SourceControlFactory:
    @staticmethod
    def SourceControlServiceForgejo(
        *,
        base_url: str,
        admin_token: str,
        organization: str = "",
        timeout: int = 30,
        forges: Forges = None,
    ) -> SourceControlService:
        return SourceControlService(
            ForgejoAdapter(
                base_url=base_url,
                admin_token=admin_token,
                organization=organization,
                timeout=timeout,
            ),
            forges=forges,
        )

    @staticmethod
    def SourceControlServiceGitHub(
        *,
        api_url: str = "https://api.github.com",
        auth: str = "app",
        app_id: str = "",
        private_key: str = "",
        installation_id: str = "",
        token: str = "",
        organization: str = "",
        timeout: int = 30,
        forges: Forges = None,
    ) -> SourceControlService:
        """GitHub as one bot: ``auth="app"`` (``app_id``, ``private_key``) or
        ``auth="token"`` (``token``)."""
        from naas_abi_core.services.source_control.adapters.secondary.GitHubAdapter import (
            GitHubAdapter,
        )

        return SourceControlService(
            GitHubAdapter(
                api_url=api_url,
                auth=auth,
                app_id=app_id,
                private_key=private_key,
                installation_id=installation_id,
                token=token,
                organization=organization,
                timeout=timeout,
            ),
            forges=forges,
        )

    @staticmethod
    def SourceControlServiceGitLab(
        *,
        token: str,
        api_url: str = "https://gitlab.com/api/v4",
        group: str = "",
        repo_tokens: bool = False,
        timeout: int = 30,
        forges: Forges = None,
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
            ),
            forges=forges,
        )

    @staticmethod
    def SourceControlServiceInMemory(*, forges: Forges = None) -> SourceControlService:
        return SourceControlService(InMemoryAdapter(), forges=forges)

    @staticmethod
    def SourceControlServiceLocalGit(
        *, repos_root: str, forges: Forges = None
    ) -> SourceControlService:
        from naas_abi_core.services.source_control.adapters.secondary.LocalGitAdapter import (
            LocalGitAdapter,
        )

        return SourceControlService(
            LocalGitAdapter(repos_root=repos_root), forges=forges
        )
