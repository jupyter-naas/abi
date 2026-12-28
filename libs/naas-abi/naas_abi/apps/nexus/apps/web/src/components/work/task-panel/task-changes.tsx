'use client';

/**
 * The Changes tab of the task panel: the pull request card, the task's diff (all of it, or since
 * a review round), the line comments a person writes on it, the "Send back with comments" form,
 * and the review rounds with their comments.
 *
 * Comments are a draft in the browser until they are sent (`useDrafts`). One send is one round:
 * `POST /tasks/{id}/send-back` with the note and every comment, then the task is in its build
 * column. A send that may have reached the API keeps its idempotency key, so sending the same
 * drafts again writes one note only.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { GitCompare, RefreshCw, Send, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { dateTime, formatter } from '@/i18n/format';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { Loading, Spinner } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import { timeAgo } from '@/lib/notifications/inbox-model';
import { authorLabel, columnLabel } from '@/lib/work/task-panel';
import {
  addDraft,
  afterSend,
  anchorLabel,
  anchorOf,
  buildColumn,
  canSendBack,
  draftsInOrder,
  fileStatusLabel,
  hasDrafts,
  keptSince,
  newerHead,
  parsePatch,
  placeComments,
  removeDraft,
  roundChoices,
  roundComments,
  roundsInOrder,
  sameCommit,
  selectLine,
  sendBackInput,
  sendRefusal,
  setDraftBody,
  shortSha,
  totals,
  type LinePoint,
  type LineSelection,
} from '@/lib/work/task-changes';
import type { LineComment, TaskDiff } from '@/lib/work/types';
import { DiffFile, fileElementId } from './diff-file';
import { Markdown } from './markdown';
import type { PanelState } from './panel-state';
import { PullRequestCard } from './pull-request-card';
import { newId, useDiff, useDrafts, useLanding, useRounds } from './use-changes';

export function TaskChanges({ panel }: { panel: PanelState }) {
  const t = useTranslations('work.changes');
  const { api, task, definition, allowed, workspaceId } = panel;
  const [since, setSince] = useState<number | null>(null);
  const [roundGone, setRoundGone] = useState<{ round: number; reason: string } | null>(null);
  const [selection, setSelection] = useState<LineSelection | null>(null);
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);

  const landing = useLanding(api, task.id, task.project_id);
  const rounds = useRounds(api, task.id, task.project_id);
  const onRoundGone = useCallback((gone: number, reason: string) => {
    setRoundGone({ round: gone, reason });
    setSince(null);
  }, []);
  const diff = useDiff(api, task.id, since, onRoundGone);
  const { drafts, update, clear } = useDrafts(workspaceId, task.id);

  const roundList = useMemo(() => rounds.value?.items ?? [], [rounds.value]);
  // A round the rounds no longer offer (no head) is not a choice.
  const chosen = keptSince(since, rounds.value ? roundList : null);
  useEffect(() => {
    if (chosen !== since) setSince(chosen);
  }, [chosen, since]);

  const shown = diff.value;
  const head = shown?.head ?? null;
  const oldSide = shown?.since === null || shown?.since === undefined;
  const parsed = useMemo(
    () => (shown?.files ?? []).map((file) => ({ file, hunks: file.patch ? parsePatch(file.patch) : [] })),
    [shown],
  );
  const earlier = useMemo(() => roundComments(roundList), [roundList]);
  const canComment = canSendBack(allowed, definition, task.stage) && Boolean(head);

  // The pull request's head when the diff was read: only a head it changes to after that read
  // says that the branch moved (its record is read from the forge less often than the diff).
  const pullHead = landing.value ? (landing.value.pull_request?.head_commit ?? null) : undefined;
  const latestPullHead = useRef(pullHead);
  latestPullHead.current = pullHead;
  const [seen, setSeen] = useState<{ diff: TaskDiff; head: string | null | undefined } | null>(null);
  useEffect(() => {
    if (shown) setSeen({ diff: shown, head: latestPullHead.current });
  }, [shown]);
  useEffect(() => {
    // The diff came before the first read of the pull request: that first read is the head at the diff read.
    if (pullHead !== undefined) setSeen((kept) => (kept && kept.head === undefined ? { ...kept, head: pullHead } : kept));
  }, [pullHead]);
  const moved = newerHead(shown, pullHead, seen && seen.diff === shown ? seen.head : undefined);

  // A new diff (another round, a read again) drops a selection it may not hold.
  useEffect(() => setSelection(null), [shown]);

  const onSelect = useCallback((point: LinePoint, extend: boolean) => {
    setSendError(null);
    setSelection((current) => selectLine(current, point, extend));
  }, []);

  const onComment = (body: string) => {
    if (!selection || !head) return;
    const file = parsed.find((p) => p.file.path === selection.path);
    if (!file) return;
    const anchor = anchorOf(file.hunks, selection);
    if ('refusal' in anchor) return;
    update((d) => addDraft(d, anchor, head, body, newId()));
    setSelection(null);
  };

  const send = async () => {
    if (sending) return;
    const refusal = sendRefusal(drafts);
    if (refusal) {
      setSendError(refusal);
      return;
    }
    const key = drafts.key ?? newId();
    const keyed = { ...drafts, key };
    update(keyed); // a send that may reach the API keeps its key: sent again, it writes one note
    setSending(true);
    setSendError(null);
    try {
      const sent = await api.sendBack(task.id, sendBackInput(keyed, key));
      // Only what was sent goes: a comment or note written while it was on its way stays.
      update((current) => afterSend(current, keyed));
      setSelection(null);
      if (sent.repeated) {
        toast({ tone: 'info', title: t('alreadySent'), detail: t('notMovedAgain') });
      } else {
        toast({ tone: 'success', title: t('sentBackTo', { column: columnLabel(definition, sent.task.stage) }) });
      }
      rounds.reload();
      landing.reload();
      panel.done();
    } catch (error) {
      panel.report(error, t('notSentBack'));
    } finally {
      setSending(false);
    }
  };

  const draftList = draftsInOrder(drafts.comments);
  const sum = totals(shown?.files ?? []);
  const choices = roundChoices(roundList);
  const target = buildColumn(definition);

  return (
    <div className="work-changes" data-testid="work-changes">
      <PullRequestCard panel={panel} landing={landing} />

      <section className="work-panel-section" aria-labelledby="work-changes-title">
        <div className="work-panel-section-head">
          <h2 id="work-changes-title" className="work-panel-section-title">
            {t('title')}{' '}
            {shown && shown.files.length > 0 && <span className="work-panel-count">{shown.files.length}</span>}
          </h2>
          <span className="work-panel-header-spacer" />
          {choices.length > 1 && (
            <label className="work-changes-round">
              <span className="sr-only">{t('toShow')}</span>
              <select
                value={since === null ? '' : String(since)}
                onChange={(event) => {
                  setRoundGone(null);
                  setSince(event.target.value ? Number(event.target.value) : null);
                }}
                data-testid="work-changes-since"
              >
                {choices.map((choice) => (
                  <option key={choice.label} value={choice.since === null ? '' : String(choice.since)}>
                    {choice.label}
                  </option>
                ))}
              </select>
            </label>
          )}
          <Button
            variant="ghost"
            size="icon"
            aria-label={t('reload')}
            title={t('reload')}
            onClick={diff.reload}
            disabled={diff.loading}
            data-testid="work-changes-reload"
          >
            {diff.loading ? <Spinner size={14} /> : <RefreshCw size={14} aria-hidden="true" />}
          </Button>
        </div>

        {roundGone !== null && (
          <Notice tone="warning">
            <span data-testid="work-round-gone">
              {t('roundGone', { round: roundGone.round, reason: roundGone.reason })}
            </span>
          </Notice>
        )}
        {moved && (
          <Notice tone="info">
            <span data-testid="work-changes-moved">
              {t.rich('moved', { commit: shortSha(moved), code: (chunks) => <code>{chunks}</code> })}{' '}
              <Button variant="link" size="sm" onClick={diff.reload}>
                {t('showNew')}
              </Button>
            </span>
          </Notice>
        )}

        {!shown ? (
          diff.error ? (
            <Notice tone={diff.refused ? 'warning' : 'error'}>
              {diff.refused ? t('mayNotRead', { error: diff.error }) : diff.error}
            </Notice>
          ) : (
            <Loading label={t('loading')} />
          )
        ) : shown.nothing ? (
          <p className="work-panel-none" data-testid="work-changes-nothing">
            {shown.reason ?? t('nothing')}
            {shown.nothing === 'landed' && shown.commit && (
              <>
                {' '}
                (<code>{shortSha(shown.commit)}</code>)
              </>
            )}
          </p>
        ) : (
          <>
            {diff.error && <Notice tone="error">{diff.error}</Notice>}
            <p className="work-changes-meta">
              <GitCompare size={12} aria-hidden="true" />
              {shown.branch && <code>{shown.branch}</code>}
              {shown.head && (
                <>
                  {' '}
                  {t.rich('at', { commit: shortSha(shown.head), code: (chunks) => <code data-testid="work-changes-head">{chunks}</code> })}
                </>
              )}
              {shown.since !== null
                ? ` · ${t('sinceRound', { number: shown.since })}`
                : shown.base && (
                    <>
                      {' '}
                      {t.rich('against', { base: shown.base, code: (chunks) => <code>{chunks}</code> })}
                    </>
                  )}
              {' · '}
              <span className="work-diff-add">+{sum.additions}</span> <span className="work-diff-del">−{sum.deletions}</span>
            </p>
            {shown.truncated && (
              <Notice tone="warning">{t('truncated')}</Notice>
            )}
            {shown.files.length === 0 ? (
              <p className="work-panel-none">{t('noFile')}</p>
            ) : (
              <ol className="work-changes-files" aria-label={t('files')}>
                {shown.files.map((file, index) => (
                  <li key={`${index}:${file.path}`} data-testid="work-changes-file">
                    <button
                      type="button"
                      className="work-changes-file-link"
                      onClick={() => document.getElementById(fileElementId(index))?.scrollIntoView({ block: 'start' })}
                    >
                      <span className="work-diff-path">{file.path}</span>
                    </button>
                    <span className="work-changes-file-status">
                      {file.binary ? t('binaryShort') : file.too_large ? t('tooLargeShort') : fileStatusLabel(file.status)}
                    </span>
                    <span className="work-diff-counts">
                      <span className="work-diff-add">+{file.additions}</span>{' '}
                      <span className="work-diff-del">−{file.deletions}</span>
                    </span>
                  </li>
                ))}
              </ol>
            )}
            {canComment && (
              <p className="work-panel-hint">
                {t('commentHint')}
                {!oldSide && ` ${t('newSideOnly')}`}
              </p>
            )}
            {parsed.map(({ file, hunks }, index) => (
              <DiffFile
                key={`${index}:${file.path}`}
                file={file}
                index={index}
                hunks={hunks}
                canComment={canComment}
                oldSide={oldSide}
                selection={selection}
                onSelect={onSelect}
                onCancel={() => setSelection(null)}
                onComment={onComment}
                drafts={placeComments(file.path, hunks, drafts.comments, head, oldSide)}
                earlier={placeComments(file.path, hunks, earlier, head, oldSide)}
                onRemoveDraft={(id) => update((d) => removeDraft(d, id))}
              />
            ))}
          </>
        )}
      </section>

      {(canSendBack(allowed, definition, task.stage) || hasDrafts(drafts)) && (
        <section className="work-panel-section work-review" aria-labelledby="work-review-title" data-testid="work-review">
          <h2 id="work-review-title" className="work-panel-section-title">
            {t('review')}{' '} {draftList.length > 0 && <span className="work-panel-count">{draftList.length}</span>}
          </h2>
          {draftList.length > 0 && (
            <ul className="work-review-drafts" aria-label={t('drafts')}>
              {draftList.map((comment) => (
                <li key={comment.id} data-testid="work-review-draft">
                  <span className="work-review-anchor">
                    {anchorLabel(comment)}
                    {head && !sameCommit(comment.commit, head) && ` · ${t('onCommit', { commit: shortSha(comment.commit) })}`}
                  </span>
                  <span className="work-review-body">{comment.body}</span>
                  <button
                    type="button"
                    className="work-diff-inline-remove"
                    aria-label={t('removeDraft', { place: anchorLabel(comment) })}
                    onClick={() => update((d) => removeDraft(d, comment.id))}
                  >
                    <X size={12} aria-hidden="true" />
                  </button>
                </li>
              ))}
            </ul>
          )}
          {canSendBack(allowed, definition, task.stage) ? (
            <form
              className="work-panel-note-form"
              onSubmit={(event) => {
                event.preventDefault();
                void send();
              }}
            >
              <Textarea
                aria-label={t('roundNote')}
                placeholder={t('roundNotePlaceholder')}
                rows={3}
                value={drafts.body}
                onChange={(event) => update((d) => setDraftBody(d, event.target.value))}
                data-testid="work-review-body"
              />
              {sendError && (
                <p className="work-diff-refusal" role="alert">
                  {sendError}
                </p>
              )}
              <div className="work-diff-composer-actions">
                <Button type="submit" size="sm" disabled={sending || !hasDrafts(drafts)} data-testid="work-send-back">
                  {sending ? <Spinner size={12} /> : <Send size={12} aria-hidden="true" />}
                  {t('sendBack')}
                </Button>
                {hasDrafts(drafts) && (
                  <Button type="button" size="sm" variant="ghost" onClick={clear} disabled={sending} data-testid="work-review-clear">
                    {t('discardDrafts')}
                  </Button>
                )}
              </div>
              {target && (
                <p className="work-panel-hint">
                  {t('goesBackTo', { column: columnLabel(definition, target) })}
                </p>
              )}
            </form>
          ) : (
            <p className="work-panel-hint">
              {t('cannotSendBack', { column: columnLabel(definition, task.stage) })}{' '}
              <Button variant="link" size="sm" onClick={clear}>
                {t('discardThem')}
              </Button>
            </p>
          )}
        </section>
      )}

      <section className="work-panel-section" aria-labelledby="work-rounds-title">
        <h2 id="work-rounds-title" className="work-panel-section-title">
          {t('rounds')}{' '} {roundList.length > 0 && <span className="work-panel-count">{roundList.length}</span>}
        </h2>
        {rounds.error && !rounds.value ? (
          <Notice tone="error">{rounds.error}</Notice>
        ) : roundList.length === 0 ? (
          <p className="work-panel-none">{rounds.value ? t('noRound') : t('loadingRounds')}</p>
        ) : (
          <ol className="work-panel-notes" aria-label={t('rounds')}>
            {roundsInOrder(roundList).map((round) => (
              <li key={round.number} className="work-panel-note" data-testid="work-round">
                <p className="work-panel-note-meta">
                  <span className="work-panel-note-author">{t('roundNumber', { number: round.number })}</span>
                  <span>
                    {t('sentBackFrom', { author: authorLabel(round, definition), column: columnLabel(definition, round.source) })}
                  </span>
                  <time dateTime={round.at} title={dateTime(formatter(), round.at)}>
                    {timeAgo(round.at)}
                  </time>
                  {round.head && <code>{shortSha(round.head)}</code>}
                </p>
                {round.note?.body && <Markdown text={round.note.body} />}
                {round.note?.comments && round.note.comments.length > 0 && <CommentList comments={round.note.comments} />}
              </li>
            ))}
          </ol>
        )}
      </section>
    </div>
  );
}

/** A note's line comments, as a list: where each is, the lines it quotes, and its text. */
export function CommentList({ comments }: { comments: readonly LineComment[] }) {
  const t = useTranslations('work.changes');
  return (
    <ul className="work-comments" aria-label={t('lineComments')}>
      {comments.map((comment, index) => (
        <li key={index} className="work-comment" data-testid="work-line-comment">
          <p className="work-comment-anchor">
            <code>{anchorLabel(comment)}</code> <span className="work-comment-commit">{t('onCommit', { commit: shortSha(comment.commit) })}</span>
          </p>
          {comment.text && <pre className="work-comment-quote">{comment.text}</pre>}
          <Markdown text={comment.body} />
        </li>
      ))}
    </ul>
  );
}
