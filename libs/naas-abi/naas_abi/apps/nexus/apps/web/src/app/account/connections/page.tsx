'use client';

import { PrivateGate } from '@/components/view-as/private-to-person';
import { useTranslations } from 'next-intl';
import ConnectionsPage from './connections';

export default function Page() {
  const t = useTranslations('connections');
  // The person's connections stay private in a view: nothing is asked for.
  return (
    <PrivateGate what={t('title')}>
      <ConnectionsPage />
    </PrivateGate>
  );
}
