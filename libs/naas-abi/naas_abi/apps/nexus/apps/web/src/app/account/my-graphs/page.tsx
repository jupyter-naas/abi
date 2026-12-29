'use client';

import { Suspense } from 'react';
import { useTranslations } from 'next-intl';
import { Loading } from '@/components/ui/spinner';
import { PrivateGate } from '@/components/view-as/private-to-person';
import { MyGraphs } from './my-graphs';

export default function Page() {
  const t = useTranslations('account.myGraphs');
  return (
    <PrivateGate what={t('title')}>
      <Suspense fallback={<Loading />}>
        <MyGraphs />
      </Suspense>
    </PrivateGate>
  );
}
