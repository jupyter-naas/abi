'use client';

import { useEffect, useState } from 'react';
import { type LoginsProbe, probeLogins } from '@/lib/agent-logins';

// One probe per page load: whether the platform offers own logins does not
// change while the person reads their settings. An error is asked again next time.
let probe: Promise<LoginsProbe> | null = null;

/** Whether the platform offers Account › Logins (the feature `agent_session_logins`). */
export function useLoginsOffered(): boolean {
  const [offered, setOffered] = useState(false);
  useEffect(() => {
    let live = true;
    probe ??= probeLogins();
    void probe.then((answer) => {
      if (answer === 'error') probe = null;
      if (live) setOffered(answer === 'on');
    });
    return () => {
      live = false;
    };
  }, []);
  return offered;
}
