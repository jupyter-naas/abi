/**
 * Platform Settings › Theme: the living reference of the design kit (`components/ui`).
 * Every kit module is listed here, with what it is for, and shown on the page in its
 * states, with the platform's own tokens and branding. No React: the nav and the
 * middleware read the path, and a test checks that no kit module is left off the page.
 */

import type { CatalogMessages } from '@/i18n/messages';

export const PLATFORM_THEME_PATH = '/settings/theme';

/** A kit module the page describes (a key of `settings.platform.theme.kit`). */
export type KitModule = keyof CatalogMessages['settings']['platform']['theme']['kit'];

export type KitEntry = {
  /** The module under `components/ui`, without extension. */
  module: KitModule;
  /** The section's anchor on the page. */
  id: string;
};

/* Each entry's name and what it is for (and what it replaces) are the page's words, by module:
   `settings.platform.theme.kit.<module>.label` and `.use`. */

export const KIT_CATALOG: readonly KitEntry[] = [
  { module: 'button', id: 'buttons' },
  { module: 'copy-button', id: 'buttons' },
  { module: 'badge', id: 'badges' },
  { module: 'input', id: 'fields' },
  { module: 'checkbox', id: 'fields' },
  { module: 'switch', id: 'fields' },
  { module: 'field', id: 'fields' },
  { module: 'search-box', id: 'search' },
  { module: 'notice', id: 'notices' },
  { module: 'empty-state', id: 'empty' },
  { module: 'status-line', id: 'notices' },
  { module: 'spinner', id: 'loading' },
  { module: 'progress', id: 'loading' },
  { module: 'skeleton', id: 'loading' },
  { module: 'state-sign', id: 'states' },
  { module: 'stage-progress', id: 'states' },
  { module: 'request-card', id: 'requests' },
  { module: 'card', id: 'cards' },
  { module: 'page-header', id: 'page-header' },
  { module: 'kpi-card', id: 'cards' },
  { module: 'toolbar', id: 'toolbar' },
  { module: 'column-filter-popover', id: 'toolbar' },
  { module: 'tabs', id: 'tabs' },
  { module: 'menu', id: 'menus' },
  { module: 'hover-tip', id: 'hover-tip' },
  { module: 'tree-row', id: 'tree' },
  { module: 'split-pane', id: 'split' },
  { module: 'side-sheet', id: 'side-sheet' },
  { module: 'fold', id: 'side-sheet' },
  { module: 'dialog', id: 'dialogs' },
  { module: 'dialogs', id: 'dialogs' },
  { module: 'toast', id: 'toasts' },
  { module: 'ltr', id: 'ltr' },
];

/** The page's sections, in order, each once. */
export function themeSections(catalog: readonly KitEntry[] = KIT_CATALOG): { id: string; entries: KitEntry[] }[] {
  const sections: { id: string; entries: KitEntry[] }[] = [];
  for (const entry of catalog) {
    const section = sections.find((s) => s.id === entry.id);
    if (section) section.entries.push(entry);
    else sections.push({ id: entry.id, entries: [entry] });
  }
  return sections;
}
