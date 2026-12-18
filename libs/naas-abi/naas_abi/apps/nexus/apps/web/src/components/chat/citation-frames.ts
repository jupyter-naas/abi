/**
 * How the chat view frames a URL an answer cites (its text, a tool's output or
 * a source): text an agent read or produced chooses these URLs.
 *
 * - A URL of this app or of the API is never framed: a page there would run as
 *   the app. It opens in a new tab instead.
 * - Nothing is fetched or framed before the person opens a link: no probe of
 *   whether a site exists or may be embedded (it told third parties the
 *   person's IP for every link of every answer). Where a link opens is decided
 *   from the URL alone (`opensInPreview`); a site that refuses the frame is
 *   handed to a new tab by the preview panel itself.
 * - The preview panel lets a page run, never with the app's origin (no
 *   `allow-same-origin`).
 */

export const PREVIEW_FRAME_SANDBOX = 'allow-scripts allow-forms allow-popups';

/** This app's origin and the API's: the origins whose pages are never framed. */
export function appOrigins(apiBase: string, here: string = window.location.href): string[] {
  const origins = [new URL(here).origin];
  try {
    origins.push(new URL(apiBase, here).origin);
  } catch {
    // An API base that is no URL names no other origin.
  }
  return origins;
}

/** Whether `url` is on one of `origins`; anything that is no http(s) URL counts as one. */
export function isAppOrigin(url: string, origins: readonly string[]): boolean {
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return true;
    return origins.includes(parsed.origin);
  } catch {
    return true;
  }
}

// Sites that only show a sign-in page inside a frame.
const LOGIN_REQUIRED_RE = /(?:^|\.)linkedin\.com$/i;

// Paths and extensions that serve a download: a frame would start it.
const FILE_PATH_RE = /\/asset\/[^/]+\/object\b|\/download\/|\/export\/|\/file\/[^/?#]+(?:[?#]|$)/i;
const FILE_EXT_RE = /\.(pdf|xlsx?|docx?|pptx?|zip|tar\.gz|gz|csv|tsv|mp4|mp3|wav|png|jpe?g|gif|svg|webp|ico|json|xml|ttl|rdf|owl)(?:[?#]|$)/i;

export function isPdfUrl(url: string): boolean {
  try {
    return /\.pdf$/i.test(new URL(url).pathname);
  } catch {
    return /\.pdf$/i.test(url.split('?')[0]);
  }
}

/**
 * Whether a cited URL opens in the preview panel (else in a new tab), decided
 * from the URL alone: a PDF opens in the PDF viewer; a sign-in-only site, a
 * download or a page of the app opens in a new tab; any other page is framed.
 */
export function opensInPreview(url: string, origins: readonly string[]): boolean {
  if (isPdfUrl(url)) return true;
  if (isAppOrigin(url, origins)) return false;
  const { hostname, pathname } = new URL(url);
  return !LOGIN_REQUIRED_RE.test(hostname) && !FILE_PATH_RE.test(url) && !FILE_EXT_RE.test(pathname);
}
