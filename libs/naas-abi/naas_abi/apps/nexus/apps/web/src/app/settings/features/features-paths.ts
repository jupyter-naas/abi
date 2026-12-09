/**
 * Platform settings › Features: the detail of a feature in an organization's offer, as a
 * workspace's Features group (#1911). Access › Features switches a feature; its page here says
 * which of its namespaces or collections an organization offers (or a new organization starts
 * with), the organization picked atop (`?org=`). No React here: the middleware reads it
 * (`redirects.ts`).
 *
 * Bare `/settings/features` stays a workspace link (`LEGACY_WORKSPACE_SETTINGS_SLUGS`): only the
 * pages below are the platform's.
 */
import { PLATFORM_TARGET, orgIdOf } from '@/lib/access-model/target';

export const PLATFORM_FEATURES_PATH = '/settings/features';

/** The page of each feature that has one, by feature key (`chat`'s is Models, `ontology`'s
 *  Ontologies, as a workspace's `FEATURE_PAGES`). */
export const PLATFORM_FEATURE_PAGES: Readonly<Record<string, string>> = {
  datasets: `${PLATFORM_FEATURES_PATH}/datasets`,
  files: `${PLATFORM_FEATURES_PATH}/files`,
  chat: `${PLATFORM_FEATURES_PATH}/models`,
  ontology: `${PLATFORM_FEATURES_PATH}/ontologies`,
  search: `${PLATFORM_FEATURES_PATH}/search`,
  vectors: `${PLATFORM_FEATURES_PATH}/vectors`,
};

/** Whether the platform serves this path: one of the pages above, or below one. */
export function isPlatformFeaturePath(pathname: string): boolean {
  return Object.values(PLATFORM_FEATURE_PAGES).some(
    (path) => pathname === path || pathname.startsWith(`${path}/`)
  );
}

/** The page a feature's row links to, for `target` (an organization, `org-limit:<id>`, or New
 *  organizations), picked there too; null for a feature with no page, or for the platform's own
 *  offer ("Platform access" names no namespace or collection). */
export function platformFeaturePage(key: string, target: string): string | null {
  const path = Object.hasOwn(PLATFORM_FEATURE_PAGES, key) ? PLATFORM_FEATURE_PAGES[key] : null;
  if (!path || target === PLATFORM_TARGET) return null;
  const org = orgIdOf(target) ?? target;
  return `${path}?${new URLSearchParams({ org }).toString()}`;
}
