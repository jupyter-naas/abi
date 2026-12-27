'use client';
import { useCallback, useEffect, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import Link from 'next/link';
import { useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import { ArrowLeft, RefreshCw } from 'lucide-react';
import { GraphHeader } from './graph-header';
import { IndividualDetailPanel, type InstanceDetail } from './instance-detail-editor';
import { InstanceDetailNetwork } from './detail-network';
import { useGraphRequest } from '@/hooks/use-graph-request';
import { authFetch, useAuthStore } from '@/stores/auth';
import { getApiUrl } from '@/lib/config';
import { resolveInstanceDisplayTitle } from '@/lib/instance-display-title';
import { instancePageView } from '@/lib/graph-instance-browser';
import type { ExplorerGraph } from '@/lib/graph-explorer';
import { explorerQuery } from '@/lib/graph-explorer';
import './graph-object.css';

export function GraphObjectPage({workspaceId, graphUri, instanceUri}: {workspaceId: string; graphUri: string; instanceUri: string}) {
  const t = useTranslations('graph.graphObjectPage');
  const tc = useTranslations('common');
  const text = useText();
  const userId = useAuthStore(s => s.user?.id);
  const router = useRouter();
  const query = useSearchParams().toString();
  const view = instancePageView(query);
  const key = JSON.stringify([workspaceId, graphUri, userId]);
  const [catalog, setCatalog] = useState<{key: string; graphs: ExplorerGraph[]; error: boolean} | null>(null);
  const [attempt, setAttempt] = useState(0);
  const detail = useGraphRequest<InstanceDetail>('discovery/instance-detail', {
    workspace_id: workspaceId, graph_uri: graphUri, instance_uri: instanceUri,
  }, Boolean(graphUri && instanceUri));
  useEffect(() => {
    const controller = new AbortController();
    void authFetch(`${getApiUrl()}/api/graph/list?workspace_id=${encodeURIComponent(workspaceId)}`, {signal: controller.signal})
      .then(async response => {
        if (!response.ok) throw new Error(String(response.status));
        const packs = await response.json() as Array<{graphs: ExplorerGraph[]}>;
        if (!controller.signal.aborted) setCatalog({key, graphs: packs.flatMap(pack => pack.graphs), error: false});
      }).catch(() => {
        if (!controller.signal.aborted) setCatalog({key, graphs: [], error: true});
      });
    return () => controller.abort();
  }, [workspaceId, key, attempt]);
  const current = catalog?.key === key ? catalog : null;
  const graph = current?.graphs.find(g => g.uri === graphUri);
  const isSchema = graphUri === 'http://ontology.naas.ai/graph/schema';
  const canWrite = graph?.can_write === true && !isSchema;
  const listQuery = explorerQuery(query, {selected: null, view: 'instances'});
  const back = `/workspace/${workspaceId}/graph/explorer?${listQuery}`;
  const retryDetail = detail.retry;
  const refresh = useCallback(() => { retryDetail(); setAttempt(value => value + 1); }, [retryDetail]);
  useEffect(() => {
    window.addEventListener('graph-cache-refresh', refresh);
    return () => window.removeEventListener('graph-cache-refresh', refresh);
  }, [refresh]);
  const changed = () => window.dispatchEvent(new Event('graph-cache-refresh'));
  const openView = (next: 'details' | 'network') => {
    router.replace(`?${explorerQuery(query, { view: next })}`, { scroll: false });
  };
  const title = detail.data
    ? resolveInstanceDisplayTitle({
        uri: detail.data.uri,
        label: detail.data.label,
        dataProperties: detail.data.data_properties,
      })
    : instanceUri;
  return <div className="graph-object-page" data-view={view}>
    <GraphHeader />
    <div className="graph-object-toolbar">
      <Link href={back}><ArrowLeft size={14} />{tc('instances')}</Link>
      <span>{current && !current.error && graph
        ? t('graphAccess', { graph: graph.label || tc('instance'), access: canWrite ? 'editable' : 'readOnly' })
        : graph?.label || tc('instance')}</span>
      <button type="button" onClick={refresh} aria-label={t('refresh')}><RefreshCw size={14} /></button>
    </div>
    <nav className="graph-object-tabs" aria-label={t('views')}>
      {(['details', 'network'] as const).map(value =>
        <button key={value} type="button" aria-current={view === value ? 'page' : undefined} onClick={() => openView(value)}>{t('view', { view: value })}</button>)}
    </nav>
    {view === 'network' ? <main className="graph-object-network">
      {!graphUri ? <p className="graph-object-error" role="alert">{t('selectGraph')}</p> : detail.error ? <p className="graph-object-error" role="alert">{text(detail.error)} <button onClick={detail.retry}>{tc('retry')}</button></p> : detail.loading || !detail.data ? <p className="graph-object-status" role="status">{t('loadingNetwork')}</p> :
        <InstanceDetailNetwork layout="page" uri={detail.data.uri} label={title} classLabel={detail.data.class_label}
          relations={detail.data.relations ?? []}
          workspaceId={workspaceId} graphUri={graphUri} />}
    </main> : <main className="graph-object-content">
      {!graphUri ? <p className="graph-object-error" role="alert">{t('selectGraph')}</p> : detail.error ? <p className="graph-object-error" role="alert">{text(detail.error)} <button onClick={detail.retry}>{tc('retry')}</button></p> : detail.loading || !detail.data ? <p className="graph-object-status" role="status">{t('loadingInstance')}</p> : <>
        {isSchema && <p className="graph-object-notice">{t('schemaNotice')}</p>}
        {!isSchema && current && !canWrite && !current.error && <p className="graph-object-notice">{t('readOnlyNotice')}</p>}
        {!current && <p className="graph-object-status" role="status">{t('checkingAccess')}</p>}
        {current?.error && <p className="graph-object-error" role="alert">{t('permissionsFailed')} <button onClick={refresh}>{tc('retry')}</button></p>}
        <IndividualDetailPanel key={`${key}:${instanceUri}`} workspaceId={workspaceId} graphUri={graphUri}
          readOnly={!canWrite} instance={{...detail.data, properties: {}}} detail={detail.data} loading={false}
          onPropertyDeleted={changed} onIndividualDeleted={() => {changed(); router.push(back);}} />
      </>}
    </main>}
  </div>;
}
