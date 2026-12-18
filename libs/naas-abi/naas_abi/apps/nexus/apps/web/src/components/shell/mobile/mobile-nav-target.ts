import { getFeatureForWorkspacePath } from '@/lib/feature-access';

/**
 * Where a phone nav entry (bottom nav, More sheet) opens, from its feature's top (``home``):
 * that top again when the page shown is already one of the feature's, else ``entry(home)``,
 * the feature's last page in this tab, else its top (`useFeatureEntryPath`). An entry that is
 * no feature's (Home) opens ``home``.
 */
export function mobileNavTarget(
  home: string,
  pathname: string,
  entry: (home: string) => string,
): string {
  const feature = getFeatureForWorkspacePath(home);
  if (feature && getFeatureForWorkspacePath(pathname) === feature) return home;
  return entry(home);
}
