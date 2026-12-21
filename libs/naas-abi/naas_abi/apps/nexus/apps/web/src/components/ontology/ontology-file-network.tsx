'use client';

import { useEffect, useMemo, useState } from 'react';
import dynamic from 'next/dynamic';
import { useTranslations } from 'next-intl';
import { authFetch } from '@/stores/auth';
import { msg, useText, UserError, type Message } from '@/i18n/message';
import { useOntologyStore } from '@/stores/ontology';
import { getApiUrl } from '@/lib/config';
import type { DashboardRestriction } from '@/lib/ontology-dashboard';
import type { DictionaryTerm } from '@/lib/ontology-dictionary-tree';
import { buildFileNetwork, presentFileNetwork, type ProcessSlice } from '@/lib/ontology-file-network';
import { inspectorTerm } from '@/lib/ontology-node-inspector';
import { OntologyNodeInspector } from './ontology-node-inspector';

function NetworkLoading() {
  const t = useTranslations('ontology.fileNetwork');
  return <p className="ontology-dashboard-empty">{t('loading')}</p>;
}

const OntologyFileNetworkFlow = dynamic(
  () => import('./ontology-file-network-flow').then((mod) => mod.OntologyFileNetworkFlow),
  { ssr: false, loading: () => <NetworkLoading /> },
);

type Slices = { path: string; items: ProcessSlice[]; loading: boolean; error?: Message };
const SLICES_FAILED = msg('ontology.fileNetwork.slicesFailed');

const NO_SLICES: ProcessSlice[] = [];
const NO_FIELDS: readonly string[] = [];
const sliceRequests = new Map<string, Promise<ProcessSlice[]>>();
const sliceResults = new Map<string, ProcessSlice[]>();
const slicesKey = (workspaceId: string, path: string, revision: number) => JSON.stringify([workspaceId, path, revision]);

/** The process slices of one file, asked once per workspace revision: the Network tab and a remount share them. */
function loadProcessSlices(workspaceId: string, path: string, revision: number): Promise<ProcessSlice[]> {
  const key = slicesKey(workspaceId, path, revision);
  const pending = sliceRequests.get(key);
  if (pending) return pending;
  const request = (async () => {
    const response = await authFetch(`${getApiUrl()}/api/ontology/process-slices?${new URLSearchParams({ workspace_id: workspaceId, path })}`);
    if (!response.ok) throw new UserError(SLICES_FAILED);
    const data: { items?: ProcessSlice[] } = await response.json();
    const items = Array.isArray(data.items) ? data.items : [];
    sliceResults.set(key, items);
    return items;
  })();
  sliceRequests.set(key, request);
  request.catch(() => { if (sliceRequests.get(key) === request) sliceRequests.delete(key); });
  return request;
}

/**
 * One ontology file as a network in the BFO 7 buckets layout: its classes and
 * the restrictions it states. A consolidated module ontology can be narrowed
 * to the process slices it carries.
 */
