import { redirect } from 'next/navigation';
import { movedTracesPath, searchParamsQuery } from '../../system/system-tabs';

/** Traces moved to System (#1872): an old link opens it there, its query kept. The
 *  middleware redirects first (`platformSettingsRedirect`); this page is the fallback. */
export default async function ActivityTracesPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  redirect(movedTracesPath('traces', searchParamsQuery(await searchParams)));
}
