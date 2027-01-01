'use client';

/** Approve and Decline of a coordinator's request, for its card in the chat and its row in Requests. */
import { useState, type ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { toast } from '@/components/ui/toast';
import { errorMessage } from '@/lib/work/api';
import type { CoordinatorRequest, CoordinatorsApi } from '@/lib/work/coordinators';
import { requestEnd, requestSteps, requestTitle } from '@/lib/work/coordinator-words';
import { ReasonDialog } from './reason-dialog';

export interface RequestAnswers {
  buttons: (request: CoordinatorRequest) => ReactNode;
  /** Asks why, before a request is declined. */
  dialog: ReactNode;
}

export function useRequestAnswers(api: CoordinatorsApi, workspaceId: string, onSettled: () => void): RequestAnswers {
  const t = useTranslations('work.coordinators.requests');
  const [busy, setBusy] = useState<number | null>(null);
  const [declining, setDeclining] = useState<CoordinatorRequest | null>(null);

  const answer = async (request: CoordinatorRequest, approve: boolean, reason = '') => {
    setBusy(request.id);
    try {
      const settled = approve
        ? await api.approve(workspaceId, request.id)
        : await api.decline(workspaceId, request.id, reason.trim() || undefined);
      // Approved, but a step was refused, or its task moved before: that is no success.
      if (approve && settled.state !== 'approved') toast.error(settled.outcome || requestEnd(settled.state).words, requestTitle(request));
      else toast.success(approve ? t('approved', { id: request.id }) : t('declined', { id: request.id }), requestTitle(request));
      onSettled();
    } catch (err) {
      toast.error(errorMessage(err));
      // Most often another answer came first: the page reads it.
      onSettled();
    } finally {
      setBusy(null);
      setDeclining(null);
    }
  };

  return {
    buttons: (request) => {
      if (!request.may_approve && !request.may_decline) return null;
      return (
        <>
          {request.may_approve && (
            <Button size="sm" onClick={() => void answer(request, true)} disabled={busy !== null} data-testid="request-approve">
              {t('approve')}
            </Button>
          )}
          {request.may_decline && (
            <Button size="sm" variant={request.may_approve ? 'ghost' : 'secondary'} onClick={() => setDeclining(request)} disabled={busy !== null} data-testid="request-decline">
              {t('decline')}
            </Button>
          )}
        </>
      );
    },
    dialog: declining && (
      <ReasonDialog
        title={t('declineTitle', { id: declining.id })}
        label={t('why')}
        confirmLabel={t('decline')}
        busy={busy === declining.id}
        onConfirm={(reason) => void answer(declining, false, reason)}
        onCancel={() => setDeclining(null)}
      />
    ),
  };
}

/** What the request holds besides its title: each step when there are more, and who must answer. */
export function RequestDetail({ request }: { request: CoordinatorRequest }) {
  const t = useTranslations('work.coordinators.requests');
  const steps = requestSteps(request);
  return (
    <>
      {steps.length > 1 && (
        <ol className="work-coordinators-steps" aria-label={t('steps')}>
          {steps.map((step, index) => (
            <li key={`${index}-${step}`}>
              {step}
              {request.needs.includes(request.steps[index]) && <span> ({t('needsApprover')})</span>}
            </li>
          ))}
        </ol>
      )}
      {!request.may_approve && request.state === 'open' && (
        <p className="work-coordinators-note">{request.yours && request.needs.length > 0 ? t('approverSettles') : t('noAnswer')}</p>
      )}
    </>
  );
}
