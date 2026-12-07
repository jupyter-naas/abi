'use client';

import { useEffect, useState } from 'react';
import { AGENT_SESSIONS_API } from '@/lib/agent-sessions/api';
import { authFetch } from '@/stores/auth';

// One probe for each organization and page load: whether it offers agent sessions does not
// change while the person reads their settings. An error is asked again next time.
const probes = new Map<string, Promise<boolean | 'error'>>();

/** What the read of the organization's sandbox policy says of the feature: 200 (or 403 for
 *  someone who may not read it) is "offered", 404 "not offered". Any other answer (401, 5xx,
 *  no answer) says nothing: `error`, asked again next time. */
export async function probeSandboxPolicy(orgId: string, fetchFn = authFetch): Promise<boolean | 'error'> {
  try {
    const res = await fetchFn(`${AGENT_SESSIONS_API}/sandbox-policy/organizations/${encodeURIComponent(orgId)}`);
    if (res.ok || res.status === 403) return true;
    if (res.status === 404) return false;
    return 'error';
  } catch {
    return 'error';
  }
}

/** Whether the organization offers agent sessions, so Organization › Access › Sandbox policy
 *  is listed. ``ask``: false for someone the entry is not for (no probe). */
export function useSandboxPolicyOffered(orgId: string | null | undefined, ask = true): boolean {
  const [offered, setOffered] = useState<{ orgId: string; on: boolean } | null>(null);
  useEffect(() => {
    if (!orgId || !ask) return;
    let live = true;
    let probe = probes.get(orgId);
    if (!probe) {
      probe = probeSandboxPolicy(orgId);
      probes.set(orgId, probe);
    }
    void probe.then((answer) => {
      if (answer === 'error') probes.delete(orgId);
      if (live) setOffered({ orgId, on: answer === true });
    });
    return () => {
      live = false;
    };
  }, [orgId, ask]);
  return !!orgId && ask && offered?.orgId === orgId && offered.on;
}
