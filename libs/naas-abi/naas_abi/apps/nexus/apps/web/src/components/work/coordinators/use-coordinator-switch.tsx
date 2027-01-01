'use client';

/**
 * The switch of a coordinator, for the list and for its chat. On is the person's consent that it acts
 * for them, with its own account, on their own tasks alone: it asks first, and nothing starts before the
 * answer. Off takes the consent back and stops it, at once.
 */
import { useState, type ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import { msg, translate } from '@/i18n/message';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { toast } from '@/components/ui/toast';
import { errorMessage } from '@/lib/work/api';
import { coordinatorTitle, type Coordinator, type CoordinatorsApi } from '@/lib/work/coordinators';

export const CONSENT_TEXT = msg('work.coordinators.list.consent');

export interface CoordinatorSwitch {
  /** The key of the one that changes now. */
  busy: string | null;
  turn: (coordinator: Coordinator, on: boolean) => void;
  /** The question before it goes on. */
  dialog: ReactNode;
}

export function useCoordinatorSwitch(
  api: CoordinatorsApi | null,
  workspaceId: string | null,
  projectNames: ReadonlyMap<number, string>,
  onChanged: (coordinator: Coordinator) => void,
): CoordinatorSwitch {
  const t = useTranslations('work.coordinators.list');
  const [consent, setConsent] = useState<Coordinator | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const configure = async (coordinator: Coordinator, enabled: boolean) => {
    if (!api || !workspaceId) return;
    setBusy(coordinator.key);
    try {
      // The recipe it has stays: an inherited one stays the default of its kind.
      const recipe = coordinator.inherits ? null : coordinator.recipe;
      onChanged(await api.configure(workspaceId, coordinator.key, enabled, recipe));
      toast.success(enabled ? t('switchedOn') : t('switchedOff'), coordinatorTitle(coordinator, projectNames));
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setBusy(null);
      setConsent(null);
    }
  };

  return {
    busy,
    turn: (coordinator, on) => {
      if (on) setConsent(coordinator);
      else void configure(coordinator, false);
    },
    dialog: (
      <ConfirmDialog
        open={consent !== null}
        title={consent ? t('switchOnTitle', { title: coordinatorTitle(consent, projectNames) }) : t('switchOn')}
        description={translate(CONSENT_TEXT)}
        confirmLabel={t('switchOn')}
        destructive={false}
        busy={busy !== null}
        onConfirm={() => consent && void configure(consent, true)}
        onCancel={() => setConsent(null)}
      />
    ),
  };
}
