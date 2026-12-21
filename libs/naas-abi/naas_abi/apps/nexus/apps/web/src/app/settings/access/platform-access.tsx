'use client';

import { useCallback, useMemo, useState } from 'react';
import { usePathname, useRouter } from 'next/navigation';
import { RefreshCw } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { AccessPage, type AccessHrefs } from '@/components/access/access-page';
import { AccessHeaderSlot } from '@/components/access/access-list';
import { pageFocus, platformAccessPath, platformPersonPath } from '@/components/access/access-paths';
import { PLATFORM_ACCESS_SCOPE } from '@/components/access/access-scope';
import type { AccessSection } from '@/components/access/access-sections';
import { usePlatformSettingsAccess } from '@/hooks/use-platform-settings-access';
import { OrgSettingsPageHeader } from '@/app/organizations/[orgId]/settings/components/org-settings-page-header';
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';
import { ACCESS_ITEMS, holds, USERS_ITEM } from '../lib/nav';
import { usePlatformSettingsNavText } from '../lib/nav-text';

const SCOPES = [PLATFORM_ACCESS_SCOPE];

/** What each page of Access is for, under its title: a key of `settings.platform.access.subtitles`. */
const ACCESS_SUBTITLE_KEYS = {
  policies: 'policies',
  groups: 'groups',
  'service-accounts': 'serviceAccounts',
  approvals: 'approvals',
  simulator: 'simulator',
} as const satisfies Record<AccessSection, string>;

/**
 * A page of Platform › Access: the shared Access UI at platform scope. A policy's or a group's
 * page is its address (`/settings/access/policies/<id>`), and a name opens the person's page
 * under Users for whoever may open Users. Refresh reloads it, for a change made from the CLI or
 * another tab.
 */
export function PlatformAccess({ section }: { section: AccessSection }) {
  const t = useTranslations('settings.platform.access');
  const tc = useTranslations('common');
  const navText = usePlatformSettingsNavText();
  const router = useRouter();
  const pathname = usePathname();
  const { actions } = usePlatformSettingsAccess();
  // The page's name: the column's (the same words at every level).
  const sectionItem = ACCESS_ITEMS.find((item) => item.id === `access-${section}`);
  const [nonce, setNonce] = useState(0);
  // The page's own action (Create …) goes after Refresh, as on Platform › Users.
  const [headerSlot, setHeaderSlot] = useState<HTMLElement | null>(null);
  const [badge, setBadge] = useState<string | null>(null);
  const navigate = useCallback((href: string) => router.push(href), [router]);
  const opensPeople = holds(USERS_ITEM.needs, actions);
  // A policy's or a group's page is the page alone: no header of the list (its back link leads to it).
  const focus = pageFocus(pathname, platformAccessPath(section));
  // What the view shows (a row opens its page before the address follows), else the address.
  const [instance, setInstance] = useState<boolean | null>(null);
  const alone = instance ?? !!focus;
  const hrefs = useMemo<AccessHrefs>(
    () => ({ page: platformAccessPath, person: opensPeople ? platformPersonPath : null }),
    [opensPeople],
  );
  return (
    <div className="access-settings-page">
      {!alone && (
      <OrgSettingsPageHeader
        title={sectionItem ? navText.item(sectionItem.labelKey) : section}
        badge={badge ?? undefined}
        subtitle={t(`subtitles.${ACCESS_SUBTITLE_KEYS[section]}`)}
        actions={
          <>
            <button
              type="button"
              className="org-settings-users-secondary-button"
              data-action="refresh"
              onClick={() => setNonce((n) => n + 1)}
              title={tc('refresh')}
              aria-label={tc('refresh')}
            >
              <RefreshCw size={16} />
            </button>
            <AccessHeaderSlot onSlot={setHeaderSlot} />
          </>
        }
      />
      )}
      <AccessPage
        headerSlot={headerSlot}
        onBadge={setBadge}
        onInstance={setInstance}
        section={section}
        scopes={SCOPES}
        focus={focus}
        hrefs={hrefs}
        navigate={navigate}
        nonce={nonce}
      />
    </div>
  );
}
