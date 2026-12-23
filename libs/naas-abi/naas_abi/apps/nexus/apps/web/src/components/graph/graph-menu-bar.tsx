'use client';

import { useState } from 'react';
import { useParams, usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { graphMode } from '@/lib/graph-explorer';
import { useKnowledgeGraphStore } from '@/stores/knowledge-graph';
import { useGraphExplorerStore } from '@/stores/graph-explorer';
import { authFetch } from '@/stores/auth';
import { getApiUrl } from '@/lib/config';
import { useConfirm } from '@/components/ui/dialogs';
import { Menu, MenuBar, type MenuEntry } from '@/components/ui/menu';
import { useWithShellViewItems } from '@/components/shell/shell-view-menu';

export function GraphMenuBar() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const path = usePathname();
  const router = useRouter();
  const query = useSearchParams();
  const t = useTranslations('graph.graphMenuBar');
  const tc = useTranslations('common');
  /** What failed, shown beside the menus: the refresh, or clearing or deleting the graph. */
  const [error, setError] = useState<'' | 'refresh' | 'clear' | 'delete'>('');
  const [busy, setBusy] = useState(false);
  const { confirm, dialog } = useConfirm();
  const root = `/workspace/${workspaceId}/graph`;
  const graphs = query.getAll('graph');
  const catalogKey = JSON.stringify([workspaceId, [...new Set(graphs)].sort()]);
  const catalog = useGraphExplorerStore((s) => (s.key === catalogKey ? s.data?.graphs : undefined));
  const selected = graphs.length === 1 ? catalog?.find((g) => g.uri === graphs[0]) : undefined;
  const editable =
    selected && selected.can_write === true &&
    !['schema', 'nexus'].includes(selected.uri.split('/').pop() || '') &&
    !['schema', 'nexus'].includes(selected.id);
  async function refresh() {
    setBusy(true);
    setError('');
    try {
      await useKnowledgeGraphStore.getState().clearCache();
      window.dispatchEvent(new Event('graph-cache-refresh'));
      window.dispatchEvent(new Event('views-changed'));
    } catch {
      setError('refresh');
    } finally {
      setBusy(false);
    }
  }
  async function remove(action: 'clear' | 'delete') {
    if (!selected || !editable) return;
    if (
      !(await confirm({
        title: t('confirmTitle', { action, name: selected.label }),
        description: t('confirmDescription', { action }),
        confirmLabel: t('confirmLabel', { action }),
        destructive: true,
      }))
    )
      return;
    setBusy(true);
    setError('');
    try {
      const response = await authFetch(`${getApiUrl()}/api/graph/${action}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ workspace_id: workspaceId, uri: selected.uri }),
      });
      if (!response.ok) throw new Error();
      useKnowledgeGraphStore.getState().setActiveSavedView(null);
      if (action === 'delete') {
        useKnowledgeGraphStore.getState().selectGraph(null);
        useKnowledgeGraphStore.getState().setVisibleGraphs([]);
      }
      router.push(`${root}/explorer`);
      window.dispatchEvent(new Event('graph-list-update'));
      window.dispatchEvent(new Event('graph-cache-refresh'));
    } catch {
      setError(action);
    } finally {
      setBusy(false);
    }
  }
  function openNetwork() {
    const p = new URLSearchParams();
    if (graphs[0]) p.set('graph', graphs[0]);
    const cls = query.get('class');
    if (cls) p.set('class', cls);
    router.push(`${root}/network?${p}`);
  }
  const inGraph = graphs[0] ? `?graph=${encodeURIComponent(graphs[0])}` : '';
  const locked = !editable || busy;
  const fileItems: MenuEntry[] = [
    { id: 'create-graph', label: t('file.createGraph'), onSelect: () => router.push(`${root}/create-graph`) },
    { id: 'create-individual', label: t('file.createInstance'), onSelect: () => router.push(`${root}/create-individual${inGraph}`) },
    { id: 'sep-io', kind: 'separator' },
    { id: 'import', label: t('file.import'), onSelect: () => router.push(`${root}/import`) },
    { id: 'export', label: t('file.export'), onSelect: () => router.push(`${root}/export`) },
    { id: 'sep-graph', kind: 'separator' },
    { id: 'edit', label: t('file.edit'), disabled: locked, onSelect: () => router.push(`${root}/create-graph?edit=${encodeURIComponent(selected!.uri)}`) },
    { id: 'clear', label: t('file.clear'), disabled: locked, onSelect: () => void remove('clear') },
    { id: 'delete', label: t('file.delete'), disabled: locked, onSelect: () => void remove('delete') },
  ];
  const viewItems: MenuEntry[] = [
    ...(['explorer', 'composer'] as const).map((mode) => ({
      id: mode,
      label: t('view.mode', { mode }),
      checked: graphMode(path) === mode,
      onSelect: () => router.push(`${root}/${mode}`),
    })),
    { id: 'sep-open', kind: 'separator' },
    { id: 'network', label: t('view.openNetwork'), onSelect: openNetwork },
    { id: 'individuals', label: t('view.manageInstances'), onSelect: () => router.push(`${root}/individuals${inGraph}`) },
    { id: 'sep-refresh', kind: 'separator' },
    { id: 'refresh', label: busy ? tc('refreshing') : tc('refresh'), disabled: busy, onSelect: () => void refresh() },
  ];
  const viewMenu = useWithShellViewItems(viewItems);
  return (
    <>
      <MenuBar
        label={t('menusLabel')}
        title={t('title')}
        className="flex-wrap"
        trailing={error ? <span role="alert" className="ml-2 text-xs text-destructive">{t('failed', { action: error })}</span> : null}
      >
        <Menu label={tc('file')} items={fileItems} />
        <Menu label={t('view.label')} items={viewMenu} />
      </MenuBar>
      {dialog}
    </>
  );
}
