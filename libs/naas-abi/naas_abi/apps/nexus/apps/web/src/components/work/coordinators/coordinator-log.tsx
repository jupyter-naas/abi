'use client';

/**
 * The text of a coordinator's chat: what the person and the coordinator said, as in an agent session;
 * what it did between two texts, folded into one line; and what happened, on quiet lines.
 */
import Link from 'next/link';
import type { ReactNode } from 'react';
import { useFormatter, useTranslations } from 'next-intl';
import { dateTime } from '@/i18n/format';
import { aroundTask, Markdown } from '@/components/agent-session/markdown';
import { Fold } from '@/components/ui/fold';
import { entryAuthor, keptSession, type LogEntry } from '@/lib/work/coordinators';
import type { LogBlock } from '@/lib/work/coordinator-words';
import { workTaskPath } from '@/app/workspace/[workspaceId]/work/lib/work-route';

/** Longer than this, a quiet line opens on a click. */
const LINE = 220;

/** A text with the number of its task as a link; `href` null: the task is not in this workspace. */
function linked(text: string, taskId: number | null, href: string | null): ReactNode {
  if (taskId === null || href === null) return text;
  return aroundTask(text, taskId).map((part, index) =>
    index % 2 === 1 ? (
      <Link key={index} href={href}>
        {part}
      </Link>
    ) : (
      part
    ),
  );
}

export function CoordinatorLog({
  blocks,
  workspaceId,
  taskWorkspace,
}: {
  blocks: readonly LogBlock[];
  workspaceId: string;
  /** Where its tasks are; null for the organisation's coordinator. */
  taskWorkspace: string | null;
}) {
  const t = useTranslations('work.coordinators.chat');
  const tCommon = useTranslations('common');
  const tRequests = useTranslations('work.coordinators.requests');
  const format = useFormatter();
  const taskHref = (entry: LogEntry) => (entry.task_id !== null && taskWorkspace ? workTaskPath(taskWorkspace, entry.task_id) : null);
  /** Its task, when its text does not name it. */
  const about = (entry: LogEntry) => {
    const href = taskHref(entry);
    if (entry.task_id === null || aroundTask(entry.text, entry.task_id).length > 1) return null;
    const name = tRequests('task', { id: entry.task_id });
    return href ? <Link href={href}>{name}</Link> : name;
  };

  const said = (entry: LogEntry) => {
    const mine = entry.kind === 'you';
    const task = about(entry);
    return (
      <article className={mine ? 'agent-session-user' : 'agent-session-agent'} data-kind={entry.kind} title={dateTime(format, entry.at)} dir="auto">
        <span className="sr-only">{entryAuthor(entry)}</span>
        {mine ? <p>{entry.text}</p> : <Markdown text={entry.text} taskId={entry.task_id ?? undefined} taskHref={taskHref(entry) ?? undefined} />}
        {task && <p className="work-coordinators-note">{task}</p>}
      </article>
    );
  };

  /** One line of what happened. */
  const line = (entry: LogEntry) => {
    const old = keptSession(entry);
    const who = entry.kind === 'message' && (entry.author ? t('from', { name: entry.author }) : entry.recipient ? t('to', { name: entry.recipient }) : null);
    const text = linked(entry.text, entry.task_id, taskHref(entry));
    const task = about(entry);
    const long = entry.text.length > LINE || entry.text.trim().includes('\n');
    const first = entry.text.trim().split('\n')[0].slice(0, LINE);
    return (
      <div className="work-coordinators-line" data-kind={entry.kind} title={dateTime(format, entry.at)}>
        {who && <b className="own-direction">{who}</b>}
        {long ? (
          <Fold summary={<span className="own-direction">{first}…</span>}>
            <p className="own-direction" dir="auto">
              {text}
            </p>
          </Fold>
        ) : (
          <p className="own-direction" dir="auto">
            {text}
          </p>
        )}
        {task && <p>{task}</p>}
        {old && (
          <p>
            <Link href={`/workspace/${encodeURIComponent(workspaceId)}/agent-sessions/${encodeURIComponent(old)}`}>{t('oldSession')}</Link>
          </p>
        )}
      </div>
    );
  };

  return blocks.map((block) => {
    switch (block.kind) {
      case 'day':
        return (
          <p key={block.id} className="work-coordinators-day">
            {block.text}
          </p>
        );
      case 'new':
        return (
          <div key={block.id} className="work-coordinators-unread" role="separator" aria-label={tCommon('new')} data-testid="unread-mark">
            <span>{tCommon('new')}</span>
          </div>
        );
      case 'did': {
        const count = block.entries.filter((entry) => entry.kind === 'action').length;
        return (
          <Fold key={block.id} summary={t('did', { count })} data-testid="coordinator-did">
            {block.entries.map((entry) => (
              <div key={entry.id}>{line(entry)}</div>
            ))}
          </Fold>
        );
      }
      case 'entry': {
        const { entry } = block;
        return <div key={block.id} className="contents">{entry.kind === 'you' || entry.kind === 'reply' ? said(entry) : line(entry)}</div>;
      }
    }
  });
}
