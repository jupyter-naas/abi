'use client';

import { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { ChevronRight } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, useText, type Text } from '@/i18n/message';
import { orgSettingsSectionPath } from '@/app/organizations/[orgId]/settings/lib/nav';
import { userAccess, type Fetcher } from './users-api';
import type { UserAccess } from './users-model';
import { Card } from '@/components/ui/card';

type Loaded = { state: 'loading' } | { state: 'error'; error: Text } | { state: 'ready'; access: UserAccess };

/**
 * Platform › Users › a person › Organizations: the organizations they belong to, and those they
 * administer, read from their groups. Nothing to change here: each opens their page in that
 * organization (its Users), where their workspaces, groups and policies there are changed.
 * `personId` is their IAM id or their account id.
 */
export function PlatformOrganizations({
  personId,
  nonce = 0,
  fetcher,
  onAccess,
}: {
  personId: string;
  nonce?: number;
  fetcher?: Fetcher;
  /** The answer, for the page to name the person with their account (one read for both); null
   *  when there is none (no account, an error). */
  onAccess?: (access: UserAccess | null) => void;
}) {
  const t = useTranslations('settings.platform.users.person');
  const tc = useTranslations('common');
  const text = useText();
  const told = useRef(onAccess);
  told.current = onAccess;
  const [loaded, setLoaded] = useState<Loaded>({ state: 'loading' });

  useEffect(() => {
    let live = true;
    setLoaded({ state: 'loading' });
    void (async () => {
      // One read by their IAM id or account id (#1608): the API finds the account, so the
      // directory is not downloaded to find it. Not found: no account (an invitee, a deleted one).
      const answer = await userAccess(personId, fetcher);
      if (!live) return;
      if (answer.ok) {
        told.current?.(answer.data);
        return setLoaded({ state: 'ready', access: answer.data });
      }
      told.current?.(null);
      setLoaded({ state: 'error', error: answer.status === 404 ? msg('settings.platform.users.person.noAccount') : answer.error });
    })();
    return () => {
      live = false;
    };
  }, [personId, nonce, fetcher]);

  return (
    <Card
      title={t('organizations')}
      description={t('organizationsHint')}
    >
      <div data-role-list="organizations">
        {loaded.state === 'loading' && <p className="text-sm text-muted-foreground">{tc('loading')}</p>}
        {loaded.state === 'error' && (
          <p className="text-sm text-muted-foreground" role="alert">
            {text(loaded.error)}
          </p>
        )}
        {loaded.state === 'ready' &&
          (loaded.access.organizations.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t('noOrganization')}</p>
          ) : (
            <ul className="divide-y divide-border">
              {[...loaded.access.organizations]
                .sort((a, b) => a.name.localeCompare(b.name))
                .map((org) => (
                  <li key={org.id} className="flex items-center justify-between gap-3 py-2" data-organization={org.id}>
                    <span className="min-w-0">
                      <span dir="auto" className="block truncate text-sm text-foreground own-direction">{org.name}</span>
                      <span className="block text-xs text-muted-foreground">{org.org_admin ? t('administers') : tc('member')}</span>
                    </span>
                    <Link
                      href={`${orgSettingsSectionPath(org.id, 'users')}/${encodeURIComponent(loaded.access.user_id)}`}
                      className="inline-flex shrink-0 items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
                      data-action="open-organization"
                    >
                      {t('theirPage')}
                      <ChevronRight size={14} />
                    </Link>
                  </li>
                ))}
            </ul>
          ))}
      </div>
    </Card>
  );
}
