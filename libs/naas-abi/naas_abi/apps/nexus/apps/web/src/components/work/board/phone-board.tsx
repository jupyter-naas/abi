'use client';

/**
 * The board on a phone: one list, the tasks that need the person first, then those an agent works
 * on, those that failed, those that wait, and those that are done. A stage is a word in each entry;
 * the List view has the stages. The bar's order holds in each group. A move is in the task ("Move to").
 */
import { memo, useMemo, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { TASK_SIGNS, type TaskSign } from '@/lib/work/board-model';
import type { Task } from '@/lib/work/types';
import type { BoardViewProps } from './columns-view';
import { TaskEntryBody, useCardName, type CardInfo, type CardLook } from './task-card';

/** The entries a group shows before "Show more". */
const ENTRIES_PER_GROUP = 50;

export function PhoneBoard({
  tasks,
  sorted,
  infoOf,
  look,
  onOpen,
}: {
  tasks: readonly Task[];
  /** `tasks` are in the order that the person chose; else the newest change comes first. */
  sorted: boolean;
} & Pick<BoardViewProps, 'infoOf' | 'look' | 'onOpen'>) {
  const groups = useMemo(() => {
    const found = new Map<TaskSign, CardInfo[]>(TASK_SIGNS.map((sign) => [sign, []]));
    for (const task of tasks) {
      const info = infoOf(task);
      found.get(info.line.sign)?.push(info);
    }
    // The newest change first: what a person comes back for.
    if (!sorted) for (const list of found.values()) list.sort((a, b) => b.task.updated_at.localeCompare(a.task.updated_at) || b.task.id - a.task.id);
    return [...found].filter(([, list]) => list.length > 0);
  }, [tasks, sorted, infoOf]);
  return (
    <div className="work-phone-board" data-testid="work-phone-board">
      {groups.map(([sign, list]) => (
        <EntryGroup key={sign} sign={sign} list={list} look={look} onOpen={onOpen} />
      ))}
    </div>
  );
}

function EntryGroup({ sign, list, look, onOpen }: { sign: TaskSign; list: CardInfo[]; look: CardLook; onOpen: (taskId: number) => void }) {
  const signs = useTranslations('ui.stateSign');
  const t = useTranslations('work.card');
  const [limit, setLimit] = useState(ENTRIES_PER_GROUP);
  const more = list.length - limit;
  return (
    <section aria-label={signs(sign)} data-sign-group={sign}>
      <h2>
        {signs(sign)} <span>{list.length}</span>
      </h2>
      <ul>
        {list.slice(0, limit).map((info) => (
          <Entry key={info.task.id} info={info} look={look} onOpen={onOpen} />
        ))}
      </ul>
      {more > 0 && (
        <Button variant="ghost" size="sm" onClick={() => setLimit((n) => n + ENTRIES_PER_GROUP)}>
          {t('showMore', { count: Math.min(more, ENTRIES_PER_GROUP), more })}
        </Button>
      )}
    </section>
  );
}

const Entry = memo(function Entry({ info, look, onOpen }: { info: CardInfo; look: CardLook; onOpen: (taskId: number) => void }) {
  const name = useCardName(info, true);
  return (
    <li>
      <button type="button" className="work-entry" aria-label={name} data-work-card="" data-task-id={info.task.id} onClick={() => onOpen(info.task.id)}>
        <TaskEntryBody info={info} look={look} />
      </button>
    </li>
  );
});
