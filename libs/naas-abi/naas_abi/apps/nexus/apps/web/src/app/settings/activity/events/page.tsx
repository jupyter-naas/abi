import { redirect } from 'next/navigation';
import { movedActivityPath, searchParamsQuery } from '../../system/system-tabs';

/** Events is the Activity page now (#1871): an old link opens it, its query kept. The
 *  middleware redirects first (`platformSettingsRedirect`); this page is the fallback. */
export default async function ActivityEventsPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  redirect(movedActivityPath('events', searchParamsQuery(await searchParams)));
}
