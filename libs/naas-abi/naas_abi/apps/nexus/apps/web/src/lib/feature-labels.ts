import { getFeatureForWorkspacePath } from './feature-access';

/** Display names of the feature flag keys (api core/feature_flags.py KNOWN_FEATURE_KEYS). */
export const FEATURE_LABELS: Record<string, string> = {
  maps: 'Maps',
  chat: 'Chat',
  files: 'Files',
  agents: 'Agents',
  skills: 'Skills',
  apps: 'Apps',
  marketplace: 'Marketplace',
  search: 'Search',
  ontology: 'Ontology',
  graph: 'Graph',
  datasets: 'Datasets',
  settings: 'Settings',
  code: 'Code',
  slides: 'Slides',
  documents: 'Documents',
  sheets: 'Sheets',
  orchestrations: 'Orchestrations',
  notifications: 'Notifications',
  agent_session: 'Agent sessions',
  agent_session_logins: 'Own logins',
  vectors: 'Vectors',
  work: 'Work',
};

export function featureLabel(feature: string): string {
  return FEATURE_LABELS[feature] || feature;
}

export function sortFeaturesByName(features: string[]): string[] {
  return [...features].sort((a, b) =>
    featureLabel(a).localeCompare(featureLabel(b), undefined, { sensitivity: 'base' })
  );
}

/** The section a blocked workspace path belongs to, by its display name ("Sheets"). */
export function blockedSectionLabel(path: string | null): string | null {
  const feature = path ? getFeatureForWorkspacePath(path) : null;
  return (feature && FEATURE_LABELS[feature]) || null;
}
