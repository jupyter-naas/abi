'use client';

import { useEffect, useState } from 'react';
import { type MachinesProbe, probeMachines } from '@/lib/machines';

// One probe per page load: whether the platform offers machines does not change
// while the person reads their settings. An error is asked again next time.
let probe: Promise<MachinesProbe> | null = null;

/** Whether the platform offers Account › Machines (the feature `agent_session`). */
export function useMachinesOffered(): boolean {
  const [offered, setOffered] = useState(false);
  useEffect(() => {
    let live = true;
    probe ??= probeMachines();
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
