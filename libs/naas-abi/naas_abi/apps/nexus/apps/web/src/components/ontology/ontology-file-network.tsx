'use client';

import { useEffect, useMemo, useState } from 'react';
import dynamic from 'next/dynamic';
import { authFetch } from '@/stores/auth';
import { getApiUrl } from '@/lib/config';
import type { DashboardRestriction } from '@/lib/ontology-dashboard';
import type { DictionaryTerm } from '@/lib/ontology-dictionary-tree';
import { buildFileNetwork, type ProcessSlice } from '@/lib/ontology-file-network';
import { inspectorTerm } from '@/lib/ontology-node-inspector';
import { OntologyNodeInspector } from './ontology-node-inspector';

const OntologyFileNetworkFlow = dynamic(
  () => import('./ontology-file-network-flow').then((mod) => mod.OntologyFileNetworkFlow),
  { ssr: false, loading: () => <p className="ontology-dashboard-empty">Loading network…</p> },
);

type Slices = { path: string; items: ProcessSlice[]; loading: boolean; error?: string };

/**
 * One ontology file as a network in the BFO 7 buckets layout: its classes and
 * the restrictions it states. A consolidated module ontology can be narrowed
 * to the process slices it carries.
 */
export function OntologyFileNetwork({ workspaceId, path, fileTerms, restrictions, terms, zones = false, selectedNodeId, onSelect, onOpenTerm, onExploreTerm }: {
  workspaceId: string; path: string; fileTerms: DictionaryTerm[]; restrictions: DashboardRestriction[]; terms: DictionaryTerm[];
  zones?: boolean; selectedNodeId: string | null; onSelect: (nodeId: string | null) => void;
  onOpenTerm: (term: DictionaryTerm) => void;
  onExploreTerm: (term: DictionaryTerm) => void;
}) {
  const [slices, setSlices] = useState<Slices | null>(null);
  const [selected, setSelected] = useState<{ path: string; ids: Set<string> }>({ path, ids: new Set() });
  const [focusRequestKey, setFocusRequestKey] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setSlices({ path, items: [], loading: true });
    void (async () => {
      try {
        const response = await authFetch(`${getApiUrl()}/api/ontology/process-slices?${new URLSearchParams({ workspace_id: workspaceId, path })}`);
        if (!response.ok) throw new Error('Could not load the process files.');
        const data: { items?: ProcessSlice[] } = await response.json();
        if (!cancelled) setSlices({ path, items: Array.isArray(data.items) ? data.items : [], loading: false });
      } catch (error) {
        if (!cancelled) setSlices({ path, items: [], loading: false, error: error instanceof Error ? error.message : 'Could not load the process files.' });
      }
    })();
    return () => { cancelled = true; };
  }, [workspaceId, path]);

  const items = useMemo(() => slices?.path === path ? slices.items : [], [slices, path]);
  const chosen = useMemo(() => selected.path === path ? selected.ids : new Set<string>(), [selected, path]);
  const network = useMemo(() => buildFileNetwork(fileTerms, restrictions, terms, items, chosen), [fileTerms, restrictions, terms, items, chosen]);
  const toggle = (id: string) => setSelected(current => {
    const ids = new Set(current.path === path ? current.ids : []);
    if (ids.has(id)) ids.delete(id); else ids.add(id);
    return { path, ids };
  });

  const showToolbar = items.length > 0 || Boolean(slices?.loading) || Boolean(slices?.error);
  const selectedNode = network.nodes.find((node) => node.id === selectedNodeId) ?? null;
  const inspected = selectedNode ? inspectorTerm(selectedNode, terms) : undefined;
  return <section className="ontology-dashboard-network" aria-label="Ontology network">
    {showToolbar && <div className="ontology-dashboard-network-toolbar">
      {items.length > 0 && <div className="ontology-dashboard-network-processes" role="group" aria-label="Filter by process file">
        <span>Processes</span>
        <button type="button" aria-pressed={!chosen.size} onClick={() => setSelected({ path, ids: new Set() })}>All</button>
        {items.map(item => <button type="button" key={item.id} aria-pressed={chosen.has(item.id)} title={item.path} onClick={() => toggle(item.id)}>
          {item.name.replace(/\s+Process Ontology$/i, '').replace(/\s+Ontology$/i, '')}
        </button>)}
      </div>}
      {slices?.loading && <span role="status">Loading process files…</span>}
      {slices?.error && <span role="alert">{slices.error}</span>}
      <span className="ontology-dashboard-network-count">{network.nodes.length} classes · {network.edges.length} restrictions</span>
    </div>}
    <div className="ontology-dashboard-network-stage">
      <div className="ontology-dashboard-network-canvas">
        {network.nodes.length ? <OntologyFileNetworkFlow key={`${path}:${[...chosen].sort().join('|')}`} nodes={network.nodes} edges={network.edges}
          zones={zones} selectedNodeId={selectedNodeId} focusRequestKey={focusRequestKey} focusOnSelect={false} onSelect={onSelect} />
          : <p className="ontology-dashboard-empty">No classes or restrictions to draw.</p>}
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
          exploreLabel="Explore network"
        />
      )}
    </div>
  </section>;
}
