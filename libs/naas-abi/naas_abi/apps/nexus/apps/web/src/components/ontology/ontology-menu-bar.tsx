'use client';

import { useState } from 'react';
import { useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import { useRouter, useSearchParams } from 'next/navigation';
import { authFetch } from '@/stores/auth';
import { getApiUrl } from '@/lib/config';
import { ontologyApiQuery } from '@/lib/ontology-query';
import { useOntologyStore } from '@/stores/ontology';
import { browserRoute, termTabs, ontologyBrowser } from '@/lib/ontology-navigation';
import { useWorkspaceStore } from '@/stores/workspace';
import { ontologyMenuRoute } from '@/lib/ontology-page';
import { ONTOLOGY_SPACING, ontologySpacing, ontologySpacingRoute } from '@/lib/ontology-spacing';
import { Menu, MenuBar, type MenuEntry } from '@/components/ui/menu';
import { useWithShellViewItems } from '@/components/shell/shell-view-menu';
import { termMenuState } from '@/lib/ontology-create';
import { NewTermDialog, type NewTermKind } from './new-term-dialog';
import { useOntologyMeta } from './use-ontology-inventory';

/** The ontology open on the page: its detail page (`dashboardFile`), else the Files
 *  sidebar's selection. */
export function openOntologyPath(query: string): string | null {
  const params = new URLSearchParams(query);
  return params.get('dashboardFile') || (ontologyBrowser(query) === 'dictionary' ? null : params.get('ontology'));
}

/** The views the View menu opens; their names are `ontology.views`. */
type OntologyMenuView = 'system' | 'details' | 'network' | 'overview' | (typeof termTabs)[number];

/** A refresh the API refused, with its status. */
class RefreshFailed extends Error {
  constructor(readonly status: number) {
    super(`refresh ${status}`);
  }
}

export function OntologyMenuBar() {
  const t = useTranslations('ontology.menu');
  const tViews = useTranslations('ontology.views');
  const tSpacing = useTranslations('ontology.spacing');
  const tc = useTranslations('common');
  const text = useText();
  const router = useRouter();
  const searchParams = useSearchParams();
  const spacing = ontologySpacing(searchParams?.toString() || '');
  const workspaceId = useWorkspaceStore(state => state.currentWorkspaceId);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [newTerm, setNewTerm] = useState<NewTermKind | null>(null);
  const openPath = openOntologyPath(searchParams?.toString() || '');
  const openMeta = useOntologyMeta(state => (state.workspaceId === workspaceId && openPath ? state.meta[openPath] : undefined));
  const terms = termMenuState(openPath, openMeta);
  const root = `/workspace/${workspaceId}/ontology`;
  function navigate(view: string) {
    const query = searchParams?.toString() || '';
    // With an ontology open, Dashboard, Network and Details open its tabs.
    router.push(`${root}?${ontologyMenuRoute(query, view)}`, { scroll: false });
  }
  function selectBrowser(mode: string) {
    router.push(`${root}?${browserRoute(searchParams?.toString() || '', mode)}`);
  }
  function filePage(page: string) {
    const params = new URLSearchParams();
    const path = ontologyBrowser(searchParams?.toString() || '') === 'dictionary' ? null : searchParams?.get('ontology');
    if (path) params.set('ontology', path);
    router.push(`${root}/${page}${params.size ? `?${params}` : ''}`);
  }
  const query = searchParams?.toString() || '';
  const dictionary = ontologyBrowser(query) === 'dictionary';
  const curved = searchParams?.get('connectors') === 'curved';
  function setConnectors(value: string) {
    const params = new URLSearchParams(query);
    params.set('connectors', value);
    router.replace(`${root}?${params}`, { scroll: false });
  }
  async function refresh() {
    setRefreshing(true); setRefreshError(null);
    try {
      const response = await authFetch(`${getApiUrl()}/api/ontology/cache/clear${ontologyApiQuery()}`, { method: 'POST' });
      if (!response.ok) throw new RefreshFailed(response.status);
      useOntologyStore.setState(state => ({ graphRefreshTrigger: state.graphRefreshTrigger + 1 }));
    } catch (error) {
      setRefreshError(error instanceof RefreshFailed ? t('refreshFailedStatus', { status: error.status }) : t('refreshFailed'));
    } finally { setRefreshing(false); }
  }
  const fileItems: MenuEntry[] = [
    { id: 'new-class', label: t('newClass'), disabled: !terms.enabled, onSelect: () => setNewTerm('class') },
    { id: 'new-property', label: t('newObjectProperty'), disabled: !terms.enabled, onSelect: () => setNewTerm('property') },
    ...(terms.enabled ? [] : [{ id: 'no-create', kind: 'note' as const, label: text(terms.note) }]),
    { id: 'sep-io', kind: 'separator' },
    { id: 'import', label: t('importOntology'), onSelect: () => filePage('import') },
    { id: 'export', label: t('exportOntology'), onSelect: () => filePage('export') },
  ];
  const views: OntologyMenuView[] = dictionary ? ['system', 'details', 'network', 'overview'] : ['network', 'overview', ...termTabs];
  const viewItems: MenuEntry[] = [
    { id: 'sidebar', kind: 'heading', label: t('sidebar') },
    { id: 'files', label: tc('files'), checked: !dictionary, onSelect: () => selectBrowser('files') },
    { id: 'dictionary', label: t('dictionary'), checked: dictionary, onSelect: () => selectBrowser('dictionary') },
    { id: 'sep-views', kind: 'separator' },
    ...views.map(view => ({ id: `view-${view}`, label: tViews(view), onSelect: () => navigate(view) })),
    { id: 'sep-connectors', kind: 'separator' },
    { id: 'connectors', kind: 'heading', label: t('connectors') },
    { id: 'orthogonal', label: t('rightAngles'), checked: !curved, onSelect: () => setConnectors('orthogonal') },
    { id: 'curved', label: t('curves'), checked: curved, onSelect: () => setConnectors('curved') },
    { id: 'sep-spacing', kind: 'separator' },
    {
      id: 'spacing', kind: 'submenu', label: tc('spacing'), value: tSpacing(spacing.value),
      items: ONTOLOGY_SPACING.map(option => ({
        id: option.value, label: tSpacing(option.value), checked: option.value === spacing.value,
        onSelect: () => router.replace(`${root}?${ontologySpacingRoute(query, option.value)}`, { scroll: false }),
      })),
    },
    { id: 'sep-refresh', kind: 'separator' },
    { id: 'refresh', label: refreshing ? tc('refreshing') : tc('refresh'), disabled: refreshing, onSelect: () => void refresh() },
  ];
  const viewMenu = useWithShellViewItems(viewItems);
  return <MenuBar
    label={t('label')}
    title={tc('ontology')}
    className="flex-wrap"
    trailing={refreshError && <span role="alert" className="ms-2 text-xs text-destructive">{refreshError}</span>}
  >
    <Menu label={tc('file')} items={fileItems} />
    <Menu label={t('view')} items={viewMenu} />
    {newTerm && openPath && <NewTermDialog kind={newTerm} ontology={openPath} onClose={() => setNewTerm(null)}
      onCreated={() => { setNewTerm(null); useOntologyStore.setState(state => ({ graphRefreshTrigger: state.graphRefreshTrigger + 1 })); }} />}
  </MenuBar>;
}
