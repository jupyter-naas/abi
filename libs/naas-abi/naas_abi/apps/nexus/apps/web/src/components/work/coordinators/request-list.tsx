'use client';

/**
 * Requests of coordinators, one under the other: what it asks (in the platform's words), who asks, on
 * which task, when, why (its coordinator's words, in quotes) and each step when there are more. An open
 * one has Approve, which runs each step as the one who approves it, and Decline, with a reason. An
 * answered one says how it ended. Amber is only for what this person may answer.
 *
 * A "Needs you" item links here with `?request=<id>`: that request is shown first, marked.
 */
import { useEffect, useRef, type ReactNode } from 'react';
import Link from 'next/link';
import { useTranslations } from 'next-intl';
import { StateSign, STATE_TEXT } from '@/components/ui/state-sign';
import { Since } from '@/components/work/since';
import { requestOpen, requestPlace, type CoordinatorRequest, type CoordinatorsApi } from '@/lib/work/coordinators';
import { requestEnd, requestTitle } from '@/lib/work/coordinator-words';
import { workTaskPath } from '@/app/workspace/[workspaceId]/work/lib/work-route';
import { RequestDetail, useRequestAnswers } from './request-actions';

/** Who asks, and the task it is about. */
export function RequestFrom({
  request,
  workspaceId,
  projectNames,
}: {
  request: CoordinatorRequest;
  workspaceId: string;
  projectNames: ReadonlyMap<number, string>;
}) {
  const t = useTranslations('work.coordinators.requests');
  const parts: ReactNode[] = [t('coordinatorOf', { place: requestPlace(request, workspaceId, projectNames) })];
  if (request.workspace_id && request.workspace_id !== workspaceId) parts.push(t('otherWorkspace'));
  if (request.task_id !== null) {
    const task = t('task', { id: request.task_id });
    parts.push(request.workspace_id ? <Link href={workTaskPath(request.workspace_id, request.task_id)}>{task}</Link> : task);
  }
  return (
    <span className="work-coordinators-from">
      {parts.map((part, index) => (
        <span key={index}>
          {index > 0 && ' · '}
          {part}
        </span>
      ))}
    </span>
  );
}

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
  /** In the order to show them. */
  requests: readonly CoordinatorRequest[];
  label: string;
  empty: string;
  /** The request a link names: first, and marked. */
  focus: number | null;
  projectNames: ReadonlyMap<number, string>;
  onSettled: () => void;
}) {
  const answers = useRequestAnswers(api, workspaceId, onSettled);
  const focused = useRef<HTMLLIElement>(null);
  const shown = [...requests].sort((a, b) => Number(b.id === focus) - Number(a.id === focus));
  const named = shown[0]?.id === focus;
  useEffect(() => {
    if (named) focused.current?.scrollIntoView?.({ block: 'nearest' });
  }, [focus, named]);

  return (
    <section aria-label={label} className="work-coordinators-section">
      <h3>{label}</h3>
      {shown.length === 0 && <p className="work-coordinators-note">{empty}</p>}
      <ul>
        {shown.map((request) => {
          const open = requestOpen(request);
          const end = requestEnd(request.state);
          const buttons = open ? answers.buttons(request) : null;
          const marked = request.id === focus;
          return (
            <li key={request.id} ref={marked ? focused : undefined} className="work-coordinators-request" data-marked={marked || undefined} data-testid={`request-${request.id}`}>
              <StateSign state={open ? (request.may_approve ? 'need' : 'wait') : end.sign} label={open ? undefined : end.words} className="mt-[3px]" />
              <div className="work-coordinators-request-text">
                <div className="work-coordinators-request-head">
                  <b>{requestTitle(request)}</b>
                  {!open && <span className={end.sign === 'fail' ? STATE_TEXT.fail : undefined}>{end.words}</span>}
                  <Since at={open ? request.at : request.settled_at} />
                </div>
                <RequestFrom request={request} workspaceId={workspaceId} projectNames={projectNames} />
                {request.reason && (
                  <p className="work-coordinators-why own-direction" dir="auto">
                    “{request.reason}”
                  </p>
                )}
                <RequestDetail request={request} />
                {!open && request.outcome && (
                  <p className="work-coordinators-why own-direction" dir="auto">
                    {request.outcome}
                  </p>
                )}
                {buttons && <div className="work-coordinators-answers">{buttons}</div>}
              </div>
            </li>
          );
        })}
      </ul>
      {answers.dialog}
    </section>
  );
}
