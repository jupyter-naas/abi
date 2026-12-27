'use client';

/**
 * The open requests of coordinators: each says what it asks (its steps in words, or a Master
 * of its own), why (its coordinator's reason), on which task, from which coordinator and
 * Business workspace, and which steps need an approver. Approve runs each step as the one
 * who approves it; Decline takes a reason.
 *
 * "My coordinators' requests" are the person's own; "Approvals for me" are the requests of
 * other people that name the person as an approver (a step their person may not do). A
 * "Needs you" item links here with `?request=<id>`: that request is shown first, marked.
 */
import { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { Check, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { toast } from '@/components/ui/toast';
import { errorMessage } from '@/lib/work/api';
import { requestPlace, type CoordinatorRequest, type CoordinatorsApi } from '@/lib/work/coordinators';
import { workTaskPath } from '@/app/workspace/[workspaceId]/work/lib/work-route';
import { ReasonDialog } from './reason-dialog';

export function RequestList({
  workspaceId,
  api,
  requests,
  label,
  empty,
  focus,
  projectNames,
  onSettled,
}: {
  workspaceId: string;
  api: CoordinatorsApi;
  requests: readonly CoordinatorRequest[];
  label: string;
  empty: string;
  /** The request a link names: first, and marked. */
  focus: number | null;
  projectNames: ReadonlyMap<number, string>;
  onSettled: () => void;
}) {
  const t = useTranslations('work.coordinators.requests');
  const [busy, setBusy] = useState<number | null>(null);
  const [declining, setDeclining] = useState<CoordinatorRequest | null>(null);
  const focused = useRef<HTMLLIElement>(null);
  const shown = [...requests].sort((a, b) => Number(b.id === focus) - Number(a.id === focus) || b.id - a.id);
  useEffect(() => {
    focused.current?.scrollIntoView?.({ block: 'nearest' });
  }, [focus, requests.length]);

  const approve = async (request: CoordinatorRequest) => {
    setBusy(request.id);
    try {
      await api.approve(workspaceId, request.id);
      toast.success(t('approved', { id: request.id }), request.says);
      onSettled();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setBusy(null);
    }
  };
  const decline = async (request: CoordinatorRequest, reason: string) => {
    setBusy(request.id);
    try {
      await api.decline(workspaceId, request.id, reason.trim() || undefined);
      toast.success(t('declined', { id: request.id }), request.says);
      onSettled();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setBusy(null);
      setDeclining(null);
    }
  };

  return (
    <section aria-label={label} className="work-coordinators-section">
      <h3 className="work-coordinators-section-title">{label}</h3>
      {shown.length === 0 && <p className="work-coordinators-meta">{empty}</p>}
      <ul className="work-coordinators-list">
        {shown.map((request) => (
          <li
            key={request.id}
            ref={request.id === focus ? focused : undefined}
            className="work-coordinators-row"
            data-open={request.id === focus || undefined}
            data-testid={`request-${request.id}`}
          >
            <div className="work-coordinators-row-main">
              <div className="min-w-0 flex-1">
                <span className="work-coordinators-title">
                  {t('request', { id: request.id, what: request.kind === 'master' ? t('ownMaster') : request.says })}
                </span>
                <span className="work-coordinators-meta">
                  {t('coordinatorOf', { place: requestPlace(request, workspaceId, projectNames) })}
                  {request.workspace_id && request.workspace_id !== workspaceId ? ` · ${t('otherWorkspace', { id: request.workspace_id })}` : ''}
                  {request.task_id !== null && request.workspace_id ? (
                    <>
                      {' · '}
                      <Link href={workTaskPath(request.workspace_id, request.task_id)}>{t('task', { id: request.task_id })}</Link>
                    </>
                  ) : request.task_id !== null ? (
                    ` · ${t('task', { id: request.task_id })}`
                  ) : null}
                </span>
                {request.steps.length > 0 && (
                  <ol className="work-coordinators-steps" aria-label={t('steps')}>
                    {request.steps.map((step, index) => (
                      <li key={`${index}-${step}`}>
                        {step}
                        {request.needs.includes(step) && (
                          <Badge variant="warning" className="ms-2">
                            {t('needsApprover')}
                          </Badge>
                        )}
                      </li>
                    ))}
                  </ol>
                )}
                {request.reason && <p className="work-coordinators-reason-text">“{request.reason}”</p>}
              </div>
              {!request.yours && <Badge variant="info">{t('forYou')}</Badge>}
            </div>
            <div className="work-coordinators-row-actions">
              {request.may_approve && (
                <Button
                  size="sm"
                  onClick={() => void approve(request)}
                  disabled={busy === request.id}
                  data-testid="request-approve"
                >
                  <Check size={14} aria-hidden="true" />
                  {t('approve')}
                </Button>
              )}
              {request.may_decline && (
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => setDeclining(request)}
                  disabled={busy === request.id}
                  data-testid="request-decline"
                >
                  <X size={14} aria-hidden="true" />
                  {t('decline')}
                </Button>
              )}
              {!request.may_approve && request.yours && request.needs.length > 0 && (
                <span className="work-coordinators-meta">{t('approverSettles')}</span>
              )}
            </div>
          </li>
        ))}
      </ul>
      {declining && (
        <ReasonDialog
          title={t('declineTitle', { id: declining.id })}
          label={t('why')}
          confirmLabel={t('decline')}
          busy={busy === declining.id}
          onConfirm={(reason) => void decline(declining, reason)}
          onCancel={() => setDeclining(null)}
        />
      )}
    </section>
  );
}
