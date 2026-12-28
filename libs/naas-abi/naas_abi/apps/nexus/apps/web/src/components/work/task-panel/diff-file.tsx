'use client';

/**
 * One file of the Changes tab: its status, additions and deletions, and its unified diff. A
 * person who may send the task back selects a line with a click on its number (the old or the
 * new one: the side), and a range with Shift and a click on another number of the same side of
 * the same hunk; then writes a comment under it. Draft comments and the comments of earlier
 * rounds show under their last line, when the diff still holds them.
 */
import { Fragment, useState, type ReactNode } from 'react';
import { ChevronDown, ChevronRight, MessageSquarePlus, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/input';
import {
  FOLD_ROWS,
  MAX_COMMENT_CHARS,
  anchorLabel,
  anchorOf,
  fileStatusLabel,
  fileWithoutDiff,
  isSelected,
  lineOn,
  rowCount,
  rowKey,
  type DiffRow,
  type DiffSide,
  type DraftComment,
  type Hunk,
  type LinePoint,
  type LineSelection,
  type RoundComment,
} from '@/lib/work/task-changes';
import type { ChangedFile } from '@/lib/work/types';
import { Markdown } from './markdown';

export interface DiffFileProps {
  file: ChangedFile;
  /** The file's place in the list (its element's id). */
  index: number;
  hunks: Hunk[];
  /** The caller may comment: the numbers are buttons. */
  canComment: boolean;
  /** Comments may go on the old side (the whole diff, not one since a round). */
  oldSide: boolean;
  selection: LineSelection | null;
  onSelect: (point: LinePoint, extend: boolean) => void;
  onCancel: () => void;
  onComment: (body: string) => void;
  /** Where the drafts and the earlier rounds' comments show (`placeComments`). */
  drafts: Map<string, DraftComment[]>;
  earlier: Map<string, RoundComment[]>;
  onRemoveDraft: (id: string) => void;
}

export function fileElementId(index: number): string {
  return `work-diff-file-${index}`;
}

export function DiffFile(props: DiffFileProps) {
  const t = useTranslations('work.diff');
  const { file, index, hunks } = props;
  const without = fileWithoutDiff(file);
  const big = rowCount(hunks) > FOLD_ROWS;
  const [open, setOpen] = useState(!big);
  return (
    <section className="work-diff-file" id={fileElementId(index)} data-testid="work-diff-file" data-path={file.path}>
      <header className="work-diff-file-head">
        <button
          type="button"
          className="work-diff-fold"
          aria-expanded={open}
          aria-label={open ? t('fold', { path: file.path }) : t('show', { path: file.path })}
          onClick={() => setOpen((o) => !o)}
        >
          {open ? <ChevronDown size={14} aria-hidden="true" /> : <ChevronRight size={14} aria-hidden="true" />}
        </button>
        <span className="work-diff-path">
          {file.old_path && file.old_path !== file.path ? (
            <>
              <span className="work-diff-old-path">{file.old_path}</span> → {file.path}
            </>
          ) : (
            file.path
          )}
        </span>
        <Badge variant="outline">{fileStatusLabel(file.status)}</Badge>
        <span className="work-diff-counts">
          <span className="work-diff-add">+{file.additions}</span> <span className="work-diff-del">−{file.deletions}</span>
        </span>
      </header>
      {open &&
        (without ? (
          <p className="work-diff-without" data-testid="work-diff-without">
            {without}
          </p>
        ) : (
          <DiffTable {...props} />
        ))}
      {!open && big && (
        <p className="work-diff-without">
          {t('lines', { count: rowCount(hunks) })}{' '}
          <Button variant="link" size="sm" onClick={() => setOpen(true)}>
            {t('showIt')}
          </Button>
        </p>
      )}
    </section>
  );
}

function DiffTable({
  file,
  hunks,
  canComment,
  oldSide,
  selection,
  onSelect,
  onCancel,
  onComment,
  drafts,
  earlier,
  onRemoveDraft,
}: DiffFileProps) {
  const t = useTranslations('work.diff');
  const tCommon = useTranslations('common');
  const path = file.path;
  const mine = selection && selection.path === path ? selection : null;
  const anchor = mine ? anchorOf(hunks, mine) : null;
  return (
    <div className="work-diff" role="table" aria-label={t('of', { path })}>
      {hunks.map((hunk, h) => (
        <Fragment key={h}>
          <div className="work-diff-hunk" role="row">
            <span role="cell" className="work-diff-hunk-text">
              {hunk.header}
            </span>
          </div>
          {hunk.rows.map((row, r) => {
            const key = rowKey(h, r);
            const selected = isSelected(mine, path, h, row);
            const end = mine && mine.hunk === h && lineOn(row, mine.side) === mine.end;
            const rowDrafts = drafts.get(key) ?? [];
            const rowEarlier = earlier.get(key) ?? [];
            return (
              <Fragment key={key}>
                <div
                  className={`work-diff-row work-diff-row-${row.kind}${selected ? ' work-diff-selected' : ''}`}
                  role="row"
                  data-testid="work-diff-row"
                  data-old={row.old ?? ''}
                  data-new={row.new ?? ''}
                >
                  <Gutter row={row} side="old" hunk={h} path={path} enabled={canComment && oldSide} onSelect={onSelect} />
                  <Gutter row={row} side="new" hunk={h} path={path} enabled={canComment} onSelect={onSelect} />
                  <span role="cell" className="work-diff-sign" aria-hidden="true">
                    {row.kind === 'add' ? '+' : row.kind === 'del' ? '−' : ' '}
                  </span>
                  <span role="cell" className="work-diff-code">
                    {row.text || ' '}
                  </span>
                </div>
                {rowEarlier.map((comment, i) => (
                  <Inline key={`e${i}`} kind="earlier" label={t('earlier', { round: comment.round, place: anchorLabel(comment) })}>
                    <Markdown text={comment.body} />
                  </Inline>
                ))}
                {rowDrafts.map((comment) => (
                  <Inline
                    key={comment.id}
                    kind="draft"
                    label={t('draft', { place: anchorLabel(comment) })}
                    onRemove={() => onRemoveDraft(comment.id)}
                  >
                    <Markdown text={comment.body} />
                  </Inline>
                ))}
                {end && anchor && (
                  <div className="work-diff-inline work-diff-composer" role="row">
                    <div role="cell">
                      {'refusal' in anchor ? (
                        <p className="work-diff-refusal" data-testid="work-comment-refusal">
                          {anchor.refusal}{' '}
                          <Button variant="link" size="sm" onClick={onCancel}>
                            {tCommon('cancel')}
                          </Button>
                        </p>
                      ) : (
                        <Composer label={anchorLabel(anchor)} onCancel={onCancel} onComment={onComment} />
                      )}
                    </div>
                  </div>
                )}
              </Fragment>
            );
          })}
        </Fragment>
      ))}
    </div>
  );
}

function Gutter({
  row,
  side,
  hunk,
  path,
  enabled,
  onSelect,
}: {
  row: DiffRow;
  side: DiffSide;
  hunk: number;
  path: string;
  enabled: boolean;
  onSelect: (point: LinePoint, extend: boolean) => void;
}) {
  const t = useTranslations('work.diff');
  const line = lineOn(row, side);
  if (line === null || !enabled) {
    return (
      <span role="cell" className="work-diff-number">
        {line ?? ''}
      </span>
    );
  }
  return (
    <span role="cell" className="work-diff-number">
      <button
        type="button"
        className="work-diff-number-button"
        title={t('commentLine', { line, side })}
        aria-label={t('lineSide', { line, side })}
        data-testid={`work-diff-line-${side}`}
        onClick={(event) => onSelect({ path, side, hunk, line }, event.shiftKey)}
      >
        {line}
      </button>
    </span>
  );
}

function Inline({
  kind,
  label,
  children,
  onRemove,
}: {
  kind: 'draft' | 'earlier';
  label: string;
  children: ReactNode;
  onRemove?: () => void;
}) {
  const t = useTranslations('work.diff');
  return (
    <div className={`work-diff-inline work-diff-inline-${kind}`} role="row" data-testid={`work-diff-${kind}`}>
      <div role="cell">
        <p className="work-diff-inline-label">
          {label}
          {onRemove && (
            <button type="button" className="work-diff-inline-remove" aria-label={t('removeDraft', { place: label })} onClick={onRemove}>
              <X size={12} aria-hidden="true" />
            </button>
          )}
        </p>
        {children}
      </div>
    </div>
  );
}

function Composer({ label, onCancel, onComment }: { label: string; onCancel: () => void; onComment: (body: string) => void }) {
  const t = useTranslations('work.diff');
  const tCommon = useTranslations('common');
  const [text, setText] = useState('');
  const body = text.trim();
  const add = () => {
    if (body && body.length <= MAX_COMMENT_CHARS) onComment(body);
  };
  return (
    <form
      className="work-diff-composer-form"
      onSubmit={(event) => {
        event.preventDefault();
        add();
      }}
    >
      <p className="work-diff-inline-label">{t('commentOn', { place: label })}</p>
      <Textarea
        aria-label={t('commentOnMarkdown', { place: label })}
        placeholder={t('write')}
        rows={3}
        autoFocus
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
            event.preventDefault();
            add();
          } else if (event.key === 'Escape' && !text) {
            event.preventDefault();
            event.stopPropagation();
            onCancel();
          }
        }}
        data-testid="work-comment-draft"
      />
      {body.length > MAX_COMMENT_CHARS && (
        <p className="work-diff-refusal">{t('atMost', { max: MAX_COMMENT_CHARS })}</p>
      )}
      <div className="work-diff-composer-actions">
        <Button type="submit" size="sm" disabled={!body || body.length > MAX_COMMENT_CHARS} data-testid="work-comment-add">
          <MessageSquarePlus size={12} aria-hidden="true" />
          {t('add')}
        </Button>
        <Button type="button" size="sm" variant="ghost" onClick={onCancel}>
          {tCommon('cancel')}
        </Button>
      </div>
    </form>
  );
}
