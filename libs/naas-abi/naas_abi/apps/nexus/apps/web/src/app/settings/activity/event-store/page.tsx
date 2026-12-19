import { redirect } from 'next/navigation';
import { movedActivityPath, searchParamsQuery } from '../../system/system-tabs';

/** The Event store is the Activity page's Types now (#1871): an old link opens it, its query
 *  kept (an `item` opens that event). The middleware redirects first; this is the fallback. */
export default async function ActivityEventStorePage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  redirect(movedActivityPath('event-store', searchParamsQuery(await searchParams)));
}
