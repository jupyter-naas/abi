'use client';

/**
 * The Changes tab of the task panel: the task's diff (all of it, or since a review round), the line
 * comments a person writes on it, and one box at the end for the review: what must change, send back,
 * approve. Its pull request, its files and its review rounds stand beside it at full size (`aside`),
 * else around the diff.
 *
 * Comments are a draft in the browser until they are sent (`useDrafts`). One send is one round:
 * `POST /tasks/{id}/send-back` with the note and every comment, then the task is in its build
 * column. A send that may have reached the API keeps its idempotency key, so sending the same
 * drafts again writes one note only.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { CornerUpLeft, RefreshCw, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, translate, type Message } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { Select, Textarea } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { SkeletonGroup, Skeleton } from '@/components/ui/skeleton';
import { Spinner } from '@/components/ui/spinner';
import { StateSign } from '@/components/ui/state-sign';
import { toast } from '@/components/ui/toast';
import { Since } from '@/components/work/since';
import { approvingEdges, authorLabel, columnLabel } from '@/lib/work/task-panel';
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
import type { ChangedFile, LineComment, Round, TaskDiff, TaskLandingState } from '@/lib/work/types';
import { Counts } from './diff-counts';
import { DiffFile, fileElementId } from './diff-file';
import { Markdown } from './markdown';
import type { PanelState } from './panel-state';
import { PullRequestCard, pullSentence, toneSign } from './pull-request-card';
import { Section } from './section';
import { newId, useDiff, useDrafts, useRounds, type Read } from './use-changes';

/** Why there is no change to show, for a reader. A reason this page does not know shows as the service says it. */
const NOTHING: Record<string, Message> = {
  nothing: msg('work.changes.none.nothing'),
  landed: msg('work.changes.none.landed'),
  gone: msg('work.changes.none.gone'),
  no_repository: msg('work.changes.none.noRepository'),
  unpushed: msg('work.changes.none.unpushed'),
};

