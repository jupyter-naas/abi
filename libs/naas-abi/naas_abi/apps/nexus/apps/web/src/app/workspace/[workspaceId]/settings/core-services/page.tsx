'use client';

/**
 * Settings › Access › Services: how far people go with each core service in the workspace, for a
 * policy picked in the header ("<W> access" by default, `?policy=`). `CoreServices`.
 */
import { Suspense } from 'react';
import { useTranslations } from 'next-intl';
import { useParams } from 'next/navigation';
import { usePagePolicy } from '@/components/settings/settings-policy-picker';
import { Loading } from '@/components/ui/spinner';
import { CoreServices } from './core-services';
// The level choices (General's CSS).
import '../general/general.css';

function Services() {
  const workspaceId = useParams().workspaceId as string;
  const { policyId: policy, pick } = usePagePolicy(workspaceId);
  return (
    <CoreServices
      // The policy is the URL's (`?policy=`): another one opens the page afresh.
      key={`${workspaceId}:${policy ?? ''}`}
      workspaceId={workspaceId}
      initialPolicy={policy}
      onPolicyChange={pick}
    />
  );
}

export default function CoreServicesSettingsPage() {
  const t = useTranslations('settings.workspace.coreServices');
  return (
    <Suspense fallback={<Loading label={t('loading')} />}>
      <Services />
    </Suspense>
  );
}
