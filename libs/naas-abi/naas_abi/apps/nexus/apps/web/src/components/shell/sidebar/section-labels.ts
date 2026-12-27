import type { SidebarSection } from '@/stores/workspace';

/**
 * Every section of the second sidebar. Their titles are the navigation's, in the page's language:
 * `useNavText().section(id)` (`../nav-registry`), as TopNav paints the active one.
 */
export const SIDEBAR_SECTIONS: readonly SidebarSection[] = [
  'home', 'workspaces', 'maps', 'search', 'chat', 'agent-sessions', 'ontology', 'graph', 'files', 'datasets', 'vectors',
  'code', 'slides', 'sheets', 'work', 'orchestrations', 'documents', 'apps', 'marketplace', 'settings',
];

/** Panel titles that open the section home. Slides goes to the cover gallery. */
export const SECTION_HOME_HREF: Partial<Record<SidebarSection, string>> = {
  slides: '/slides',
  sheets: '/sheets',
  documents: '/documents',
};
