'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import { ChevronRight, Search } from 'lucide-react';
import { useOntologyDictionaryStore } from '@/stores/ontology-dictionary';
import { useOntologyStore } from '@/stores/ontology';
import { useWorkspaceStore } from '@/stores/workspace';
import { cn } from '@/lib/utils';
import { groupClassesByBfoBucket, referencedClasses } from '@/lib/ontology-bfo-groups';
import { bfoBucketTag } from '@/lib/bfo-buckets';
import { buildDictionaryTree, dictionaryKindLabel, groupDictionaryTermsByKind, type DictionaryNode, type DictionaryTerm } from '@/lib/ontology-dictionary-tree';
import { clearDictionarySidebarFilters, dictionaryFilters, dictionaryFiltersRoute, termRoute } from '@/lib/ontology-navigation';
import { termPageRoute } from '@/lib/ontology-page';
import { dictionaryFiles, type DictionaryFile } from '@/lib/ontology-file-filter';
import { dashboardFilesRoute } from '@/lib/ontology-dashboard';
import { selectedSystems, systemOntologyPaths } from '@/lib/ontology-system-filter';
import { getWorkspacePath } from './utils';
import { OntologyTopicIcon } from '@/components/ontology/ontology-topic-icon';
import { OntologySystemTree } from '@/components/ontology/ontology-system-tree';
import { OntologySystemPicker } from './ontology-system-picker';
import { OntologyFilePicker } from './ontology-file-picker';
import { SearchPicker } from './search-picker';
import { useOntologyTreeKeyboard } from '@/hooks/use-ontology-tree-keyboard';

/** The term types the dictionary filters on; their names are `dictionary.types.<type>`. */
const TYPE_VALUES = ['entity', 'relationship', 'attribute', 'annotation', 'individual'] as const satisfies readonly DictionaryTerm['type'][];
type FilterType = (typeof TYPE_VALUES)[number];
const isFilterType = (value: string): value is FilterType => (TYPE_VALUES as readonly string[]).includes(value);