export function TaskChanges({
  panel,
  landing,
  aside,
  onCount,
}: {
  panel: PanelState;
  /** The task's pull request and landing, read by the panel. */
  landing: Read<TaskLandingState>;
  /** The column beside the task, when there is room for one: the facts go there. */
  aside: HTMLElement | null;
  /** How many files changed, once read. */
  onCount: (files: number | null) => void;
}) {
  const t = useTranslations('work.changes');
  const tTask = useTranslations('work.task');
  const { api, task, definition, allowed, workspaceId } = panel;
  const [since, setSince] = useState<number | null>(null);
  const [roundGone, setRoundGone] = useState<{ round: number; reason: string } | null>(null);
  const [selection, setSelection] = useState<LineSelection | null>(null);
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);

  const [approving, setApproving] = useState(false);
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
  const count = shown && shown.since === null ? shown.files.length : null;
  useEffect(() => {
    if (count !== null) onCount(count);
  }, [count, onCount]);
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

  const approve = async (to: string) => {
    setApproving(true);
    try {
      await api.approveStage(task.id, to);
      panel.done();
    } catch (error) {
      panel.report(error, tTask('notApproved'));
    } finally {
      setApproving(false);
    }
  };

  const draftList = draftsInOrder(drafts.comments);
  const files = shown?.files ?? [];
  const sum = totals(files);
  const choices = roundChoices(roundList);
  const target = buildColumn(definition);
  const sendable = canSendBack(allowed, definition, task.stage);
  const gates = approvingEdges(allowed, definition, task);
  const sentence = pullSentence(landing.value);

  const fileList = files.length > 0 && (
    <ol className="work-panel-rows" aria-label={t('files')}>
      {files.map((file, index) => (
        <li key={`${index}:${file.path}`} data-testid="work-changes-file">
          <button
            type="button"
            className="work-panel-row work-changes-file"
            onClick={() => document.getElementById(fileElementId(index))?.scrollIntoView({ block: 'start' })}
          >
            <bdi dir="ltr" className="work-diff-path">
              {file.path}
            </bdi>
            <FileMark file={file} />
          </button>
        </li>
      ))}
    </ol>
  );
  const pullCard = <PullRequestCard panel={panel} landing={landing} />;
  const roundRows = (
    <>
      {rounds.error && !rounds.value ? (
        <Notice tone="error">{rounds.error}</Notice>
      ) : roundList.length === 0 ? (
        <p className="work-panel-none">{rounds.value ? t('noRound') : t('loadingRounds')}</p>
      ) : (
        <ol className="work-panel-rows" aria-label={t('rounds')}>
          {roundsInOrder(roundList).map((round) => (
            <RoundRow
              key={round.number}
              round={round}
              from={t('sentBackFrom', { author: authorLabel(round, definition), column: columnLabel(definition, round.source) })}
            />
          ))}
        </ol>
      )}
    </>
  );

  return (
    <div className="work-changes" data-testid="work-changes">
      {aside
        ? createPortal(
            <>
              {pullCard}
              {files.length > 0 && (
                <Section title={t('filesChanged')} count={files.length}>
                  {fileList}
                </Section>
              )}
              <Section title={t('rounds')}>{roundRows}</Section>
            </>,
            aside,
          )
        : sentence ? (
            // The whole card is one press away; it is open when something of it waits for a person.
            <details className="work-panel-more work-changes-pull" open={sentence.tone === 'destructive' || task.stage === lands(panel)}>
              <summary>
                <StateSign state={toneSign(sentence.tone)} hidden />
                <span>
                  {t('pull', { number: sentence.number, merge: sentence.merge })}
                  {sentence.checks && ` ${t('pullChecks', { checks: sentence.checks })}`}
                </span>
              </summary>
              {pullCard}
            </details>
          ) : (
            pullCard
          )}

      {roundGone !== null && (
        <Notice tone="warning">
          <span data-testid="work-round-gone">{t('roundGone', { round: roundGone.round, reason: roundGone.reason })}</span>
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
            {!diff.refused && (
              <>
                {' '}
                <Button variant="link" size="sm" onClick={diff.reload} data-testid="work-changes-reload">
                  {t('reload')}
                </Button>
              </>
            )}
          </Notice>
        ) : (
          <SkeletonGroup label={t('loading')}>
            <Skeleton className="h-9" />
            <Skeleton className="mt-3 h-40" />
          </SkeletonGroup>
        )
      ) : shown.nothing ? (
        <p className="work-panel-none" data-testid="work-changes-nothing">
          {translate(NOTHING[shown.nothing] ?? shown.reason ?? msg('work.changes.nothing'))}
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
          <div className="work-changes-tools">
            {choices.length > 1 && (
              <label className="work-changes-round">
                <span className="sr-only">{t('toShow')}</span>
                <Select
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
                </Select>
              </label>
            )}
            {canComment && files.length > 0 && (
              <p className="work-panel-none work-changes-hint" title={t('commentHint')}>
                {t('commentShort')}
                {!oldSide && ` ${t('newSideOnly')}`}
              </p>
            )}
            <span className="work-panel-spacer" />
            {shown.base && (
              <span className="work-panel-row-meta work-changes-base" data-testid="work-changes-base">
                {t.rich('base', { branch: shown.base, code: (chunks) => <code>{chunks}</code> })}
              </span>
            )}
            {shown.head && (
              <code className="work-panel-row-meta" title={shown.branch ?? undefined} data-testid="work-changes-head">
                {shortSha(shown.head)}
              </code>
            )}
            <Button variant="ghost" size="icon" aria-label={t('reload')} title={t('reload')} onClick={diff.reload} disabled={diff.loading} data-testid="work-changes-reload">
              {diff.loading ? <Spinner size={14} /> : <RefreshCw size={14} aria-hidden="true" />}
            </Button>
          </div>
          {shown.truncated && <Notice tone="warning">{t('truncated')}</Notice>}
          {files.length === 0 ? (
            <p className="work-panel-none">{t('noFile')}</p>
          ) : (
            !aside && (
              <details className="work-panel-more">
                <summary>
                  <span>{t('fileCount', { count: files.length })}</span>
                  <Counts additions={sum.additions} deletions={sum.deletions} />
                </summary>
                {fileList}
              </details>
            )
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

      {!aside && roundList.length > 0 && <Section title={t('rounds')}>{roundRows}</Section>}

      {(sendable || gates.length > 0 || hasDrafts(drafts)) && (
        <form
          className="work-review"
          aria-label={t('review')}
          data-testid="work-review"
          onSubmit={(event) => {
            event.preventDefault();
            void send();
          }}
        >
          {sendable && (
            <Textarea
              aria-label={t('roundNote')}
              placeholder={t('whatMustChange')}
              title={t('roundNotePlaceholder')}
              rows={1}
              value={drafts.body}
              onChange={(event) => update((d) => setDraftBody(d, event.target.value))}
              data-testid="work-review-body"
            />
          )}
          {!sendable && hasDrafts(drafts) && <p className="work-panel-none">{t('cannotSendBack', { column: columnLabel(definition, task.stage) })}</p>}
          {sendError && (
            <p className="work-panel-error" role="alert">
              {sendError}
            </p>
          )}
          <div className="work-review-line">
            {draftList.length > 0 && (
              <details className="work-panel-more work-review-drafts">
                <summary>{t('notSent', { count: draftList.length })}</summary>
                <ul aria-label={t('drafts')}>
                  {draftList.map((comment) => (
                    <li key={comment.id} data-testid="work-review-draft">
                      <span className="work-review-anchor">
                        {anchorLabel(comment)}
                        {head && !sameCommit(comment.commit, head) && ` · ${t('onCommit', { commit: shortSha(comment.commit) })}`}
                      </span>
                      <span className="work-review-body">{comment.body}</span>
                      <button
                        type="button"
                        className="work-diff-inline-remove touch-target"
                        aria-label={t('removeDraft', { place: anchorLabel(comment) })}
                        onClick={() => update((d) => removeDraft(d, comment.id))}
                      >
                        <X size={14} aria-hidden="true" />
                      </button>
                    </li>
                  ))}
                </ul>
              </details>
            )}
            <span className="work-panel-spacer" />
            {hasDrafts(drafts) && (
              <Button type="button" variant="ghost" onClick={clear} disabled={sending} aria-label={t('discardDrafts')} data-testid="work-review-clear">
                {t('discard')}
              </Button>
            )}
            {sendable && target && (
              <Button
                type="submit"
                variant={gates.length > 0 ? 'secondary' : 'primary'}
                disabled={sending || !hasDrafts(drafts)}
                title={hasDrafts(drafts) ? undefined : t('round.empty')}
                data-testid="work-send-back"
              >
                {sending && <Spinner size={12} />}
                {t('sendBackTo', { column: columnLabel(definition, target) })}
              </Button>
            )}
            {gates.map((edge) => (
              <Button key={edge.to} type="button" disabled={approving || sending} onClick={() => void approve(edge.to)} data-testid="work-review-approve">
                {approving && <Spinner size={12} />}
                {tTask('approveTo', { column: columnLabel(definition, edge.to) })}
              </Button>
            ))}
          </div>
        </form>
      )}
    </div>
  );
}

/** The column that lands the work, in the task's workflow. */
function lands({ definition }: PanelState): string | null {
  return definition?.columns.find((column) => column.lands)?.id ?? null;
}

function FileMark({ file }: { file: ChangedFile }): ReactNode {
  const t = useTranslations('work.changes');
  if (file.binary) return <span className="work-panel-row-meta">{t('binaryShort')}</span>;
  if (file.too_large) return <span className="work-panel-row-meta">{t('tooLargeShort')}</span>;
  return (
    <>
      {file.status !== 'modified' && file.status !== 'changed' && <span className="work-panel-row-meta">{fileStatusLabel(file.status)}</span>}
      <Counts additions={file.additions} deletions={file.deletions} />
    </>
  );
}

/** One review round: who sent the task back, and on a press its note and its comments. */
function RoundRow({ round, from }: { round: Round; from: string }) {
  const t = useTranslations('work.changes');
  const comments = round.note?.comments ?? [];
  const holds = Boolean(round.note?.body) || comments.length > 0;
  const line = (
    <>
      <CornerUpLeft size={14} aria-hidden="true" className="rtl:-scale-x-100" />
      <span className="work-panel-run-words">
        <span className="work-panel-run-agent">{t('roundNumber', { number: round.number })}</span>
        <span className="work-panel-run-about">
          <span>{comments.length > 0 ? t('roundComments', { from, count: comments.length }) : from}</span>
        </span>
      </span>
      <Since at={round.at} className="work-panel-row-meta" />
    </>
  );
  return (
    <li data-testid="work-round">
      {holds ? (
        <details className="work-panel-round">
          <summary className="work-panel-row">{line}</summary>
          <div className="work-panel-round-body">
            {round.note?.body && <Markdown text={round.note.body} />}
            {comments.length > 0 && <CommentList comments={comments} />}
          </div>
        </details>
      ) : (
        <div className="work-panel-row work-panel-row-still">{line}</div>
      )}
    </li>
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
