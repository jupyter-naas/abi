'use client';

/**
 * Features › Models above a workspace (#1913): the chat models the workspaces of an organization
 * may use ("<O> access", Organization settings, and Platform settings with the organization picked
 * atop) or what a new organization starts offering (Platform settings). The workspace page's own part
 * of the offer (`WorkspaceOfferPart`, models), on the target; what a policy above closes shows
 * closed.
 */
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import { useWorkspaceSettingsText } from '@/components/shell/settings-nav';
import { SettingsPageHeader } from '@/components/settings/settings-ui';
import { WorkspaceOfferPart } from '@/components/settings/workspace-offer-part';
import { isNewOrganizationsTarget } from '@/lib/access-model/target';
import { createOfferApi, type ModelsPart, type OfferApi } from '@/lib/access-model/workspace-offer';

const DEFAULT_API = createOfferApi();

/** "Every model", or how many models the workspace (or the organization) uses. */
export function useModelsBadge(): (part: ModelsPart | undefined) => string | undefined {
  const t = useTranslations('settings.workspace.models');
  return useMemo(
    () => (part: ModelsPart | undefined) => {
      if (!part) return undefined;
      if (part.every) return t('everyModel');
      return t('count', { count: part.offered.length });
    },
    [t]
  );
}

export function ModelsOffer({
  target,
  pickerPrefix,
  api = DEFAULT_API,
}: {
  /** `org:<id>` or `new-organizations` (`lib/access-model/target`). */
  target: string;
  /** Platform settings: the Organization picker (an organization, or New organizations). */
  pickerPrefix?: ReactNode;
  api?: OfferApi;
}) {
  const t = useTranslations('settings.workspace.models');
  const pages = useWorkspaceSettingsText();
  const modelsBadge = useModelsBadge();
  const [part, setPart] = useState<ModelsPart | undefined>(undefined);
  const newOrganizations = isNewOrganizationsTarget(target);

  const load = useCallback(async () => {
    try {
      setPart((await api.read(target)).models);
    } catch {
      setPart(undefined);
    }
  }, [api, target]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="space-y-6">
      <SettingsPageHeader
        title={pages.item('models')}
        badge={modelsBadge(part)}
        description={t('offerDescription', { target: newOrganizations ? 'newOrganizations' : 'organization' })}
      />
      {pickerPrefix ? (
        <div className="-mt-3 flex flex-wrap items-center justify-start gap-4" data-policy-picker="">
          {pickerPrefix}
        </div>
      ) : null}
      <WorkspaceOfferPart
        key={target}
        workspaceId={target}
        parts={['models']}
        title={t('offeredTo', { target: newOrganizations ? 'newOrganizations' : 'organization' })}
        onChanged={() => void load()}
      />
    </div>
  );
}
