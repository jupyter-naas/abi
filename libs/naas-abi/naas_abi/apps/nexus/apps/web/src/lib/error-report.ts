/**
 * What a crash screen shows. In development, the error's message and stack; in
 * production, a generic sentence (and the digest Next gives a server error, which
 * names it in the server's logs): a stack or an internal message tells a visitor
 * about the deployment, its paths and its data, and nothing they can act on (#904,
 * Gn6). The full error always goes to the browser console.
 */
export type ErrorReport = { message: string; details: string | null };

const GENERIC = 'Something went wrong. Reload the page; if it happens again, tell your administrator.';

export function errorReport(error: unknown): ErrorReport {
  const err = (error ?? {}) as { message?: unknown; stack?: unknown; digest?: unknown };
  if (process.env.NODE_ENV === 'development') {
    const message = typeof err.message === 'string' && err.message ? err.message : String(error);
    return { message, details: typeof err.stack === 'string' ? err.stack : null };
  }
  const digest = typeof err.digest === 'string' && err.digest ? ` (reference ${err.digest})` : '';
  return { message: `${GENERIC}${digest}`, details: null };
}
