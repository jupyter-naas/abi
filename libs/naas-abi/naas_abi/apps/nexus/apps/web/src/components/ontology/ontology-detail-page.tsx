'use client';

/**
 * One ontology opened from the Ontology page (`dashboardFile`): back, its heading (icon,
 * name, description; Save on Details), then tabs (Overview · Network · Terms · Details).
 * A term is a separate page.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useFormatter, useTranslations } from 'next-intl';
import { msg, useText } from '@/i18n/message';
import { ArrowLeft, ArrowRight, X } from 'lucide-react';
import { KpiCard } from '@/components/ui/kpi-card';
import { Tabs, type TabItem } from '@/components/ui/tabs';
import {
  dashboardRoute,
  isPseudoKind,
  type DashboardTile,
  type OntologyDeclaration,
} from '@/lib/ontology-dashboard';
import { dictionaryFilters, termRoute } from '@/lib/ontology-navigation';
import { termKey } from '@/lib/ontology-context';
import type { DictionaryTerm } from '@/lib/ontology-dictionary-tree';
import {
  ontologyDetailTab,
  ontologyKindTermsRoute,
  ontologyKpis,
  ontologyTabRoute,
  termPageRoute,
  termRecords,
  termsKind,
  type OntologyFileMeta,
  type OntologyRecord,
  type OntologyTab,
} from '@/lib/ontology-page';
import { isCreatedOntology } from '@/lib/ontology-create';
import { rememberVersion } from '@/lib/ontology-edit';
import { refreshOntologies } from '@/stores/ontology';
import { useAuthStore } from '@/stores/auth';
import { useOntologyVersions } from '@/stores/ontology-versions';
import { dismissToast, toast } from '@/components/ui/toast';
import { useWebSocket } from '@/contexts/websocket-context';
import {
  listVersions,
  ONTOLOGY_VERSION_EVENT,
  openedVersion,
  type OntologyVersion,
  type OntologyVersionEvent,
} from '@/lib/ontology-history';
import { CreatedOntologyActions } from './created-ontology-actions';
import { OntologyDetails } from './ontology-details';
import { OntologySaveButton, useOntologyEditor } from './ontology-editor';
import { OntologyHierarchyQuality } from './ontology-hierarchy-quality';
import { OntologyHistory } from './ontology-history';
import { OntologyIconPicker } from './ontology-icon-picker';
import { OntologyMetadataCoverage } from './ontology-metadata-coverage';
import { OntologyTermsDatabase } from './ontology-terms-database';
import '@/components/access/policies/policies.css';
import './ontology-dashboard.css';
import './ontology-page.css';

const TAB_IDS: readonly OntologyTab[] = ['overview', 'types', 'terms', 'details'];
// A workspace ontology keeps its versions (#2200): one more tab.
const VERSIONED_TAB_IDS: readonly OntologyTab[] = [...TAB_IDS, 'history'];

function OntologyDetailChrome({
  tab,
  query,
  navigate,
  back,
  heading,
  showTabs = true,
  versioned = false,
}: {
  tab: OntologyTab;
  query: string;
  navigate: (next: URLSearchParams) => void;
  back: () => void;
  /** The ontology's heading, above the tabs on every tab. */
  heading?: ReactNode;
  showTabs?: boolean;
  /** The ontology has a History tab. */
  versioned?: boolean;
}) {
  const t = useTranslations('ontology.detail');
  const tabs: TabItem<OntologyTab>[] = (versioned ? VERSIONED_TAB_IDS : TAB_IDS).map((id) => ({ id, label: t(`tabs.${id}`) }));
  return (
    <div className="ontology-detail-chrome">
      <div className="ontology-detail-toolbar">
        <button type="button" className="access-policy-back shrink-0" data-action="back" onClick={back}>
          <ArrowLeft size={14} aria-hidden /> {t('allOntologies')}
        </button>
        <button type="button" className="ontology-page-close shrink-0" aria-label={t('close')} onClick={back}>
          <X size={18} aria-hidden />
        </button>
      </div>
      {heading}
      {showTabs && (
        <Tabs
          label={t('tabsLabel')}
          items={tabs}
          value={tab}
          onChange={(next) => navigate(ontologyTabRoute(query, next))}
          className="ontology-detail-tabs w-full min-w-0"
        />
      )}
    </div>
  );
}

