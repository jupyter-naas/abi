"""GitHub REST API, async, on ``naas_abi_sdk`` only.

Port of ``naas_abi_marketplace.applications.github.integrations``: same
methods and tool names, each method awaited. HTTP errors raise
``IntegrationConnectionError`` (the in-engine client let ``requests`` errors
through while its ``except`` waited for another type).

Every endpoint is checked one path segment at a time before it is sent
(``checked_endpoint``), and a configuration may keep requests to
``repositories``. Deleting a repository and writing or deleting an Actions
secret are methods only: no tool of ``as_tools`` does either.

``iter_repository_issues`` pages through a repository's issues for the daily
collection (``naas_abi_apps.github.collection``); a rate limit raises
``GitHubRateLimitError`` (``rate_limit_error``).
"""

import inspect
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from naas_abi_apps.common.agents import schema_tool as _tool
from naas_abi_apps.common.http import HttpConfiguration, error_message, request
from naas_abi_sdk.integration import Integration, IntegrationConnectionError
from pydantic import BaseModel, Field


@dataclass
class GitHubIntegrationConfiguration(HttpConfiguration):
    """Configuration for Github integration.

    Attributes:
        access_token (str): Github personal access token for authentication
        base_url (str): Base URL for Github API, defaults to https://api.github.com
    """

    access_token: str
    base_url: str = "https://api.github.com"
    # When set, requests reach only these repositories ("owner/repo"); every
    # other endpoint (users, organizations, other repositories) is refused.
    repositories: list[str] | None = None


# One path segment of an endpoint: a GitHub name, a number or a secret name.
# "." and ".." are refused, so no segment walks to another endpoint.
_SEGMENT = re.compile(r"^[A-Za-z0-9._-]+$")

# The tools that only read. GitHubAgent carries these, plus the write tools its
# module configuration names.
READ_TOOLS: frozenset[str] = frozenset(
    {
        "github_get_user_details",
        "github_get_repository_details",
        "github_list_organization_repositories",
        "github_list_repository_activities",
        "github_get_repository_contributors",
        "github_get_issue",
        "github_list_issues",
        "github_list_issue_comments",
        "github_get_issue_comment",
        "github_list_assignees",
        "github_check_assignee_permission",
        "github_list_repository_secrets",
        "github_get_repository_secret",
        "github_list_repository_contributors",
    }
)


def checked_endpoint(endpoint: str, repositories: list[str] | None = None) -> str:
    """``endpoint`` (a path: query values go in ``params``) when each of its
    segments is a plain name and, with ``repositories``, it lies under one of
    them; ``ValueError`` otherwise. "?" and "#" fit no segment."""
    segments = endpoint.split("/")
    if segments[0] != "" or len(segments) < 2:
        raise ValueError(f"GitHub endpoint must start with '/': {endpoint!r}")
    for segment in segments[1:]:
        if segment in (".", "..") or not _SEGMENT.fullmatch(segment):
            raise ValueError(f"Invalid name in GitHub endpoint: {segment!r}")
    if repositories is not None:
        allowed = {name.strip().lower() for name in repositories}
        if not (
            len(segments) >= 4
            and segments[1] == "repos"
            and f"{segments[2]}/{segments[3]}".lower() in allowed
        ):
            raise ValueError(
                "This GitHub integration is limited to the repositories "
                f"{sorted(allowed)}"
            )
    return endpoint


class GitHubRateLimitError(IntegrationConnectionError):
    """GitHub refused a request for its rate limit; ``reset_at`` is when it
    says to try again (None when it did not say)."""

    def __init__(self, message: str, reset_at: datetime | None = None):
        super().__init__(message)
        self.reset_at = reset_at


class GitHubRequestError(IntegrationConnectionError):
    """GitHub answered an error status; ``status_code`` is that status."""

    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.status_code = status_code


def request_error(service: str, exc: httpx.HTTPStatusError) -> GitHubRequestError:
    """The ``GitHubRequestError`` of an HTTP error status."""
    return GitHubRequestError(error_message(service, exc), exc.response.status_code)


def rate_limit_error(
    response: httpx.Response, service: str = "GitHub"
) -> GitHubRateLimitError | None:
    """The rate-limit error ``response`` stands for, or None: a 429, or a 403
    with ``retry-after`` or no request left (``x-ratelimit-remaining: 0``).
    The message says when to try again (``retry-after`` seconds, else the
    ``x-ratelimit-reset`` epoch)."""
    headers = response.headers
    limited = response.status_code == 429 or (
        response.status_code == 403
        and ("retry-after" in headers or headers.get("x-ratelimit-remaining") == "0")
    )
    if not limited:
        return None
    reset_at: datetime | None = None
    try:
        if "retry-after" in headers:
            reset_at = datetime.now(UTC) + timedelta(
                seconds=int(headers["retry-after"])
            )
        elif "x-ratelimit-reset" in headers:
            reset_at = datetime.fromtimestamp(int(headers["x-ratelimit-reset"]), UTC)
    except ValueError:
        reset_at = None
    when = (
        f"try again after {reset_at.strftime('%Y-%m-%dT%H:%M:%SZ')}"
        if reset_at
        else "try again later"
    )
    return GitHubRateLimitError(
        f"{service} API rate limit reached ({response.status_code}): {when}",
        reset_at,
    )


def next_page(response: httpx.Response) -> int | None:
    """The page number of the ``Link: <...>; rel="next"`` header, or None.

    Only the number is taken: GitHub's next link may name the repository by id
    (``/repositories/<id>/issues``), which ``checked_endpoint`` would refuse,
    so the next request is the same endpoint with ``page`` set."""
    url = response.links.get("next", {}).get("url")
    if not url:
        return None
    page = httpx.URL(url).params.get("page")
    return int(page) if page and page.isdigit() else None


