'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { Box, ChevronRight, LayoutGrid, Search, X } from 'lucide-react';
import { SearchPicker } from '@/components/shell/sidebar/search-picker';
import { OntologyTopicIcon } from '@/components/ontology/ontology-topic-icon';
import { useOntologyIconsStore } from '@/stores/ontology-icons';
import { useOntologyTreeKeyboard } from '@/hooks/use-ontology-tree-keyboard';
import {
  buildDictionaryTree,
  filterDictionaryTree,
  type DictionaryNode,
} from '@/lib/ontology-dictionary-tree';
import {
  classTerms,
  explorerQuery,
  explorerScope,
  explorerShowsGraphHint,
  groupSearchHitsByClass,
  toggleValue,
  TECHNICAL_GRAPHS,
  graphModule,
  instanceGraphsHint,
  mergeInstanceHits,
} from '@/lib/graph-explorer';
import { useGraphExplorer, useGraphExplorerStore, useWorkspaceGraphList } from '@/stores/graph-explorer';
import { useGraphSearch, useIndividualsListing } from '@/hooks/use-graph-search';
import { useWorkspaceDictionary } from '@/hooks/use-class-buckets';
import { useGraphKpis } from '@/hooks/use-graph-kpis';
import { bfoBucketName } from '@/lib/bfo-buckets';
import { graphClassBuckets, individualPageQuery } from '@/lib/graph-explorer-page';
import { ExplorerClassInstances } from './explorer-class-instances';
import './graph-explorer.css';

/** "N individuals", or "n of N individuals" when graphs or classes are picked. */
export function individualsCount(total: number | null | undefined, selected: number | null | undefined): string {
  if (total == null) return 'Counting instances…';
  if (selected == null) return `${total.toLocaleString()} instances`;
  return `${selected.toLocaleString()} of ${total.toLocaleString()} instances`;
}

