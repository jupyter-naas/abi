'use client';

/**
 * The signed-in person's coordinators: of the organisation, of this Business workspace and of each of its
 * projects. A row says what its coordinator does now and how many messages are new; it opens the chat.
 * The switch beside it is a control of its own (`useCoordinatorSwitch`).
 */
import { useTranslations } from 'next-intl';
import { StateSign, STATE_TEXT } from '@/components/ui/state-sign';
import { Switch } from '@/components/ui/switch';
import type { AgentSession } from '@/lib/agent-sessions/types';
import { coordinatorTitle, kindLabel, type Coordinator, type CoordinatorRequest } from '@/lib/work/coordinators';
import { coordinatorNow, requestsOf } from '@/lib/work/coordinator-words';
import { cn } from '@/lib/utils';
import type { CoordinatorSwitch } from './use-coordinator-switch';

export const coordinatorRow = (key: string): HTMLElement | null =>
  document.querySelector(`[data-coordinator-row="${CSS.escape(key)}"]`);

export function CoordinatorList({
  coordinators,
  requests,
  sessions,
  projectNames,
  openKey,
  power,
  onOpen,
}: {
  coordinators: readonly Coordinator[];
  requests: readonly CoordinatorRequest[];
  /** The sessions read as the person (`useReadSessions`). */
  sessions: ReadonlyMap<string, AgentSession | null>;
  projectNames: ReadonlyMap<number, string>;
  /** The one whose chat is beside the list. */
  openKey: string | null;
  power: CoordinatorSwitch;
  onOpen: (key: string) => void;
}) {
  const t = useTranslations('work.coordinators.list');
  return (
    <ul className="work-coordinators-list" aria-label={t('title')} data-testid="my-coordinators">
      {coordinators.map((coordinator) => {
        const title = coordinatorTitle(coordinator, projectNames);
        const now = coordinatorNow(coordinator, {
          asks: requestsOf(coordinator, requests).some((request) => request.may_approve),
          session: coordinator.session_id ? sessions.get(coordinator.session_id) : null,
        });
        const open = coordinator.key === openKey;
        return (
          <li key={coordinator.key} data-testid={`coordinator-${coordinator.key}`} data-open={open || undefined}>
            <button
              type="button"
              className="work-coordinators-open"
              aria-current={open ? 'true' : undefined}
              data-coordinator-row={coordinator.key}
              onClick={() => onOpen(coordinator.key)}
            >
              <StateSign state={now.sign} hidden />
              <span className="work-coordinators-open-text">
                <span className="work-coordinators-name own-direction" dir="auto">
                  {title}
                </span>
                <small>
                  {kindLabel(coordinator.kind)} ·{' '}
                  <span className={cn(now.sign !== 'wait' && now.sign !== 'run' && STATE_TEXT[now.sign])}>{now.words}</span>
                </small>
                {now.reason && (
                  <small className={cn('own-direction', now.sign === 'fail' && STATE_TEXT.fail)} dir="auto">
                    {now.reason}
                  </small>
                )}
              </span>
              {coordinator.unread > 0 && <span className="work-coordinators-new">{t('fresh', { count: coordinator.unread })}</span>}
            </button>
            <Switch
              label={t('switch', { title })}
              checked={coordinator.enabled}
              disabled={power.busy === coordinator.key}
              onChange={(on) => power.turn(coordinator, on)}
              testId="coordinator-switch"
            />
          </li>
        );
      })}
    </ul>
  );
}
