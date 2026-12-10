import { SystemPage } from '../system/system';

/** Settings › Activity: what happened on the platform, read from the event log (#1871). */
export default function ActivityPage() {
  return <SystemPage view="events" />;
}
