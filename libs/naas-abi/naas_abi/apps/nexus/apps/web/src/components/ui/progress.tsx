import { cn } from '@/lib/utils';

/** How far along `value` of `max` is, in percent (0 to 100); undefined when unknown. */
export function progressPercent(value: number | undefined, max: number | undefined): number | undefined {
  if (value === undefined || max === undefined || !Number.isFinite(value) || !Number.isFinite(max)) return undefined;
  if (max <= 0) return value > 0 ? 100 : 0;
  return Math.min(100, Math.max(0, (value / max) * 100));
}

/**
 * The one progress bar: how far along a long task is (an archive being prepared, an
 * upload). Without `max`, or before anything is known, it shows that work is going on
 * without a figure. `label` names it for screen readers.
 */
export function Progress({
  value,
  max,
  label,
  className,
}: {
  value?: number;
  max?: number;
  label: string;
  className?: string;
}) {
  const percent = progressPercent(value, max);
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={percent === undefined ? undefined : Math.round(percent)}
      data-state={percent === undefined ? 'indeterminate' : 'determinate'}
      className={cn('h-1.5 w-full overflow-hidden bg-muted', className)}
    >
      <div
        className={cn('h-full bg-primary transition-[width] duration-300', percent === undefined && 'w-1/3 animate-pulse')}
        style={percent === undefined ? undefined : { width: `${percent}%` }}
      />
    </div>
  );
}
