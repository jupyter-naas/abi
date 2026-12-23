from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from naas_abi.apps.nexus.apps.api.app.models import (
    AgentConfigModel,
    AppConfigModel,
    OrganizationModel,
    UserModel,
    WorkspaceModel,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import given_graphs
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    CONTAINER_DEFAULTS,
    _as_api,
    organization_chain,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    in_offer_form,
    offer_of,
    within_organization,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.port import (
    IdentityAgentConfig,
    IdentityAppConfig,
    IdentityMembership,
    IdentityOffer,
    IdentityOrganization,
    IdentityOrganizationMembership,
    IdentitySnapshot,
    IdentitySourcePort,
    IdentityUser,
    IdentityWorkspace,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

# Branding and settings columns carried into the graph as data properties.
ORGANIZATION_PROFILE_COLUMNS = (
    "logo_url",
    "logo_rectangle_url",
    "logo_emoji",
    "primary_color",
    "accent_color",
    "background_color",
    "font_family",
    "font_url",
    "login_card_max_width",
    "login_card_padding",
    "login_card_color",
    "login_text_color",
    "login_input_color",
    "login_border_radius",
    "login_bg_image_url",
    "show_terms_footer",
    "show_powered_by",
    "login_footer_text",
    "secondary_logo_url",
    "show_logo_separator",
    "default_theme",
)
WORKSPACE_SETTING_COLUMNS = (
    "logo_url",
    "logo_emoji",
    "primary_color",
    "accent_color",
    "background_color",
    "background_image_url",
    "sidebar_color",
    "font_family",
    "coding_default_repo_id",
)


def _columns(model: Any, names: tuple[str, ...]) -> dict[str, Any]:
    return {name: getattr(model, name, None) for name in names}


def offer_in_graph(workspace_id: str, offer: Any) -> IdentityOffer:
    """A workspace's offer (``workspace_offer.Offer``) as the graphs say it."""
    graphs = given_graphs.config_of(offer)
    return IdentityOffer(
        workspace_id=workspace_id,
        features=tuple(sorted(offer.features)),
        agents=tuple(sorted(offer.agents)),
        apps=tuple(sorted(offer.apps)),
        ontologies=tuple(sorted(offer.ontology_refs())),
        models=tuple(sorted(offer.models)),
        graphs=tuple(sorted({*graphs.read, *graphs.write, *graphs.organization})),
        every_graph=graphs.read_all,
    )


def offered(chain: Sequence[Any], container: str) -> Any:
    """What a workspace (at ``container``) gives its people to use (``Offer``), from the
    documents of its "<W> access" and of the policies above it, nearest first: its offer,
    less what its organization refuses. None when "<W> access" is no allow-list yet:
    nothing is said."""
    if not chain or not in_offer_form(chain[0]):
        return None
    return within_organization(offer_of(chain[0]), chain[1:], container, name_wildcards=False)


async def _offers(containers: dict[str, str]) -> list[IdentityOffer]:
    """Each workspace's offer (``containers``: by id, where it is)."""
    records = {ws: await CONTAINER_DEFAULTS.record_of(at) for ws, at in containers.items()}

    def read(iam: Any) -> list[IdentityOffer]:
        found = []
        for workspace_id, record in records.items():
            chain = organization_chain(iam, record.access_policy_id if record else None)
            offer = offered(chain, containers[workspace_id])
            if offer is not None:
                found.append(offer_in_graph(workspace_id, offer))
        return found

    return await run_in_threadpool(lambda: _as_api(read))


class IdentitySourceSecondaryAdapterPostgres(IdentitySourcePort):
    def __init__(self, db: AsyncSession):
        self.db = db

    async def _all(self, model: Any, *order_by: Any) -> list[Any]:
        result = await self.db.execute(select(model).order_by(*order_by))
        return list(result.scalars().all())

    async def load_snapshot(self) -> IdentitySnapshot:
        users = await self._all(UserModel, UserModel.created_at, UserModel.id)
        organizations = await self._all(
            OrganizationModel, OrganizationModel.created_at, OrganizationModel.id
        )
        workspaces = await self._all(WorkspaceModel, WorkspaceModel.created_at, WorkspaceModel.id)
        apps = await self._all(AppConfigModel, AppConfigModel.workspace_id, AppConfigModel.app_id)
        # Each workspace's default agent only. Every workspace has a row per agent the
        # engine knows (115 workspaces x 220 agents = 25k rows on one install), and who
        # may use an agent is IAM's, not these rows': mirroring them all made the graph
        # 100k+ triples, rewritten on every identity change.
        agents = list(
            (
                await self.db.execute(
                    select(AgentConfigModel)
                    .where(AgentConfigModel.is_default != 0)
                    .order_by(AgentConfigModel.workspace_id, AgentConfigModel.id)
                )
            )
            .scalars()
            .all()
        )

        # The rows are read: end the read before asking IAM, which takes a while on a
        # large install, so the sync holds no pooled connection meanwhile. Detached
        # first, the rows keep what they loaded whatever the session expires.
        self.db.expunge_all()
        await self.db.rollback()

        # Roles are IAM's: the graph mirrors its attachments, never the old rows.
        # The organization's directory: its members, and whoever holds a role only
        # in one of its workspaces (linked to it, with no org role).
        directories = await MEMBERSHIPS.org_directories()
        organization_members = [
            (org, member) for org in organizations for member in directories.get(org.id, [])
        ]
        # Every workspace's members in one pass over the roles' attachments (one per
        # workspace was 115 passes on one install, each over every attachment).
        containers = {
            workspace.id: workspace_container(workspace.organization_id, workspace.id)
            for workspace in workspaces
        }
        held = await MEMBERSHIPS.members_of(list(containers.values()))
        members = [
            (workspace, member)
            for workspace in workspaces
            for member in held.get(containers[workspace.id], [])
        ]
        offers = await _offers(containers)
        platform_admins = {u.id for u in users if await AUTHZ.allowed("ManageSystem", user=u.id)}

        return IdentitySnapshot(
            users=[
                IdentityUser(
                    id=u.id,
                    name=u.name,
                    email=u.email,
                    created_at=u.created_at,
                    avatar=u.avatar,
                    organization=u.organization,
                    job_title=u.job_title,
                    bio=u.bio,
                    is_superadmin=u.id in platform_admins,
                )
                for u in users
            ],
            organizations=[
                IdentityOrganization(
                    id=o.id,
                    name=o.name,
                    slug=o.slug,
                    owner_id=o.owner_id,
                    created_at=o.created_at,
                    profile=_columns(o, ORGANIZATION_PROFILE_COLUMNS),
                )
                for o in organizations
            ],
            organization_memberships=[
                IdentityOrganizationMembership(
                    id=f"member-{org.id}-{m.user_id}",
                    organization_id=org.id,
                    user_id=m.user_id,
                    role=m.role,
                    created_at=m.since,
                )
                for org, m in organization_members
            ],
            workspaces=[
                IdentityWorkspace(
                    id=w.id,
                    name=w.name,
                    slug=w.slug,
                    owner_id=w.owner_id,
                    organization_id=w.organization_id,
                    created_at=w.created_at,
                    settings=_columns(w, WORKSPACE_SETTING_COLUMNS),
                )
                for w in workspaces
            ],
            memberships=[
                IdentityMembership(
                    id=f"member-{w.id}-{m.user_id}",
                    workspace_id=w.id,
                    user_id=m.user_id,
                    role=m.role,
                    created_at=m.since,
                )
                for w, m in members
            ],
            app_configs=[
                IdentityAppConfig(workspace_id=a.workspace_id, app_id=a.app_id) for a in apps
            ],
            agent_configs=[
                IdentityAgentConfig(
                    id=a.id,
                    workspace_id=a.workspace_id,
                    name=a.name,
                    class_name=a.class_name,
                    module_path=a.module_path,
                    model_id=a.model_id,
                    provider=a.provider,
                    is_default=bool(a.is_default),
                )
                for a in agents
            ],
            offers=offers,
        )
