'use client';

/**
 * What an action emits, in the Access pages (#1869): a compact list of chips, one per event type,
 * each with its count in the event log and a tip with the last one, linking to Activity narrowed
 * to that type. Read once per page (`useActionEmits`), for whoever reads Activity (a platform
 * administrator): for anyone else the pages show no chip, as Activity is not theirs to open.
 */
import './action-emits.css';

import Link from 'next/link';
import { useEffect, useMemo, useState } from 'react';
import { Badge } from '@/components/ui/badge';
import { absoluteTime } from '@/app/settings/system/data/data-model';
import { useAuthStore } from '@/stores/auth';
import {
  activityTypeHref,
  createActionEmitsApi,
  emitsIndex,
  emittedText,
  emittedTitle,
  type ActionEmitsApi,
  type EmitsIndex,
} from './action-emits';

const DEFAULT_API = createActionEmitsApi();

/**
 * The page's one read of what its services' actions emit. `api` null reads nothing; left out,
 * the page reads with the default client when the signed-in person is a platform administrator.
 */
export function useActionEmits(services: string[], api?: ActionEmitsApi | null): EmitsIndex | null {
  const platformAdmin = useAuthStore((s) => s.user?.is_superadmin === true);
  const client = api === undefined ? (platformAdmin ? DEFAULT_API : null) : api;
  const key = [...new Set(services)].sort().join(',');
  const [read, setRead] = useState<{ key: string; index: EmitsIndex } | null>(null);

  useEffect(() => {
    if (!client || !key) return;
    let live = true;
    void client.read(key.split(',')).then((answer) => {
      if (live && answer.ok) setRead({ key, index: emitsIndex(answer.data) });
    });
    return () => {
      live = false;
    };
  }, [client, key]);

  return client && read?.key === key ? read.index : null;
}

/** The event types `action` emits, as chips; for one that emits none, why. */
export function ActionEmitsChips({
  action,
  index,
  timeZone,
}: {
  action: string;
  index: EmitsIndex;
  timeZone?: string;
}) {
  const types = useMemo(() => index.of(action), [index, action]);
  if (!index.knows(action)) return null;
  if (types.length === 0) {
    return (
      <span className="action-emits-none" data-emits={action} data-emits-none="">
        {index.without(action)}
      </span>
    );
  }
  return (
    <span className="action-emits" data-emits={action}>
      {types.map((type) => (
        <Link
          key={type.event_type}
          href={activityTypeHref(type.event_type)}
          className="action-emits-chip"
          data-emits-type={type.event_type}
          title={emittedTitle(type, index.counted, (iso) => absoluteTime(iso, timeZone))}
        >
          <Badge variant={type.count > 0 ? 'info' : 'outline'} mono>
            {emittedText(type, index.counted)}
          </Badge>
        </Link>
      ))}
    </span>
  );
}

/** What the chips count, said once where they show. */
export const EMITS_NOTE = 'Each action’s events: the count is every event of the type in the log; open one in Activity.';
