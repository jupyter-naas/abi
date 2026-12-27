'use client';

/**
 * Settings › Access › Modules: what a policy of the workspace allows of each module, "<W> access"
 * (its offer) by default (`WorkspaceModules`). The policy edited is picked atop the page and kept
 * in the URL (`?policy=`), the one every page of Features and Access sets.
 */
import { Suspense } from 'react';
import { useTranslations } from 'next-intl';
import { useParams, useSearchParams } from 'next/navigation';
import { usePagePolicy } from '@/components/settings/settings-policy-picker';
import { Loading } from '@/components/ui/spinner';
import { WorkspaceModules } from './modules';

function Modules() {
  const workspaceId = useParams().workspaceId as string;
  const search = useSearchParams();
  const { policyId: policy, pick } = usePagePolicy(workspaceId);
  return (
    <WorkspaceModules
      // The policy is the URL's (`?policy=`): another one opens the page afresh.
      key={`${workspaceId}:${policy ?? ''}`}
      workspaceId={workspaceId}
      initialPolicy={policy}
      onPolicyChange={pick}
      initialSearch={search.get('module')}
    />
  );
}

export default function ModulesSettingsPage() {
  const t = useTranslations('settings.workspace.modules');
  return (
    <Suspense fallback={<Loading label={t('loading')} />}>
      <Modules />
    </Suspense>
  );
}