export function OntologyFileNetwork({ workspaceId, path, fileTerms, restrictions, terms, zones: zonesProp, showRestrictions: restrictionsProp, showObjectProperties: objectPropertiesProp, fields = NO_FIELDS, quickFilters = true, selectedNodeId, onSelect, onOpenTerm, onExploreTerm }: {
  workspaceId: string; path: string; fileTerms: DictionaryTerm[]; restrictions: DashboardRestriction[]; terms: DictionaryTerm[];
  /** The view bar owns these when it draws the quick filters. */
  zones?: boolean; showRestrictions?: boolean; showObjectProperties?: boolean;
  /** Properties the view asked to write on the classes and the relations. */
  fields?: readonly string[];
  quickFilters?: boolean;
  selectedNodeId: string | null; onSelect: (nodeId: string | null) => void;
  onOpenTerm: (term: DictionaryTerm) => void;
  onExploreTerm: (term: DictionaryTerm) => void;
}) {
  const t = useTranslations('ontology.fileNetwork');
  const tc = useTranslations('common');
  const text = useText();
  const revision = useOntologyStore(state => state.graphRefreshTrigger);
  const [slices, setSlices] = useState<Slices | null>(() => {
    const cached = sliceResults.get(slicesKey(workspaceId, path, revision));
    return cached ? { path, items: cached, loading: false } : null;
  });
  const [selected, setSelected] = useState<{ path: string; ids: Set<string> }>({ path, ids: new Set() });
  const [focusRequestKey, setFocusRequestKey] = useState(0);
  const [zonesOn, setZonesOn] = useState(true);
  const [restrictionsOn, setRestrictionsOn] = useState(true);
  const [objectPropertiesOn, setObjectPropertiesOn] = useState(false);
  const zones = zonesProp ?? zonesOn;
  const showRestrictions = restrictionsProp ?? restrictionsOn;
  const showObjectProperties = objectPropertiesProp ?? objectPropertiesOn;

  useEffect(() => {
    const cached = sliceResults.get(slicesKey(workspaceId, path, revision));
    if (cached) {
      setSlices(current => current?.path === path && current.items === cached ? current : { path, items: cached, loading: false });
      return;
    }
    let cancelled = false;
    setSlices({ path, items: [], loading: true });
    loadProcessSlices(workspaceId, path, revision).then(
      (items) => { if (!cancelled) setSlices({ path, items, loading: false }); },
      (error) => { if (!cancelled) setSlices({ path, items: [], loading: false, error: error instanceof UserError ? error.text : SLICES_FAILED }); },
    );
    return () => { cancelled = true; };
  }, [workspaceId, path, revision]);

  const items = useMemo(() => slices?.path === path ? slices.items : NO_SLICES, [slices, path]);
  const chosen = useMemo(() => selected.path === path ? selected.ids : new Set<string>(), [selected, path]);
  // Slices only narrow the drawing once a process is picked: their arrival alone must not lay the graph out again.
  const drawnSlices = chosen.size ? items : NO_SLICES;
  const network = useMemo(
    () => presentFileNetwork(
      buildFileNetwork(fileTerms, restrictions, terms, drawnSlices, chosen, { restrictions: showRestrictions, properties: showObjectProperties }, text),
      fields,
      text,
    ),
    [fileTerms, restrictions, terms, drawnSlices, chosen, showRestrictions, showObjectProperties, fields, text],
  );
  const toggle = (id: string) => setSelected(current => {
    const ids = new Set(current.path === path ? current.ids : []);
    if (ids.has(id)) ids.delete(id); else ids.add(id);
    return { path, ids };
  });

  const selectedNode = network.nodes.find((node) => node.id === selectedNodeId) ?? null;
  const inspected = selectedNode ? inspectorTerm(selectedNode, terms) : undefined;
  return <section className="ontology-dashboard-network" aria-label={t('label')}>
    {(quickFilters || items.length > 0 || slices?.loading || slices?.error) && <div className="ontology-dashboard-network-toolbar">
      {quickFilters && <div className="flex items-center gap-1" role="group" aria-label={tc('graph')}>
        <button type="button" className="ontology-quick-filter" aria-pressed={zones} onClick={() => setZonesOn((on) => !on)}>{tc('zone')}</button>
        <button type="button" className="ontology-quick-filter" aria-pressed={showRestrictions} onClick={() => setRestrictionsOn((on) => !on)}>{tc('restrictions')}</button>
        <button type="button" className="ontology-quick-filter" aria-pressed={showObjectProperties} onClick={() => setObjectPropertiesOn((on) => !on)}>{t('objectProperties')}</button>
      </div>}
      {items.length > 0 && <div className="ontology-dashboard-network-processes" role="group" aria-label={t('filterByProcess')}>
        <span>{tc('processes')}</span>
        <button type="button" aria-pressed={!chosen.size} onClick={() => setSelected({ path, ids: new Set() })}>{tc('all')}</button>
        {items.map(item => <button type="button" key={item.id} aria-pressed={chosen.has(item.id)} title={item.path} onClick={() => toggle(item.id)}>
          {item.name.replace(/\s+Process Ontology$/i, '').replace(/\s+Ontology$/i, '')}
        </button>)}
      </div>}
      {slices?.loading && <span role="status">{t('loadingProcesses')}</span>}
      {slices?.error && <span role="alert">{text(slices.error)}</span>}
      {quickFilters && <span className="ontology-dashboard-network-count">{t('count', { classes: network.nodes.length, relations: network.edges.length })}</span>}
    </div>}
    <div className="ontology-dashboard-network-stage">
      <div className="ontology-dashboard-network-canvas">
        {network.nodes.length ? <OntologyFileNetworkFlow key={`${path}:${[...chosen].sort().join('|')}`} nodes={network.nodes} edges={network.edges}
          zones={zones} selectedNodeId={selectedNodeId} focusRequestKey={focusRequestKey} focusOnSelect={false} onSelect={onSelect} />
          : <p className="ontology-dashboard-empty">{t('empty')}</p>}
      </div>
      {selectedNode && (
        <OntologyNodeInspector
          node={selectedNode}
          nodes={network.nodes}
          edges={network.edges}
          terms={terms}
          onClose={() => onSelect(null)}
          onSelect={onSelect}
          onOpenFullPage={onOpenTerm}
          onFocus={() => setFocusRequestKey((key) => key + 1)}
          onExplore={inspected ? () => onExploreTerm(inspected) : undefined}
          exploreLabel={t('explore')}
        />
      )}
    </div>
  </section>;
}
