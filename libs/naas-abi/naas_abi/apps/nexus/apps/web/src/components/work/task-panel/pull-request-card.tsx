'use client';

/**
 * The pull request card of the Changes tab: the task's pull request as the forge last answered
 * (number and link, state, checks, mergeable, head commit), its landing's status and error, and
 * the landing buttons the caller may use (`landingButtons`): Land, Retry, Reopen and retry,
 * Discard (with a confirmation) and Retry of a pull request that did not open. The change stream
 * keeps it up to date (`useLanding`). A button the work service refuses keeps its reason in the
 * card until the next click: a toast alone fades before it is read.
 */
import { useState } from 'react';
import { ExternalLink, GitMerge, GitPullRequest, RotateCcw, Trash2 } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { useConfirm } from '@/components/ui/dialogs';
import { Notice } from '@/components/ui/notice';
import { Spinner } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import { timeAgo } from '@/lib/notifications/inbox-model';
import {
  anyButton,
  checkWords,
  checksInOrder,
  checksSummary,
  hasCard,
  landingButtons,
  landingWords,
  mergeableWords,
  pullTitle,
  pullWords,
  safeLink,
  type CardTone,
} from '@/lib/work/landing';
import { errorMessage } from '@/lib/work/api';
import { shortSha } from '@/lib/work/task-changes';
import type { TaskLandingState } from '@/lib/work/types';
import type { PanelState } from './panel-state';
import type { Read } from './use-changes';

const BADGE: Record<CardTone, 'neutral' | 'info' | 'success' | 'warning' | 'destructive'> = {
  neutral: 'neutral',
  info: 'info',
  success: 'success',
  warning: 'warning',
  destructive: 'destructive',
};

type Action = 'land' | 'retry' | 'reopen' | 'discard' | 'openAgain';

