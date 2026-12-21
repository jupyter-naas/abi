"""GitHub GraphQL API (projects), async, on ``naas_abi_sdk`` only.

Port of ``naas_abi_marketplace.applications.github.integrations``: same
methods and tool names. GraphQL errors come back as ``{"error": ...}`` as
before; HTTP errors raise ``IntegrationConnectionError``.

The paged reads of the daily collection (``iter_repository_pull_requests``,
``iter_project_items``) go through ``query_data``, which raises instead: a
GraphQL error is an ``IntegrationConnectionError``, a rate limit (HTTP, or
a ``RATE_LIMITED`` error) a ``GitHubRateLimitError``.
"""

import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from naas_abi_apps.common.agents import schema_tool as _tool
from naas_abi_apps.common.http import HttpConfiguration, request
from naas_abi_apps.github.integrations.GitHubIntegration import (
    GitHubRateLimitError,
    rate_limit_error,
    request_error,
)
from naas_abi_sdk.integration import Integration, IntegrationConnectionError
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

# The pull requests of a repository, the most recently updated first.
PULL_REQUESTS_QUERY = """
query($owner: String!, $name: String!, $first: Int!, $after: String) {
    repository(owner: $owner, name: $name) {
        pullRequests(
            first: $first
            after: $after
            orderBy: {field: UPDATED_AT, direction: DESC}
        ) {
            pageInfo { hasNextPage endCursor }
            nodes {
                id
                number
                title
                body
                state
                isDraft
                mergedAt
                headRefName
                baseRefName
                author { login }
                createdAt
                updatedAt
                closedAt
                url
                labels(first: 50) { nodes { name } }
                assignees(first: 20) { nodes { login } }
                closingIssuesReferences(first: 50) {
                    nodes { number repository { nameWithOwner } }
                }
            }
        }
    }
}
"""

_FIELD_NAME = "field { ... on ProjectV2FieldCommon { name } }"

# The items of an organization's project board, with their field values.
PROJECT_ITEMS_QUERY = f"""
query($org: String!, $number: Int!, $first: Int!, $after: String) {{
    organization(login: $org) {{
        projectV2(number: $number) {{
            title
            items(first: $first, after: $after) {{
                pageInfo {{ hasNextPage endCursor }}
                nodes {{
                    id
                    type
                    createdAt
                    updatedAt
                    content {{
                        __typename
                        ... on Issue {{
                            number title repository {{ nameWithOwner }}
                        }}
                        ... on PullRequest {{
                            number title repository {{ nameWithOwner }}
                        }}
                        ... on DraftIssue {{ title }}
                    }}
                    fieldValues(first: 50) {{
                        nodes {{
                            __typename
                            ... on ProjectV2ItemFieldSingleSelectValue {{
                                name {_FIELD_NAME}
                            }}
                            ... on ProjectV2ItemFieldIterationValue {{
                                title startDate {_FIELD_NAME}
                            }}
                            ... on ProjectV2ItemFieldTextValue {{
                                text {_FIELD_NAME}
                            }}
                            ... on ProjectV2ItemFieldDateValue {{
                                date {_FIELD_NAME}
                            }}
                            ... on ProjectV2ItemFieldNumberValue {{
                                number {_FIELD_NAME}
                            }}
                        }}
                    }}
                }}
            }}
        }}
    }}
}}
"""


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value)


@dataclass
class GitHubGraphqlIntegrationConfiguration(HttpConfiguration):
    """Configuration for Github GraphQL integration.

    Attributes:
        access_token (str): Github personal access token for authentication
        api_url (str): GraphQL API endpoint, defaults to https://api.github.com/graphql
    """

    access_token: str
    api_url: str = "https://api.github.com/graphql"