class GitHubIntegration(Integration):
    """Github API integration client.

    This integration provides methods to interact with Github's API endpoints.
    """

    __configuration: GitHubIntegrationConfiguration

    def __init__(self, configuration: GitHubIntegrationConfiguration):
        """Initialize Github client with access token."""
        super().__init__(configuration)
        self.__configuration = configuration

        self.headers = {
            "Authorization": f"Bearer {self.__configuration.access_token}",
            "Accept": "application/vnd.github.v3+json",
        }

    async def _make_request(
        self,
        method: str,
        endpoint: str,
        data: dict | None = None,
        params: dict | None = None,
        headers: dict | None = None,
    ) -> Any:
        """One request to the GitHub API; JSON body, or ``[]`` when empty.
        ``endpoint`` is checked (``checked_endpoint``) before anything is sent."""
        endpoint = checked_endpoint(endpoint, self.__configuration.repositories)
        response = await request(
            self.__configuration,
            method,
            f"{self.__configuration.base_url}{endpoint}",
            service="Github",
            headers={**self.headers, **(headers or {})},
            json=data,
            params=params,
        )
        return response.json() if response.content else []

    async def _get_page(self, endpoint: str, params: dict) -> httpx.Response:
        """One GET of a listing: a rate limit raises ``GitHubRateLimitError``,
        another error status ``IntegrationConnectionError``."""
        endpoint = checked_endpoint(endpoint, self.__configuration.repositories)
        response = await request(
            self.__configuration,
            "GET",
            f"{self.__configuration.base_url}{endpoint}",
            service="Github",
            headers=self.headers,
            params=params,
            raise_for_status=False,
        )
        limited = rate_limit_error(response)
        if limited is not None:
            raise limited
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise request_error("Github", exc) from None
        return response

    async def iter_repository_issues(
        self,
        repo_name: str,
        since: datetime | None = None,
        per_page: int = 100,
    ) -> AsyncIterator[list[dict]]:
        """Every issue of a repository (pull requests included, with their
        ``pull_request`` key), one page at a time, the least recently updated
        first (``state=all&sort=updated&direction=asc``).

        Args:
            repo_name (str): Repository in 'owner/repo' format
            since (datetime, optional): Only issues updated at or after it;
                None: the whole history
            per_page (int, optional): Issues per page, at most 100

        Yields:
            list[dict]: The issues of one page, as the REST API returns them
        """
        params: dict[str, Any] = {
            "state": "all",
            "sort": "updated",
            "direction": "asc",
            "per_page": per_page,
        }
        if since is not None:
            params["since"] = since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        page: int | None = 1
        while page is not None:
            response = await self._get_page(
                f"/repos/{repo_name}/issues", {**params, "page": page}
            )
            items = response.json() if response.content else []
            if items:
                yield items
            following = next_page(response)
            page = following if following and following > page else None

    async def get_user_details(self, username: str) -> list | dict:
        """Get detailed information about a specific GitHub user.

        Args:
            username (str): The GitHub username of the user

        Returns:
            List | Dict: Detailed user information including:
                - Name
                - Bio
                - Location
                - Email
                - Number of public repos
                - Number of followers
                - Company
                - Blog URL
                - And more
        """
        return await self._make_request("GET", f"/users/{username}")

    async def create_user_repository(
        self, name: str, private: bool = False, description: str = ""
    ) -> list | dict:
        """Create a new repository."""
        data = {"name": name, "private": private, "description": description}
        return await self._make_request("POST", "/user/repos", data)

    async def get_repository_details(self, repo_name: str) -> list | dict:
        """Get a repository by full name (format: 'owner/repo')."""
        return await self._make_request("GET", f"/repos/{repo_name}")

    async def list_organization_repositories(
        self, org: str, return_list: bool = False
    ) -> list | dict:
        """Get all repositories for a given owner.

        Args:
            owner (str): The GitHub username or organization name

        Returns:
            List[Dict]: List of repository details owned by the specified owner
        """
        params = {"page": 1, "per_page": 100, "sort": "full_name"}
        response = await self._make_request("GET", f"/orgs/{org}/repos", params=params)
        if return_list:
            # Sets in the in-engine version: not JSON, so not a tool result.
            return [
                {"name": repo["name"], "full_name": repo["full_name"]}
                for repo in response
            ]
        return response

    async def create_organization_repository(
        self, org: str, name: str, private: bool = True, description: str = ""
    ) -> list | dict:
        """Create a new repository for an organization."""
        data = {"name": name, "private": private, "description": description}
        return await self._make_request("POST", f"/orgs/{org}/repos", data)

    async def update_organization_repository(
        self,
        org: str,
        repo_name: str,
        name: str | None = None,
        description: str | None = None,
        homepage: str | None = None,
        private: bool | None = None,
        visibility: str | None = None,
        security_and_analysis: dict | None = None,
        has_issues: bool | None = None,
        has_projects: bool | None = None,
        has_wiki: bool | None = None,
        is_template: bool | None = None,
        default_branch: str | None = None,
        allow_squash_merge: bool | None = None,
        allow_merge_commit: bool | None = None,
        allow_rebase_merge: bool | None = None,
        allow_auto_merge: bool | None = None,
        delete_branch_on_merge: bool | None = None,
        allow_update_branch: bool | None = None,
        use_squash_pr_title_as_default: bool | None = None,
        squash_merge_commit_title: str | None = None,
        squash_merge_commit_message: str | None = None,
        merge_commit_title: str | None = None,
        merge_commit_message: str | None = None,
        archived: bool | None = None,
        allow_forking: bool | None = None,
        web_commit_signoff_required: bool | None = None,
        accept: str = "application/vnd.github+json",
    ) -> list | dict:
        """Updates a repository for an organization.

        Args:
            org (str): The organization name (case insensitive)
            repo_name (str): The repository name without .git extension (case insensitive)
            name (str, optional): New name of the repository
            description (str, optional): Short description of the repository
            homepage (str, optional): URL with more information about the repository
            private (bool, optional): Make repository private (true) or public (false)
            visibility (str, optional): Repository visibility: "public" or "private"
            security_and_analysis (Dict, optional): Security and analysis feature settings
            has_issues (bool, optional): Enable/disable issues
            has_projects (bool, optional): Enable/disable projects
            has_wiki (bool, optional): Enable/disable wiki
            is_template (bool, optional): Make repository available as template
            default_branch (str, optional): Update default branch
            allow_squash_merge (bool, optional): Enable/disable squash-merging
            allow_merge_commit (bool, optional): Enable/disable merge commits
            allow_rebase_merge (bool, optional): Enable/disable rebase-merging
            allow_auto_merge (bool, optional): Enable/disable auto-merge
            delete_branch_on_merge (bool, optional): Enable/disable auto branch deletion
            allow_update_branch (bool, optional): Enable/disable updating branches behind base
            use_squash_pr_title_as_default (bool, optional): Use PR title for squash merges
            squash_merge_commit_title (str, optional): Default squash merge commit title
            squash_merge_commit_message (str, optional): Default squash merge commit message
            merge_commit_title (str, optional): Default merge commit title
            merge_commit_message (str, optional): Default merge commit message
            archived (bool, optional): Archive/unarchive repository
            allow_forking (bool, optional): Enable/disable private forks
            web_commit_signoff_required (bool, optional): Require signoff on web commits
            accept (str, optional): Media type. Defaults to "application/vnd.github+json"

        Returns:
            List | Dict: Updated repository information

        Note:
            - Requires admin permissions or owner/security manager role
            - For security_and_analysis changes, admin/owner/security manager required
            - Some org settings may restrict changing repository visibility
        """
        data: dict[str, Any] = {}
        if name is not None:
            data["name"] = name
        if description is not None:
            data["description"] = description
        if homepage is not None:
            data["homepage"] = homepage
        if private is not None:
            data["private"] = private
        if visibility is not None:
            data["visibility"] = visibility
        if security_and_analysis is not None:
            data["security_and_analysis"] = security_and_analysis
        if has_issues is not None:
            data["has_issues"] = has_issues
        if has_projects is not None:
            data["has_projects"] = has_projects
        if has_wiki is not None:
            data["has_wiki"] = has_wiki
        if is_template is not None:
            data["is_template"] = is_template
        if default_branch is not None:
            data["default_branch"] = default_branch
        if allow_squash_merge is not None:
            data["allow_squash_merge"] = allow_squash_merge
        if allow_merge_commit is not None:
            data["allow_merge_commit"] = allow_merge_commit
        if allow_rebase_merge is not None:
            data["allow_rebase_merge"] = allow_rebase_merge
        if allow_auto_merge is not None:
            data["allow_auto_merge"] = allow_auto_merge
        if delete_branch_on_merge is not None:
            data["delete_branch_on_merge"] = delete_branch_on_merge
        if allow_update_branch is not None:
            data["allow_update_branch"] = allow_update_branch
        if use_squash_pr_title_as_default is not None:
            data["use_squash_pr_title_as_default"] = use_squash_pr_title_as_default
        if squash_merge_commit_title is not None:
            data["squash_merge_commit_title"] = squash_merge_commit_title
        if squash_merge_commit_message is not None:
            data["squash_merge_commit_message"] = squash_merge_commit_message
        if merge_commit_title is not None:
            data["merge_commit_title"] = merge_commit_title
        if merge_commit_message is not None:
            data["merge_commit_message"] = merge_commit_message
        if archived is not None:
            data["archived"] = archived
        if allow_forking is not None:
            data["allow_forking"] = allow_forking
        if web_commit_signoff_required is not None:
            data["web_commit_signoff_required"] = web_commit_signoff_required

        return await self._make_request(
            "PATCH", f"/repos/{org}/{repo_name}", headers={"Accept": accept}, data=data
        )

    async def delete_repository(
        self, repo_name: str, accept: str = "application/vnd.github+json"
    ) -> None:
        """Deletes a repository."""
        await self._make_request(
            "DELETE", f"/repos/{repo_name}", headers={"Accept": accept}
        )

    async def list_repository_activities(
        self,
        repo_name: str,
        direction: str = "desc",
        per_page: int = 30,
        before: str | None = None,
        after: str | None = None,
        ref: str | None = None,
        actor: str | None = None,
        time_period: str | None = None,
        activity_type: str | None = None,
        accept: str = "application/vnd.github+json",
    ) -> list | dict:
        """Lists a detailed history of changes to a repository.

        Args:
            repo_name (str): Repository name in 'owner/repo' format
            direction (str, optional): Sort direction: asc, desc. Defaults to "desc"
            per_page (int, optional): Number of results per page (max 100). Defaults to 30
            before (str, optional): Cursor for pagination - only returns results before this cursor
            after (str, optional): Cursor for pagination - only returns results after this cursor
            ref (str, optional): Git reference to filter activities by (e.g. branch name)
            actor (str, optional): GitHub username to filter by actor who performed activity
            time_period (str, optional): Time period to filter by: day, week, month, quarter, year
            activity_type (str, optional): Activity type to filter by: push, force_push,
                branch_creation, branch_deletion, pr_merge, merge_queue_merge
            accept (str, optional): Media type for response format. Defaults to "application/vnd.github+json"

        Returns:
            List | Dict: Repository activity data

        Note:
            - Works without authentication for public repositories
            - OAuth tokens need repo scope
            - Fine-grained tokens need "Contents" repository read permissions
        """
        headers = {"Accept": accept}
        params = {"direction": direction, "per_page": per_page}

        if before:
            params["before"] = before
        if after:
            params["after"] = after
        if ref:
            params["ref"] = ref
        if actor:
            params["actor"] = actor
        if time_period:
            params["time_period"] = time_period
        if activity_type:
            params["activity_type"] = activity_type

        return await self._make_request(
            "GET", f"/repos/{repo_name}/activity", headers=headers, params=params
        )

    async def get_repository_contributors(self, repo_name: str) -> list | dict:
        """Get a list of contributors for the specified repository.

        Args:
            repo_name (str): Repository name in 'owner/repo' format

        Returns:
            List[Dict]: List of contributors with their contribution details
        """
        return await self._make_request("GET", f"/repos/{repo_name}/contributors")

    async def create_issue(
        self,
        repo_name: str,
        title: str,
        body: str,
        labels: list[str] | None = None,
        assignees: list[str] | None = None,
    ) -> dict:
        """Create an issue in the specified repository."""
        if assignees is None:
            assignees = []
        if labels is None:
            labels = []
        data = {
            "title": title,
            "body": body,
            "labels": labels or [],
            "assignees": assignees or [],
        }
        return await self._make_request("POST", f"/repos/{repo_name}/issues", data)

    async def get_issue(self, repo_name: str, issue_id: str) -> dict:
        """Get an issue from a repository."""
        return await self._make_request("GET", f"/repos/{repo_name}/issues/{issue_id}")

    async def list_issues(
        self,
        repo_name: str,
        filter: str | None = "all",
        state: str | None = "open",
        sort: str | None = "created",
        direction: str | None = "desc",
        limit: int | None = -1,
        since: str | None = None,
        labels: str | None = None,
    ) -> list[dict]:
        """Get issues from a repository.

        Args:
            repo_name (str): Repository name in 'owner/repo' format
            filter (str, optional): Filter issues by: assigned, created, mentioned, subscribed, repos, all.
                Defaults to "assigned"
            state (str, optional): Filter issues by state: open, closed, all. Defaults to "open"
            labels (str, optional): Comma-separated list of label names. Example: "bug,ui,@high"
            sort (str, optional): Sort issues by: created, updated, comments. Defaults to "created"
            direction (str, optional): Sort direction: asc, desc. Defaults to "desc"
            since (str, optional): Only show results updated after timestamp (ISO 8601: YYYY-MM-DDTHH:MM:SSZ)
            limit (int, optional): Maximum number of issues to return. If -1, returns all issues.

        Returns:
            List[Dict]: List of issues matching the specified criteria
        """
        all_issues: list[dict] = []
        page = 1
        per_page = 100  # Max allowed by GitHub API

        while True:
            params = {
                "filter": filter,
                "state": state,
                "sort": sort,
                "direction": direction,
                "per_page": per_page,
                "page": page,
            }

            if labels:
                params["labels"] = labels
            if since:
                params["since"] = since

            response = await self._make_request(
                "GET",
                f"/repos/{repo_name}/issues",
                params={k: v for k, v in params.items() if v is not None},
            )

            if not isinstance(response, list):
                break

            all_issues.extend(response)

            # Break if we've reached the requested limit
            if limit is not None and limit != -1 and len(all_issues) >= limit:
                all_issues = all_issues[:limit]
                break

            if len(response) == 0:
                break

            page += 1

        return all_issues

    async def list_issue_comments(
        self,
        repo_name: str,
        sort: str = "created",
        direction: str = "asc",
        since: str | None = None,
        per_page: int = 30,
        page: int = 1,
    ) -> list | dict:
        """List comments on issues and pull requests for a repository.

        Args:
            repo_name (str): Repository name in 'owner/repo' format
            sort (str, optional): Property to sort results by: created, updated. Defaults to "created"
            direction (str, optional): Sort direction: asc, desc. Defaults to "asc"
            since (str, optional): Only show results updated after timestamp (ISO 8601: YYYY-MM-DDTHH:MM:SSZ)
            per_page (int, optional): Number of results per page (max 100). Defaults to 30
            page (int, optional): Page number of results to fetch. Defaults to 1

        Returns:
            List[Dict]: List of issue comments matching the specified criteria
        """
        params = {
            "sort": sort,
            "direction": direction,
            "per_page": min(per_page, 100),
            "page": page,
        }

        if since:
            params["since"] = since

        return await self._make_request(
            "GET", f"/repos/{repo_name}/issues/comments", params=params
        )

    async def get_issue_comment(
        self,
        repo_name: str,
        comment_id: int,
        accept: str = "application/vnd.github+json",
    ) -> dict:
        """Get a comment on an issue or pull request.

        Args:
            repo_name (str): Repository name in 'owner/repo' format
            comment_id (int): The unique identifier of the comment
            accept (str, optional): Media type for the response format. Defaults to "application/vnd.github+json"
                Supported values:
                - application/vnd.github.raw+json: Returns raw markdown body
                - application/vnd.github.text+json: Returns text-only representation
                - application/vnd.github.html+json: Returns HTML rendered markdown
                - application/vnd.github.full+json: Returns raw, text and HTML representations

        Returns:
            List | Dict: The issue comment data
        """
        headers = {"Accept": accept}
        return await self._make_request(
            "GET", f"/repos/{repo_name}/issues/comments/{comment_id}", headers=headers
        )

    async def update_issue_comment(
        self,
        repo_name: str,
        comment_id: int,
        body: str,
        accept: str = "application/vnd.github+json",
    ) -> dict:
        """Update a comment on an issue or pull request.

        Args:
            repo_name (str): Repository name in 'owner/repo' format
            comment_id (int): The unique identifier of the comment
            body (str): The new contents of the comment
            accept (str, optional): Media type for the response format. Defaults to "application/vnd.github+json"
                Supported values:
                - application/vnd.github.raw+json: Returns raw markdown body
                - application/vnd.github.text+json: Returns text-only representation
                - application/vnd.github.html+json: Returns HTML rendered markdown
                - application/vnd.github.full+json: Returns raw, text and HTML representations

        Returns:
            List | Dict: The updated issue comment data
        """
        headers = {"Accept": accept}
        data = {"body": body}
        return await self._make_request(
            "PATCH",
            f"/repos/{repo_name}/issues/comments/{comment_id}",
            headers=headers,
            data=data,
        )

    async def delete_issue_comment(
        self,
        repo_name: str,
        comment_id: int,
        accept: str = "application/vnd.github+json",
    ) -> None:
        """Delete a comment on an issue or pull request.

        Args:
            repo_name (str): Repository name in 'owner/repo' format
            comment_id (int): The unique identifier of the comment
            accept (str, optional): Media type for the response format. Defaults to "application/vnd.github+json"

        Returns:
            None
        """
        headers = {"Accept": accept}
        await self._make_request(
            "DELETE",
            f"/repos/{repo_name}/issues/comments/{comment_id}",
            headers=headers,
        )

    async def create_issue_comment(
        self,
        repo_name: str,
        issue_number: int,
        body: str,
        accept: str = "application/vnd.github+json",
    ) -> dict:
        """Create a comment on an issue or pull request.

        Args:
            repo_name (str): Repository name in 'owner/repo' format
            issue_number (int): The number that identifies the issue
            body (str): The contents of the comment
            accept (str, optional): Media type for the response format. Defaults to "application/vnd.github+json"
                Supported values:
                - application/vnd.github.raw+json: Returns raw markdown body
                - application/vnd.github.text+json: Returns text-only representation
                - application/vnd.github.html+json: Returns HTML rendered markdown
                - application/vnd.github.full+json: Returns raw, text and HTML representations

        Returns:
            List | Dict: The created issue comment data
        """
        headers = {"Accept": accept}
        data = {"body": body}
        return await self._make_request(
            "POST",
            f"/repos/{repo_name}/issues/{issue_number}/comments",
            headers=headers,
            data=data,
        )

    async def create_pull_request(
        self, repo_name: str, title: str, body: str, head: str, base: str
    ) -> dict:
        """Create a pull request."""
        data = {"title": title, "body": body, "head": head, "base": base}
        return await self._make_request("POST", f"/repos/{repo_name}/pulls", data)

    async def list_pull_requests(
        self,
        repo_name: str,
        state: str = "open",
        sort: str = "created",
        direction: str = "desc",
        per_page: int = 30,
        page: int = 1,
    ) -> list:
        """List pull requests for a repository."""
        params = {
            "state": state,
            "sort": sort,
            "direction": direction,
            "per_page": per_page,
            "page": page,
        }
        return await self._make_request(
            "GET", f"/repos/{repo_name}/pulls", params=params
        )

    async def list_assignees(
        self,
        repo_name: str,
        per_page: int = 30,
        page: int = 1,
        accept: str = "application/vnd.github+json",
    ) -> list:
        """Lists the available assignees for issues in a repository.

        Args:
            repo_name (str): Repository name in 'owner/repo' format
            per_page (int, optional): Number of results per page (max 100). Defaults to 30
            page (int, optional): Page number of results to fetch. Defaults to 1
            accept (str, optional): Media type for the response format. Defaults to "application/vnd.github+json"

        Returns:
            List | Dict: List of available assignees for the repository
        """
        headers = {"Accept": accept}
        params = {"per_page": per_page, "page": page}
        return await self._make_request(
            "GET", f"/repos/{repo_name}/assignees", headers=headers, params=params
        )

    async def check_assignee(
        self, repo_name: str, assignee: str, accept: str = "application/vnd.github+json"
    ) -> bool:
        """Check if a user can be assigned to issues in a repository.

        Args:
            repo_name (str): Repository name in 'owner/repo' format
            assignee (str): Username to check assignability for
            accept (str, optional): Media type for the response format. Defaults to "application/vnd.github+json"

        Returns:
            bool: True if user can be assigned, False otherwise
        """
        headers = {"Accept": accept}
        try:
            await self._make_request(
                "GET", f"/repos/{repo_name}/assignees/{assignee}", headers=headers
            )
            return True
        except IntegrationConnectionError:
            return False

    async def add_assignees_to_issue(
        self,
        repo_name: str,
        issue_number: int,
        assignees: list[str],
        accept: str = "application/vnd.github+json",
    ) -> dict:
        """Adds up to 10 assignees to an issue. Users already assigned to an issue are not replaced.

        Args:
            repo_name (str): Repository name in 'owner/repo' format
            issue_number (int): The number that identifies the issue
            assignees (List[str]): Usernames of people to assign this issue to
            accept (str, optional): Media type for the response format. Defaults to "application/vnd.github+json"

        Returns:
            List | Dict: Updated issue information

        Note:
            Only users with push access can add assignees to an issue.
            Assignees are silently ignored otherwise.
        """
        headers = {"Accept": accept}
        data = {"assignees": assignees}
        return await self._make_request(
            "POST",
            f"/repos/{repo_name}/issues/{issue_number}/assignees",
            headers=headers,
            data=data,
        )

    async def remove_assignees_from_issue(
        self,
        repo_name: str,
        issue_number: int,
        assignees: list[str],
        accept: str = "application/vnd.github+json",
    ) -> dict:
        """Removes one or more assignees from an issue.

        Args:
            repo_name (str): Repository name in 'owner/repo' format
            issue_number (int): The number that identifies the issue
            assignees (List[str]): Usernames of assignees to remove from the issue
            accept (str, optional): Media type for the response format. Defaults to "application/vnd.github+json"

        Returns:
            List | Dict: Updated issue information

        Note:
            Only users with push access can remove assignees from an issue.
            Assignees are silently ignored otherwise.
        """
        headers = {"Accept": accept}
        data = {"assignees": assignees}
        return await self._make_request(
            "DELETE",
            f"/repos/{repo_name}/issues/{issue_number}/assignees",
            headers=headers,
            data=data,
        )

    async def check_assignee_permission(
        self,
        repo_name: str,
        issue_number: int,
        assignee: str,
        accept: str = "application/vnd.github+json",
    ) -> bool:
        """Checks if a user can be assigned to a specific issue.

        Args:
            repo_name (str): Repository name in 'owner/repo' format
            issue_number (int): The number that identifies the issue
            assignee (str): Username of the assignee to check
            accept (str, optional): Media type for the response format. Defaults to "application/vnd.github+json"

        Returns:
            bool: True if user can be assigned, False otherwise

        Note:
            Returns True (204 status code) if assignee can be assigned.
            Returns False (404 status code) if assignee cannot be assigned.
            Can be used without authentication for public repositories.
        """
        headers = {"Accept": accept}
        try:
            await self._make_request(
                "GET",
                f"/repos/{repo_name}/issues/{issue_number}/assignees/{assignee}",
                headers=headers,
            )
            return True
        except IntegrationConnectionError:
            return False

    async def get_repository_public_key(
        self,
        repo_name: str,
    ) -> dict:
        """Gets the public key needed to encrypt secrets for a repository.

        Args:
            repo_name (str): Repository name in 'owner/repo' format

        Returns:
            List | Dict: Response containing:
                - key_id (str): The identifier for the key
                - key (str): The Base64 encoded public key

        Note:
            - Anyone with read access to the repository can use this endpoint
            - For private repos, OAuth tokens need repo scope
            - Fine-grained tokens need "Secrets" repository read permissions
        """
        return await self._make_request(
            "GET", f"/repos/{repo_name}/actions/secrets/public-key"
        )

    async def list_repository_secrets(
        self,
        repo_name: str,
    ) -> list:
        """Lists all secrets available in a repository without revealing their encrypted values.

        Args:
            repo_name (str): Repository name in 'owner/repo' format

        Returns:
            List | Dict: Response containing:
                - total_count (int): Total number of secrets
                - secrets (List[Dict]): List of secrets with name, created_at and updated_at

        Note:
            Requires collaborator access to repository.
            OAuth tokens need repo scope.
            Fine-grained tokens need "Secrets" repository read permissions.
        """
        return await self._make_request("GET", f"/repos/{repo_name}/actions/secrets")

    async def get_repository_secret(
        self,
        repo_name: str,
        secret_name: str,
    ) -> dict:
        """Get a repository secret."""
        return await self._make_request(
            "GET", f"/repos/{repo_name}/actions/secrets/{secret_name}"
        )

    async def create_or_update_repository_secret(
        self,
        repo_name: str,
        secret_name: str,
        value: str,
    ) -> dict:
        """Creates or updates a repository secret with an encrypted value.

        Args:
            repo_name (str): Repository name in 'owner/repo' format
            secret_name (str): Name of the secret
            value (str): Plain text value that will be encrypted with LibSodium using the repository public key

        Returns:
            List | Dict: Response data from creating/updating the secret

        Note:
            - Requires collaborator access to repository
            - OAuth tokens need repo scope
            - Fine-grained tokens need "Secrets" repository write permissions
        """
        from base64 import b64decode

        import nacl.encoding
        from nacl.public import PublicKey, SealedBox

        # Get repository public key
        public_key_response = await self.get_repository_public_key(repo_name)
        public_key: str = (
            public_key_response.get("key", "")
            if isinstance(public_key_response, dict)
            else ""
        )
        key_id: str = (
            public_key_response.get("key_id", "")
            if isinstance(public_key_response, dict)
            else ""
        )

        # Encrypt value using LibSodium
        public_key_bytes = b64decode(public_key)
        sealed_box = SealedBox(PublicKey(public_key_bytes))
        encrypted_value = sealed_box.encrypt(value.encode("utf-8"))
        encrypted_value_b64 = nacl.encoding.Base64Encoder.encode(
            encrypted_value
        ).decode("utf-8")

        data = {"encrypted_value": encrypted_value_b64, "key_id": key_id}
        return await self._make_request(
            "PUT", f"/repos/{repo_name}/actions/secrets/{secret_name}", data=data
        )

    async def delete_repository_secret(
        self,
        repo_name: str,
        secret_name: str,
    ) -> None:
        """Deletes a secret from a repository.

        Args:
            repo_name (str): Repository name in 'owner/repo' format
            secret_name (str): Name of the secret to delete

        Returns:
            None

        Note:
            - Requires collaborator access to repository
            - OAuth tokens need repo scope
            - Fine-grained tokens need "Secrets" repository write permissions
        """
        await self._make_request(
            "DELETE", f"/repos/{repo_name}/actions/secrets/{secret_name}"
        )

    async def list_repository_contributors(
        self,
        repo_name: str,
        page: int = 1,
        per_page: int = 30,
        return_login: bool = False,
    ) -> list:
        """Lists contributors to a repository.

        Args:
            repo_name (str): Repository name in 'owner/repo' format
            anon (bool, optional): Include anonymous contributors. Defaults to False.
            per_page (int, optional): Results per page. Defaults to 30.
            page (int, optional): Page number of results. Defaults to 1.
            return_login (bool, optional): Return only login names of contributors. Defaults to False.
            accept (str, optional): Media type for response format. Defaults to "application/vnd.github+json"

        Returns:
            List | Dict: List of contributors to the repository, including:
                - Login
                - ID
                - Node ID
                - Avatar URL
                - URL
                - Type
                - Contributions count
                - And more

        Note:
            Lists contributors to the specified repository, sorted by number of commits per contributor in descending order.
        """
        params = {"per_page": per_page, "page": page}
        response = await self._make_request(
            "GET", f"/repos/{repo_name}/contributors", params=params
        )

        if return_login:
            return [
                {"login": c.get("login"), "contributions": c.get("contributions")}
                for c in response
                if c.get("type") == "User" and c.get("login")
            ]
        return response


