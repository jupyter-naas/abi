/**
 * Server-side ABI base URL (Docker compose uses NEXUS_INTERNAL_API_URL). The first variable that
 * is set and not empty wins: an empty one (`NEXUS_INTERNAL_API_URL=` in a compose file) falls
 * through to the next, then to the local API.
 */
export function nexusInternalApiBase(): string {
  const configured =
    process.env.NEXUS_INTERNAL_API_URL || process.env.NEXUS_API_URL || process.env.NEXT_PUBLIC_API_URL;
  if (configured?.startsWith('http')) return configured.replace(/\/$/, '');
  if (configured) return `http://${configured.replace(/\/$/, '')}`;
  return 'http://localhost:9879';
}

/** A caller's failure memory: after a failed read the next ones are skipped for `ms`. */
export type FailureBackoff = { ms: number; failedAt: number };

/**
 * Read a public (no session) JSON route of the API from the Next server, for a page that must not
 * wait on a slow or down API: Next caches the answer for `revalidate` seconds, the read is
 * abandoned past `timeoutMs`, and after a failure the caller's `backoff` skips the API for
 * `backoff.ms`, so an API that is down does not cost every page the whole timeout. Returns null on
 * a skip, a timeout, a non-2xx answer or a body that is not JSON; the caller falls back.
 */
export async function fetchPublicJson<T>(
  path: string,
  options: { revalidate: number; timeoutMs: number; backoff: FailureBackoff }
): Promise<T | null> {
  const { revalidate, timeoutMs, backoff } = options;
  if (Date.now() - backoff.failedAt < backoff.ms) return null;
  try {
    const res = await fetch(`${nexusInternalApiBase()}${path}`, {
      next: { revalidate },
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (!res.ok) throw new Error(`${path} ${res.status}`);
    return (await res.json()) as T;
  } catch {
    backoff.failedAt = Date.now();
    return null;
  }
}
