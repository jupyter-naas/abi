'use client';

import { useEffect } from 'react';
import { useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { usePlatformSettingsAccess } from '@/hooks/use-platform-settings-access';
import { ACCESS_ITEMS, holds } from '../lib/nav';
import { Loading } from '@/components/ui/spinner';

/** Platform › Access: the first of its pages the caller holds (an old Roles & permissions
 *  link that named no section lands here). */
export default function PlatformAccessIndex() {
  const t = useTranslations('settings.platform.access');
  const router = useRouter();
  const { status, actions } = usePlatformSettingsAccess();
  const first = status === 'ready' ? ACCESS_ITEMS.find((item) => holds(item.needs, actions)) : undefined;
  useEffect(() => {
    if (first) router.replace(first.href);
  }, [first, router]);
  if (status === 'ready' && !first) {
    return (
      <p className="org-settings-empty-body" role="status">
        {t('noAccess')}
      </p>
    );
  }
  return <Loading />;
}
