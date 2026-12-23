"""Link a workspace to a GitHub repository and publish its module there.

Publishing copies what the workspace's Code repository holds of its module on
the default branch (``MODULE_DIRS``: decks, theme, layouts) into the linked
folder, on the workspace's review branch, and opens a draft pull request; the
next publish moves the same branch and finds the same pull request. Nothing is
mirrored: the workspace repository's branches and history stay in Nexus.

Who may link, and who may publish, is the route's (IAM), before this is reached.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from naas_abi.apps.nexus.apps.api.app.services.git_projects.port import (
    ProjectAuthor,
    ProjectError,
    ProjectFilesPort,
    ProjectSubmission,
    ReviewPublisherPort,
)
from naas_abi.apps.nexus.apps.api.app.services.github_link.port import (
    MODULE_DIRS,
    GitHubLink,
    GitHubLinkError,
    GitHubLinkStorePort,
    NothingToPublishError,
    NotLinkedError,
    parse_folder,
    parse_repo,
    review_branch,
)

logger = logging.getLogger(__name__)

# ``(repo, token)`` -> the publisher of that repository.
PublisherFactory = Callable[[str, str], ReviewPublisherPort]


class GitHubLinkService:
    def __init__(self, store: GitHubLinkStorePort, publisher: PublisherFactory) -> None:
        self.store = store
        self._publisher = publisher

    async def read(self, workspace_id: str) -> GitHubLink | None:
        return await self.store.read(workspace_id)

    async def link(
        self, workspace_id: str, *, repo: str, folder: str, token: str | None
    ) -> GitHubLink:
        """Save the link once the token can see the repository; no token keeps
        the one saved (a first link needs one)."""
        repo, folder = parse_repo(repo), parse_folder(folder)
        token = (token or "").strip() or None
        secret = token or await self.store.token(workspace_id)
        if not secret:
            raise GitHubLinkError("A token is needed to link a repository.")
        publisher = self._publisher(repo, secret)
        try:
            found = await asyncio.to_thread(publisher.repository)
        except ProjectError as exc:  # a token GitHub refuses
            raise GitHubLinkError(str(exc)) from None
        if not found:
            raise GitHubLinkError(f"{repo} is not found, or the token cannot read it.")
        await self.store.save(workspace_id, repo=repo, folder=folder, token=token)
        return GitHubLink(repo=repo, folder=folder, token_set=True)

    async def unlink(self, workspace_id: str) -> None:
        await self.store.clear(workspace_id)

    async def publish(
        self,
        workspace_id: str,
        *,
        module: ProjectFilesPort | None,
        workspace_slug: str,
        workspace_name: str,
        author: ProjectAuthor,
    ) -> ProjectSubmission:
        """Send the module to the linked folder on the review branch, with a
        draft pull request. Publishing an unchanged module answers the branch
        and the pull request as they are."""
        link = await self.store.read(workspace_id)
        token = await self.store.token(workspace_id) if link else None
        if link is None or not token:
            raise NotLinkedError("This workspace is not linked to a GitHub repository.")
        files = await asyncio.to_thread(module.read_published, MODULE_DIRS) if module else {}
        if not files:
            raise NothingToPublishError(
                "Nothing to publish yet: publish a deck in this workspace first."
            )
        decks = sorted({p.split("/")[1] for p in files if p.startswith("slides/")})
        publisher = self._publisher(link.repo, token)
        submission = await asyncio.to_thread(
            publisher.publish,
            branch=review_branch(workspace_slug),
            target_path=link.folder,
            writes=files,
            deletes=[],
            prune=MODULE_DIRS,
            unchanged_ok=True,
            message=f"feat: update the {workspace_name} module from Nexus",
            author=author,
            title=f"feat: the {workspace_name} module from Nexus",
            body=_body(workspace_name, link.folder, decks, author),
        )
        logger.info(
            "Published the module of workspace %s to %s/%s (%s)",
            workspace_id,
            link.repo,
            link.folder,
            submission.pull_request_url or submission.branch,
        )
        return submission


def _body(workspace_name: str, folder: str, decks: list[str], author: ProjectAuthor) -> str:
    lines = [
        f"The module of the Nexus workspace **{workspace_name}**, published by "
        f"{author.name or 'a member'} into `{folder}`.",
        "",
        f"It holds what Nexus writes there: {', '.join(f'`{d}/`' for d in MODULE_DIRS)}. "
        "Anything else in the folder is left as it is.",
    ]
    if decks:
        lines += ["", "Decks:", *[f"- `{deck}`" for deck in decks]]
    lines += ["", "Publishing again from Nexus updates this branch and this pull request."]
    return "\n".join(lines)
