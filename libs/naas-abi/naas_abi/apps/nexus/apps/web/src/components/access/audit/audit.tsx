'use client';

import { Suspense, useContext } from 'react';
import { Loading } from '@/components/ui/spinner';
import type { ActivityApi } from '@/components/activity/activity-api';
import { ActivityDashboard } from '@/components/activity/activity-dashboard';
import { AccessHeaderSlotContext } from '../access-list';
import type { PlatformViewProps } from '../access-props';

/** Access › Audit (#1875): Activity's Events database (table, list and graph views, filters,
 *  the inspector, Live) over the administration changes, IAM's and the System app's, and the
 *  other changes (#1866). The API keeps it to their types (`/api/admin/audit/events`), its
 *  views are saved apart from Activity's, and its Live goes to the page header beside Refresh. */
export function AuditView({ nonce, activityApi }: PlatformViewProps & { activityApi?: ActivityApi }) {
  const slot = useContext(AccessHeaderSlotContext);
  // The page reads its filters and the open change from the address (`useSearchParams`).
  return (
    <Suspense fallback={<Loading />}>
      <ActivityDashboard scope="audit" api={activityApi} nonce={nonce} eventsOnly actionsSlot={slot} />
    </Suspense>
  );
}
