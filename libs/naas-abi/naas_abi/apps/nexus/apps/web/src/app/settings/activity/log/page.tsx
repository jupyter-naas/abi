import { redirect } from 'next/navigation';
import { movedRequestsPath, searchParamsQuery } from '../../system/system-tabs';

/** The Activity log is Requests now (#1873): an old link opens it, its actor and event kept.
 *  The middleware redirects first (`platformSettingsRedirect`); this page is the fallback. */
export default async function ActivityLogPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  redirect(movedRequestsPath(searchParamsQuery(await searchParams)));
}
