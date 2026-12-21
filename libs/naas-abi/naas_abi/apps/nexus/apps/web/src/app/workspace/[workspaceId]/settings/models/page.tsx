'use client';

import Link from 'next/link';
import { Suspense, useCallback, useEffect, useState } from 'react';
import { useParams, useSearchParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { useWorkspaceSettingsText } from '@/components/shell/settings-nav';
import { SettingsPageHeader } from '@/components/settings/settings-ui';
import { Loading } from '@/components/ui/spinner';
import { policyOfSearch } from '@/components/settings/settings-policy';
import { WorkspacePolicyPicker } from '@/components/settings/settings-policy-picker';
import { WORKSPACE_PAGE_DESCRIPTIONS } from '@/components/settings/settings-page-descriptions';
import { WorkspaceOfferPart } from '@/components/settings/workspace-offer-part';
import { usePolicyHref } from '@/components/settings/use-policy-href';
import { createOfferApi, type ModelsPart } from '@/lib/access-model/workspace-offer';
import { useModelsBadge } from './models-offer';
// The secondary button of Settings › Users.
import '@/app/organizations/[orgId]/settings/users/users.css';

const OFFER_API = createOfferApi();

/**
 * Settings › Models: the chat models this workspace's chats use, its part of the offer (or what
 * the policy picked atop the page grants, `?policy=`). The models they are picked from
 * are the Model catalog (`models/catalog`), each opening its page.
 */
export default function ModelsPage() {
  const t = useTranslations('settings.workspace.models');
  return (
    <Suspense fallback={<Loading label={t('loading')} />}>
      <Models />
    </Suspense>
  );
}

function Models() {
  const t = useTranslations('settings.workspace.models');
  const pages = useWorkspaceSettingsText();
  const modelsBadge = useModelsBadge();
  const workspaceId = useParams()?.workspaceId as string | undefined;
  const policy = policyOfSearch(useSearchParams());
  const policyHref = usePolicyHref();
  const [part, setPart] = useState<ModelsPart | undefined>(undefined);

  const load = useCallback(async () => {
    if (!workspaceId) return;
    try {
      setPart((await OFFER_API.read(workspaceId, policy)).models);
    } catch {
      setPart(undefined);
    }
  }, [workspaceId, policy]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="space-y-6">
      <SettingsPageHeader
        title={pages.item('models')}
        badge={modelsBadge(part)}
        description={WORKSPACE_PAGE_DESCRIPTIONS['/settings/models']}
        actions={
          <Link
            href={policyHref(`/workspace/${workspaceId}/settings/models/catalog`)}
            className="org-settings-users-secondary-button"
            data-action="model-catalog"
            title={t('catalogHint')}
          >
            {t('catalog')}
          </Link>
        }
      />
      {/* The policy the page sets, under its words, as on every page of Features and Access. */}
      {workspaceId && <WorkspacePolicyPicker workspaceId={workspaceId} row />}
      {workspaceId && (
        <WorkspaceOfferPart
          key={policy ?? ''}
          workspaceId={workspaceId}
          parts={['models']}
          policyId={policy}
          onChanged={() => void load()}
        />
      )}
    </div>
  );
}
