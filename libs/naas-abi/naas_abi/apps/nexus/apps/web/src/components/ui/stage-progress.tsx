'use client';

import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { StateSign, type SignState } from './state-sign';

const SEGMENT: Record<SignState, string> = {
  need: 'var(--state-need)',
  run: 'var(--state-run)',
  fail: 'var(--state-fail)',
  done: 'var(--state-done)',
  wait: 'hsl(var(--muted-foreground))',
};

const GAP_PX = 3;

/** The segments as one background: a board draws hundreds of them, so they are no elements. */
export function segmentsBackground(total: number, at: number, state: SignState): string {
  const edge = (index: number, less = 0) => `calc((100% + ${GAP_PX}px) * ${index} / ${total} - ${less}px)`;
  const stops = Array.from({ length: total }, (_, index) => {
    const color = index < at ? SEGMENT.wait : index === at ? SEGMENT[state] : 'hsl(var(--border))';
    return `${color} ${edge(index)} ${edge(index + 1, GAP_PX)}, transparent ${edge(index + 1, GAP_PX)} ${edge(index + 1)}`;
  });
  return `linear-gradient(to right, ${stops.join(', ')})`;
}

/**
 * How far a task is, as thin segments: one per stage, the ones before `at` filled, the one at `at`
 * in the colour of its state. One picture for a screen reader, with `label`.
 */
export function StageSegments({
  total,
  at,
  state,
  label,
  className,
}: {
  total: number;
  /** The stage the task is in, from 0. */
  at: number;
  state: SignState;
  label: string;
  className?: string;
}) {
  return (
    <span
      role="img"
      aria-label={label}
      className={cn('block h-1 rtl:-scale-x-100', className)}
      style={{ backgroundImage: segmentsBackground(total, at, state) }}
    />
  );
}

export interface StageStep {
  id: string;
  name: string;
  state: SignState;
}

/** The line of stages: a sign and a name each, joined by a thin line; the current one is strong. */
export function StageLine({
  steps,
  current,
  label,
  className,
}: {
  steps: readonly StageStep[];
  current: string;
  label: string;
  className?: string;
}) {
  const t = useTranslations('ui.stageProgress');
  return (
    <ol aria-label={label} className={cn('m-0 flex list-none overflow-x-auto p-0', className)}>
      {steps.map((step, index) => {
        const here = step.id === current;
        const last = index === steps.length - 1;
        return (
          <li key={step.id} aria-current={here ? 'step' : undefined} className={cn('min-w-0', last ? 'shrink-0' : 'flex-1 basis-auto')}>
            <span className="flex items-center">
              {/* A stage that neither passed nor is the current one says nothing: its name is enough. */}
              <StateSign state={step.state} hidden={step.state === 'wait' && !here} label={step.state === 'done' && !here ? t('passed') : undefined} />
              {last ? null : <span aria-hidden="true" className="h-px min-w-3 flex-1 bg-border" />}
            </span>
            <span className={cn('mt-1.5 block whitespace-nowrap pe-3 text-xs', here ? 'font-semibold text-foreground' : 'text-muted-foreground', last && 'pe-0')}>
              {step.name}
            </span>
          </li>
        );
      })}
    </ol>
  );
}
