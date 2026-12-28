'use client';

/**
 * /workspace/<id>/work/tasks/<task>: the task panel at full size (a link to share, the phone's
 * task screen, with back to the board). Esc goes back to the board; `[` and `]` step through
 * the board's order at this size.
 */
import { useCallback, useEffect, useState } from 'react';
import { useParams, useRouter } from 'next/navigation';
import { FileQuestion } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Header } from '@/components/shell/header';
import { EmptyState } from '@/components/ui/empty-state';
import { TaskPanel } from '@/components/work/task-panel/task-panel';
import { useWorkspaceWork } from '@/components/work/workspace-work';
import { workTaskBackPath, workTaskPath } from '../../lib/work-route';
import '../../work.css';
import './task.css';

export default function WorkTaskRoute() {
  const t = useTranslations('work.task');
  const tWork = useTranslations('work');
  const { taskId: raw } = useParams<{ taskId: string }>();
  const taskId = /^[1-9][0-9]{0,15}$/.test(raw ?? '') ? Number(raw) : null;
  const shared = useWorkspaceWork();
  const router = useRouter();
  const workspaceId = shared?.workspaceId ?? null;
  const [title, setTitle] = useState<string | undefined>(undefined);
  useEffect(() => setTitle(taskId === null ? undefined : `#${taskId}`), [taskId]);

  const back = useCallback(() => {
    if (workspaceId) router.push(workTaskBackPath(workspaceId));
  }, [router, workspaceId]);
  const open = useCallback(
    (id: number) => {
      if (workspaceId) router.push(workTaskPath(workspaceId, id));
    },
    [router, workspaceId],
  );

  if (!shared) return null;
  return (
    <div className="work-page" data-testid="work-task">
      <Header title={tWork('board.title')} subtitle={title} />
      {taskId === null ? (
        <EmptyState
          className="work-task-gone"
          icon={<FileQuestion size={28} aria-hidden="true" />}
          title={t('notHere')}
          description={t('notHereDetail')}
        />
      ) : (
        <TaskPanel key={taskId} taskId={taskId} size="full" onClose={back} onOpen={open} />
      )}
    </div>
  );
}
