'use client';

/**
 * Settings › Datasets: the dataset namespaces the workspace uses, in its offer "<W> access"
 * (`OfferDatasetsDeny`), or those another policy picked atop the page closes for its
 * holders (`?policy=`), laid out as Settings › Users.
 */
import { Suspense } from 'react';
import { useTranslations } from 'next-intl';
import { useParams, useSearchParams } from 'next/navigation';
import { Loading } from '@/components/ui/spinner';
import { policyOfSearch } from '@/components/settings/settings-policy';
import { WorkspacePolicyPicker } from '@/components/settings/settings-policy-picker';
import { DatasetsOffer } from './datasets';
// The notes of a row.
import '../general/general.css';
// The table of Settings › Users: columns that sort and filter.
import '@/app/organizations/[orgId]/settings/users/users.css';

function Datasets() {
  const workspaceId = useParams().workspaceId as string;
  const policy = policyOfSearch(useSearchParams());
  return (
    <DatasetsOffer
      key={`${workspaceId}:${policy ?? ''}`}
      target={workspaceId}
      policyId={policy}
      pickerPrefix={<WorkspacePolicyPicker workspaceId={workspaceId} />}
    />
  );
}

export default function DatasetsSettingsPage() {
  const t = useTranslations('settings.workspace.datasets');
  return (
    <Suspense fallback={<Loading label={t('loading')} />}>
      <Datasets />
    </Suspense>
  );
}
