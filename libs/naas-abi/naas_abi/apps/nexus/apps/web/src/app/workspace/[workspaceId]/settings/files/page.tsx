'use client';

/** Settings › Files: every kind of files the people of the workspace open (``WorkspaceFiles``), on
 *  "<W> access" or the policy picked atop the page (`?policy=`). */
import { Suspense } from 'react';
import { useTranslations } from 'next-intl';
import { useParams, useSearchParams } from 'next/navigation';
import { WORKSPACE_PAGE_DESCRIPTIONS } from '@/components/settings/settings-page-descriptions';
import { policyOfSearch } from '@/components/settings/settings-policy';
import { WorkspacePolicyPicker } from '@/components/settings/settings-policy-picker';
import { Loading } from '@/components/ui/spinner';
import { WorkspaceFiles } from './workspace-files';
import '../general/general.css';

function Files() {
  const workspaceId = useParams().workspaceId as string;
  const policy = policyOfSearch(useSearchParams());
  return (
    <div className="workspace-general space-y-6">
      {/* The header of every page under Features (`SettingsPageHeader`), drawn by `WorkspaceFiles`. */}
      <WorkspaceFiles
        key={`${workspaceId}:${policy ?? ''}`}
        workspaceId={workspaceId}
        policyId={policy}
        pickerPrefix={<WorkspacePolicyPicker workspaceId={workspaceId} />}
        description={WORKSPACE_PAGE_DESCRIPTIONS['/settings/files']}
      />
    </div>
  );
}

export default function FilesSettingsPage() {
  const t = useTranslations('settings.workspace.files');
  return (
    <Suspense fallback={<Loading label={t('loading')} />}>
      <Files />
    </Suspense>
  );
}
