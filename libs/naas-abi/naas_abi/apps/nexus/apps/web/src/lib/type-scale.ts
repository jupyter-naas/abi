/**
 * The font sizes below Tailwind's `text-xs`, so that sub-12px type is a decision made once
 * here rather than re-invented as text-[10px]/text-[11px] at each call site.
 *
 * - caption: page-level fine print (terms, attribution, footers).
 * - micro: dense chrome and any line that must survive a 360px viewport.
 *
 * `tailwind.config.ts` makes the `text-caption` and `text-micro` classes from it, and `cn()`
 * reads its names: tailwind-merge takes an unknown `text-<name>` for a colour, and would
 * drop the size or the colour of an element that has both.
 */
export const TYPE_SCALE = {
  caption: ['0.6875rem', { lineHeight: '0.9375rem' }],
  micro: ['0.625rem', { lineHeight: '0.875rem' }],
} satisfies Record<string, [string, { lineHeight: string }]>;