class GitHubGraphqlIntegration(Integration):
    """Github GraphQL API integration class.

    This integration provides methods to interact with Github's GraphQL API endpoints.
    """

    __configuration: GitHubGraphqlIntegrationConfiguration

    def __init__(self, configuration: GitHubGraphqlIntegrationConfiguration):
        """Initialize Github GraphQL client with access token."""
        super().__init__(configuration)
        self.__configuration = configuration

        self.headers = {
            "Authorization": f"Bearer {self.__configuration.access_token}",
            "Content-Type": "application/json",
        }

    async def execute_query(
        self, query: str, variables: dict | None = None
    ) -> dict[str, Any]:
        """Execute a GraphQL query against Github's API.

        Args:
            query (str): The GraphQL query to execute
            variables (Dict, optional): Variables for the GraphQL query

        Returns:
            Dict[str, Any]: The query response data

        Raises:
            IntegrationConnectionError: If the API request fails
        """
        response = await request(
            self.__configuration,
            "POST",
            self.__configuration.api_url,
            service="Github GraphQL",
            headers=self.headers,
            json={"query": query, "variables": variables},
        )
        result = response.json()
        if "errors" in result:
            logger.error("GraphQL query failed: %s", result["errors"])
            return {"error": result["errors"]}
        return result

    async def query_data(
        self, query: str, variables: dict | None = None
    ) -> dict[str, Any]:
        """The ``data`` of a GraphQL query; any failure raises.

        Raises:
            GitHubRateLimitError: GitHub refused it for its rate limit
            IntegrationConnectionError: another HTTP or GraphQL error
        """
        response = await request(
            self.__configuration,
            "POST",
            self.__configuration.api_url,
            service="Github GraphQL",
            headers=self.headers,
            json={"query": query, "variables": variables},
            raise_for_status=False,
        )
        limited = rate_limit_error(response, "GitHub GraphQL")
        if limited is not None:
            raise limited
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise request_error("Github GraphQL", exc) from None
        result = response.json()
        errors = result.get("errors") or []
        if any(error.get("type") == "RATE_LIMITED" for error in errors):
            raise GitHubRateLimitError(
                "GitHub GraphQL API rate limit reached: try again later"
            )
        if errors:
            messages = "; ".join(str(error.get("message", error)) for error in errors)
            raise IntegrationConnectionError(f"GitHub GraphQL query failed: {messages}")
        return result.get("data") or {}

    async def iter_repository_pull_requests(
        self,
        owner: str,
        name: str,
        since: datetime | None = None,
        per_page: int = 100,
    ) -> AsyncIterator[list[dict[str, Any]]]:
        """The pull requests of a repository, one page at a time, the most
        recently updated first; with ``since``, it stops at the first one
        updated before it (that one is left out).

        Args:
            owner (str): The repository owner
            name (str): The repository name
            since (datetime, optional): Only pull requests updated at or after it
            per_page (int, optional): Pull requests per page, at most 100

        Yields:
            list[dict]: The pull request nodes of one page
        """
        after: str | None = None
        while True:
            data = await self.query_data(
                PULL_REQUESTS_QUERY,
                {"owner": owner, "name": name, "first": per_page, "after": after},
            )
            repository = data.get("repository")
            if repository is None:
                raise IntegrationConnectionError(
                    f"GitHub repository {owner}/{name} not found or not readable"
                )
            connection = repository["pullRequests"]
            nodes = [node for node in connection["nodes"] if node]
            kept = nodes
            if since is not None:
                kept = []
                for node in nodes:
                    updated = _parse_time(node.get("updatedAt"))
                    if updated is not None and updated < since:
                        break
                    kept.append(node)
            if kept:
                yield kept
            if len(kept) < len(nodes) or not connection["pageInfo"]["hasNextPage"]:
                return
            after = connection["pageInfo"]["endCursor"]

    async def iter_project_items(
        self, organization: str, number: int, per_page: int = 100
    ) -> AsyncIterator[list[dict[str, Any]]]:
        """Every item of an organization's project board (ProjectV2), one page
        at a time, with its content and field values.

        Args:
            organization (str): The organization login name
            number (int): The project number

        Yields:
            list[dict]: The item nodes of one page
        """
        after: str | None = None
        while True:
            data = await self.query_data(
                PROJECT_ITEMS_QUERY,
                {
                    "org": organization,
                    "number": int(number),
                    "first": per_page,
                    "after": after,
                },
            )
            project = (data.get("organization") or {}).get("projectV2")
            if project is None:
                raise IntegrationConnectionError(
                    f"GitHub project {organization}#{number} not found or not readable"
                )
            connection = project["items"]
            nodes = [node for node in connection["nodes"] if node]
            if nodes:
                yield nodes
            if not connection["pageInfo"]["hasNextPage"]:
                return
            after = connection["pageInfo"]["endCursor"]

    async def get_project_node_id(
        self, organization: str, number: int
    ) -> dict[str, Any]:
        """Get the node ID of an organization project.

        Args:
            organization (str): The organization login name
            number (int): The project number

        Returns:
            str: The project node ID
        """
        query = """
        query($org: String!, $number: Int!) {
            organization(login: $org) {
                projectV2(number: $number) {
                    id
                }
            }
        }
        """
        variables = {"org": organization, "number": int(number)}
        return await self.execute_query(query, variables)

    async def get_project_details(self, project_node_id: str) -> dict[str, Any]:
        """Get detailed information about a GitHub Project.

        Args:
            project_node_id (str): The node ID of the GitHub Project

        Returns:
            Dict[str, Any]: Response containing project details including:
                - Basic project info (title, number, url)
                - Fields configuration
                - Items count

        Raises:
            IntegrationConnectionError: If the API request fails
        """
        query = """
        query($projectId: ID!) {
            node(id: $projectId) {
                ... on ProjectV2 {
                    id
                    title
                    number
                    url
                    shortDescription
                    public
                    closed
                    items(first: 0) {
                        totalCount
                    }
                    fields(first: 20) {
                        nodes {
                            ... on ProjectV2Field {
                                id
                                name
                                dataType
                            }
                            ... on ProjectV2IterationField {
                                id
                                name
                                configuration {
                                    iterations {
                                        id
                                        title
                                        duration
                                        startDate
                                    }
                                }
                            }
                            ... on ProjectV2SingleSelectField {
                                id
                                name
                                options {
                                    id
                                    name
                                }
                            }
                        }
                    }
                }
            }
        }
        """

        variables = {"projectId": project_node_id}
        return await self.execute_query(query, variables)

    async def get_current_iteration_id(self, project_node_id: str) -> str | None:
        """Get the ID of the current iteration in a GitHub Project.

        Args:
            project_node_id (str): The node ID of the GitHub Project

        Returns:
            str: The ID of the current iteration
            None: If no current iteration is found
            IntegrationConnectionError: If the API request fails

        """

        project_details = await self.get_project_details(project_node_id)

        # Get current date
        current_date = datetime.now(UTC)

        # Find iteration field and extract iterations
        iteration_field = next(
            (
                field
                for field in project_details["data"]["node"]["fields"]["nodes"]
                if field.get("configuration", {}).get("iterations")
            ),
            None,
        )

        if not iteration_field:
            return None

        iterations = iteration_field["configuration"]["iterations"]

        # Find current iteration based on start date and duration
        for iteration in iterations:
            start_date = datetime.strptime(iteration["startDate"], "%Y-%m-%d").replace(
                tzinfo=UTC
            )
            end_date = start_date + timedelta(days=iteration["duration"])
            if start_date <= current_date <= end_date:
                return iteration["id"]

        return None

    async def list_priorities(self, project_node_id: str) -> list[dict[str, Any]]:
        """List all priorities configured in a GitHub Project.

        Args:
            project_node_id (str): The node ID of the GitHub Project

        Returns:
            List[str]: List of formatted priority strings (name and ID)
            None: If no priority field is found
            IntegrationConnectionError: If the API request fails
        """
        project_details = await self.get_project_details(project_node_id)

        # Find priority field and extract priorities
        priority_field = next(
            (
                field
                for field in project_details["data"]["node"]["fields"]["nodes"]
                if field["name"] == "Priority"
            ),
            None,
        )

        if not priority_field:
            return []

        priorities = priority_field.get("options", [])
        return priorities

    async def get_project_fields(self, project_id: str) -> dict[str, Any]:
        """Get information about project fields in a GitHub Project.

        Args:
            project_id (str): The node ID of the GitHub Project

        Returns:
            dict: Response containing project field information including:
                - Regular fields with id and name
                - Iteration fields with id, name and iteration configuration
                - Single select fields with id, name and options
        """
        query = """
        query($projectId: ID!) {
            node(id: $projectId) {
                ... on ProjectV2 {
                    fields(first: 20) {
                        nodes {
                            ... on ProjectV2Field {
                                id
                                name
                            }
                            ... on ProjectV2IterationField {
                                id
                                name
                                configuration {
                                    iterations {
                                        startDate
                                        id
                                    }
                                }
                            }
                            ... on ProjectV2SingleSelectField {
                                id
                                name
                                options {
                                    id
                                    name
                                }
                            }
                        }
                    }
                }
            }
        }
        """

        variables = {"projectId": project_id}
        return await self.execute_query(query, variables)

    async def get_item_id_from_node_id(self, node_id: str) -> dict[str, Any]:
        """Retrieves a project item ID from a node ID using the GitHub GraphQL API.

        Args:
            node_id (str): The Node ID to look up

        Returns:
            Dict[str, Any]: Response data containing the project item information

        Raises:
            IntegrationConnectionError: If the API request fails
        """
        query = """
        query GetProjectItemFromNode($nodeId: ID!) {
            node(id: $nodeId) {
                ... on Issue {
                    projectItems(first: 1) {
                        nodes {
                            id
                            project {
                                id
                                title
                                number
                            }
                        }
                    }
                }
                ... on PullRequest {
                    projectItems(first: 1) {
                        nodes {
                            id
                            project {
                                id
                                title
                                number
                            }
                        }
                    }
                }
            }
        }
        """

        variables = {"nodeId": node_id}
        return await self.execute_query(query, variables)

    async def get_item_details(self, item_id: str) -> dict[str, Any]:
        """Retrieves a project item using its ID from the GitHub GraphQL API.

        Args:
            item_id (str): The Node ID of the project item

        Returns:
            Dict[str, Any]: Response data containing the project item details

        Raises:
            IntegrationConnectionError: If the API request fails
        """
        query = """
        query GetProjectItem($itemId: ID!) {
            node(id: $itemId) {
                ... on ProjectV2Item {
                    id
                    type
                    fieldValues(first: 20) {
                        nodes {
                            ... on ProjectV2ItemFieldTextValue {
                                text
                                field {
                                    ... on ProjectV2FieldCommon {
                                        name
                                    }
                                }
                            }
                            ... on ProjectV2ItemFieldDateValue {
                                date
                                field {
                                    ... on ProjectV2FieldCommon {
                                        name
                                    }
                                }
                            }
                            ... on ProjectV2ItemFieldSingleSelectValue {
                                name
                                field {
                                    ... on ProjectV2FieldCommon {
                                        name
                                    }
                                }
                            }
                            ... on ProjectV2ItemFieldNumberValue {
                                number
                                field {
                                    ... on ProjectV2FieldCommon {
                                        name
                                    }
                                }
                            }
                            ... on ProjectV2ItemFieldIterationValue {
                                title
                                startDate
                                duration
                                field {
                                    ... on ProjectV2FieldCommon {
                                        name
                                    }
                                }
                            }
                            ... on ProjectV2ItemFieldMilestoneValue {
                                milestone {
                                    title
                                    dueOn
                                }
                                field {
                                    ... on ProjectV2FieldCommon {
                                        name
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
        """

        variables = {"itemId": item_id}
        return await self.execute_query(query, variables)

    async def add_issue_to_project(
        self,
        project_node_id: str,
        issue_node_id: str,
        status_field_id: str | None = None,
        priority_field_id: str | None = None,
        iteration_field_id: str | None = None,
        status_option_id: str | None = None,
        priority_option_id: str | None = None,
        iteration_option_id: str | None = None,
    ) -> dict[str, Any]:
        """
        Associates an issue with a project using the GitHub GraphQL API and sets the status and priority fields.

        Args:
            project_node_id (str): The Node ID of the project (ProjectV2)
            issue_node_id (str): The Node ID of the issue
            status_field_id (str): The field ID for status (e.g., "PVTSSF_lADOBESWNM4AKRt3zgGZRV8")
            priority_field_id (str): The field ID for priority (e.g., "PVTSSF_lADOBESWNM4AKRt3zgGac0g")
            iteration_field_id (str): The field ID for iteration (e.g., "PVTIF_lADOBESWNM4AKRt3zgGZRc4")
            status_option_id (str): The option ID for status (e.g., "97363483" for "📥Inbox")
            priority_option_id (str): The option ID for priority (e.g., "82a23910" for "Urgent")
            iteration_option_id (str): The option ID for iteration (e.g., "6e296546" for "Iteration 42 - 2025")

        Returns:
            dict: Response data from the API
        """
        # First mutation: Add issue to project
        add_mutation = """
        mutation AddIssueToProject($projectId: ID!, $issueId: ID!) {
            addProjectV2ItemById(input: {
                projectId: $projectId
                contentId: $issueId
            }) {
                item {
                    id
                }
            }
        }
        """

        # Add issue to project
        variables = {"projectId": project_node_id, "issueId": issue_node_id}
        add_result = await self.execute_query(add_mutation, variables)

        # Get the item ID from the response
        item_id = add_result["data"]["addProjectV2ItemById"]["item"]["id"]

        # Optional mutation responses are initialized to None when not executed.
        status_result: dict[str, Any] | None = None
        priority_result: dict[str, Any] | None = None
        iteration_result: dict[str, Any] | None = None

        # Update status field if provided
        if status_field_id and status_option_id:
            status_mutation = """
            mutation UpdateStatus($projectId: ID!, $itemId: ID!, $fieldId: ID!, $optionId: String!) {
                updateProjectV2ItemFieldValue(input: {
                    projectId: $projectId
                    itemId: $itemId
                    fieldId: $fieldId
                    value: { singleSelectOptionId: $optionId }
                }) {
                    projectV2Item {
                        id
                    }
                }
            }
            """
            variables = {
                "projectId": project_node_id,
                "itemId": item_id,
                "fieldId": status_field_id,
                "optionId": status_option_id,
            }
            status_result = await self.execute_query(status_mutation, variables)

        # Update priority field if provided
        if priority_field_id and priority_option_id:
            priority_mutation = """
            mutation UpdatePriority($projectId: ID!, $itemId: ID!, $fieldId: ID!, $optionId: String!) {
                updateProjectV2ItemFieldValue(input: {
                    projectId: $projectId
                    itemId: $itemId
                    fieldId: $fieldId
                    value: { singleSelectOptionId: $optionId }
                }) {
                    projectV2Item {
                        id
                    }
                }
            }
            """
            variables = {
                "projectId": project_node_id,
                "itemId": item_id,
                "fieldId": priority_field_id,
                "optionId": priority_option_id,
            }
            priority_result = await self.execute_query(priority_mutation, variables)

        # Update iteration field if provided
        if iteration_field_id and iteration_option_id:
            iteration_mutation = """
            mutation UpdateIteration($projectId: ID!, $itemId: ID!, $fieldId: ID!, $optionId: String!) {
                updateProjectV2ItemFieldValue(input: {
                    projectId: $projectId
                    itemId: $itemId
                    fieldId: $fieldId
                    value: { iterationId: $optionId }
                }) {
                    projectV2Item {
                        id
                    }
                }
            }
            """
            variables = {
                "projectId": project_node_id,
                "itemId": item_id,
                "fieldId": iteration_field_id,
                "optionId": iteration_option_id,
            }
            iteration_result = await self.execute_query(iteration_mutation, variables)

        return {
            "add_result": add_result,
            "status_result": status_result,
            "priority_result": priority_result,
            "iteration_result": iteration_result,
        }


