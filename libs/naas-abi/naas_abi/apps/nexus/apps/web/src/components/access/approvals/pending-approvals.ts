/**
 * The Module approvals notification: permission manifests still waiting for a decision. The
 * Platform Settings shell polls once and shares it (`PendingApprovalsContext`): the item's badge
 * in the settings nav, and the approvals page, which reloads it after each decision so the badge
 * follows at once.
 */
import { createContext, useCallback, useContext, useState } from 'react';
import { usePoll } from '@/app/settings/system/use-poll';
import type { IamAdminApi } from '@/lib/iam-admin/api';

const POLL_MS = 60_000;

/** The nav item's badge for `count` pending manifests, titled by `title`; none while nothing waits. */
export function pendingApprovalsBadge(
  count: number | null,
  title: (count: number) => string,
): { text: string; title: string } | null {
  if (!count) return null;
  return { text: String(count), title: title(count) };
}

/** How many manifests are pending, polled every minute while `enabled`. */
export function usePendingApprovals(api: Pick<IamAdminApi, 'listManifests'>, enabled: boolean) {
  const [count, setCount] = useState<number | null>(null);
  const [reloads, setReloads] = useState(0);

  usePoll(
    (signal) =>
      api.listManifests('pending').then(({ items }) => {
        if (!signal.aborted) setCount(items.length);
      }),
    POLL_MS,
    enabled,
    [api, reloads],
  );

  const reload = useCallback(() => setReloads((n) => n + 1), []);
  return { count: enabled ? count : null, reload };
}

export type PendingApprovalsState = ReturnType<typeof usePendingApprovals>;

export const PendingApprovalsContext = createContext<PendingApprovalsState | null>(null);

export function useSharedPendingApprovals(): PendingApprovalsState {
  return useContext(PendingApprovalsContext) ?? { count: null, reload: () => undefined };
}
