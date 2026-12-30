'use client';

/**
 * "Move to…" (`m`): the columns of the task's workflow, in order. ↑ / ↓ go from one to the
 * next, Enter (or its number, 1 to 9) moves the task there, Escape closes. A column that the
 * caller may not reach says why: a move over a gate of you approves the stage, which needs
 * the right to approve; a move that lands the task needs the right to merge. The task's own column is marked, and moves nothing.
 */
import { useRef, type KeyboardEvent } from 'react';
import { ArrowRightLeft, Check } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, translate } from '@/i18n/message';
import { Dialog } from '@/components/ui/dialog';
import { cn } from '@/lib/utils';
import { moveLacks } from '@/lib/work/board-model';
import type { Task, WorkflowDefinition } from '@/lib/work/types';

export interface MoveChoice {
  id: string;
  label: string;
  here: boolean;
  /** Why the caller may not move it there; null: may. */
  refused: string | null;
}

/** The columns of the task's workflow as the dialog offers them. */
export function moveChoices(
  task: Pick<Task, 'stage'> & Partial<Pick<Task, 'lands'>>,
  definition: WorkflowDefinition | null | undefined,
  allowed: readonly string[] | null,
): MoveChoice[] {
  return (definition?.columns ?? []).map((column) => {
    const here = column.id === task.stage;
    const lacks = here ? null : moveLacks(allowed, definition, task, column.id);
    const refused =
      !allowed?.includes('MoveTask')
        ? translate(msg('work.move.mayNot'))
        : lacks === 'LandTask'
          ? translate(msg('work.move.lands'))
          : lacks
            ? translate(msg('work.move.approves'))
            : null;
    return { id: column.id, label: column.label, here, refused };
  });
}

export function MoveDialog({
  task,
  definition,
  allowed,
  onMove,
  onClose,
}: {
  task: Task;
  definition: WorkflowDefinition | null;
  allowed: readonly string[] | null;
  onMove: (stage: string) => void;
  onClose: () => void;
}) {
  const t = useTranslations('work.move');
  const tCommon = useTranslations('common');
  const choices = moveChoices(task, definition, allowed);
  const list = useRef<HTMLUListElement>(null);
  const start = Math.max(
    0,
    choices.findIndex((choice) => !choice.here && !choice.refused),
  );

  const pick = (choice: MoveChoice | undefined) => {
    if (!choice || choice.here || choice.refused) return;
    onMove(choice.id);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLUListElement>) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      // Only the columns it may go to: a disabled button (Here, refused) takes no focus.
      const buttons = Array.from(list.current?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)') ?? []);
      const at = buttons.indexOf(document.activeElement as HTMLButtonElement);
      const next = event.key === 'ArrowDown' ? Math.min(buttons.length - 1, at + 1) : Math.max(0, at - 1);
      buttons[next]?.focus();
    } else if (/^[1-9]$/.test(event.key) && !event.metaKey && !event.ctrlKey && !event.altKey) {
      event.preventDefault();
      pick(choices[Number(event.key) - 1]);
    }
  };

  return (
    <Dialog
      title={t('title', { id: task.id })}
      description={task.title}
      icon={<ArrowRightLeft size={18} aria-hidden="true" />}
      size="sm"
      onClose={onClose}
      data-testid="work-move-dialog"
    >
      <ul ref={list} className="work-move-list" aria-label={tCommon('columns')} onKeyDown={onKeyDown}>
        {choices.map((choice, index) => (
          <li key={choice.id}>
            <button
              type="button"
              className={cn('work-move-choice', choice.here && 'work-move-here')}
              disabled={choice.here || Boolean(choice.refused)}
              title={choice.refused ?? undefined}
              data-autofocus={index === start ? '' : undefined}
              data-stage={choice.id}
              onClick={() => pick(choice)}
            >
              <span className="work-move-key">{index < 9 ? index + 1 : ''}</span>
              <span className="work-move-label">{choice.label}</span>
              {choice.here && (
                <span className="work-move-note">
                  <Check size={12} aria-hidden="true" /> {' '}{t('here')}
                </span>
              )}
              {!choice.here && choice.refused && <span className="work-move-note">{choice.refused}</span>}
            </button>
          </li>
        ))}
      </ul>
    </Dialog>
  );
}
