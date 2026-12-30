import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';

/** The five states of a piece of work. Amber is only for `need`, red only for `fail`. */
export const SIGN_STATES = ['need', 'run', 'fail', 'done', 'wait'] as const;
export type SignState = (typeof SIGN_STATES)[number];

/** The text colour of each state; the quiet ones read as secondary text. */
export const STATE_TEXT: Record<SignState, string> = {
  need: 'text-state-need',
  run: 'text-state-run',
  fail: 'text-state-fail',
  done: 'text-state-done',
  wait: 'text-muted-foreground',
};

function Shape({ state }: { state: SignState }) {
  const ring = { cx: 12, cy: 12, r: 9 };
  switch (state) {
    case 'need':
      return (
        <>
          <circle cx={12} cy={12} r={10} fill="currentColor" stroke="none" />
          <path d="M12 7v6" className="stroke-background" strokeWidth={2.6} />
          <path d="M12 16.8h.01" className="stroke-background" strokeWidth={3} />
        </>
      );
    case 'run':
      return (
        <>
          <circle {...ring} opacity={0.28} />
          <path d="M12 3a9 9 0 0 1 9 9" />
        </>
      );
    case 'fail':
      return (
        <>
          <circle {...ring} />
          <path d="M9 9l6 6M15 9l-6 6" />
        </>
      );
    case 'done':
      return (
        <>
          <circle {...ring} />
          <path d="M8 12.5l2.8 2.8L16 9.5" />
        </>
      );
    case 'wait':
      return <circle {...ring} strokeDasharray="3 3.4" />;
  }
}

/**
 * The one state sign: needs you, at work, failed, done or waits. The shape says it, not the colour
 * alone. `label` replaces the state's own words for a screen reader ("Review: done"); `hidden` when
 * the text beside the sign says the state already.
 */
export function StateSign({
  state,
  size = 15,
  label,
  hidden = false,
  className,
}: {
  state: SignState;
  size?: number;
  label?: string;
  hidden?: boolean;
  className?: string;
}) {
  const t = useTranslations('ui.stateSign');
  return (
    <svg
      viewBox="0 0 24 24"
      width={size}
      height={size}
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      data-state-sign={state}
      {...(hidden ? { 'aria-hidden': true } : { role: 'img', 'aria-label': label ?? t(state) })}
      // The whole sign turns, not the path in it: the browser then draws it once.
      className={cn('shrink-0', state === 'run' && 'animate-[spin_1.6s_linear_infinite] motion-reduce:animate-none', STATE_TEXT[state], className)}
    >
      <Shape state={state} />
    </svg>
  );
}
