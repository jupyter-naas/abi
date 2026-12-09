'use client';

/**
 * Features › Models above a workspace (#1913): the chat models the workspaces of an organization
 * may use ("<O> offer", Organization settings), the platform's limit on it ("<O> access") or what a
 * new organization starts offering (Platform settings, picked atop). The workspace page's own part
 * of the offer (`WorkspaceOfferPart`, models), on the target; what a policy above closes shows
 * closed.
 */
import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { SettingsPageHeader } from '@/components/settings/settings-ui';
import { WorkspaceOfferPart } from '@/components/settings/workspace-offer-part';
import { isNewOrganizationsTarget } from '@/lib/access-model/target';
import { createOfferApi, type ModelsPart, type OfferApi } from '@/lib/access-model/workspace-offer';

const DEFAULT_API = createOfferApi();

/** "Every model", or how many models the workspace (or the organization) uses. */
export function modelsBadge(part: ModelsPart | undefined): string | undefined {
  if (!part) return undefined;
  if (part.every) return 'Every model';
  return `${part.offered.length} model${part.offered.length === 1 ? '' : 's'}`;
}

export function ModelsOffer({
  target,
  pickerPrefix,
  api = DEFAULT_API,
}: {
  /** `org:<id>`, `org-limit:<id>` or `new-organizations` (`lib/access-model/target`). */
  target: string;
  /** Platform settings: the Organization picker (an organization, or New organizations). */
  pickerPrefix?: ReactNode;
  api?: OfferApi;
}) {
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
        title="Models"
        badge={modelsBadge(part)}
        description={
          newOrganizations
            ? 'The chat models a new organization starts offering its workspaces (a copy, made once)'
            : 'The chat models the workspaces of this organization may use, within each person’s model set'
        }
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
        title={newOrganizations ? 'Offered to a new organization' : 'Offered to its workspaces'}
        onChanged={() => void load()}
      />
    </div>
  );
}