export function OntologyDictionary({files, filesLoading, filesError}: {
  files: DictionaryFile[]; filesLoading: boolean; filesError: string | null;
}) {
  const t = useTranslations('shell.sidebar.ontology.dictionary');
  const text = useText();
  const tc = useTranslations('common');
  const keyboard = useOntologyTreeKeyboard();
  const router = useRouter();
  const typeOptions = TYPE_VALUES.map(value => ({ value, label: t(`types.${value}`) }));
  const searchParams = useSearchParams();
  const workspaceId = useWorkspaceStore(state => state.currentWorkspaceId);
  const refresh = useOntologyStore(state => state.graphRefreshTrigger);
  const dictionary = useOntologyDictionaryStore();
  const { load, loading, error, errors } = dictionary;
  const terms = useMemo(() => dictionary.workspaceId === workspaceId ? dictionary.terms : [], [dictionary.workspaceId, dictionary.terms, workspaceId]);
  const iconSubjects = useMemo(() => new Map(terms.map(term => [`${term.type}:${term.id}`, term])), [terms]);
  const [query, setQuery] = useState('');
  const routeQuery = searchParams?.toString() || '';
  const systemMode = searchParams?.get('view') === 'system';
  const systemScope = [systemMode, searchParams?.get('system'), searchParams?.get('subsystem'), searchParams?.get('process')].join(':');
  useEffect(() => { setQuery(''); }, [systemScope]);
  const latestQuery = useRef(routeQuery);
  useEffect(() => { latestQuery.current = routeQuery; }, [routeQuery]);
  const selectedFiles = useMemo(() => dictionaryFiles(routeQuery), [routeQuery]);
  const systemPaths = useMemo(() => systemOntologyPaths(terms, routeQuery), [terms, routeQuery]);
  const fileTerms = useMemo(() => terms.filter(term => (!selectedFiles.length && systemPaths === null) || term.sources?.some(source => (systemPaths === null || systemPaths.has(source.path)) && (!selectedFiles.length || selectedFiles.includes(source.path)))), [terms, selectedFiles, systemPaths]);
  function updateFiles(path?: string) {
    const selected = dictionaryFiles(latestQuery.current);
    const nextPaths = !path ? [] : selected.includes(path) ? selected.filter(value => value !== path) : [...selected, path];
    const next = dashboardFilesRoute(latestQuery.current, nextPaths);
    latestQuery.current = next.toString();
    router.replace(`?${next}`, {scroll: false});
  }
  const [preferredLayout, setLayout] = useState<'alphabetical' | 'hierarchy' | 'bfo' | 'buckets'>(systemMode ? 'buckets' : 'alphabetical');
  const kinds = useMemo(() => dictionaryFilters(routeQuery), [routeQuery]);
  // BFO grouping applies to classes only, so it is offered while classes are in scope.
  const classesInScope = !kinds.length || kinds.includes('entity');
  const layout = (!systemMode && preferredLayout === 'buckets') || (!classesInScope && preferredLayout === 'bfo') ? 'alphabetical' : preferredLayout;
  const bucketsView = layout === 'buckets';
  const typeLabel = !kinds.length ? t('allTypes') : kinds.length === 1 && isFilterType(kinds[0]) ? t(`types.${kinds[0]}`) : t('typesSelected', { count: kinds.length });
  function updateTypes(type?: DictionaryTerm['type']) {
    const current = dictionaryFilters(latestQuery.current);
    const selected = !type ? [] : current.includes(type) ? current.filter(value => value !== type) : [...current, type];
    const next = dictionaryFiltersRoute(latestQuery.current, selected);
    latestQuery.current = next.toString();
    if (bucketsView) setLayout('alphabetical');
    router.push(`?${next}`, {scroll: false});
  }
  const systemFilters = useMemo(() => selectedSystems(routeQuery), [routeQuery]);
  const hasSidebarFilters = systemFilters.length > 0 || selectedFiles.length > 0 || kinds.length > 0 || Boolean(query.trim());
  function clearAllFilters() {
    const next = clearDictionarySidebarFilters(latestQuery.current);
    latestQuery.current = next.toString();
    setQuery('');
    if (bucketsView) setLayout('alphabetical');
    router.replace(`?${next}`, { scroll: false });
  }
  const [closed, setClosed] = useState<Set<string>>(new Set());
  useEffect(() => { setClosed(new Set()); }, [query]);
  function toggleNode(id: string) {
    setClosed(previous => { const next = new Set(previous); if (next.has(id)) next.delete(id); else next.add(id); return next; });
  }

  useEffect(() => {
    if (workspaceId) void load(workspaceId, refresh);
    setClosed(new Set());
  }, [workspaceId, refresh, load]);

  // Selected files also list the classes their restrictions point at, flagged referenced.
  const scopedTerms = useMemo(() => [...fileTerms, ...(selectedFiles.length && classesInScope ? referencedClasses(fileTerms, terms, selectedFiles) : [])]
    .filter(term => !kinds.length || kinds.includes(term.type)), [fileTerms, kinds, selectedFiles, classesInScope, terms]);
  const matches = useMemo(() => scopedTerms.filter(term => `${term.name} ${term.description || ''}`.toLowerCase().includes(query.trim().toLowerCase())), [scopedTerms, query]);
  const bfoGroups = useMemo(() => layout === 'bfo' ? groupClassesByBfoBucket(matches, terms) : [], [layout, matches, terms]);
  const azTerms = useMemo(
    () => (layout === 'alphabetical'
      ? [...matches].sort((a, b) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id))
      : []),
    [layout, matches],
  );
  const hierarchyKindGroups = useMemo(
    () => (layout === 'hierarchy'
      ? groupDictionaryTermsByKind(matches).map((group) => ({
        ...group,
        tree: buildDictionaryTree(group.terms),
      }))
      : []),
    [layout, matches],
  );
  function selectTerm(term: DictionaryTerm) {
    const current = searchParams?.toString() || '';
    const openOntology = new URLSearchParams(current).has('dashboardFile');
    const params = openOntology ? termPageRoute(current, term) : termRoute(current, term);
    params.set('browser', 'dictionary');
    if (!openOntology && ['network', 'system'].includes(searchParams?.get('view') || '')) params.set('view', 'network');
    router.push(getWorkspacePath(workspaceId, `/ontology?${params}`), { scroll: false });
  }

  function renderTerm(term: DictionaryTerm, itemKey = `${term.type}:${term.id}`, flat = false) {
    const selected = searchParams?.get('term') === term.id && searchParams?.get('termType') === term.type;
    return <button type="button" data-ontology-tree-item={itemKey} data-ontology-tree-select onClick={() => selectTerm(term)} aria-current={selected ? 'page' : undefined}
      title={`${term.name}\n${term.id}`}
      className={cn('ontology-dictionary-tree-term text-start rounded-md min-h-7 py-1 text-xs leading-[18px]', flat ? 'ontology-dictionary-az-term px-0' : 'px-2', selected && 'bg-workspace-accent-10 text-workspace-accent')}>
      <OntologyTopicIcon subject={term} className="ontology-sidebar-topic-icon" />
      <span dir="auto" className="ontology-dictionary-term-name min-w-0 flex-1 truncate own-direction">{term.name}</span>
      {term.referenced && <span className="ms-1 shrink-0 text-muted-foreground" title={t('referencedTitle')}>{t('referenced')}</span>}
      <span className="sr-only">{text(dictionaryKindLabel(term.type))}</span>
    </button>;
  }

  function renderNode(node: DictionaryNode, depth = 0, path: string[] = [], indent = 0) {
    const itemPath = [...path, node.id];
    const open = !closed.has(node.id);
    return <li key={node.id} data-ontology-tree-row>
      <div className="flex items-center" style={{ paddingInlineStart: indent + Math.min(depth, 6) * 12 }}>
        {node.children.length > 0 ? <button type="button" data-ontology-tree-toggle aria-label={open ? t('collapseNode', { name: node.name }) : t('expandNode', { name: node.name })} aria-expanded={open}
          onClick={() => toggleNode(node.id)}
          className="ontology-dictionary-tree-disclosure"><ChevronRight size={12} className={cn(open && 'rotate-90')} /></button>
          : <span className="ontology-dictionary-tree-spacer" aria-hidden />}
        {node.term && (!node.term.referenced || node.term.sources?.length) ? renderTerm(node.term, JSON.stringify(itemPath)) : <button type="button" data-ontology-tree-item={JSON.stringify(itemPath)} onClick={() => toggleNode(node.id)} className="ontology-dictionary-tree-term min-w-0 flex-1 px-2 py-1 text-xs leading-[18px] text-muted-foreground" title={node.term ? t('referencedNodeTitle', { name: node.name, id: node.term.id }) : t('parentOutside')}><OntologyTopicIcon subject={iconSubjects.get(node.id) || { name: node.name }} className="ontology-sidebar-topic-icon" /><span dir="auto" className="min-w-0 truncate own-direction">{node.name}</span><span className="ms-1 shrink-0 text-xs">{node.term ? t('referenced') : t('parent')}</span></button>}
      </div>
      {open && node.children.length > 0 && <ul>{node.children.map(child => renderNode(child, depth + 1, itemPath, indent))}</ul>}
    </li>;
  }

  /** Hierarchy view: OWL kind sections, subclass tree inside each (not one global A–Z root list). */
  function renderHierarchyKindGroups() {
    if (!hierarchyKindGroups.length) return <p className="text-xs text-muted-foreground">{t('noMatching')}</p>;
    return <ul>{hierarchyKindGroups.map((group) => {
      const id = `hierarchy-kind:${group.kind}`;
      const open = !closed.has(id);
      const hasTree = group.tree.length > 0;
      return <li key={id} data-ontology-tree-row>
        <button type="button" data-ontology-tree-item={id} data-ontology-tree-toggle aria-expanded={open} onClick={() => toggleNode(id)}
          disabled={!hasTree}
          className={cn('ontology-dictionary-kind-toggle', !hasTree && 'opacity-60')}>
          <ChevronRight size={10} className={cn('shrink-0 transition-transform', open && 'rotate-90', !hasTree && 'invisible')} aria-hidden />
          <span dir="auto" className="min-w-0 flex-1 truncate own-direction">{group.label}</span>
          <span className="shrink-0 tabular-nums text-muted-foreground">{group.terms.length}</span>
        </button>
        {open && hasTree && <ul className="ontology-dictionary-tree-children">{group.tree.map((node) => renderNode(node, 0, [id], 0))}</ul>}
      </li>;
    })}</ul>;
  }

  /** A–Z view: one flat list sorted by name (types mixed; use the type filter to narrow). */
  function renderAlphabeticalList() {
    if (!azTerms.length) return <p className="text-xs text-muted-foreground">{t('noMatching')}</p>;
    return <ul className="ontology-dictionary-az-list">{azTerms.map((term) => (
      <li className="flex w-full min-w-0 justify-start" key={`${term.type}:${term.id}`} data-ontology-tree-row>{renderTerm(term, `${term.type}:${term.id}`, true)}</li>
    ))}</ul>;
  }

  function renderBfoGroups() {
    if (!bfoGroups.some(group => group.terms.length)) return <p className="text-xs text-muted-foreground">{t('noClassesToGroup')}</p>;
    return <ul>{bfoGroups.map(({ bucket, terms: grouped, tree: groupTree }) => {
      const id = `bfo:${bucket.type}`;
      const open = !closed.has(id) && grouped.length > 0;
      return <li key={id} data-ontology-tree-row>
        <button type="button" data-ontology-tree-item={id} data-ontology-tree-toggle aria-expanded={open} onClick={() => toggleNode(id)}
          title={bucket.uri ? `${text(bucket.name)}\n${bucket.uri}` : text(bucket.description)}
          disabled={!grouped.length}
          className={cn('ontology-dictionary-kind-toggle', !grouped.length && 'opacity-60')}>
          <ChevronRight size={10} className={cn('shrink-0 transition-transform', open && 'rotate-90', !grouped.length && 'invisible')} aria-hidden />
          <span className="h-2.5 w-2.5 shrink-0 rounded-full border" style={{ backgroundColor: bucket.color, borderColor: bucket.border }} />
          <span className="min-w-0 truncate">{bfoBucketTag(bucket, text)}</span>
          <span className="ms-auto shrink-0 text-muted-foreground">{grouped.length}</span>
        </button>
        {open && <ul>{groupTree.map(node => renderNode(node, 0, [id], 8))}</ul>}
      </li>;
    })}</ul>;
  }

  return <div className="space-y-2 px-2 pb-3">
    <div className="search-picker-stack">
      <OntologySystemPicker />
      <OntologyFilePicker key={workspaceId} files={files} value={selectedFiles} onToggle={updateFiles} onClear={() => updateFiles()} loading={filesLoading} error={filesError} />
      <SearchPicker key={`types:${workspaceId}`} items={typeOptions} value={kinds}
        onToggle={type => updateTypes(type as DictionaryTerm['type'])} onClear={() => updateTypes()}
        loading={false} error={null} label={typeLabel} noun={t('typesNoun')} allLabel={t('allTypes')} />
    </div>
    <label className="relative block"><Search size={13} className="absolute start-2 top-2.5 text-muted-foreground" />
      <input aria-label={bucketsView ? t('searchSystem') : t('searchTerms')} placeholder={bucketsView ? t('searchSystemPlaceholder') : t('searchTermsPlaceholder')} value={query} onChange={event => setQuery(event.target.value)}
        className="w-full rounded-md border bg-background py-2 ps-7 pe-2 text-xs" /></label>
    {hasSidebarFilters && (
      <div className="flex justify-start">
        <button type="button" className="text-xs text-workspace-accent hover:underline" onClick={clearAllFilters}>
          {tc('clearAllFilters')}
        </button>
      </div>
    )}
    <div className="flex flex-wrap gap-1" aria-label={t('viewLabel')}>
      {(['alphabetical', 'hierarchy', ...(classesInScope ? ['bfo' as const] : []), ...(systemMode ? ['buckets' as const] : [])] as const).map(value => <button key={value} type="button" aria-pressed={layout === value} onClick={() => { setLayout(value); if (bucketsView !== (value === 'buckets')) setQuery(''); }}
        className={cn('rounded-md px-2 py-1 text-xs', layout === value ? 'bg-workspace-accent-10 text-workspace-accent' : 'text-muted-foreground hover:bg-muted')}>
        {t(`layouts.${value}`)}</button>)}
    </div>
    {loading ? <p role="status" className="text-xs text-muted-foreground">{t('loadingTerms')}</p>
      : error ? <div role="alert" className="text-xs text-destructive">{error} <button type="button" onClick={() => { if (workspaceId) void load(workspaceId, refresh, true); }} className="underline">{tc('retry')}</button></div>
      : <>{!bucketsView && <p className="text-xs text-muted-foreground" aria-live="polite">{t('matchCount', { matches: matches.length, total: fileTerms.length })}</p>}
        {!bucketsView && matches.length === 0 && <p className="text-xs text-muted-foreground">{selectedFiles.length ? t('noMatchingInFiles') : terms.length ? t('noMatching') : t('noDeclaredTerms')}</p>}
        {errors.length > 0 && <div role="alert" className="space-y-1 text-xs text-destructive"><p>{t('incomplete', { count: errors.length })}</p>{errors.map(source => <p key={source.path}>{source.name}: {source.message}</p>)}<button type="button" className="underline" onClick={() => { if (workspaceId) void load(workspaceId, refresh, true); }}>{tc('retry')}</button></div>}
        {bucketsView ? <OntologySystemTree key={workspaceId} query={query} /> : <nav {...keyboard} aria-label={t('treeLabel')}>{layout === 'alphabetical' ? renderAlphabeticalList()
          : layout === 'bfo' ? renderBfoGroups()
          : renderHierarchyKindGroups()}</nav>}</>}
  </div>;
}
