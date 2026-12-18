/**
 * How the chat view opens a URL an answer cites (its text, a tool's output or
 * a source): text an agent read or produced chooses these URLs.
 *
 * - A PDF opens in the PDF viewer (the side panel, a full-screen sheet on a
 *   phone); any other link opens in a new tab. Nothing is framed.
 * - Nothing leaves the browser before the person opens a link: no probe of
 *   whether a site exists or may be embedded. It told every cited site the
 *   person's IP on each render, and could never succeed anyway: a sandboxed
 *   cross-origin frame shows no document, so every page went to a new tab.
 */

/** Whether a URL names a PDF, by its path (not its query). */
export function isPdfUrl(url: string): boolean {
  try {
    return /\.pdf$/i.test(new URL(url).pathname);
  } catch {
    return /\.pdf$/i.test(url.split('?')[0]);
  }
}