export function OntologyDetailPage({
  workspaceId,
  tile,
  record,
  meta,
  terms,
  ontologies,
  onReload,
}: {
  workspaceId: string | null;
  tile: DashboardTile | undefined;
  record: OntologyRecord | undefined;
  meta: OntologyFileMeta | undefined;
  terms: DictionaryTerm[];
  ontologies: OntologyDeclaration[];
  onReload: () => void;
}) {
  const t = useTranslations('ontology.detail');
  const tc = useTranslations('common');
  const text = useText();
  const format = useFormatter();
  const number = (value: number) => format.number(value);
  const router = useRouter();
  const query = useSearchParams()?.toString() || '';
  const params = new URLSearchParams(query);
  const versioned = isCreatedOntology(meta);
  const asked = ontologyDetailTab(query);
  const tab: OntologyTab = asked === 'history' && !versioned ? 'overview' : asked;
  const navigate = (next: URLSearchParams) => router.push(`?${next}`, { scroll: false });
  const back = () => navigate(dashboardRoute(query));
  // Fetch the graph's code once the tab in view has painted, so Network opens without waiting for it.
  useEffect(() => {
    const preload = () => { void import('./ontology-file-network-flow'); };
    if (typeof window.requestIdleCallback === 'function') {
      const id = window.requestIdleCallback(preload, { timeout: 4000 });
      return () => window.cancelIdleCallback(id);
    }
    const id = window.setTimeout(preload, 1500);
    return () => window.clearTimeout(id);
  }, []);
  const kpis = useMemo(() => (tile ? ontologyKpis(tile, terms, ontologies) : null), [tile, terms, ontologies]);
  // An ontology made or imported in this workspace is edited on its Details tab (#2199).
  const editor = useOntologyEditor(tile && meta?.editable ? tile.path : null, {
    label: tile?.name || '',
    description: tile?.description,
  });
  // The latest version: who changed the ontology last. Opening it remembers the version the
  // next save names; later ones (told by the server, or a restore here) only update the page.
  const [latest, setLatest] = useState<OntologyVersion | null>(null);
  const [historyKey, setHistoryKey] = useState(0);
  const [told, setTold] = useState<number | null>(null);
  const versionedPath = versioned && tile ? tile.path : null;
  const { socket } = useWebSocket();
  const me = useAuthStore((state) => state.user?.id ?? null);
  const reload = useRef(onReload);
  reload.current = onReload;
  useEffect(() => {
    const versions = useOntologyVersions.getState();
    versions.opened(versionedPath);
    return () => versions.opened(null);
  }, [versionedPath]);
  useEffect(() => {
    setLatest(null);
    setTold(null);
    if (!versionedPath) return;
    const controller = new AbortController();
    openedVersion(versionedPath, controller.signal)
      .then((version) => { if (!controller.signal.aborted) setLatest(version); })
      .catch(() => { /* The Details tab shows no last change; the History tab says why. */ });
    return () => controller.abort();
  }, [versionedPath]);
  useEffect(() => {
    if (!socket || !versionedPath) return;
    // Someone else's save: the page offers to read it again (one toast, the latest version).
    let shown: number | null = null;
    const heard = (event: OntologyVersionEvent) => {
      const version = event?.version;
      if (event?.ontology !== versionedPath || typeof version !== 'number') return;
      setTold(version);
      if (me && event.author_id === me) return;
      if (shown !== null) dismissToast(shown);
      const label = event.label || versionedPath;
      shown = toast({
        tone: 'info',
        title: event.author_name
          ? msg('ontology.detail.changedBy', { label, author: event.author_name })
          : msg('ontology.detail.changed', { label }),
        duration: 0,
        action: {
          label: msg('ontology.detail.reloadChanged'),
          onClick: () => { shown = null; rememberVersion(versionedPath, version); reload.current(); },
        },
      });
    };
    socket.on(ONTOLOGY_VERSION_EVENT, heard);
    return () => {
      socket.off(ONTOLOGY_VERSION_EVENT, heard);
      if (shown !== null) dismissToast(shown);
    };
  }, [socket, versionedPath, me]);
  useEffect(() => {
    if (!versionedPath || (told === null && historyKey === 0)) return;
    const controller = new AbortController();
    listVersions(versionedPath, { limit: 1 }, controller.signal)
      .then((page) => { if (!controller.signal.aborted) setLatest(page.items[0] ?? null); })
      .catch(() => { /* The last change shown stays the one read before. */ });
    return () => controller.abort();
  }, [versionedPath, told, historyKey]);
  const kinds = dictionaryFilters(query);
  const dashboardType = params.get('dashboardType');
  const typed = termsKind(query);
  const records = useMemo(
    () => (tile && kpis ? termRecords(typed, tile.terms, kpis.restrictions) : []),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- keyed by the kind, not the object
    [tile, kpis, typed.kind, typed.kinds.join(',')],
  );

  const openTerm = useCallback((term: DictionaryTerm, network = false) => {
    const next = network ? termRoute(query, term) : termPageRoute(query, term);
    if (network) {
      next.delete('dashboardFile');
      next.delete('from');
      next.set('view', 'network');
    }
    navigate(next);
  }, [navigate, query]);

  const [selection, setSelection] = useState<{ path: string; root: string; node: string } | null>(null);
  const [dismissed, setDismissed] = useState<string | null>(null);
  const openKey = params.get('term') && params.get('termType') ? `${params.get('termType')}:${params.get('term')}` : null;
  const current = selection?.path === tile?.path ? selection
    : openKey && openKey !== dismissed && tile && terms.some((term) => termKey(term) === openKey)
      ? { path: tile.path, root: openKey, node: openKey }
      : null;
  const selectNode = (id: string | null) => {
    if (!id) { setSelection(null); setDismissed(openKey); return; }
    setSelection(terms.some((term) => termKey(term) === id) ? { path: tile?.path || '', root: id, node: id } : null);
  };

  if (!tile || !kpis) {
    return (
      <div className="ontology-page ontology-page--detail">
        <OntologyDetailChrome tab={tab} query={query} navigate={navigate} back={back} showTabs={false} />
        <main className="ontology-page-body ontology-page-body--detail">
          <p className="text-sm text-muted-foreground">{t('notInSelection')}</p>
        </main>
      </div>
    );
  }

  const kpisPanel = (
    <section className="ontology-page-kpis" aria-label={t('kpis')}>
      <div className="ontology-overview-kpis">
        {kpis.figures.map((figure) => {
          const pressed = isPseudoKind(figure.type)
            ? dashboardType === figure.type
            : !(dashboardType && isPseudoKind(dashboardType)) && (kinds as string[]).includes(figure.type);
          const label = text(figure.label);
          return (
            <div key={figure.type} className="ontology-kind-kpi" aria-pressed={pressed}>
              <button
                type="button"
                className="ontology-kind-kpi-body"
                onClick={() => navigate(ontologyKindTermsRoute(query, figure.type))}
                title={
                  figure.type === 'restriction'
                    ? t('restrictionsTitle')
                    : t('figureTitle', { kind: label })
                }
              >
                <KpiCard className="ontology-kpi-card h-full" label={label} value={number(figure.count)} />
              </button>
              <button type="button" className="ontology-open-view" aria-label={t('openNetwork', { kind: label })} onClick={() => navigate(ontologyTabRoute(query, 'types'))}>
                <ArrowRight size={12} aria-hidden />
              </button>
            </div>
          );
        })}
      </div>
      <OntologyMetadataCoverage figures={kpis.figures} />
    </section>
  );

  let panel;
  const ontologyTitle = (
    <div className="ontology-page-heading">
      <div className="ontology-page-heading-top">
        <OntologyIconPicker subject={tile} className="ontology-page-title-icon" />
        <h2 dir="auto" className="min-w-0 flex-1 truncate text-lg font-semibold text-foreground own-direction">{tile.name}</h2>
        {isCreatedOntology(meta) ? <CreatedOntologyActions path={tile.path} name={tile.name} /> : null}
        {tab === 'details' && editor ? <OntologySaveButton editor={editor} /> : null}
      </div>
      <p dir="auto" className="ontology-page-heading-description own-direction">{tile.description || tile.moduleName}</p>
    </div>
  );

  if (tab === 'overview') {
    panel = (
      <div className="ontology-page-panel">
        {kpisPanel}
        <OntologyHierarchyQuality terms={tile.terms} allTerms={terms} path={tile.path} onOpen={openTerm} onOpenNetwork={() => navigate(ontologyTabRoute(query, 'types'))} />
      </div>
    );
  } else if (tab === 'types') {
    panel = tile.failed ? (
      <p className="ontology-dashboard-empty">
        {t('unreadable')} <button type="button" onClick={onReload}>{tc('tryAgain')}</button>
      </p>
    ) : (
      <OntologyTermsDatabase
        network
        key="network"
        workspaceId={workspaceId}
        kind="all"
        records={records}
        graph={workspaceId ? {
          path: tile.path,
          fileTerms: tile.terms,
          restrictions: kpis.restrictions,
          terms,
          selectedNodeId: current?.node ?? null,
          onSelect: selectNode,
          onOpenTerm: (term) => openTerm(term),
          onExploreTerm: (term) => openTerm(term, true),
        } : undefined}
        emptyLabel={t('noClassesToDraw')}
        onOpen={(item) => openTerm(item.term)}
      />
    );
  } else if (tab === 'terms') {
    panel = tile.failed ? (
      <p className="ontology-dashboard-empty">
        {t('unreadable')} <button type="button" onClick={onReload}>{tc('tryAgain')}</button>
      </p>
    ) : (
      <OntologyTermsDatabase
        catalog
        key={`terms:${typed.kind}`}
        workspaceId={workspaceId}
        kind={typed.kind}
        records={records}
        emptyLabel={
          typed.kind === 'restriction'
            ? t('noRestrictions')
            : tile.terms.length
              ? t('noTypesOfKind')
              : t('noTypes')
        }
        onOpen={(item) => openTerm(item.term)}
      />
    );
  } else if (tab === 'history') {
    panel = (
      <OntologyHistory
        path={tile.path}
        name={tile.name}
        editable={Boolean(meta?.editable)}
        latest={told}
        onRestored={() => {
          setHistoryKey((value) => value + 1);
          refreshOntologies();
        }}
      />
    );
  } else {
    panel = <OntologyDetails tile={tile} record={record} meta={meta} ontologies={ontologies} editor={editor} latest={latest} onDeleted={back} />;
  }

  return (
    <div className="ontology-page ontology-page--detail">
      <OntologyDetailChrome tab={tab} query={query} navigate={navigate} back={back} heading={ontologyTitle} versioned={versioned} />
      <main className="ontology-page-body ontology-page-body--detail" aria-label={t('section', { name: tile.name })}>
        {panel}
      </main>
    </div>
  );
}