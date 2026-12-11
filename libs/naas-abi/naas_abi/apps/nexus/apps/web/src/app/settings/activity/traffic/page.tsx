import { redirect } from 'next/navigation';
import { movedTracesPath, searchParamsQuery } from '../../system/system-tabs';

/** Live traffic became Traces' Live mode (#1872): an old link opens it, its query kept. The
 *  middleware redirects first (`platformSettingsRedirect`); this page is the fallback. */
export default async function ActivityTrafficPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  redirect(movedTracesPath('traffic', searchParamsQuery(await searchParams)));
}
