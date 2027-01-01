'use client';

/**
 * The workflow as the list of its stages, in order: the number, the name, what happens there in a
 * sentence, and where a task goes next. Each row is one button that opens the stage in the sheet.
 * The keys are the page's (`workflowEditorShortcuts`): the list carries the attribute that lets
 * them act.
 */
import { ChevronRight, CornerDownRight, Undo2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { edgesFrom, flagsColumn, isBackward, sameSelection, selectedColumn, type GraphSelection, type WorkflowGraph } from '@/lib/work/workflow-graph';
import { CANVAS_ATTRIBUTE } from '@/lib/work/workflow-keys';
import { linkWords, stageSentences } from '@/lib/work/workflow-words';
import './workflow-editor.css';

/** The row of a stage in the page: where the focus goes back to. */
export const stageRow = (id: string) => document.querySelector<HTMLElement>(`[data-stage-row="${CSS.escape(id)}"]`);

export function WorkflowStages({
  graph,
  selection,
  flagged,
  onSelect,
  onOpen,
}: {
  graph: WorkflowGraph;
  /** What the sheet shows, or what the keys chose last. */
  selection: GraphSelection;
  /** The element that the last refusal names. */
  flagged: GraphSelection | null;
  /** The focus is on a stage: the keys act on it. */
  onSelect: (selection: GraphSelection) => void;
  onOpen: (selection: GraphSelection) => void;
}) {
  const t = useTranslations('work.editor');
  const at = selection.kind === 'edge' ? selection.from : selectedColumn(selection);
  return (
    <ol className="work-flow-stages" aria-label={t('views.stages')} {...{ [CANVAS_ATTRIBUTE]: '' }} data-testid="workflow-stages">
      {graph.columns.map((column, index) => {
        const links = edgesFrom(graph, column.id);
        const wrong = flagsColumn(flagged, column.id) || (flagged?.kind === 'edge' && flagged.from === column.id);
        return (
          <li key={column.id}>
            <button
              type="button"
              className={cn('work-flow-stage', at === column.id && 'is-selected', wrong && 'is-flagged')}
              aria-current={at === column.id ? 'true' : undefined}
              onFocus={() => at !== column.id && onSelect({ kind: 'column', id: column.id })}
              onClick={() => onOpen({ kind: 'column', id: column.id })}
              data-stage-row={column.id}
            >
              <span className="work-flow-stage-number">{index + 1}</span>
              <span className="work-flow-stage-name own-direction" dir="auto">
                {column.label || column.id}
              </span>
              <span className="work-flow-stage-words">{stageSentences(graph, column).join(' ')}</span>
              <span className="work-flow-stage-links">
                {links.map((edge) => {
                  const Icon = isBackward(graph, edge) ? Undo2 : CornerDownRight;
                  return (
                    <span key={edge.to} className={cn('work-flow-stage-link', sameSelection(flagged, { kind: 'edge', from: edge.from, to: edge.to }) && 'is-flagged')}>
                      <Icon size={13} aria-hidden="true" className="rtl:-scale-x-100" />
                      <span>{linkWords(graph, edge)}</span>
                    </span>
                  );
                })}
              </span>
              <ChevronRight size={15} aria-hidden="true" className="work-flow-stage-chevron rtl:-scale-x-100" />
            </button>
          </li>
        );
      })}
    </ol>
  );
}
