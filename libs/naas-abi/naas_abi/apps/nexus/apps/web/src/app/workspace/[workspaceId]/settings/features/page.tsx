'use client';

/**
 * Settings › Access › Features: which features a policy of the workspace allows, "<W> access" (its
 * offer) by default, laid out as Settings › Users. The policy edited is picked atop the page and
 * kept in the URL (`?policy=`), the one every page of Features and Access sets.
 * Files are Settings › Files.
 */
import { Suspense } from 'react';
import { useParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { usePagePolicy } from '@/components/settings/settings-policy-picker';
import { Loading } from '@/components/ui/spinner';
import { FeatureAccess } from './feature-access';
// The choices and notes of a row.
import '../general/general.css';
// The table of Settings › Users: columns that sort and filter.
import '@/app/organizations/[orgId]/settings/users/users.css';

function Features() {
  const workspaceId = useParams().workspaceId as string;
  const { policyId: policy, pick } = usePagePolicy(workspaceId);
  return (
    <FeatureAccess
      // The policy is the URL's (`?policy=`): another one opens the page afresh.
      key={`${workspaceId}:${policy ?? ''}`}
      workspaceId={workspaceId}
      initialPolicy={policy}
      onPolicyChange={pick}
    />
  );
}

export default function FeaturesSettingsPage() {
  const t = useTranslations('settings.workspace.features');
  return (
    <Suspense fallback={<Loading label={t('loading')} />}>
      <Features />
    </Suspense>
  );
}
