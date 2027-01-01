'use client';

/**
 * The task's pull request as the forge last answered (number and link, state, checks, mergeable, head
 * commit), its landing's status, and the landing buttons the caller may use (`useLandingActions`).
 * The change stream keeps it up to date (`useLanding`). `brief`: on the Task tab, without the list of
 * its checks. A landing that failed says why at the top of the task, with its own buttons
 * (`LandingAlert`).
 */
import { useTranslations } from 'next-intl';
import { ExternalLink } from 'lucide-react';
import { dateTime, formatter } from '@/i18n/format';
import { Button } from '@/components/ui/button';
import { Notice } from '@/components/ui/notice';
import { Spinner } from '@/components/ui/spinner';
import { StateSign, type SignState } from '@/components/ui/state-sign';
import { timeAgo } from '@/lib/notifications/inbox-model';
import {
  anyButton,
  checkWords,
  checksInOrder,
  checksSummary,
  failedLanding,
  hasCard,
  landingWords,
  mergeableWords,
  NO_BUTTONS,
  pullTitle,
  pullWords,
  safeLink,
  type CardTone,
} from '@/lib/work/landing';
import { shortSha } from '@/lib/work/task-changes';
import type { PullCheck, TaskLandingState, WorkflowDefinition } from '@/lib/work/types';
import type { PanelState } from './panel-state';
import { Facts, Section } from './section';
import type { Read } from './use-changes';
import { useLandingActions } from './use-landing-actions';

const SIGN: Partial<Record<CardTone, SignState>> = { info: 'run', success: 'done', destructive: 'fail' };

/** A state in words, with its sign when it is good, bad or at work. */
function Word({ tone, children, testId }: { tone: CardTone; children: string; testId?: string }) {
  const sign = SIGN[tone];
  return (
    <span className="work-pr-word">
      {sign && <StateSign state={sign} size={14} hidden />}
      <span data-testid={testId}>{children}</span>
    </span>
  );
}

/** The state of all its checks, as one tone: one that fails says it for all. */
export function checksTone(checks: readonly PullCheck[]): CardTone {
  if (checks.some((check) => check.state === 'failing')) return 'destructive';
  if (checks.some((check) => check.state === 'pending')) return 'info';
  return checks.some((check) => check.state === 'passing') ? 'success' : 'neutral';
}

/** The column whose entry opens the pull request, in words; null when the task is past it or its workflow opens none. */
function opensAt(definition: WorkflowDefinition | null, stage: string): string | null {
  const columns = definition?.columns ?? [];
  const at = columns.findIndex((column) => column.pull_request);
  return at > columns.findIndex((column) => column.id === stage) ? columns[at].label : null;
}

