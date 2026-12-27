import { msg, type Message, type MessageKey } from '@/i18n/message';

/**
 * What each page of Settings is for, in a few words: the hover tip of its link in the Settings
 * column (`SettingsLevelsNav`), and the description under the title of the pages that have one.
 * One place for the texts (`access.kit.pageDescriptions`), so the same page reads the same at
 * every level, and in every language. Short fragments, no final period, as the dock's tips.
 */
const dm = (path: string): Message => msg(`access.kit.pageDescriptions.${path}` as MessageKey);

/** A workspace's pages, by link (`/settings/<page>`). */
export const WORKSPACE_PAGE_DESCRIPTIONS: Record<string, Message> = {
  '/settings/general': dm('workspace.general'),
  '/settings/users': dm('workspace.users'),
  '/settings/groups': dm('workspace.groups'),
  '/settings/analytics': dm('workspace.analytics'),
  '/settings/policies': dm('workspace.policies'),
  '/settings/features': dm('workspace.features'),
  '/settings/core-services': dm('workspace.core-services'),
  '/settings/modules': dm('workspace.modules'),
  '/settings/sandbox-policy': dm('workspace.sandbox-policy'),
  '/settings/agents': dm('workspace.agents'),
  '/settings/apps': dm('workspace.apps'),
  '/settings/datasets': dm('workspace.datasets'),
  '/settings/files': dm('workspace.files'),
  '/settings/graphs': dm('workspace.graphs'),
  '/settings/maps': dm('workspace.maps'),
  '/settings/models': dm('workspace.models'),
  '/settings/ontologies': dm('workspace.ontologies'),
  '/settings/search': dm('workspace.search'),
  '/settings/skills': msg('access.kit.pageDescriptions.workspace.skills', { slug: '<slug>' }),
  '/settings/vectors': dm('workspace.vectors'),
  '/settings/workflows': dm('workspace.workflows'),
  '/settings/orchestrations': dm('workspace.orchestrations'),
};

/** An organization's pages, by slug. */
export const ORGANIZATION_PAGE_DESCRIPTIONS: Record<string, Message> = {
  general: dm('organization.general'),
  branding: dm('organization.branding'),
  workspaces: dm('organization.workspaces'),
  users: dm('organization.users'),
  groups: dm('organization.groups'),
  analytics: dm('organization.analytics'),
  'knowledge-graph': dm('organization.knowledge-graph'),
  policies: dm('organization.policies'),
  features: dm('organization.features'),
  'core-services': dm('organization.core-services'),
  modules: dm('organization.modules'),
  'sandbox-policy': dm('organization.sandbox-policy'),
  agents: dm('organization.agents'),
  apps: dm('organization.apps'),
  orchestrations: dm('organization.orchestrations'),
  datasets: dm('organization.datasets'),
  vectors: dm('organization.vectors'),
  models: dm('organization.models'),
  search: dm('organization.search'),
  files: dm('organization.files'),
  ontologies: dm('organization.ontologies'),
  domains: dm('organization.domains'),
  servers: dm('organization.servers'),
  services: dm('organization.services'),
  billing: dm('organization.billing'),
};

/** Another organization's link, under "Other organizations". */
export const OTHER_ORGANIZATION_DESCRIPTION = dm('other.organization');

/** The platform's pages, by item id (`app/settings/lib/nav.ts`), and its services' (`service-<service>`). */
export const PLATFORM_PAGE_DESCRIPTIONS: Record<string, Message> = {
  general: dm('platform.general'),
  theme: dm('platform.theme'),
  language: dm('platform.language'),
  organizations: dm('platform.organizations'),
  users: dm('platform.users'),
  workflows: dm('platform.workflows'),
  'access-groups': dm('platform.access-groups'),
  analytics: dm('platform.analytics'),
  'access-policies': dm('platform.access-policies'),
  'access-features': dm('platform.access-features'),
  'access-core-services': dm('platform.access-core-services'),
  'access-modules': dm('platform.access-modules'),
  'features-agents': dm('platform.features-agents'),
  'features-apps': dm('platform.features-apps'),
  'features-orchestrations': dm('platform.features-orchestrations'),
  'features-datasets': dm('platform.features-datasets'),
  'features-files': dm('platform.features-files'),
  'features-models': dm('platform.features-models'),
  'features-ontologies': dm('platform.features-ontologies'),
  'features-search': dm('platform.features-search'),
  'features-vectors': dm('platform.features-vectors'),
  'access-service-accounts': dm('platform.access-service-accounts'),
  'access-approvals': dm('platform.access-approvals'),
  'access-simulator': dm('platform.access-simulator'),
  models: dm('platform.models'),
  'system-layers': dm('platform.system-layers'),
  'system-diagrams': dm('platform.system-diagrams'),
  drives: dm('platform.drives'),
  tables: dm('platform.tables'),
  'system-overview': dm('platform.system-overview'),
  'system-services': dm('platform.system-services'),
  'system-modules': dm('platform.system-modules'),
  'system-agents': dm('platform.system-agents'),
  'system-orchestrations': dm('platform.system-orchestrations'),
  'system-nats': dm('platform.system-nats'),
  'system-traces': dm('platform.system-traces'),
  'system-events': dm('platform.system-events'),
  'system-requests': dm('platform.system-requests'),
  'service-discovery': dm('platform.service-discovery'),
  'service-bus': dm('platform.service-bus'),
  'service-event': dm('platform.service-event'),
  'service-model_registry': dm('platform.service-model_registry'),
  'service-secret': dm('platform.service-secret'),
  'service-email': dm('platform.service-email'),
  'service-source_control': dm('platform.service-source_control'),
  'service-coding_environment': dm('platform.service-coding_environment'),
  'service-triple_store': dm('platform.service-triple_store'),
  'service-vector_store': dm('platform.service-vector_store'),
  'service-document': dm('platform.service-document'),
  'service-dataset': dm('platform.service-dataset'),
  'service-object_storage': dm('platform.service-object_storage'),
  'service-keyvalue': dm('platform.service-keyvalue'),
  'service-cache': dm('platform.service-cache'),
};

/** The caller's own pages, by link. */
export const ACCOUNT_PAGE_DESCRIPTIONS: Record<string, Message> = {
  '/account/profile': dm('account.profile'),
  '/account/appearance': dm('account.appearance'),
  '/account/api-keys': dm('account.api-keys'),
  '/account/usage': dm('account.usage'),
  '/account/notifications': dm('account.notifications'),
  '/account/machines': dm('account.machines'),
  '/account/logins': dm('account.logins'),
};

/** The pickers atop the column: what each picks and what it drives (shown after a pause). */
export const SCOPE_PICKER_DESCRIPTIONS = {
  /** In a workspace's Settings. */
  workspaceOrganization: dm('scope.workspaceOrganization'),
  workspace: dm('scope.workspace'),
  /** In an organization's Settings. */
  organization: dm('scope.organization'),
};