export function PullRequestCard({ panel, landing }: { panel: PanelState; landing: Read<TaskLandingState> }) {
  const { api, task, detail, definition, allowed } = panel;
  const { confirm, dialog } = useConfirm();
  const [busy, setBusy] = useState<Action | null>(null);
  const [refused, setRefused] = useState<string | null>(null);
  const state = landing.value;
  const buttons = landingButtons({ allowed, task, definition, state, history: detail.history });

  const act = async (action: Action) => {
    if (busy) return;
    if (action === 'discard') {
      const sure = await confirm({
        title: 'Discard the work of this task?',
        description: 'Its branch is deleted and its pull request is closed. Nothing lands. You cannot undo this.',
        confirmLabel: 'Discard',
      });
      if (!sure) return;
    }
    setBusy(action);
    setRefused(null);
    try {
      if (action === 'land' || action === 'retry') await api.land(task.id);
      else if (action === 'reopen') await api.land(task.id, true);
      else if (action === 'discard') await api.discardLanding(task.id);
      else await api.openPullRequest(task.id);
      toast({ tone: 'success', title: STARTED[action] });
      landing.reload();
      panel.done();
    } catch (error) {
      setRefused(`${REFUSED[action]}: ${errorMessage(error)}`);
      panel.report(error, REFUSED[action]);
      landing.reload();
    } finally {
      setBusy(null);
    }
  };

  if (landing.refused) return null;
  if (!state) {
    if (landing.error) return <Notice tone="error">{landing.error}</Notice>;
    return null;
  }
  // With no landing and no pull request yet, the card still shows for a button (Land, in the column that lands).
  if (!hasCard(state, buttons)) return null;

  const pull = state.pull_request;
  const link = safeLink(pull?.url);
  const result = state.landing;
  const words = result ? landingWords(result.status) : null;
  const any = anyButton(buttons);
  const nothingYet = !pull && !result && !state.opening && !state.starting;

  return (
    <section className="work-pr-card" aria-labelledby="work-pr-card-title" data-testid="work-pr-card">
      <div className="work-pr-card-head">
        <GitPullRequest size={16} aria-hidden="true" />
        <h3 id="work-pr-card-title" className="work-pr-card-title">
          {pull && pull.number !== null ? (
            link ? (
              <a href={link} target="_blank" rel="noopener noreferrer" data-testid="work-pr-link">
                {pullTitle(pull)}
                <ExternalLink size={12} aria-hidden="true" />
              </a>
            ) : (
              pullTitle(pull)
            )
          ) : pull || state.opening ? (
            'Pull request'
          ) : (
            'Landing'
          )}
        </h3>
        {pull && pull.number !== null && (
          <Badge variant={BADGE[pullWords(pull.state).tone]} data-testid="work-pr-state">
            {pullWords(pull.state).label}
          </Badge>
        )}
        {state.opening && (
          <span className="work-pr-card-busy">
            <Spinner size={12} /> Opening
          </span>
        )}
      </div>

      {nothingYet && (
        <p className="work-pr-card-line" data-testid="work-landing-none">
          It has not landed yet, and has no pull request.
        </p>
      )}
      {pull && pull.number === null && pull.reason && (
        <p className={pull.failed ? 'work-pr-card-error' : 'work-pr-card-line'} data-testid="work-pr-reason">
          {pull.failed ? `It did not open: ${pull.reason}` : pull.reason}
        </p>
      )}
      {pull && pull.number !== null && (
        <dl className="work-pr-card-facts">
          {pull.head && pull.base && (
            <>
              <dt>Branch</dt>
              <dd>
                <code>{pull.head}</code> into <code>{pull.base}</code>
              </dd>
            </>
          )}
          <dt>Head</dt>
          <dd data-testid="work-pr-head">{pull.head_commit ? <code>{shortSha(pull.head_commit)}</code> : 'Not known'}</dd>
          {pull.state === 'open' && (
            <>
              <dt>Merge</dt>
              <dd>
                <Badge variant={BADGE[mergeableWords(pull.mergeable).tone]} data-testid="work-pr-mergeable">
                  {mergeableWords(pull.mergeable).label}
                </Badge>
              </dd>
            </>
          )}
          <dt>Checks</dt>
          <dd data-testid="work-pr-checks">{checksSummary(pull.checks)}</dd>
        </dl>
      )}
      {pull && pull.checks.length > 0 && (
        <ul className="work-pr-checks" aria-label="Checks">
          {checksInOrder(pull.checks).map((check, index) => {
            const words = checkWords(check.state);
            const checkLink = safeLink(check.link);
            return (
              // Two checks can share a name and a state (two workflows, a matrix): the place keeps each key apart.
              <li key={`${index}:${check.name}:${check.state}`} data-testid="work-pr-check">
                <Badge variant={BADGE[words.tone]}>{words.label}</Badge>
                {checkLink ? (
                  <a href={checkLink} target="_blank" rel="noopener noreferrer">
                    {check.name}
                  </a>
                ) : (
                  <span>{check.name}</span>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {pull && pull.held_reason && <p className="work-pr-card-line">{pull.held_reason}</p>}
      {pull && pull.read_at && (
        <p className="work-pr-card-meta">
          Read from the forge{' '}
          <time dateTime={pull.read_at} title={new Date(pull.read_at).toLocaleString()}>
            {timeAgo(pull.read_at)}
          </time>
        </p>
      )}

      {(result || state.starting) && (
        <div className="work-pr-card-landing" data-testid="work-landing">
          <span className="work-pr-card-label">Landing</span>
          {state.starting && !result ? (
            <span className="work-pr-card-busy">
              <Spinner size={12} /> Starting
            </span>
          ) : (
            words && (
              <Badge variant={BADGE[words.tone]} data-testid="work-landing-status">
                {words.label}
              </Badge>
            )
          )}
          {result?.status === 'landed' && result.commit && (
            <span className="work-pr-card-line">
              as <code>{shortSha(result.commit)}</code>
            </span>
          )}
          {result?.waiting && <p className="work-pr-card-line">{result.waiting}</p>}
          {result?.error && (
            <p className="work-pr-card-error" data-testid="work-landing-error">
              {result.error}
            </p>
          )}
          {result?.branch_note && <p className="work-pr-card-line">{result.branch_note}</p>}
        </div>
      )}

      {any && (
        <div className="work-pr-card-actions">
          {buttons.land && (
            <Button size="sm" onClick={() => void act('land')} disabled={busy !== null} data-testid="work-land">
              {busy === 'land' ? <Spinner size={12} /> : <GitMerge size={12} aria-hidden="true" />}
              Land
            </Button>
          )}
          {buttons.retry && (
            <Button size="sm" onClick={() => void act('retry')} disabled={busy !== null} data-testid="work-land-retry">
              {busy === 'retry' ? <Spinner size={12} /> : <RotateCcw size={12} aria-hidden="true" />}
              Retry
            </Button>
          )}
          {buttons.reopen && (
            <Button size="sm" onClick={() => void act('reopen')} disabled={busy !== null} data-testid="work-land-reopen">
              {busy === 'reopen' ? <Spinner size={12} /> : <RotateCcw size={12} aria-hidden="true" />}
              Reopen and retry
            </Button>
          )}
          {buttons.openAgain && (
            <Button size="sm" variant="secondary" onClick={() => void act('openAgain')} disabled={busy !== null} data-testid="work-pr-retry">
              {busy === 'openAgain' ? <Spinner size={12} /> : <RotateCcw size={12} aria-hidden="true" />}
              Retry
            </Button>
          )}
          {buttons.discard && (
            <Button
              size="sm"
              variant="destructive-ghost"
              onClick={() => void act('discard')}
              disabled={busy !== null}
              data-testid="work-land-discard"
            >
              {busy === 'discard' ? <Spinner size={12} /> : <Trash2 size={12} aria-hidden="true" />}
              Discard
            </Button>
          )}
        </div>
      )}
      {refused && (
        <div className="work-pr-card-refused" data-testid="work-land-refused">
          <Notice tone="error">{refused}</Notice>
        </div>
      )}
      {dialog}
    </section>
  );
}

const STARTED: Record<Action, string> = {
  land: 'The landing started',
  retry: 'The landing started again',
  reopen: 'The pull request opens again, then the task lands',
  discard: 'Its work is being discarded',
  openAgain: 'The pull request opens again',
};

const REFUSED: Record<Action, string> = {
  land: 'The task did not land',
  retry: 'The task did not land',
  reopen: 'The pull request was not reopened',
  discard: 'Its work was not discarded',
  openAgain: 'The pull request did not open',
};
