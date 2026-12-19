import { Fragment } from 'react';

// After a run of separators, before the next character: "https://", "example.", "com/".
const BREAK_AFTER_SEPARATORS = /(?<=[/.?&=#_-])(?=[^/.?&=#_-])/;

/** A URL cut where a line may break: after its separators, never inside a word. */
export function urlBreakSegments(url: string): string[] {
  return url.split(BREAK_AFTER_SEPARATORS);
}

/** Whether a link's visible text is a URL (it then wraps at its separators). */
export function isUrlText(text: unknown): text is string {
  return typeof text === 'string' && /^https?:\/\/\S+$/i.test(text);
}

/**
 * A URL shown as text, with a break opportunity (`<wbr>`) after each run of
 * separators, so a long link wraps at "/" or "." instead of mid-word. The link
 * keeps `overflow-wrap: anywhere` for a single segment wider than the line.
 */
export function BreakableUrl({ text }: { text: string }) {
  return (
    <>
      {urlBreakSegments(text).map((segment, i) => (
        <Fragment key={i}>
          {i > 0 && <wbr />}
          {segment}
        </Fragment>
      ))}
    </>
  );
}
