import { msg, type Message, type Text } from '@/i18n/message';

/** Display names of the feature flag keys (api core/feature_flags.py KNOWN_FEATURE_KEYS), as messages. */
export const FEATURE_LABELS: Record<string, Message> = {
  maps: msg('settings.organization.workspaces.featureNames.maps'),
  chat: msg('settings.organization.workspaces.featureNames.chat'),
  files: msg('settings.organization.workspaces.featureNames.files'),
  agents: msg('settings.organization.workspaces.featureNames.agents'),
  skills: msg('settings.organization.workspaces.featureNames.skills'),
  apps: msg('settings.organization.workspaces.featureNames.apps'),
  marketplace: msg('settings.organization.workspaces.featureNames.marketplace'),
  search: msg('settings.organization.workspaces.featureNames.search'),
  ontology: msg('settings.organization.workspaces.featureNames.ontology'),
  graph: msg('settings.organization.workspaces.featureNames.graph'),
  datasets: msg('settings.organization.workspaces.featureNames.datasets'),
  settings: msg('settings.organization.workspaces.featureNames.settings'),
  code: msg('settings.organization.workspaces.featureNames.code'),
  slides: msg('settings.organization.workspaces.featureNames.slides'),
  documents: msg('settings.organization.workspaces.featureNames.documents'),
  sheets: msg('settings.organization.workspaces.featureNames.sheets'),
  work: msg('settings.organization.workspaces.featureNames.work'),
  orchestrations: msg('settings.organization.workspaces.featureNames.orchestrations'),
  vectors: msg('settings.organization.workspaces.featureNames.vectors'),
  notifications: msg('settings.organization.workspaces.featureNames.notifications'),
  agent_session: msg('settings.organization.workspaces.featureNames.agent_session'),
  agent_session_logins: msg('settings.organization.workspaces.featureNames.agent_session_logins'),
};

/** A feature's name: a message of the catalog, or its key when it is not a known one. */
export function featureLabel(feature: string): Text {
  return FEATURE_LABELS[feature] ?? feature;
}
