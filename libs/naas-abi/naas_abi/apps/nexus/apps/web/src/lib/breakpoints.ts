/**
 * The one set of breakpoints, shared by TS, Tailwind and CSS.
 *
 * - phone: below 768 px. Tailwind `max-md:`; CSS `@media (max-width: 767px)`.
 * - mobile: a phone either way up (the mobile shell, `useIsMobile`): below 768 px, or a short
 *   touch screen (a phone held sideways). Tailwind `phone:`; CSS writes `MEDIA.mobile` as it is.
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
  /** Up to this height, a touch screen is a phone held sideways, not a tablet. */
  phoneLandscapeHeight: 500,
} as const;

/**
 * A phone either way up: narrower than ``widthPx``, or a phone in landscape (short and
 * touch-first), which is as cramped as a portrait phone.
 */
export function mobileMediaQuery(widthPx: number = BREAKPOINTS.tablet): string {
  return `(max-width: ${widthPx - 1}px), (max-height: ${BREAKPOINTS.phoneLandscapeHeight}px) and (pointer: coarse)`;
}

export const MEDIA = {
  phone: `(max-width: ${BREAKPOINTS.tablet - 1}px)`,
  /** The mobile shell's query (`useIsMobile`, Tailwind `phone:`). */
  mobile: mobileMediaQuery(),
  tablet: `(min-width: ${BREAKPOINTS.tablet}px) and (max-width: ${BREAKPOINTS.desktop - 1}px)`,
  desktop: `(min-width: ${BREAKPOINTS.desktop}px)`,
  coarse: '(pointer: coarse)',
  hoverless: '(hover: none)',
  landscape: '(orientation: landscape)',
} as const;

export type ViewportSize = 'phone' | 'tablet' | 'desktop';