export function GraphExplorerSidebar({ workspaceId }: { workspaceId: string }) {
  const router = useRouter();
  const query = useSearchParams().toString();
  const path = usePathname();
  const latestQuery = useRef({ observed: query, value: query });
  if (latestQuery.current.observed !== query)
    latestQuery.current = { observed: query, value: query };
  const scope = explorerScope(query);
  const treeKeyboard = useOntologyTreeKeyboard();
  const [search, setSearch] = useState(() => new URLSearchParams(query).get('find') || '');
  const hits = useGraphSearch(workspaceId, scope.graphs, scope.classes, search);
  const searching = search.trim().length > 0;
  useEffect(() => { setSearch(new URLSearchParams(query).get('find') || ''); }, [workspaceId, query]);
  const [closed, setClosed] = useState<Set<string>>(new Set());
  const [openClasses, setOpenClasses] = useState<Set<string>>(new Set());
  const list = useWorkspaceGraphList(workspaceId);
  const request = useGraphExplorer(workspaceId, scope.graphs);
  // The count under the list: the graphs' Individuals KPI, as the Knowledge graph page shows it.
  // The count under the tabs: every individual, or the selection's (graphs, classes) of them.
  const allKpis = useGraphKpis(workspaceId, []);
  const scopedKpis = useGraphKpis(workspaceId, scope.graphs);
  // A-Z previews the individuals themselves (Hierarchy and BFO 7B keep the classes).
  const az = !scope.hierarchy && !scope.bfo;
  const listing = useIndividualsListing(workspaceId, scope.graphs, scope.classes, az && !searching);
  // An instance in several graphs is one row, its graphs counted.
  const listingRows = useMemo(() => mergeInstanceHits(listing.items), [listing.items]);
  const workspaceGraphs = useMemo(() => {
    const seen = new Set<string>();
    const merged: typeof list.graphs = [];
    for (const graph of [...list.graphs, ...(request.data?.graphs || [])]) {
      if (seen.has(graph.uri) || TECHNICAL_GRAPHS.includes(graph.uri)) continue;
      seen.add(graph.uri);
      merged.push(graph);
    }
    return merged;
  }, [list.graphs, request.data?.graphs]);
  const loadIcons = useOntologyIconsStore((s) => s.load);
  useEffect(() => {
    void loadIcons(workspaceId);
  }, [workspaceId, loadIcons]);
  const graphKey = JSON.stringify(scope.graphs);
  useEffect(() => {
    const refresh = () =>
      void useGraphExplorerStore
        .getState()
        .load(workspaceId, JSON.parse(graphKey) as string[], true);
    window.addEventListener('graph-cache-refresh', refresh);
    window.addEventListener('graph-list-update', refresh);
    return () => {
      window.removeEventListener('graph-cache-refresh', refresh);
      window.removeEventListener('graph-list-update', refresh);
    };
  }, [workspaceId, graphKey]);
  const classes = request.data?.classes || [];
  const classesKey = JSON.stringify(scope.classes);
  const scopedClasses = useMemo(() => {
    const all = request.data?.classes || [];
    const selected = JSON.parse(classesKey) as string[];
    if (!selected.length) return all;
    const keep = new Set(selected);
    const byId = new Map(all.map((c) => [c.uri, c]));
    function ancestors(uri: string) {
      for (const parent of byId.get(uri)?.parents || [])
        if (!keep.has(parent)) {
          keep.add(parent);
          ancestors(parent);
        }
    }
    selected.forEach(ancestors);
    return all.filter((c) => keep.has(c.uri));
  }, [request.data, classesKey]);
  const tree = useMemo(
    () =>
      scope.hierarchy
        ? filterDictionaryTree(buildDictionaryTree(classTerms(scopedClasses)), search)
        : [],
    [scopedClasses, search, scope.hierarchy],
  );
  const alphabetical = scopedClasses.filter(
    (c) =>
      c.count > 0 &&
      (!scope.classes.length || scope.classes.includes(c.uri)) &&
      `${c.label} ${c.uri}`.toLowerCase().includes(search.trim().toLowerCase()),
  );
  // BFO 7B: the classes listed A-Z, by bucket, each nested under its superclasses of that bucket.
  const dictionary = useWorkspaceDictionary(workspaceId, scope.bfo);
  const bfoGroups = useMemo(
    () => (scope.bfo ? graphClassBuckets(alphabetical, request.data?.classes || [], dictionary.terms) : []),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `alphabetical` is derived from these
    [scope.bfo, scopedClasses, search, classesKey, request.data, dictionary.terms],
  );
  const root = `/workspace/${workspaceId}/graph/explorer`;
  const navigate = (
    changes:
      | Record<string, string | string[] | null>
      | ((query: string) => Record<string, string | string[] | null>),
  ) => {
    const current = latestQuery.current.value;
    const next = explorerQuery(current, typeof changes === 'function' ? changes(current) : changes);
    latestQuery.current.value = next;
    router.push(`${root}?${next}`, { scroll: false });
  };
  const select = (uri: string) => navigate({ class: uri, view: 'instances', page: null });
  const selectedUri = new URLSearchParams(query).get('selected');
  const graphLabels = Object.fromEntries(workspaceGraphs.map((g) => [g.uri, g.label]));
  const workspaceGraphCount = workspaceGraphs.length;
  // An individual opens its own page, as a term does on the Ontology page.
  const openInstance = (instance: { uri: string; graph_uri: string; class_uri: string }) => {
    const opened = individualPageQuery(latestQuery.current.value, instance.uri, { from: null, graph: instance.graph_uri });
    const next = explorerQuery(opened, { find: searching ? search : null });
    latestQuery.current.value = next;
    router.push(`${root}?${next}`, { scroll: false });
  };
  const toggleClosed = (key: string) =>
    setClosed((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  const toggleClass = (uri: string) =>
    setOpenClasses((prev) => {
      const next = new Set(prev);
      if (next.has(uri)) next.delete(uri);
      else next.add(uri);
      return next;
    });
  const searchGroups = useMemo(() => groupSearchHitsByClass(hits.results), [hits.results]);
  const showSearchGraphHint = explorerShowsGraphHint(
    scope.graphs,
    workspaceGraphCount,
    searchGroups.flatMap((group) => group.instances.map((hit) => hit.graph_uri)),
  );
  useEffect(() => {
    const selected = JSON.parse(classesKey) as string[];
    setOpenClasses((prev) => {
      let changed = false;
      const next = new Set(prev);
      for (const uri of selected) {
        if (!next.has(uri)) {
          next.add(uri);
          changed = true;
        }
      }
      if (scope.activeClass && !next.has(scope.activeClass)) {
        next.add(scope.activeClass);
        changed = true;
      }
      return changed ? next : prev;
    });
  }, [classesKey, scope.activeClass]);
  useEffect(() => {
    if (!searching || hits.loading) return;
    setOpenClasses((prev) => {
      const next = new Set(prev);
      const classOnly = searchGroups.filter((group) => !group.instances.length);
      for (const group of searchGroups) {
        if (group.instances.length) next.add(group.class_uri);
      }
      if (classOnly.length === 1) next.add(classOnly[0].class_uri);
      return next;
    });
  }, [searching, hits.loading, searchGroups]);
  const graphPickerProps = {
    loading: list.loading && workspaceGraphs.length === 0,
    error: list.error,
  };
  const classPickerProps = { loading: request.loading, error: request.error };
  const graphLabel =
    scope.graphs.length === 0
      ? 'All Graphs'
      : scope.graphs.length === 1
        ? workspaceGraphs.find((g) => g.uri === scope.graphs[0])?.label || '1 graph'
        : `${scope.graphs.length} graphs`;
  const classLabel = !scope.classes.length
    ? 'All Classes'
    : scope.classes.length === 1
      ? classes.find((c) => c.uri === scope.classes[0])?.label || '1 class'
      : `${scope.classes.length} classes`;
  const isExplorer = path.endsWith('/explorer');
  const instances = (uri: string, label: string) =>
    openClasses.has(uri) ? (
      <ExplorerClassInstances
        workspaceId={workspaceId}
        graphs={scope.graphs}
        classUri={uri}
        classLabel={label}
        selectedUri={selectedUri}
        graphLabels={graphLabels}
        workspaceGraphCount={workspaceGraphCount}
        onOpen={openInstance}
      />
    ) : null;
  function renderNode(node: DictionaryNode, parentPath: string): React.ReactNode {
    const uri = node.term?.id || node.id.replace(/^entity:/, '');
    const key = `${parentPath}/${uri}`;
    const childrenOpen = search !== '' || !closed.has(key);
    const count = classes.find((c) => c.uri === uri)?.count || 0;
    const instancesOpen = openClasses.has(uri);
    const canExpand = node.children.length > 0 || count > 0;
    return (
      <li key={key} data-ontology-tree-row>
        <div className="graph-explorer-tree-row">
          {canExpand ? (
            <button
              type="button"
              className="graph-explorer-disclosure"
              data-ontology-tree-toggle
              aria-label={`${(node.children.length ? childrenOpen : instancesOpen) ? 'Collapse' : 'Expand'} ${node.name}`}
              aria-expanded={node.children.length ? childrenOpen : instancesOpen}
              onClick={() => {
                if (node.children.length) {
                  setClosed((prev) => {
                    const next = new Set(prev);
                    if (next.has(key)) next.delete(key);
                    else next.add(key);
                    return next;
                  });
                  return;
                }
                if (count > 0) toggleClass(uri);
              }}
            >
              <ChevronRight
                size={12}
                style={{
                  transform: (node.children.length ? childrenOpen : instancesOpen)
                    ? 'rotate(90deg)'
                    : undefined,
                }}
              />
            </button>
          ) : (
            <span className="graph-explorer-disclosure" />
          )}
          <button
            type="button"
            data-ontology-tree-item={key}
            data-ontology-tree-select
            aria-current={isExplorer && scope.activeClass === uri ? 'page' : undefined}
            onClick={() => select(uri)}
            title={uri}
          >
            <OntologyTopicIcon subject={{ id: uri, name: node.name, type: 'entity' }} />
            <span>{node.name}</span>
            <small>{count || '—'}</small>
          </button>
        </div>
        {childrenOpen && node.children.length > 0 && (
          <ul>{node.children.map((child) => renderNode(child, key))}</ul>
        )}
        {instances(uri, node.name)}
      </li>
    );
  }
  /** The BFO 7 buckets, every one shown so the gaps are seen, as the Ontology sidebar's BFO 7B. */
  function renderBuckets() {
    if (!alphabetical.length)
      return (
        <p className="graph-explorer-message">
          <Box size={14} />
          No matching classes.
        </p>
      );
    return (
      <ul>
        {bfoGroups.map(({ bucket, terms: grouped, tree: bucketTree }) => {
          const id = `bfo:${bucket.type}`;
          const open = grouped.length > 0 && (search !== '' || !closed.has(id));
          const label = bfoBucketName(bucket);
          return (
            <li key={id} data-ontology-tree-row>
              <div className="graph-explorer-tree-row">
                <button
                  type="button"
                  className="graph-explorer-bucket"
                  data-ontology-tree-item={id}
                  data-ontology-tree-toggle
                  aria-expanded={open}
                  disabled={!grouped.length}
                  title={bucket.uri ? `${bucket.type}\n${bucket.uri}` : bucket.description}
                  onClick={() => toggleClosed(id)}
                >
                  <ChevronRight size={12} aria-hidden="true" style={{ transform: open ? 'rotate(90deg)' : undefined, visibility: grouped.length ? undefined : 'hidden' }} />
                  <i className="graph-explorer-bucket-dot" style={{ backgroundColor: bucket.color, borderColor: bucket.border }} aria-hidden="true" />
                  <span>{label}</span>
                  <small>{grouped.length}</small>
                </button>
              </div>
              {open && <ul>{bucketTree.map((node) => renderNode(node, id))}</ul>}
            </li>
          );
        })}
      </ul>
    );
  }
  return (
    <>
    <button
      type="button"
      className="shell-sidebar-home"
      aria-current={isExplorer && scope.dashboard && !scope.graphs.length ? 'page' : undefined}
      onClick={() => navigate({ graph: null, view: null, class: null, classFilter: null, page: null })}
    >
      <LayoutGrid size={14} aria-hidden="true" />
      <span>All graphs</span>
    </button>
    <div className="graph-explorer-sidebar">
      <div className="graph-explorer-sidebar-tools">
      <div className="search-picker-stack">
        <SearchPicker
          {...graphPickerProps}
          items={workspaceGraphs.map((g) => ({
            value: g.uri,
            label: g.label,
            title: g.uri,
            // Where the graph comes from, by its IRI (its role is the gallery's).
            detail: graphModule(g.uri, g.owner_workspace_name) ?? undefined,
          }))}
          value={scope.graphs}
          noun="graphs"
          allLabel="All Graphs"
          label={graphLabel}
          onClear={() => navigate({ graph: null, class: null, page: null })}
          onToggle={(uri) =>
            navigate((current) => {
              const graph = toggleValue(explorerScope(current).graphs, uri);
              // One graph opens its page; several (or none) list them, narrowed.
              return { graph, class: null, page: null, ...(graph.length === 1 ? {} : { view: null }) };
            })
          }
        />
        <SearchPicker
          {...classPickerProps}
          items={classes
            .filter((c) => c.count > 0)
            .map((c) => ({
              value: c.uri,
              label: c.label,
              title: c.uri,
              detail: `${c.count.toLocaleString()} instances`,
            }))}
          value={scope.classes}
          noun="classes"
          allLabel="All Classes"
          label={classLabel}
          onClear={() =>
            navigate({ classFilter: null, class: null, view: 'instances', page: null })
          }
          onToggle={(uri) =>
            navigate((current) => ({
              classFilter: toggleValue(explorerScope(current).classes, uri),
              class: null,
              view: 'instances',
              page: null,
            }))
          }
        />
      </div>
      <label className="relative block">
        <Search size={13} className="absolute left-2 top-2.5 text-muted-foreground" />
        <input
          aria-label="Search instances and classes"
          placeholder="Search instances and classes…"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Escape') setSearch('');
            if (event.key === 'ArrowDown') {
              event.preventDefault();
              document.querySelector<HTMLButtonElement>('.graph-explorer-search-results button[data-ontology-tree-select], .graph-explorer-class-list button[data-ontology-tree-select]')?.focus();
            }
          }}
          className={`w-full rounded-md border bg-background py-2 pl-7 text-xs ${searching ? 'pr-7' : 'pr-2'}`}
        />
        {searching && <button type="button" aria-label="Clear search" onClick={() => setSearch('')} className="absolute right-2 top-2.5 text-muted-foreground"><X size={12} /></button>}
      </label>
      {searching || scope.graphs.length || scope.classes.length ? (
        <div className="flex justify-start">
          <button
            type="button"
            className="text-xs text-workspace-accent hover:underline"
            onClick={() => {
              setSearch('');
              navigate({ graph: null, classFilter: null, class: null, find: null, page: null });
            }}
          >
            Clear all filters
          </button>
        </div>
      ) : null}
      </div>
      {searching ? (
        <section {...treeKeyboard} className="graph-explorer-class-list graph-explorer-search-results" aria-label="Search results" aria-busy={hits.loading}>
          {search.trim().length < 2 ? <p className="graph-explorer-message">Type at least two characters.</p> : hits.loading ? <p className="graph-explorer-message" role="status">Searching…</p> : hits.error ? <p className="graph-explorer-message" role="alert">{hits.error} <button onClick={hits.retry}>Retry</button></p> : (
            <>
              {searchGroups.length ? (
                <ul>
                  {searchGroups.map((group) => {
                    const expanded = openClasses.has(group.class_uri);
                    const hasChildren = group.instances.length > 0 || group.instance_count > 0;
                    return (
                      <li key={group.class_uri} data-ontology-tree-row>
                        <div className="graph-explorer-tree-row">
                          {hasChildren ? (
                            <button
                              type="button"
                              className="graph-explorer-disclosure"
                              data-ontology-tree-toggle
                              aria-label={`${expanded ? 'Collapse' : 'Expand'} ${group.class_label}`}
                              aria-expanded={expanded}
                              onClick={() => toggleClass(group.class_uri)}
                            >
                              <ChevronRight
                                size={12}
                                style={{ transform: expanded ? 'rotate(90deg)' : undefined }}
                              />
                            </button>
                          ) : (
                            <span className="graph-explorer-disclosure" />
                          )}
                          <button
                            type="button"
                            data-ontology-tree-item={group.class_uri}
                            data-ontology-tree-select
                            aria-current={isExplorer && scope.activeClass === group.class_uri ? 'page' : undefined}
                            title={group.class_uri}
                            onClick={() =>
                              navigate({
                                class: group.class_uri,
                                selected: null,
                                view: 'instances',
                                page: null,
                                find: search,
                              })
                            }
                          >
                            <OntologyTopicIcon
                              subject={{ id: group.class_uri, name: group.class_label, type: 'entity' }}
                            />
                            <span>{group.class_label}</span>
                            <small>{group.instance_count || group.instances.length || '—'}</small>
                          </button>
                        </div>
                        {expanded &&
                          (group.instances.length ? (
                            <ul>
                              {group.instances.map((hit) => (
                                <li key={hit.uri} data-ontology-tree-row>
                                  <div className="graph-explorer-tree-row">
                                    <button
                                      type="button"
                                      data-ontology-tree-item={`${hit.graph_uri}:${hit.uri}`}
                                      data-ontology-tree-select
                                      aria-current={
                                        selectedUri === hit.uri &&
                                        (!scope.graphs.length || scope.graphs.includes(hit.graph_uri))
                                          ? 'page'
                                          : undefined
                                      }
                                      title={hit.uri}
                                      onClick={() => openInstance(hit)}
                                    >
                                      <OntologyTopicIcon
                                        subject={{
                                          id: hit.class_uri,
                                          name: hit.class_label,
                                          type: 'entity',
                                        }}
                                      />
                                      <span>{hit.label}</span>
                                      {showSearchGraphHint || (hit.graph_uris?.length ?? 0) > 1 ? (
                                        <small className="graph-explorer-graph-hint" title={instanceGraphsHint(hit.graph_uris ?? [hit.graph_uri], graphLabels).title} data-instance-graphs={(hit.graph_uris ?? [hit.graph_uri]).length}>
                                          {instanceGraphsHint(hit.graph_uris ?? [hit.graph_uri], graphLabels).text}
                                        </small>
                                      ) : null}
                                    </button>
                                  </div>
                                </li>
                              ))}
                            </ul>
                          ) : (
                            <ExplorerClassInstances
                              workspaceId={workspaceId}
                              graphs={scope.graphs}
                              classUri={group.class_uri}
                              classLabel={group.class_label}
                              selectedUri={selectedUri}
                              graphLabels={graphLabels}
                              workspaceGraphCount={workspaceGraphCount}
                              onOpen={openInstance}
                            />
                          ))}
                      </li>
                    );
                  })}
                </ul>
              ) : (
                <p className="graph-explorer-message">
                  No matching instances or classes in the selected graphs.
                </p>
              )}
            </>
          )}
        </section>
      ) : <>
      <div className="graph-explorer-tabs" aria-label="Class list layout">
        {[
          ['az', 'A-Z'],
          ['hierarchy', 'Hierarchy'],
          ['bfo', 'BFO 7B'],
        ].map(([value, label]) => (
          <button
            type="button"
            key={value}
            aria-pressed={value === 'hierarchy' ? scope.hierarchy : value === 'bfo' ? scope.bfo : !scope.hierarchy && !scope.bfo}
            onClick={() => navigate({ list: value })}
          >
            {label}
          </button>
        ))}
      </div>
      <p className="graph-explorer-list-count">
        {request.loading
          ? 'Loading classes…'
          : `${individualsCount(
              allKpis?.named_individuals,
              scope.classes.length
                ? classes.filter((c) => scope.classes.includes(c.uri)).reduce((total, c) => total + c.count, 0)
                : scope.graphs.length
                  ? scopedKpis?.named_individuals
                  : undefined,
            )}${
              request.data?.pending?.length
                ? ` · counting ${request.data.pending.length} more graph${request.data.pending.length > 1 ? 's' : ''}…`
                : ''
            }`}
      </p>
      {request.error ? (
        <p className="graph-explorer-message" role="alert">
          {request.error} <button onClick={request.retry}>Retry</button>
        </p>
      ) : (
        <section {...treeKeyboard} className="graph-explorer-class-list" aria-label="Classes and instances">
          {scope.bfo ? (
            renderBuckets()
          ) : scope.hierarchy ? (
            <ul>{tree.map((node) => renderNode(node, ''))}</ul>
          ) : !listing.unindexed ? (
            <>
              <ul aria-label="Instances A-Z">
                {listingRows.map((hit) => (
                  <li key={hit.uri} data-ontology-tree-row>
                    <div className="graph-explorer-tree-row graph-explorer-flat-row">
                      <button
                        type="button"
                        data-ontology-tree-item={`${hit.graph_uri}:${hit.uri}`}
                        data-ontology-tree-select
                        aria-current={selectedUri === hit.uri ? 'page' : undefined}
                        title={`${hit.label}\n${hit.class_label} · ${instanceGraphsHint(hit.graph_uris, graphLabels).title.replace(/\n/g, ', ')}`}
                        onClick={() => openInstance(hit)}
                      >
                        <OntologyTopicIcon subject={{ id: hit.class_uri, name: hit.class_label, type: 'entity' }} />
                        <span>{hit.label}</span>
                        {hit.graph_uris.length > 1 ? (
                          <small className="graph-explorer-graph-hint" data-instance-graphs={hit.graph_uris.length}>
                            {instanceGraphsHint(hit.graph_uris, graphLabels).text}
                          </small>
                        ) : null}
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
              {listing.error ? (
                <p className="graph-explorer-message" role="alert">{listing.error}</p>
              ) : listing.loading ? (
                <p className="graph-explorer-message" role="status">Loading instances…</p>
              ) : listing.more ? (
                <button type="button" className="graph-explorer-more" onClick={listing.loadMore}>
                  Show more instances
                </button>
              ) : !listing.items.length ? (
                <p className="graph-explorer-message">No instances in the selected graphs.</p>
              ) : null}
            </>
          ) : (
            <ul>
              {alphabetical.map((c) => {
                const expanded = openClasses.has(c.uri);
                return (
                  <li key={c.uri} data-ontology-tree-row>
                    <div className="graph-explorer-tree-row">
                      {c.count > 0 ? (
                        <button
                          type="button"
                          className="graph-explorer-disclosure"
                          data-ontology-tree-toggle
                          aria-label={`${expanded ? 'Collapse' : 'Expand'} ${c.label}`}
                          aria-expanded={expanded}
                          onClick={() => toggleClass(c.uri)}
                        >
                          <ChevronRight
                            size={12}
                            style={{ transform: expanded ? 'rotate(90deg)' : undefined }}
                          />
                        </button>
                      ) : (
                        <span className="graph-explorer-disclosure" />
                      )}
                      <button
                        type="button"
                        data-ontology-tree-item={c.uri}
                        data-ontology-tree-select
                        aria-current={isExplorer && scope.activeClass === c.uri ? 'page' : undefined}
                        onClick={() => select(c.uri)}
                        title={c.uri}
                      >
                        <OntologyTopicIcon subject={{ id: c.uri, name: c.label, type: 'entity' }} />
                        <span>{c.label}</span>
                        <small>{c.count.toLocaleString()}</small>
                      </button>
                    </div>
                    {instances(c.uri, c.label)}
                  </li>
                );
              })}
            </ul>
          )}
          {!request.loading &&
            !scope.bfo &&
            (scope.hierarchy || listing.unindexed) &&
            (scope.hierarchy ? tree.length === 0 : alphabetical.length === 0) && (
              <p className="graph-explorer-message">
                <Box size={14} />
                No matching classes.
              </p>
            )}
        </section>
      )}
      </>}
    </div>
    </>
  );
}
