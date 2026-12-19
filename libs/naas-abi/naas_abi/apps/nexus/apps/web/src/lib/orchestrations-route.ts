/**
 * The Orchestrations URL drives the phone's list-then-detail shell. The page keeps its state in
 * the query (`decodeJobsLocation`):
 *
 *   /workspace/{id}/orchestrations[?view=overview|runs|jobs]   → the lists (a phone's list)
 *   …?job=<module>/<job>                                       → a job's page (a phone's detail)
 *   …?run=<run id>                                             → a run (a phone's detail)
 *
 * Back from a run goes to where it was opened (the job, else the list); back from a job, to the
 * list. The tab and the pickers are kept.
 */

import { decodeJobsLocation, encodeJobsLocation } from '@/app/settings/system/orchestrations/jobs-model';
import { href } from './orchestrations-sidebar';

export interface OrchestrationsRoute {
  isOrchestrationsRoute: boolean;
  /** A job or a run is open: a phone's detail. */
  isDetail: boolean;
  /** Where the detail's back button goes; null on the list. */
  backHref: string | null;
}

const ORCHESTRATIONS_PATH = /^\/workspace\/[^/]+\/orchestrations\/?$/;

export function parseOrchestrationsRoute(
  pathname: string | null | undefined,
  search: string | URLSearchParams | null | undefined,
): OrchestrationsRoute {
  const path = pathname?.split(/[?#]/)[0] ?? '';
  if (!ORCHESTRATIONS_PATH.test(path)) return { isOrchestrationsRoute: false, isDetail: false, backHref: null };
  const params = new URLSearchParams(search?.toString() ?? '');
  const location = decodeJobsLocation(params);
  if (!location.run && !location.job) return { isOrchestrationsRoute: true, isDetail: false, backHref: null };
  const back = location.run ? { ...location, run: null } : { ...location, job: null };
  return { isOrchestrationsRoute: true, isDetail: true, backHref: href(path, encodeJobsLocation(back, params).toString()) };
}
