'use client';

/** A file change as a header (path, `+N −M`) and, on a click, its unified hunks. */
import { useMemo, useState } from 'react';
import { ChevronRight } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { diffCounts, fileDiff } from '@/lib/agent-sessions/diff';
import type { DiffChange } from '@/lib/agent-sessions/reducer';
import { CutNote } from './cut-note';

/** Lines shown before "Show all". */
export const DIFF_COLLAPSED_LINES = 200;

export function DiffView({ change, defaultOpen = false }: { change: DiffChange; defaultOpen?: boolean }) {
  const t = useTranslations('agentSessions.diff');
  const [open, setOpen] = useState(defaultOpen);
  const [all, setAll] = useState(false);
  const diff = useMemo(() => fileDiff(change.path, change.oldText, change.newText), [change]);
  let budget = all ? Number.POSITIVE_INFINITY : DIFF_COLLAPSED_LINES;
  const hidden = Math.max(0, diff.lineCount - DIFF_COLLAPSED_LINES);
  return (
    <div className="agent-session-diff" data-diff-path={change.path}>
      <button
        type="button"
        className="agent-session-diff-header"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <ChevronRight size={12} aria-hidden="true" className="agent-session-chevron" data-open={open ? '' : undefined} />
        <span className="agent-session-diff-path">
          <bdi dir="ltr">{change.path}</bdi>
        </span>
        {diff.isNew && <span className="agent-session-diff-new">{t('new')}</span>}
        <span className="agent-session-diff-counts">
          <bdi dir="ltr">
            <span className="is-add">+{diff.added}</span> <span className="is-del">−{diff.removed}</span>
          </bdi>
          <span className="sr-only">{diffCounts(diff)}</span>
        </span>
      </button>
      {change.truncated && <CutNote />}
      {open && (
        <div className="agent-session-diff-body">
          {diff.unchanged && <p className="agent-session-diff-empty">{t('noChange')}</p>}
          {diff.hunks.map((hunk, h) => {
            if (budget <= 0) return null;
            const lines = hunk.lines.slice(0, budget);
            budget -= lines.length;
            return (
              <div key={h} className="agent-session-diff-hunk" dir="ltr">
                <div className="agent-session-diff-hunk-header">{hunk.header}</div>
                {lines.map((line, i) => (
                  <div key={i} className={`agent-session-diff-line is-${line.type}`}>
                    <span className="agent-session-diff-no">{line.oldNo ?? ''}</span>
                    <span className="agent-session-diff-no">{line.newNo ?? ''}</span>
                    <span className="agent-session-diff-mark" aria-hidden="true">
                      {line.type === 'add' ? '+' : line.type === 'del' ? '−' : ' '}
                    </span>
                    <span className="agent-session-diff-text">{line.text || ' '}</span>
                  </div>
                ))}
              </div>
            );
          })}
          {!all && hidden > 0 && (
            <Button variant="link" size="sm" onClick={() => setAll(true)} className="agent-session-diff-more">
              {t('showAll', { count: hidden })}
            </Button>
          )}
        </div>
      )}
    </div>
  );
}