export function PullRequestCard({ panel, landing, brief = false }: { panel: PanelState; landing: Read<TaskLandingState>; brief?: boolean }) {
  const t = useTranslations('work.landing');
  const tCommon = useTranslations('common');
  const { buttons: all, busy, act, refused, dialog } = useLandingActions(panel, landing);
  const state = landing.value;

  if (landing.refused) return null;
  if (!state) return landing.error ? <Notice tone="error">{landing.error}</Notice> : null;
  const after = panel.landsAfter;
  const failed = after.length === 0 && failedLanding(state, panel.landsBy, panel.task.stage, panel.detail.history) !== null;
  // The alert has the buttons of a failure; with no alert, to land again is here. While it waits for the
  // tasks it comes after, the service lands it by itself and refuses a person who asks.
  const buttons = failed ? NO_BUTTONS : { ...all, land: after.length === 0 && (all.land || all.retry), reopen: after.length === 0 && all.reopen };
  // Not opened yet, and nothing went wrong: the stage that opens it says more than the forge's reason.
  const unopened = !state.pull_request || (state.pull_request.number === null && !state.pull_request.failed);
  const later = brief && unopened && !state.opening ? opensAt(panel.definition, panel.task.stage) : null;
  // With no landing and no pull request yet, it still shows for a button (Land, in the column that lands).
  if (!hasCard(state, buttons) && later === null && after.length === 0) return null;

  const pull = state.pull_request;
  const link = safeLink(pull?.url);
  // A failure of before says nothing while a new landing starts, or while it waits for other tasks.
  const result = state.landing?.status === 'failed' && (state.starting || after.length > 0) ? null : state.landing;
  const words = result ? landingWords(result.status, result.nothing) : null;
  // It failed, and the task moved since: what happened last, not what is wrong now.
  const past = result?.status === 'failed' && !failed;
  const opened = pull !== null && pull.number !== null;
  const nothingYet = !pull && !result && !state.opening && !state.starting && later === null && after.length === 0;
  const number = pull && pull.number !== null ? pullTitle(pull) : null;

  return (
    <Section title={brief ? t('landing') : t('pull.name')} testId="work-pr-card" className="work-pr-card">
      {nothingYet && (
        <p className="work-panel-none" data-testid="work-landing-none">
          {t('nothingYet')}
        </p>
      )}
      <Facts
        items={[
          later !== null && { id: 'later', name: t('pull.name'), value: t('opensAt', { column: later }) },
          state.opening && {
            id: 'opening',
            name: t('pull.name'),
            value: (
              <span className="work-pr-word">
                <Spinner size={12} /> {t('opening')}
              </span>
            ),
          },
          opened && {
            id: 'number',
            name: brief ? t('pull.name') : t('number'),
            value: (
              <span className="work-pr-word">
                {link ? (
                  <a href={link} target="_blank" rel="noopener noreferrer" aria-label={number ?? undefined} data-testid="work-pr-link">
                    #{pull.number}
                    <ExternalLink size={12} aria-hidden="true" />
                  </a>
                ) : (
                  <span>#{pull.number}</span>
                )}
                <span className="work-panel-none" data-testid="work-pr-state">
                  {pullWords(pull.state).label}
                </span>
              </span>
            ),
          },
          opened &&
            pull.state === 'open' && {
              id: 'merge',
              name: t('merge'),
              value: (
                <Word tone={mergeableWords(pull.mergeable).tone === 'warning' ? 'destructive' : mergeableWords(pull.mergeable).tone} testId="work-pr-mergeable">
                  {mergeableWords(pull.mergeable).label}
                </Word>
              ),
            },
          opened && {
            id: 'checks',
            name: t('checks.title'),
            value: (
              <Word tone={checksTone(pull.checks)} testId="work-pr-checks">
                {checksSummary(pull.checks)}
              </Word>
            ),
          },
          opened && Boolean(pull.head) && { id: 'branch', name: t('branch'), value: <code>{pull.head}</code> },
          opened && !brief && Boolean(pull.base) && { id: 'base', name: t('base'), value: <code>{pull.base}</code> },
          opened &&
            !brief && {
              id: 'head',
              name: t('head'),
              value: <span data-testid="work-pr-head">{pull.head_commit ? <code>{shortSha(pull.head_commit)}</code> : t('pull.unknown')}</span>,
            },
          after.length > 0 &&
            !result && {
              id: 'after',
              name: t('landing'),
              value: (
                <Word tone="neutral" testId="work-landing-after">
                  {t('after', { tasks: after.map((id) => `#${id}`).join(', ') })}
                </Word>
              ),
            },
          (result || (state.starting && after.length === 0)) && {
            id: 'landing',
            name: t('landing'),
            value: (
              <span data-testid="work-landing">
                {!result ? (
                  <span className="work-pr-word">
                    <Spinner size={12} /> {t('starting')}
                  </span>
                ) : (
                  words && (
                    <>
                      <Word tone={past ? 'neutral' : words.tone} testId="work-landing-status">
                        {words.label}
                      </Word>
                      {result.status === 'landed' && result.commit && (
                        <> {t.rich('asCommit', { commit: shortSha(result.commit), code: (chunks) => <code>{chunks}</code> })}</>
                      )}
                    </>
                  )
                )}
              </span>
            ),
          },
        ]}
      />
      {pull && pull.number === null && pull.reason && later === null && (
        <p className={pull.failed ? 'work-panel-error' : 'work-panel-none'} data-testid="work-pr-reason">
          {pull.failed ? t('notOpened', { reason: pull.reason }) : pull.reason}
        </p>
      )}
      {result?.waiting && <p className="work-panel-none">{result.waiting}</p>}
      {result?.error && !failed && <p className={past ? 'work-panel-none' : 'work-panel-error'}>{result.error}</p>}
      {result?.branch_note && <p className="work-panel-none">{result.branch_note}</p>}
      {pull?.held_reason && <p className="work-panel-none">{pull.held_reason}</p>}
      {!brief && pull && pull.checks.length > 0 && (
        <details className="work-panel-more" open={checksTone(pull.checks) === 'destructive'}>
          <summary>{t('checks.each')}</summary>
          <ul className="work-pr-checks" aria-label={t('checks.title')}>
            {checksInOrder(pull.checks).map((check, index) => {
              const said = checkWords(check.state);
              const checkLink = safeLink(check.link);
              return (
                // Two checks can share a name and a state (two workflows, a matrix): the place keeps each key apart.
                <li key={`${index}:${check.name}:${check.state}`} data-testid="work-pr-check">
                  <StateSign state={SIGN[said.tone] ?? 'wait'} size={14} label={said.label} />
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
          {pull.read_at && (
            <p className="work-panel-none">
              {t('readFrom')}{' '}
              <time dateTime={pull.read_at} title={dateTime(formatter(), pull.read_at)}>
                {timeAgo(pull.read_at)}
              </time>
            </p>
          )}
        </details>
      )}
      {anyButton(buttons) && (
        <div className="work-panel-actions">
          {buttons.land && (
            <Button size="sm" onClick={() => void act('land')} disabled={busy !== null} data-testid="work-land">
              {busy === 'land' && <Spinner size={12} />}
              {t('land')}
            </Button>
          )}
          {buttons.reopen && (
            <Button size="sm" onClick={() => void act('reopen')} disabled={busy !== null} data-testid="work-land-reopen">
              {busy === 'reopen' && <Spinner size={12} />}
              {t('reopen')}
            </Button>
          )}
          {buttons.openAgain && (
            <Button size="sm" variant="secondary" onClick={() => void act('openAgain')} disabled={busy !== null} data-testid="work-pr-retry">
              {busy === 'openAgain' && <Spinner size={12} />}
              {tCommon('retry')}
            </Button>
          )}
          {buttons.discard && (
            <Button size="sm" variant="destructive-ghost" onClick={() => void act('discard')} disabled={busy !== null} data-testid="work-land-discard">
              {busy === 'discard' && <Spinner size={12} />}
              {t('discard.confirm')}
            </Button>
          )}
        </div>
      )}
      {refused && (
        <div data-testid="work-land-refused">
          <Notice tone="error">{refused}</Notice>
        </div>
      )}
      {dialog}
    </Section>
  );
}

/** The pull request in one sentence, where its card does not fit: "Pull request #42 can merge. 6 passing." */
export function pullSentence(state: TaskLandingState | null): { tone: CardTone; number: number; merge: 'yes' | 'no' | 'unknown' | 'merged' | 'closed'; checks: string | null } | null {
  const pull = state?.pull_request;
  if (!pull || pull.number === null) return null;
  const merge = pull.state === 'merged' ? 'merged' : pull.state === 'closed' ? 'closed' : pull.mergeable === true ? 'yes' : pull.mergeable === false ? 'no' : 'unknown';
  const checks = checksTone(pull.checks);
  const tone = checks === 'destructive' || merge === 'no' ? 'destructive' : checks === 'info' ? 'info' : merge === 'yes' || merge === 'merged' ? 'success' : 'neutral';
  return { tone, number: pull.number, merge, checks: pull.checks.length > 0 ? checksSummary(pull.checks) : null };
}

/** The sign of a tone, for a line of text beside it. */
export function toneSign(tone: CardTone): SignState {
  return SIGN[tone] ?? 'wait';
}
