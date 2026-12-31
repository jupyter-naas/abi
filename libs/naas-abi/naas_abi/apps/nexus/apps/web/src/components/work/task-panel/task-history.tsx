'use client';

/** What happened to the task and who did it, newest first: its moves and edits, and its agents' starts and ends. */
import { useMemo, useState } from 'react';
import { ArrowRight, GitMerge, Pencil, Plus } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { StateSign } from '@/components/ui/state-sign';
import { Since } from '@/components/work/since';
import { authorLabel, historyText, timeline, type TimelineLine } from '@/lib/work/task-panel';
import type { PanelState } from './panel-state';

/** The lines shown before "Show earlier". */
export const HISTORY_SHOWN = 30;

const LANDING = new Set(['landing', 'discarded', 'landing_on', 'landing_off']);

function Mark({ line }: { line: TimelineLine }) {
  const props = { size: 14, 'aria-hidden': true } as const;
  if (line.kind === 'started') return <StateSign state="run" size={14} hidden />;
  if (line.kind === 'ended') return <StateSign state={line.status === 'failed' ? 'fail' : line.status === 'stopped' ? 'wait' : 'done'} size={14} hidden />;
  if (line.kind === 'made') return <Plus {...props} />;
  if (line.event.kind === 'edited') return <Pencil {...props} />;
  if (LANDING.has(line.event.kind)) return <GitMerge {...props} />;
  return <ArrowRight {...props} className="rtl:-scale-x-100" />;
}

export function TaskHistory({ panel }: { panel: PanelState }) {
  const t = useTranslations('work.history');
  const { detail, definition } = panel;
  const [all, setAll] = useState(false);
  const lines = useMemo(() => timeline(detail, definition), [detail, definition]);
  const shown = all ? lines : lines.slice(0, HISTORY_SHOWN);
  const words = (line: TimelineLine) => {
    if (line.kind === 'event') {
      return t.rich('line', {
        author: authorLabel(line.event, definition),
        what: historyText(line.event, definition),
        who: (chunks) => <span className="work-panel-history-who">{chunks}</span>,
      });
    }
    if (line.kind === 'made') return detail.you && detail.task.owner_id === detail.you ? t('madeByYou') : t('made');
    if (line.kind === 'started') return t('agentStarted', { agent: line.agent });
    if (line.status === 'failed') return t('agentFailed', { agent: line.agent });
    return t(line.status === 'stopped' ? 'agentStopped' : 'agentEnded', { agent: line.agent });
  };
  return (
    <>
      <ol className="work-panel-rows" aria-label={t('title')}>
        {shown.map((line) => (
          <li key={line.id} className="work-panel-history-line" data-testid="work-history-line">
            <Mark line={line} />
            <span className="work-panel-history-words own-direction">{words(line)}</span>
            <Since at={line.at} className="work-panel-row-meta" />
          </li>
        ))}
      </ol>
      {lines.length > shown.length && (
        <Button size="sm" variant="ghost" onClick={() => setAll(true)}>
          {t('earlier', { count: lines.length - shown.length })}
        </Button>
      )}
    </>
  );
}
