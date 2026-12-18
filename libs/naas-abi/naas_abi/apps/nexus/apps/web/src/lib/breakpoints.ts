/**
 * The one set of breakpoints, shared by TS, Tailwind and CSS.
 *
 * - phone: below 768 px. Tailwind `max-md:`; CSS `@media (max-width: 767px)`.
 * - tablet: 768 to 1023 px. Tailwind `md:max-lg:`; CSS `@media (min-width: 768px) and (max-width: 1023px)`.
 * - desktop: 1024 px and up. Tailwind `lg:`; CSS `@media (min-width: 1024px)`.
 * - coarse: a touch screen (any width). Tailwind `coarse:`; CSS `@media (pointer: coarse)`.
 * - hoverless: no hover (touch). CSS `@media (hover: none)`, or the `hover-reveal` class.
 *
 * `tailwind.config.ts` reads `md` and `lg` from here (the same values as Tailwind's defaults,
 * so every existing `md:` / `lg:` class keeps its meaning). CSS cannot import these numbers:
 * a CSS file writes the queries above as they are.
 */
export const BREAKPOINTS = {
  /** First tablet pixel: below it is a phone. Tailwind `md`. */
  tablet: 768,
  /** First desktop pixel. Tailwind `lg`. */
  desktop: 1024,
} as const;

export const MEDIA = {
  phone: `(max-width: ${BREAKPOINTS.tablet - 1}px)`,
  tablet: `(min-width: ${BREAKPOINTS.tablet}px) and (max-width: ${BREAKPOINTS.desktop - 1}px)`,
  desktop: `(min-width: ${BREAKPOINTS.desktop}px)`,
  coarse: '(pointer: coarse)',
  hoverless: '(hover: none)',
  landscape: '(orientation: landscape)',
} as const;

export type ViewportSize = 'phone' | 'tablet' | 'desktop';
