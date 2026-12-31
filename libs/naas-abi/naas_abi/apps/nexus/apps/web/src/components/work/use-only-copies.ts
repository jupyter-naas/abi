'use client';

/** `readOnlyCopies` of the task a dialog asks about, read when the dialog opens. Null while it is read. */
import { useEffect, useState } from 'react';
import type { WorkApi } from '@/lib/work/api';
import { readOnlyCopies, type Going, type OnlyCopies } from '@/lib/work/only-copy';
import type { Task } from '@/lib/work/types';

export function useOnlyCopies(
  api: WorkApi | null,
  task: Pick<Task, 'id' | 'subtask_ids'> | null,
  going: Going,
): OnlyCopies | null {
  const [read, setRead] = useState<{ asked: string; copies: OnlyCopies } | null>(null);
  // The board gives a new object for the same task on each change: only another task or other subtasks are read again.
  const asked = task ? [task.id, ...task.subtask_ids].join(',') : null;
  useEffect(() => {
    setRead(null);
    if (!api || asked === null) return;
    let current = true;
    const [id, ...subtasks] = asked.split(',').map(Number);
    void readOnlyCopies(api, { id, subtask_ids: subtasks }, going).then((copies) => {
      if (current) setRead({ asked, copies });
    });
    return () => {
      current = false;
    };
  }, [api, asked, going]);
  return read !== null && read.asked === asked ? read.copies : null;
}
