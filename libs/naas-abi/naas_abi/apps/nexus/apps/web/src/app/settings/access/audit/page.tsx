import { redirect } from 'next/navigation';
import { movedAuditPath, searchParamsQuery } from '../../system/system-tabs';

/** Access › Audit is Activity's Administration filter now (#1862): an old link opens it, its
 *  filters and open change kept. The middleware redirects first (`platformSettingsRedirect`);
 *  this page is the fallback. */
export default async function AccessAuditPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  redirect(movedAuditPath(searchParamsQuery(await searchParams)));
}