def as_tools(configuration: GitHubGraphqlIntegrationConfiguration):
    from langchain_core.tools import StructuredTool

    integration = GitHubGraphqlIntegration(configuration)

    class GetProjectNodeIdSchema(BaseModel):
        organization: str = Field(..., description="The organization login name")
        number: int = Field(..., description="The project number")

    class GetProjectDetailsSchema(BaseModel):
        project_node_id: str = Field(
            ..., description="The Node ID of the GitHub Project"
        )

    class ListPrioritiesSchema(BaseModel):
        project_node_id: str = Field(
            ..., description="The Node ID of the GitHub Project"
        )

    return [
        StructuredTool(
            name="githubgraphql_get_project_node_id",
            description="Get the node ID of an organization project in GitHub from its number.",
            coroutine=_tool(
                lambda organization, number: integration.get_project_node_id(
                    organization, number
                ),
                GetProjectNodeIdSchema,
            ),
            args_schema=GetProjectNodeIdSchema,
        ),
        StructuredTool(
            name="githubgraphql_get_project_details",
            description="Get detailed information about a GitHub Project including fields configuration and items count from its node ID.",
            coroutine=_tool(
                lambda project_node_id: integration.get_project_details(
                    project_node_id
                ),
                GetProjectDetailsSchema,
            ),
            args_schema=GetProjectDetailsSchema,
        ),
        StructuredTool(
            name="githubgraphql_list_priorities",
            description="List all priorities configured in a GitHub Project.",
            coroutine=_tool(
                lambda project_node_id: integration.list_priorities(project_node_id),
                ListPrioritiesSchema,
            ),
            args_schema=ListPrioritiesSchema,
        ),
    ]
