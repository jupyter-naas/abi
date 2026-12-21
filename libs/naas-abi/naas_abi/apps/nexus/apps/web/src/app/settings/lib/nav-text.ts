import { useMemo } from 'react';
import { useTranslations } from 'next-intl';
import type { PlatformNavGroupKey, PlatformNavItemKey, PlatformNavText } from './nav';

/**
 * In a component: the names of the Platform level's groups and items (`settings.platform.nav`),
 * for `visiblePlatformSettingsGroups`. Every settings shell computes the levels; a page without the
 * `settings` namespace (Account) never shows the Platform column, and reads the key instead.
 */
export function usePlatformSettingsNavText(): PlatformNavText {
  const t = useTranslations('settings.platform.nav');
  return useMemo(
    () => ({
      group: (key: PlatformNavGroupKey) => (t.has(`groups.${key}`) ? t(`groups.${key}`) : key),
      item: (key: PlatformNavItemKey) => (t.has(`items.${key}`) ? t(`items.${key}`) : key),
    }),
    [t],
  );
}
