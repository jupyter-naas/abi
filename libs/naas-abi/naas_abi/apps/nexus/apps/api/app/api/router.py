"""
Main API router that aggregates all endpoint routers.
"""

from fastapi import APIRouter
from naas_abi.apps.nexus.apps.api.app.api.endpoints import (
    admin,
    analytics,
    graph,
    ontology,
    organizations,
    search,
    secrets,
    speech,
    transcribe,
    view,
    websocket,
)
from naas_abi.apps.nexus.apps.api.app.services.accounts.handlers import router as accounts_router
from naas_abi.apps.nexus.apps.api.app.services.agent_logins.handlers import (
    router as agent_logins_router,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.handlers import (
    mcp_router as agent_sessions_mcp_router,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.handlers import (
    profiles_router as agent_profiles_router,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.handlers import (
    router as agent_sessions_router,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.handlers import (
    sandbox_policy_router as agent_sandbox_policy_router,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.handlers import (
    stop_router as agent_stop_router,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.handlers import (
    terminal_router as agent_terminal_router,
)
from naas_abi.apps.nexus.apps.api.app.services.agents.handlers import router as agents_router
from naas_abi.apps.nexus.apps.api.app.services.api_keys.handlers import router as api_keys_router
from naas_abi.apps.nexus.apps.api.app.services.apps.handlers import router as apps_router
from naas_abi.apps.nexus.apps.api.app.services.apps.projects.handlers import (
    router as app_projects_router,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.handlers import router as auth_router
from naas_abi.apps.nexus.apps.api.app.services.chat.handlers import router as chat_router
from naas_abi.apps.nexus.apps.api.app.services.code_review.handlers import (
    router as code_review_router,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.handlers import (
    router as coding_environment_router,
)
from naas_abi.apps.nexus.apps.api.app.services.datasets.handlers import (
    router as datasets_router,
)
from naas_abi.apps.nexus.apps.api.app.services.documents.handlers import (
    router as documents_router,
)
from naas_abi.apps.nexus.apps.api.app.services.drives.handlers import router as drives_router
from naas_abi.apps.nexus.apps.api.app.services.feature_access.handlers import (
    org_router as org_feature_access_router,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access.handlers import (
    platform_router as platform_feature_access_router,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access.handlers import (
    router as feature_access_router,
)
from naas_abi.apps.nexus.apps.api.app.services.files.handlers import router as files_router
from naas_abi.apps.nexus.apps.api.app.services.github_link.handlers import (
    router as github_link_router,
)
from naas_abi.apps.nexus.apps.api.app.services.home_widgets.handlers import (
    router as home_widgets_router,
)
from naas_abi.apps.nexus.apps.api.app.services.iam_admin.handlers import (
    router as iam_admin_router,
)
from naas_abi.apps.nexus.apps.api.app.services.invites.adapters.primary.invites__primary_adapter__FastAPI import (  # noqa: E501
    idp_groups_router,
    invitations_router,
)
from naas_abi.apps.nexus.apps.api.app.services.languages.handlers import router as languages_router
from naas_abi.apps.nexus.apps.api.app.services.machines.handlers import (
    router as machines_router,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.basemaps.handlers import (
    router as maps_basemaps_router,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.catalog.handlers import (
    router as maps_catalog_router,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.feed_layers.handlers import (
    router as maps_feed_layers_router,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.layouts.handlers import (
    router as maps_layouts_router,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.permissions.handlers import (
    router as maps_permissions_router,
)
from naas_abi.apps.nexus.apps.api.app.services.modules.handlers import router as modules_router
from naas_abi.apps.nexus.apps.api.app.services.notifications.handlers import (
    router as notifications_router,
)
from naas_abi.apps.nexus.apps.api.app.services.oidc.adapters.primary.oidc__primary_adapter__FastAPI import (  # noqa: E501
    router as oidc_router,
)
from naas_abi.apps.nexus.apps.api.app.services.openai_gateway.handlers import (
    router as openai_gateway_router,
)
from naas_abi.apps.nexus.apps.api.app.services.orchestrations.handlers import (
    router as workspace_orchestrations_router,
)
from naas_abi.apps.nexus.apps.api.app.services.platform.handlers import (
    router as platform_router,
)
from naas_abi.apps.nexus.apps.api.app.services.providers.handlers import router as providers_router
from naas_abi.apps.nexus.apps.api.app.services.sheets.handlers import router as sheets_router
from naas_abi.apps.nexus.apps.api.app.services.skills.handlers import router as skills_router
from naas_abi.apps.nexus.apps.api.app.services.slides.handlers import router as slides_router
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.handlers import router as sysadmin_router
from naas_abi.apps.nexus.apps.api.app.services.tenant.handlers import router as tenant_router
from naas_abi.apps.nexus.apps.api.app.services.vectors.handlers import (
    router as vectors_router,
)
from naas_abi.apps.nexus.apps.api.app.services.view_as.adapters.primary.view_as__primary_adapter__FastAPI import (  # noqa: E501
    router as view_as_router,
)
from naas_abi.apps.nexus.apps.api.app.services.work.handlers import router as work_router
from naas_abi.apps.nexus.apps.api.app.services.workflows.handlers import (
    router as workflows_router,
)
from naas_abi.apps.nexus.apps.api.app.services.workflows.handlers import (
    workspace_router as workspace_workflows_router,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.handlers import (
    router as workspace_activity_router,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_move.handlers import (
    router as workspace_move_router,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.handlers import (
    router as workspaces_router,
)

api_router = APIRouter()

# Include endpoint routers
api_router.include_router(auth_router, prefix="/auth", tags=["auth"])
# Personal API keys and their token endpoint: session-only, like the account.
api_router.include_router(api_keys_router, prefix="/iam", tags=["iam"])
# The IAM admin pages: policies, attachments, groups, service accounts, approvals.
api_router.include_router(iam_admin_router, prefix="/iam/admin", tags=["iam-admin"])
# View as another person, read-only: session only like the rest of /iam.
api_router.include_router(view_as_router, prefix="/iam/view-as", tags=["iam-view-as"])
# Sign-in through the engine's identity providers, next to the built-in login.
api_router.include_router(oidc_router, prefix="/auth/oidc", tags=["auth"])
api_router.include_router(organizations.router, prefix="/organizations", tags=["organizations"])
api_router.include_router(
    organizations.public_router, prefix="/organizations", tags=["organizations-public"]
)
api_router.include_router(workspaces_router, prefix="/workspaces", tags=["workspaces"])
# The workspace's recent changes (the Activity panel), each shown to who may read it.
api_router.include_router(workspace_activity_router, prefix="/workspaces", tags=["workspaces"])
api_router.include_router(home_widgets_router, prefix="/workspaces", tags=["workspaces"])
# A workspace's move to another organization: the plan, then the move (#1859).
api_router.include_router(workspace_move_router, prefix="/workspaces", tags=["workspaces"])
# Workspace settings › Features and › Files, and the offer ("<W> access") of the policy page.
api_router.include_router(feature_access_router, prefix="/workspaces", tags=["workspaces"])
api_router.include_router(platform_feature_access_router, prefix="/platform", tags=["platform"])
# Organization › Access › Features, Services and Modules: the same on "<O> access".
api_router.include_router(
    org_feature_access_router, prefix="/organizations", tags=["organizations"]
)
# Invitations through the engine's identity providers, and IdP groups bound to roles.
api_router.include_router(invitations_router, prefix="/invitations", tags=["invitations"])
api_router.include_router(idp_groups_router, prefix="/idp-groups", tags=["invitations"])
api_router.include_router(chat_router, prefix="/chat", tags=["chat"])
api_router.include_router(
    coding_environment_router, prefix="/coding-environments", tags=["coding-environments"]
)
# Agent sessions (the core agent_session service): behind the feature agent_session.
# The MCP route, the profiles, the sandbox policies and the stop of all agents first:
# /agent-sessions/mcp, /agent-sessions/profiles, /agent-sessions/access-requests,
# /agent-sessions/agents-stop and /agent-sessions/live are never read as a session id.
api_router.include_router(
    agent_sessions_mcp_router, prefix="/agent-sessions", tags=["agent-sessions"]
)
api_router.include_router(agent_profiles_router, prefix="/agent-sessions", tags=["agent-sessions"])
api_router.include_router(
    agent_sandbox_policy_router, prefix="/agent-sessions", tags=["agent-sessions"]
)
api_router.include_router(agent_stop_router, prefix="/agent-sessions", tags=["agent-sessions"])
api_router.include_router(agent_sessions_router, prefix="/agent-sessions", tags=["agent-sessions"])
# The terminal of a taken-over session: a WebSocket that signs in with the session cookie.
api_router.include_router(agent_terminal_router, prefix="/agent-sessions", tags=["agent-sessions"])
api_router.include_router(machines_router, prefix="/machines", tags=["machines"])
# A person's own logins (Account › Logins): behind the feature agent_session_logins.
api_router.include_router(agent_logins_router, prefix="/agent-logins", tags=["agent-logins"])
# The workspace's GitHub link and Publish (#2210), settings of the code section.
api_router.include_router(github_link_router, prefix="/github-link", tags=["coding-environments"])
api_router.include_router(slides_router, prefix="/slides", tags=["slides"])
api_router.include_router(documents_router, prefix="/documents", tags=["documents"])
api_router.include_router(sheets_router, prefix="/sheets", tags=["sheets"])
# Work (the core work service): projects, the board, tasks and workflows, behind the feature work.
api_router.include_router(work_router, prefix="/work", tags=["work"])
api_router.include_router(openai_gateway_router, prefix="/v1", tags=["openai"])
api_router.include_router(code_review_router, prefix="/code-review", tags=["code-review"])
api_router.include_router(platform_router, prefix="/platform", tags=["platform"])
# Platform Settings > Drives: the storage backends, read-only.
api_router.include_router(drives_router, prefix="/platform/drives", tags=["platform"])
api_router.include_router(search.router, prefix="/search", tags=["search"])
api_router.include_router(ontology.router, prefix="/ontology", tags=["ontology"])
api_router.include_router(graph.router, prefix="/graph", tags=["graph"])
api_router.include_router(view.router, prefix="/view", tags=["view"])
api_router.include_router(agents_router, prefix="/agents", tags=["agents"])
api_router.include_router(skills_router, prefix="/skills", tags=["skills"])
api_router.include_router(modules_router, prefix="/modules", tags=["modules"])
api_router.include_router(apps_router, prefix="/apps", tags=["apps"])
api_router.include_router(app_projects_router, prefix="/app-projects", tags=["app-projects"])
api_router.include_router(files_router, prefix="/files", tags=["files"])
api_router.include_router(maps_layouts_router, prefix="/maps/layouts", tags=["maps"])
# Feeds are the layout records; /maps/feeds is the name the UI uses.
api_router.include_router(maps_layouts_router, prefix="/maps/feeds", tags=["maps"])
api_router.include_router(maps_feed_layers_router, prefix="/maps/feed-layers", tags=["maps"])
api_router.include_router(maps_basemaps_router, prefix="/maps/basemaps", tags=["maps"])
api_router.include_router(maps_catalog_router, prefix="/maps/catalog", tags=["maps"])
api_router.include_router(maps_permissions_router, prefix="/maps/permissions", tags=["maps"])
api_router.include_router(datasets_router, prefix="/datasets", tags=["datasets"])
api_router.include_router(vectors_router, prefix="/vectors", tags=["vectors"])
api_router.include_router(secrets.router, prefix="/secrets", tags=["secrets"])
api_router.include_router(providers_router, prefix="/providers", tags=["providers"])
api_router.include_router(websocket.router, prefix="/websocket", tags=["websocket"])
api_router.include_router(tenant_router, prefix="/tenant", tags=["tenant"])
# The signed-in user's inbox, switches and push devices (404 while not offered).
api_router.include_router(notifications_router, prefix="/notifications", tags=["notifications"])
# Platform Settings > Language: the web app's languages, and the texts changed over its catalogs.
api_router.include_router(languages_router, prefix="/languages", tags=["languages"])
api_router.include_router(transcribe.router, prefix="/transcribe", tags=["transcribe"])
api_router.include_router(speech.router, prefix="/speech", tags=["speech"])
api_router.include_router(analytics.router, prefix="/analytics", tags=["analytics"])
api_router.include_router(analytics.usage_router, prefix="/auth", tags=["analytics"])
# Analytics of an organization and of a workspace (their settings' Analytics section).
api_router.include_router(
    analytics.organization_router, prefix="/organizations", tags=["analytics"]
)
api_router.include_router(analytics.workspace_router, prefix="/workspaces", tags=["analytics"])
api_router.include_router(admin.router, prefix="/admin", tags=["admin"])
# Platform Settings > Analytics: the same figures over every organization.
api_router.include_router(analytics.platform_router, prefix="/admin", tags=["analytics"])
# Platform Settings > Users: every account and its lifecycle.
api_router.include_router(accounts_router, prefix="/admin/users", tags=["admin"])
api_router.include_router(sysadmin_router, prefix="/admin/system", tags=["sysadmin"])
api_router.include_router(workflows_router, prefix="/workflows", tags=["workflows"])
api_router.include_router(
    workspace_workflows_router, prefix="/workspaces/{workspace_id}/workflows", tags=["workflows"]
)
api_router.include_router(
    workspace_orchestrations_router,
    prefix="/workspaces/{workspace_id}/orchestrations",
    tags=["orchestrations"],
)
