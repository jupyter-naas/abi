import type { SidebarSection } from '@/stores/workspace';

/**
 * The rail warms a section's list data when the pointer rests on its item (or the item is
 * focused, or clicked): the page then shows it from memory. Each section names the reads
 * its default page makes (perf/scenario.json); a section with none here (Chat, Maps,
 * Ontology, Graph, Search, Orchestrations) keeps its own caching. A prefetch reads nothing
 * already fresh or in flight, keeps nothing before the session is confirmed, and leaves a
 * failure to the page (`prefetchList`).
 *
 * The modules load on first use: the rail does not carry every feature's store.
 */
type Prefetch = (workspaceId: string) => Promise<void>;

const apps: Prefetch = (ws) => import('@/stores/apps').then((m) => m.prefetchApps(ws));

const PREFETCH: Partial<Record<SidebarSection, Prefetch>> = {
  home: apps,
  apps,
  files: (ws) => import('@/hooks/use-file-views').then((m) => m.prefetchFileViews(ws)),
  datasets: (ws) => import('@/stores/datasets').then((m) => m.prefetchDatasets(ws)),
  vectors: (ws) => import('@/stores/vectors').then((m) => m.prefetchVectorCollections(ws)),
  slides: (ws) => import('@/lib/office-lists').then((m) => m.prefetchOfficeLists('slides', ws)),
  documents: (ws) => import('@/lib/office-lists').then((m) => m.prefetchOfficeLists('documents', ws)),
  sheets: (ws) => import('@/lib/office-lists').then((m) => m.prefetchOfficeLists('sheets', ws)),
  tasks: (ws) => import('@/stores/tasks').then((m) => m.prefetchTasks(ws)),
  code: (ws) => import('@/lib/code-repos').then((m) => m.prefetchCodeRepos(ws)),
  marketplace: (ws) => import('@/lib/marketplace-lists').then((m) => m.prefetchMarketplace(ws)),
};

/** Whether the rail warms anything for `section`. */
export function prefetchesSectionData(section: SidebarSection): boolean {
  return section in PREFETCH;
}

/**
 * Warm `section`'s list data for `workspaceId`. `allowed` is the rail's own answer to "may
 * this caller open the feature" (its feature flags): a feature the caller may not open is
 * never asked for.
 */
export function prefetchSectionData(section: SidebarSection, workspaceId: string | null, allowed: boolean): void {
  const run = PREFETCH[section];
  if (!run || !workspaceId || !allowed) return;
  void run(workspaceId).catch(() => undefined);
}

/** How long the pointer rests on a rail item before its data is warmed. */
export const RAIL_HOVER_INTENT_MS = 150;

/**
 * Hover intent: `enter` arms a timer for an item, `leave` (or entering another item)
 * disarms it, so a pointer crossing the rail warms nothing; resting on an item warms it once.
 */
export function createHoverIntent(delayMs: number = RAIL_HOVER_INTENT_MS) {
  let timer: ReturnType<typeof setTimeout> | null = null;
  let armed: string | null = null;
  const leave = () => {
    if (timer) clearTimeout(timer);
    timer = null;
    armed = null;
  };
  return {
    enter(key: string, fire: () => void) {
      if (timer && armed === key) return;
      leave();
      armed = key;
      timer = setTimeout(() => {
        timer = null;
        armed = null;
        fire();
      }, delayMs);
    },
    leave,
  };
}
