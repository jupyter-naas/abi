import type { ReactNode } from 'react';
import { cn } from '@/lib/utils';

/**
 * Text that reads left to right in a right-to-left page (#2241, D3): a figure with its unit, a ratio
 * (`13 / 16`, which would read `16 / 13`), a range, a version, an identifier, a path, an email, a
 * URL, code. Isolated from the text around it; for a string that cannot be an element, `ltrText`
 * (src/i18n/bidi.ts).
 */
export function Ltr({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <bdi dir="ltr" className={cn(className)}>
      {children}
    </bdi>
  );
}
