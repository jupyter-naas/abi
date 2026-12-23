/**
 * Right to left in code (#2241): what layout classes cannot do alone. Layout itself follows
 * `<html dir>` through logical classes (src/i18n/README.md, "Right to left"); these helpers are for
 * code that reads the pointer, a key or a string.
 */

/** Left-to-right isolate … pop directional isolate: the text between them reads left to right, isolated. */
export const LRI = '\u2066';
export const PDI = '\u2069';

/**
 * A string that reads left to right whatever the text around it: a ratio (`13 / 16`), a range, a
 * version, an identifier, a path, an email, a URL. For a string that cannot be an element (an
 * attribute, a `title`, an option, a value given to a message); in JSX, `<Ltr>` (components/ui/ltr.tsx).
 */
export function ltrText(text: string): string {
  return `${LRI}${text}${PDI}`;
}

/**
 * Whether an element is laid out right to left, by the rule the styles follow (`:dir(rtl)`: its own
 * `dir`, an island's, `dir="auto"` read from its text, the page's `<html dir>`). Where `:dir()` is not
 * known (an old test DOM), the nearest `dir` attribute.
 */
export function isRtlElement(element: Element | null | undefined): boolean {
  if (!element) return false;
  try {
    return element.matches(':dir(rtl)');
  } catch {
    return element.closest('[dir]')?.getAttribute('dir') === 'rtl';
  }
}

/**
 * The step an arrow key means along a line: `ArrowRight` is the next item left to right, the
 * previous one right to left. Null for any other key.
 */
export function inlineStep(key: string, element: Element | null | undefined): 1 | -1 | null {
  if (key !== 'ArrowRight' && key !== 'ArrowLeft') return null;
  const step = key === 'ArrowRight' ? 1 : -1;
  return isRtlElement(element) ? (-step as 1 | -1) : step;
}

/**
 * How a horizontal move of the pointer changes the width of a panel at the start of the line: it
 * grows to the right left to right, to the left right to left.
 */
export function startPanelDelta(deltaX: number, element: Element | null | undefined): number {
  return isRtlElement(element) ? -deltaX : deltaX;
}
