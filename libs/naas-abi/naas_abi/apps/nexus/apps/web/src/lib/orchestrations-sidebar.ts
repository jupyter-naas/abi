/**
 * The Orchestrations sidebar panel, pure: its pickers (in the URL, as the page reads them),
 * its search, and its list A–Z, by module or by type.
 */
import {
  decodeJobsLocation,
  encodeJobsLocation,
  filterJobs,
  moduleLabel,
  triggerClass,
  type JobFacets,
  type JobsView,
  type TriggerClass,
} from '@/app/settings/system/orchestrations/jobs-model';
import type { JobView } from '@/app/settings/system/orchestrations/jobs-types';
import { msg, type Message, type Text } from '@/i18n/message';

export type OrchestrationsLayout = 'alphabetical' | 'modules' | 'types';

export const ORCHESTRATIONS_LAYOUTS: { value: OrchestrationsLayout; label: Message }[] = [
  { value: 'alphabetical', label: msg('shell.sidebar.orchestrations.layouts.alphabetical') },
  { value: 'modules', label: msg('shell.sidebar.orchestrations.layouts.modules') },
  { value: 'types', label: msg('shell.sidebar.orchestrations.layouts.types') },
];

/** Where the layout is remembered, per browser. */
export const ORCHESTRATIONS_LAYOUT_KEY = 'nexus.orchestrations.sidebarLayout';

export function parseOrchestrationsLayout(value: string | null | undefined): OrchestrationsLayout {
  return value === 'modules' || value === 'types' ? value : 'alphabetical';
}

/** The tab a workspace's Orchestrations opens on, left out of its URL. */
const DEFAULT_VIEW: JobsView = 'overview';

/** The pickers a URL holds (the page's own reading of it). */
export function facetsOf(search: string): JobFacets {
  const { module, type } = decodeJobsLocation(new URLSearchParams(search), DEFAULT_VIEW);
  return { module, type };
}

/**
 * `search` with the pickers set to `facets`, the tab kept (or `view`), the open run dropped; the
 * job `job` opened, or none.
 */
export function withFacets(search: string, facets: JobFacets, job: string | null = null, view?: JobsView): string {
  const current = decodeJobsLocation(new URLSearchParams(search), DEFAULT_VIEW);
  const location = { ...current, ...facets, job, run: null, view: view ?? current.view, statuses: [] };
  return encodeJobsLocation(location, new URLSearchParams(), DEFAULT_VIEW).toString();
}

export function href(basePath: string, query: string): string {
  return query ? `${basePath}?${query}` : basePath;
}

/** The dashboard (Overview, no job nor run open), the sidebar's pickers kept. */
export function dashboardHref(basePath: string, search: string): string {
  return href(basePath, withFacets(search, facetsOf(search), null, 'overview'));
}

/** On Orchestrations (`basePath`) but not on its dashboard: another tab, a job or a run open. */
export function awayFromDashboard(pathname: string | null, search: string, basePath: string): boolean {
  if (!pathname || pathname.split('?')[0] !== basePath) return false;
  const location = decodeJobsLocation(new URLSearchParams(search), DEFAULT_VIEW);
  return location.view !== DEFAULT_VIEW || location.job !== null || location.run !== null;
}

/** The jobs the pickers and the search keep, A–Z. */
export function shownJobs(jobs: JobView[], facets: JobFacets, query: string): JobView[] {
  return [...filterJobs(jobs, query, facets)].sort(
    (a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }) || a.key.localeCompare(b.key),
  );
}

/** A group's label: a module's own label (as it names itself), or a type's message. */
export type OrchestrationsGroup = { key: string; label: Text; title?: string; jobs: JobView[] };

const TYPE_ORDER: TriggerClass[] = ['automation', 'event', 'manual'];
const TYPE_GROUP_LABELS: Record<TriggerClass, Message> = {
  automation: msg('shell.sidebar.orchestrations.types.automation'),
  event: msg('shell.sidebar.orchestrations.types.event'),
  manual: msg('shell.sidebar.orchestrations.types.manual'),
};

/** The jobs under their module (by its label) or their type (Automations, Events, Manual). */
export function groupJobs(jobs: JobView[], by: Exclude<OrchestrationsLayout, 'alphabetical'>): OrchestrationsGroup[] {
  const groups = new Map<string, OrchestrationsGroup>();
  for (const job of jobs) {
    const key = by === 'modules' ? job.module_id : triggerClass(job);
    let group = groups.get(key);
    if (!group) {
      group =
        by === 'modules'
          ? { key, label: moduleLabel(key), title: key, jobs: [] }
          : { key, label: TYPE_GROUP_LABELS[key as TriggerClass], jobs: [] };
      groups.set(key, group);
    }
    group.jobs.push(job);
  }
  const found = [...groups.values()];
  if (by === 'types') return found.sort((a, b) => TYPE_ORDER.indexOf(a.key as TriggerClass) - TYPE_ORDER.indexOf(b.key as TriggerClass));
  // By module: the labels are the modules' own (strings).
  return found.sort(
    (a, b) => String(a.label).localeCompare(String(b.label), undefined, { sensitivity: 'base' }) || a.key.localeCompare(b.key),
  );
}

/** The module picker's choices: each module that has an orchestration, by label. */
export function moduleOptions(jobs: JobView[]): { value: string; label: string; title: string }[] {
  return [...new Set(jobs.map((j) => j.module_id))]
    .map((id) => ({ value: id, label: moduleLabel(id), title: id }))
    .sort((a, b) => a.label.localeCompare(b.label, undefined, { sensitivity: 'base' }) || a.value.localeCompare(b.value));
}

// The Type picker's choices: Events left out for now (a job another job starts reads
// "manual"; #1678 records such runs as job-triggered). The Types grouping keeps it.
export const TYPE_OPTIONS: { value: TriggerClass; label: Message }[] = TYPE_ORDER.filter((value) => value !== 'event').map(
  (value) => ({ value, label: TYPE_GROUP_LABELS[value] }),
);

/** The picker's label: its choice (a module's own label), or All. */
export function pickerLabel(kind: 'module' | 'type', facets: JobFacets): Text {
  if (kind === 'module') return facets.module ? moduleLabel(facets.module) : msg('shell.sidebar.orchestrations.allModules');
  return facets.type === 'all' ? msg('shell.sidebar.orchestrations.allJobs') : TYPE_GROUP_LABELS[facets.type];
}

/** "12 of 192 orchestrations" when the pickers or the search keep some, "192 orchestrations" otherwise. */
export function orchestrationsCount(shown: number, total: number): Message {
  return shown === total
    ? msg('shell.sidebar.orchestrations.count', { total })
    : msg('shell.sidebar.orchestrations.countOf', { shown, total });
}