#: The keyword fields ``update_organization_repository`` accepts.
UPDATABLE_REPOSITORY_FIELDS = frozenset(
    inspect.signature(GitHubIntegration.update_organization_repository).parameters
) - {"self", "org", "repo_name", "accept"}

_NAME = r"[A-Za-z0-9_.-]+"


def organization_repository(org: str, repo_name: str) -> str:
    """``org/repo`` for a repository of ``org``, from ``repo`` or ``org/repo``.
    The name goes into the request path, so anything else is refused."""
    org, repo_name = org.strip(), repo_name.strip()
    owner, _, name = repo_name.rpartition("/")
    owner = owner or org
    if (
        not re.fullmatch(_NAME, owner)
        or not re.fullmatch(_NAME, name)
        or name in (".", "..")
        or owner in (".", "..")
    ):
        raise ValueError(f"Not a repository of {org!r}: {repo_name!r}")
    if owner.lower() != org.lower():
        raise ValueError(f"Repository {repo_name!r} is not in organization {org!r}")
    return f"{owner}/{name}"


def as_tools(configuration: GitHubIntegrationConfiguration):
    from langchain_core.tools import StructuredTool

    integration: GitHubIntegration = GitHubIntegration(configuration)

    class GetUserDetailsSchema(BaseModel):
        username: str = Field(
            ..., description="GitHub username of the user to fetch details for"
        )

    class CreateUserRepositorySchema(BaseModel):
        name: str = Field(..., description="Name of the repository to create")
        private: bool = Field(
            ..., description="Whether the repository should be private"
        )
        description: str = Field(..., description="Description of the repository")

    class GetRepositorySchema(BaseModel):
        repo_name: str = Field(
            ..., description="Full repository name in format 'owner/repo'"
        )

    class ListOrganizationRepositoriesSchema(BaseModel):
        org: str = Field(..., description="GitHub organization name")

    class CreateOrganizationRepositorySchema(BaseModel):
        org: str = Field(..., description="GitHub organization name")
        name: str = Field(..., description="Name of the repository to create")
        private: bool = Field(
            ..., description="Whether the repository should be private"
        )
        description: str = Field(..., description="Description of the repository")

    class UpdateOrganizationRepositorySchema(BaseModel):
        org: str = Field(..., description="GitHub organization name")
        repo_name: str = Field(
            ...,
            description="Repository name in the organization ('repo', or 'org/repo')",
        )
        data: dict = Field(
            ...,
            description="Fields to change, e.g. {'description': '...', "
            "'private': true, 'name': 'new-name'}. Allowed: "
            + ", ".join(sorted(UPDATABLE_REPOSITORY_FIELDS)),
        )

    async def update_organization_repository(
        org: str, repo_name: str, data: dict
    ) -> Any:
        unknown = sorted(set(data) - UPDATABLE_REPOSITORY_FIELDS)
        if unknown:
            raise ValueError(
                f"Unknown repository fields {unknown}; allowed: "
                + ", ".join(sorted(UPDATABLE_REPOSITORY_FIELDS))
            )
        owner, name = organization_repository(org, repo_name).split("/")
        return await integration.update_organization_repository(owner, name, **data)

    class ListRepositoryActivitiesSchema(BaseModel):
        repo_name: str = Field(
            ..., description="Full repository name in format 'owner/repo'"
        )

    class GetRepositoryContributorsSchema(BaseModel):
        repo_name: str = Field(
            ..., description="Full repository name in format 'owner/repo'"
        )

    class CreateIssueSchema(BaseModel):
        repo_name: str = Field(
            ..., description="Full repository name in format 'owner/repo'"
        )
        title: str = Field(..., description="Title of the issue")
        body: str = Field(..., description="Body of the issue")
        labels: list[str] = Field(..., description="Labels to apply to the issue")
        assignees: list[str] = Field(
            ..., description="Assignees to assign to the issue"
        )

    class GetIssueSchema(BaseModel):
        repo_name: str = Field(
            ..., description="Full repository name in format 'owner/repo'"
        )
        issue_id: str = Field(..., description="ID of the issue to fetch")

    class GetIssuesSchema(BaseModel):
        repo_name: str = Field(
            ..., description="Full repository name in format 'owner/repo'"
        )
        filter: str = Field(
            ...,
            description="Filter issues by: assigned, created, mentioned, subscribed, repos, all",
        )
        state: str = Field(..., description="Filter issues by state: open, closed, all")
        sort: str = Field(..., description="Sort issues by: created, updated, comments")
        direction: str = Field(..., description="Sort direction: asc, desc")
        limit: int = Field(..., description="Maximum number of issues to return")
        since: str = Field(
            ...,
            description="Only show results updated after timestamp (ISO 8601: YYYY-MM-DDTHH:MM:SSZ)",
        )
        labels: str = Field(
            ...,
            description="Comma-separated list of label names. Example: 'bug,ui,@high'",
        )

    class ListIssueCommentsSchema(BaseModel):
        repo_name: str = Field(
            ..., description="Full repository name in format 'owner/repo'"
        )
        sort: str = Field(
            ..., description="Property to sort results by: created, updated"
        )
        direction: str = Field(..., description="Sort direction: asc, desc")
        since: str = Field(
            ...,
            description="Only show results updated after timestamp (ISO 8601: YYYY-MM-DDTHH:MM:SSZ)",
        )
        per_page: int = Field(..., description="Number of results per page (max 100)")
        page: int = Field(..., description="Page number of results to fetch")

    class GetIssueCommentSchema(BaseModel):
        repo_name: str = Field(
            ..., description="Full repository name in format 'owner/repo'"
        )
        comment_id: int = Field(..., description="ID of the comment to fetch")

    class UpdateIssueCommentSchema(BaseModel):
        repo_name: str = Field(
            ..., description="Full repository name in format 'owner/repo'"
        )
        comment_id: int = Field(..., description="ID of the comment to update")
        body: str = Field(..., description="New body of the comment")

    class DeleteIssueCommentSchema(BaseModel):
        repo_name: str = Field(
            ..., description="Full repository name in format 'owner/repo'"
        )
        comment_id: int = Field(..., description="ID of the comment to delete")

    class CreateIssueCommentSchema(BaseModel):
        repo_name: str = Field(
            ..., description="Full repository name in format 'owner/repo'"
        )
        issue_number: int = Field(..., description="ID of the issue to comment on")
        body: str = Field(..., description="Body of the comment")

    class CreatePullRequestSchema(BaseModel):
        repo_name: str = Field(
            ..., description="Full repository name in format 'owner/repo'"
        )
        title: str = Field(..., description="Title of the pull request")
        body: str = Field(..., description="Body of the pull request")
        head: str = Field(..., description="Branch to merge into base")
        base: str = Field(..., description="Base branch to merge from")

    class ListAssigneesSchema(BaseModel):
        repo_name: str = Field(
            ..., description="Full repository name in format 'owner/repo'"
        )

    class CheckAssigneePermissionSchema(BaseModel):
        repo_name: str = Field(
            ..., description="Full repository name in format 'owner/repo'"
        )
        issue_number: int = Field(
            ..., description="ID of the issue to check assignee permission for"
        )
        assignee: str = Field(..., description="Username of the assignee to check")

    class AddAssigneesToIssueSchema(BaseModel):
        repo_name: str = Field(
            ..., description="Full repository name in format 'owner/repo'"
        )
        issue_number: int = Field(
            ..., description="ID of the issue to add assignees to"
        )
        assignees: list[str] = Field(
            ..., description="Usernames of people to assign this issue to"
        )

    class RemoveAssigneesFromIssueSchema(BaseModel):
        repo_name: str = Field(
            ..., description="Full repository name in format 'owner/repo'"
        )
        issue_number: int = Field(
            ..., description="ID of the issue to remove assignees from"
        )
        assignees: list[str] = Field(
            ..., description="Usernames of assignees to remove from the issue"
        )

    class ListRepositorySecretsSchema(BaseModel):
        repo_name: str = Field(
            ..., description="Full repository name in format 'owner/repo'"
        )

    class GetRepositorySecretSchema(BaseModel):
        repo_name: str = Field(
            ..., description="Full repository name in format 'owner/repo'"
        )
        secret_name: str = Field(..., description="Name of the secret")

    class ListRepositoryContributorsSchema(BaseModel):
        repo_name: str = Field(
            ..., description="Full repository name in format 'owner/repo'"
        )

    return [
        StructuredTool(
            name="github_get_user_details",
            description="Get details about a GitHub user",
            coroutine=_tool(
                lambda username: integration.get_user_details(username),
                GetUserDetailsSchema,
            ),
            args_schema=GetUserDetailsSchema,
        ),
        StructuredTool(
            name="github_create_user_repository",
            description="Create a new repository for the user",
            coroutine=_tool(
                lambda name, private, description: integration.create_user_repository(
                    name, private, description
                ),
                CreateUserRepositorySchema,
            ),
            args_schema=CreateUserRepositorySchema,
        ),
        StructuredTool(
            name="github_get_repository_details",
            description="Get details about a GitHub repository",
            coroutine=_tool(
                lambda repo_name: integration.get_repository_details(repo_name),
                GetRepositorySchema,
            ),
            args_schema=GetRepositorySchema,
        ),
        StructuredTool(
            name="github_list_organization_repositories",
            description="Lists repositories for the specified organization in GitHub",
            coroutine=_tool(
                lambda org: integration.list_organization_repositories(
                    org, return_list=True
                ),
                ListOrganizationRepositoriesSchema,
            ),
            args_schema=ListOrganizationRepositoriesSchema,
        ),
        StructuredTool(
            name="github_create_organization_repository",
            description="Create a new repository for an organization",
            coroutine=_tool(
                lambda org, name, private, description: (
                    integration.create_organization_repository(
                        org, name, private, description
                    )
                ),
                CreateOrganizationRepositorySchema,
            ),
            args_schema=CreateOrganizationRepositorySchema,
        ),
        StructuredTool(
            name="github_update_organization_repository",
            description="Update a repository for an organization",
            coroutine=_tool(
                update_organization_repository,
                UpdateOrganizationRepositorySchema,
            ),
            args_schema=UpdateOrganizationRepositorySchema,
        ),
        StructuredTool(
            name="github_list_repository_activities",
            description="Get a list of activities for the specified repository",
            coroutine=_tool(
                lambda repo_name: integration.list_repository_activities(repo_name),
                ListRepositoryActivitiesSchema,
            ),
            args_schema=ListRepositoryActivitiesSchema,
        ),
        StructuredTool(
            name="github_get_repository_contributors",
            description="Get a list of contributors for the specified repository",
            coroutine=_tool(
                lambda repo_name: integration.get_repository_contributors(repo_name),
                GetRepositoryContributorsSchema,
            ),
            args_schema=GetRepositoryContributorsSchema,
        ),
        StructuredTool(
            name="github_create_issue",
            description="Create an issue in the specified repository",
            coroutine=_tool(
                lambda repo_name, title, body, labels, assignees: (
                    integration.create_issue(repo_name, title, body, labels, assignees)
                ),
                CreateIssueSchema,
            ),
            args_schema=CreateIssueSchema,
        ),
        StructuredTool(
            name="github_get_issue",
            description="Get an issue from a repository",
            coroutine=_tool(
                lambda repo_name, issue_id: integration.get_issue(repo_name, issue_id),
                GetIssueSchema,
            ),
            args_schema=GetIssueSchema,
        ),
        StructuredTool(
            name="github_list_issues",
            description="Get issues from a repository",
            coroutine=_tool(
                lambda repo_name, filter, state, sort, direction, limit, since, labels: (
                    integration.list_issues(
                        repo_name, filter, state, sort, direction, limit, since, labels
                    )
                ),
                GetIssuesSchema,
            ),
            args_schema=GetIssuesSchema,
        ),
        StructuredTool(
            name="github_list_issue_comments",
            description="Get comments on an issue or pull request",
            coroutine=_tool(
                lambda repo_name, sort, direction, since, per_page, page: (
                    integration.list_issue_comments(
                        repo_name, sort, direction, since, per_page, page
                    )
                ),
                ListIssueCommentsSchema,
            ),
            args_schema=ListIssueCommentsSchema,
        ),
        StructuredTool(
            name="github_get_issue_comment",
            description="Get a comment on an issue or pull request",
            coroutine=_tool(
                lambda repo_name, comment_id: integration.get_issue_comment(
                    repo_name, comment_id
                ),
                GetIssueCommentSchema,
            ),
            args_schema=GetIssueCommentSchema,
        ),
        StructuredTool(
            name="github_update_issue_comment",
            description="Update a comment on an issue or pull request",
            coroutine=_tool(
                lambda repo_name, comment_id, body: integration.update_issue_comment(
                    repo_name, comment_id, body
                ),
                UpdateIssueCommentSchema,
            ),
            args_schema=UpdateIssueCommentSchema,
        ),
        StructuredTool(
            name="github_delete_issue_comment",
            description="Delete a comment on an issue or pull request",
            coroutine=_tool(
                lambda repo_name, comment_id: integration.delete_issue_comment(
                    repo_name, comment_id
                ),
                DeleteIssueCommentSchema,
            ),
            args_schema=DeleteIssueCommentSchema,
        ),
        StructuredTool(
            name="github_create_issue_comment",
            description="Create a comment on an issue or pull request",
            coroutine=_tool(
                lambda repo_name, issue_number, body: integration.create_issue_comment(
                    repo_name, issue_number, body
                ),
                CreateIssueCommentSchema,
            ),
            args_schema=CreateIssueCommentSchema,
        ),
        StructuredTool(
            name="github_create_pull_request",
            description="Create a pull request in the specified repository",
            coroutine=_tool(
                lambda repo_name, title, body, head, base: (
                    integration.create_pull_request(repo_name, title, body, head, base)
                ),
                CreatePullRequestSchema,
            ),
            args_schema=CreatePullRequestSchema,
        ),
        StructuredTool(
            name="github_list_assignees",
            description="Get a list of assignees for the specified repository",
            coroutine=_tool(
                lambda repo_name: integration.list_assignees(repo_name),
                ListAssigneesSchema,
            ),
            args_schema=ListAssigneesSchema,
        ),
        StructuredTool(
            name="github_check_assignee_permission",
            description="Check if a user can be assigned to a specific issue",
            coroutine=_tool(
                lambda repo_name, issue_number, assignee: (
                    integration.check_assignee_permission(
                        repo_name, issue_number, assignee
                    )
                ),
                CheckAssigneePermissionSchema,
            ),
            args_schema=CheckAssigneePermissionSchema,
        ),
        StructuredTool(
            name="github_add_assignees_to_issue",
            description="Add assignees to an issue",
            coroutine=_tool(
                lambda repo_name, issue_number, assignees: (
                    integration.add_assignees_to_issue(
                        repo_name, issue_number, assignees
                    )
                ),
                AddAssigneesToIssueSchema,
            ),
            args_schema=AddAssigneesToIssueSchema,
        ),
        StructuredTool(
            name="github_remove_assignees_from_issue",
            description="Remove assignees from an issue",
            coroutine=_tool(
                lambda repo_name, issue_number, assignees: (
                    integration.remove_assignees_from_issue(
                        repo_name, issue_number, assignees
                    )
                ),
                RemoveAssigneesFromIssueSchema,
            ),
            args_schema=RemoveAssigneesFromIssueSchema,
        ),
        StructuredTool(
            name="github_list_repository_secrets",
            description="List all secrets available in a GitHub repository without revealing their encrypted values",
            coroutine=_tool(
                lambda repo_name: integration.list_repository_secrets(repo_name),
                ListRepositorySecretsSchema,
            ),
            args_schema=ListRepositorySecretsSchema,
        ),
        StructuredTool(
            name="github_get_repository_secret",
            description="Get a secret from a GitHub repository",
            coroutine=_tool(
                lambda repo_name, secret_name: integration.get_repository_secret(
                    repo_name, secret_name
                ),
                GetRepositorySecretSchema,
            ),
            args_schema=GetRepositorySecretSchema,
        ),
        StructuredTool(
            name="github_list_repository_contributors",
            description="List contributors to a GitHub repository",
            coroutine=_tool(
                lambda repo_name: integration.list_repository_contributors(
                    repo_name, return_login=True
                ),
                ListRepositoryContributorsSchema,
            ),
            args_schema=ListRepositoryContributorsSchema,
        ),
    ]
