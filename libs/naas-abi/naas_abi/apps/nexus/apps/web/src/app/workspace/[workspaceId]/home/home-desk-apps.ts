import type { AppItem } from '@/stores/apps';

/**
 * Apps whose tiles appear on the Home desk (and in File ▸ Open).
 * Every installed app still appears in the Apps library.
 */
export function appsForHomeDesk(apps: AppItem[]): AppItem[] {
  return apps.filter((app) => {
    if (!app.installed || !app.url) return false;
    // Allianz APS: one hub on the desk; sub-category apps live in Apps only.
    if (app.app_id.startsWith('remote/external.allianz:')) {
      return app.app_id === 'remote/external.allianz:aps';
    }
    return true;
  });
}