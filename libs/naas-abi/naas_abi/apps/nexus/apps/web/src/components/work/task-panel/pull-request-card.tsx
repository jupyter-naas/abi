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
import { useTranslations } from 'next-intl';
import { dateTime, formatter } from '@/i18n/format';
import { msg, translate, type Message } from '@/i18n/message';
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
  const t = useTranslations('work.landing');
  const tCommon = useTranslations('common');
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
        title: t('discard.title'),
        description: t('discard.detail'),
        confirmLabel: t('discard.confirm'),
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
      toast({ tone: 'success', title: translate(STARTED[action]) });
      landing.reload();
      panel.done();
    } catch (error) {
      setRefused(`${translate(REFUSED[action])}: ${errorMessage(error)}`);
      panel.report(error, translate(REFUSED[action]));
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
  const words = result ? landingWords(result.status, result.nothing) : null;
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
            t('pull.name')
          ) : (
            t('landing')
          )}
        </h3>
        {pull && pull.number !== null && (
          <Badge variant={BADGE[pullWords(pull.state).tone]} data-testid="work-pr-state">
            {pullWords(pull.state).label}
          </Badge>
        )}
        {state.opening && (
          <span className="work-pr-card-busy">
            <Spinner size={12} /> {' '}{t('opening')}
          </span>
        )}
      </div>

      {nothingYet && (
        <p className="work-pr-card-line" data-testid="work-landing-none">
          {t('nothingYet')}
        </p>
      )}
      {pull && pull.number === null && pull.reason && (
        <p className={pull.failed ? 'work-pr-card-error' : 'work-pr-card-line'} data-testid="work-pr-reason">
          {pull.failed ? t('notOpened', { reason: pull.reason }) : pull.reason}
        </p>
      )}
      {pull && pull.number !== null && (
        <dl className="work-pr-card-facts">
          {pull.head && pull.base && (
            <>
              <dt>{t('branch')}</dt>
              <dd>
                {t.rich('into', { head: pull.head, base: pull.base, code: (chunks) => <code>{chunks}</code> })}
              </dd>
            </>
          )}
          <dt>{t('head')}</dt>
          <dd data-testid="work-pr-head">{pull.head_commit ? <code>{shortSha(pull.head_commit)}</code> : t('pull.unknown')}</dd>
          {pull.state === 'open' && (
            <>
              <dt>{t('merge')}</dt>
              <dd>
                <Badge variant={BADGE[mergeableWords(pull.mergeable).tone]} data-testid="work-pr-mergeable">
                  {mergeableWords(pull.mergeable).label}
                </Badge>
              </dd>
            </>
          )}
          <dt>{t('checks.title')}</dt>
          <dd data-testid="work-pr-checks">{checksSummary(pull.checks)}</dd>
        </dl>
      )}
      {pull && pull.checks.length > 0 && (
        <ul className="work-pr-checks" aria-label={t('checks.title')}>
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
          {t('readFrom')}{' '}
          <time dateTime={pull.read_at} title={dateTime(formatter(), pull.read_at)}>
            {timeAgo(pull.read_at)}
          </time>
        </p>
      )}

      {(result || state.starting) && (
        <div className="work-pr-card-landing" data-testid="work-landing">
          <span className="work-pr-card-label">{t('landing')}</span>
          {state.starting && !result ? (
            <span className="work-pr-card-busy">
              <Spinner size={12} /> {' '}{t('starting')}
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
              {t.rich('asCommit', { commit: shortSha(result.commit), code: (chunks) => <code>{chunks}</code> })}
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
              {t('land')}
            </Button>
          )}
          {buttons.retry && (
            <Button size="sm" onClick={() => void act('retry')} disabled={busy !== null} data-testid="work-land-retry">
              {busy === 'retry' ? <Spinner size={12} /> : <RotateCcw size={12} aria-hidden="true" />}
              {tCommon('retry')}
            </Button>
          )}
          {buttons.reopen && (
            <Button size="sm" onClick={() => void act('reopen')} disabled={busy !== null} data-testid="work-land-reopen">
              {busy === 'reopen' ? <Spinner size={12} /> : <RotateCcw size={12} aria-hidden="true" />}
              {t('reopen')}
            </Button>
          )}
          {buttons.openAgain && (
            <Button size="sm" variant="secondary" onClick={() => void act('openAgain')} disabled={busy !== null} data-testid="work-pr-retry">
              {busy === 'openAgain' ? <Spinner size={12} /> : <RotateCcw size={12} aria-hidden="true" />}
              {tCommon('retry')}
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
              {t('discard.confirm')}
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

const STARTED: Record<Action, Message> = {
  land: msg('work.landing.started.land'),
  retry: msg('work.landing.started.retry'),
  reopen: msg('work.landing.started.reopen'),
  discard: msg('work.landing.started.discard'),
  openAgain: msg('work.landing.started.openAgain'),
};

const REFUSED: Record<Action, Message> = {
  land: msg('work.landing.refused.land'),
  retry: msg('work.landing.refused.land'),
  reopen: msg('work.landing.refused.reopen'),
  discard: msg('work.landing.refused.discard'),
  openAgain: msg('work.landing.refused.openAgain'),
};
