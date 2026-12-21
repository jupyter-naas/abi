'use client';

/**
 * A part of the workspace's offer ("<W> access") on its own settings page: what Agents, Apps,
 * Workflows (and pipelines) or Models it offers, each switch saved at once as the caller. The
 * policy's page shows the document only; the offer is changed from these pages.
 */
import { useTranslations } from 'next-intl';
import { Card } from '@/components/ui/card';
import { WorkspaceOfferEditor, type OfferPart } from '@/components/access/offer/offer-editor';

export function WorkspaceOfferPart({
  workspaceId,
  parts,
  description,
  onChanged,
  policyId = null,
  title,
}: {
  workspaceId: string;
  parts: readonly OfferPart[];
  /** Under the section's title; the page's header says it when left out. */
  description?: string;
  /** Told after each change, e.g. to read the page's list again. */
  onChanged?: () => void;
  /** The policy picked atop the page (`?policy=`); "<W> access" when null. */
  policyId?: string | null;
  /** The section's title; what the workspace offers (or the policy picked grants) by default. An
   *  organization's access, or the platform's, says its own (#1913). */
  title?: string;
}) {
  const t = useTranslations('settings.workspace.shared.workspaceOfferPart');
  return (
    <Card
      title={title ?? (policyId ? t('granted') : t('offered'))}
      description={description}
    >
      <div data-offer-part={parts.join(' ')}>
        <WorkspaceOfferEditor
          workspaceId={workspaceId}
          parts={parts}
          bare
          onChanged={onChanged}
          editedPolicy={policyId}
        />
      </div>
    </Card>
  );
}
