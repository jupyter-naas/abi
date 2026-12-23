'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useRouter } from 'next/navigation'
import { useTranslations } from 'next-intl'
import { AlertCircle, Check, Code, Copy, Download, FilterX, Loader2, Pencil, Plus, RefreshCw, RotateCcw, Save, Table2, X } from 'lucide-react'
import { ToolbarItems } from '@/components/ui/toolbar'
import { cn } from '@/lib/utils'
import { msg, useText, type Text } from '@/i18n/message'
import {
  createView,
  getView,
  listViews,
  updateView,
  type SavedView,
  type SearchHit,
  searchEntities,
} from '@/lib/graph-query/client'
import { discoveredToColumns } from '@/lib/graph-query/columns'
import { specFromState, stateFromSpec, type ExploreState } from '@/lib/graph-query/explore-state'
import type { Column, ViewQuerySpec } from '@/lib/graph-query/types'
import { BuilderPanel } from './BuilderPanel'
import { downloadCsv, rowsToCsv } from './csv'
import { ResultsTable } from './ResultsTable'
import { SaveViewDialog } from './SaveViewDialog'
import { SearchBar } from './SearchBar'
import { InstanceDrawer } from './InstanceDrawer'
import { useExplore } from './use-explore'
import './composer-feedback.css'

const DEFAULT_COLUMN_COUNT = 6

export interface ExploreWorkbenchProps {
  workspaceId: string
  /** When set (from ?view_id=), that saved view is loaded into the builder. */
  viewIdToLoad?: string | null
}

export function ExploreWorkbench({ workspaceId, viewIdToLoad }: ExploreWorkbenchProps) {
  const t = useTranslations('graph.explore.workbench')
  const tc = useTranslations('common')
  const text = useText()
  const explore = useExplore(workspaceId)
  const { state, dispatch, discovered, result, running, error } = explore

  // ── Saved views ────────────────────────────────────────────────────────────
  // The views LIST lives in the left "Composer" submenu now; here we keep a copy only to
  // resolve the active view's name (toolbar badge) and known folders (Save dialog).
  const [views, setViews] = useState<SavedView[]>([])
  const [activeViewId, setActiveViewId] = useState<string | null>(null)
  // Signature of the state at the moment the active view was last loaded/saved. We diff the
  // live state against it to know whether the view has unsaved edits (drives the "Modified"
  // badge and whether "Update view" is enabled).
  const [savedSignature, setSavedSignature] = useState<string | null>(null)
  // The active saved view's description, captured on load and editable in place via the
  // description bar (so you can refine "what does this view answer?" without re-saving the spec).
  const [activeViewDescription, setActiveViewDescription] = useState('')
  const [editingDesc, setEditingDesc] = useState(false)
  const [descDraft, setDescDraft] = useState('')
  const [savingDesc, setSavingDesc] = useState(false)
  const [saveOpen, setSaveOpen] = useState(false)
  const [saving, setSaving] = useState(false)
  const [updating, setUpdating] = useState(false)
  const [saveError, setSaveError] = useState<Text | null>(null)
  const [showSparql, setShowSparql] = useState(false)
  const [copiedSparql, setCopiedSparql] = useState(false)
  const [exporting, setExporting] = useState(false)

  // ── Inspect drawer (click an individual in the table) ────────────────────────
  const router = useRouter()
  // History stack of inspected individual IRIs; the last is shown. Empty ⇒ drawer closed.
  const [inspectStack, setInspectStack] = useState<string[]>([])
  const openIndividualFull = useCallback(
    async (uri: string) => {
      try {
        // Resolve the containing graph instead of guessing in a cross-graph view.
        const response = await searchEntities({ workspaceId, graphUris: state.graphUris, query: uri })
        const hit = response.results.find(item => item.kind === 'individual' && item.uri === uri)
        if (!hit) {
          setSaveError(msg('graph.explore.workbench.instanceNotFound'))
          return
        }
        const query = new URLSearchParams({ graph: hit.graph_uri, selected: uri, class: hit.class_uri })
        router.push(`/workspace/${workspaceId}/graph/individuals?${query}`)
      } catch (error) {
        setSaveError(error instanceof Error ? error.message : msg('graph.explore.workbench.openFailed'))
      }
    },
    [router, workspaceId, state.graphUris],
  )

  const refreshViews = useCallback(() => {
    if (!workspaceId) return
    listViews({ workspaceId, path: '', recursive: true })
      .then((vs) => setViews(vs.filter((v) => v.kind === 'query')))
      .catch(() => setViews([]))
  }, [workspaceId])

  useEffect(refreshViews, [refreshViews])

  // After a save/update, refresh our own copy AND notify the left "Composer" submenu (a
  // separate React tree) via a window event so its views list stays in sync.
  const afterMutation = useCallback(() => {
    refreshViews()
    if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent('views-changed'))
  }, [refreshViews])

  // Each new root selection gets defaults, including Reset → same class. A root
  // object remains stable while columns are edited, so removing columns stays intentional.
  const anchorKey = `${state.graphUris.join('|')}::${state.classUris.join('|')}`
  const rootSelection = state.spine[0]
  const seededRoot = useRef<typeof rootSelection | null>(null)
  const fallbackRoot = useRef<typeof rootSelection | null>(null)
  const fallbackColumns = useRef<Column[] | null>(null)
  useEffect(() => {
    if (!rootSelection || state.spine.length > 1 || !state.graphUris.length) return
    if (seededRoot.current !== rootSelection) {
      seededRoot.current = rootSelection
      if (!state.columns.length) {
        // A label projection is optional: even an instance without a label remains a row.
        fallbackRoot.current = rootSelection
        const columns: Column[] = [{ id: 'label', label: tc('label'), datatype: 'string',
          source: { kind: 'property', predicate: 'http://www.w3.org/2000/01/rdf-schema#label' } }]
        fallbackColumns.current = columns
        dispatch({ type: 'setColumns', columns })
        return
      }
    }
    if (fallbackRoot.current !== rootSelection || explore.discoveredFor !== anchorKey || !discovered.length) return
    // Do not replace edits made while discovery was loading.
    if (state.columns === fallbackColumns.current) {
      dispatch({ type: 'setColumns', columns: discoveredToColumns(discovered.slice(0, DEFAULT_COLUMN_COUNT)) })
    }
    fallbackRoot.current = null
  }, [rootSelection, state.spine.length, state.graphUris.length, state.columns, discovered, explore.discoveredFor, anchorKey, dispatch, t])

  // Columns the filter popover may facet (list mode, dimension columns only).
  const facetableById = useMemo(() => {
    const map: Record<string, boolean> = {}
    if (state.mode !== 'list') return map
    const byId = new Map(discovered.map((d) => [d.id, d]))
    for (const col of state.columns) {
      const d = byId.get(col.id)
      map[col.id] = d ? d.facetable : col.source.kind !== 'aggregate'
    }
    return map
  }, [discovered, state.columns, state.mode])

  // Serialized signature of the editable state (compiled spec + drill breadcrumb). Compared
  // against the signature captured when the active view was loaded/saved to detect edits.
  const signatureOf = useCallback((s: ExploreState): string => {
    try {
      return JSON.stringify({ spec: specFromState(s), spine: s.spine })
    } catch {
      return ''
    }
  }, [])
  const currentSignature = useMemo(() => signatureOf(state), [signatureOf, state])

  // ── View load / save / delete ────────────────────────────────────────────────
  const loadView = useCallback(
    (view: SavedView) => {
      try {
        // State is stored as { spec, spine? }; tolerate a legacy bare-spec shape too.
        const stored = (view.state ?? {}) as { spec?: ViewQuerySpec; spine?: unknown[] }
        const spec = stored.spec ?? ('mode' in (view.state ?? {}) ? (view.state as unknown as ViewQuerySpec) : null)
        if (!spec || !('mode' in spec)) return
        const base = stateFromSpec(spec)
        // Restore the drill breadcrumb when it was persisted (keeps spec lowering identical).
        const restored =
          Array.isArray(stored.spine) && stored.spine.length > 0
            ? { ...base, spine: stored.spine as ExploreState['spine'] }
            : base
        seededRoot.current = restored.spine[0]
        fallbackRoot.current = null
        dispatch({ type: 'load', state: restored })
        setActiveViewId(view.id)
        setActiveViewDescription(view.description ?? '')
        setEditingDesc(false)
        setSavedSignature(signatureOf(restored))
        setSaveError(null)
      } catch {
        /* ignore malformed view state */
      }
    },
    [dispatch, signatureOf],
  )

  // Load a saved view requested via ?view_id= (clicked in the left "Composer" submenu).
  const loadedParamRef = useRef<string | null>(null)
  useEffect(() => {
    if (!viewIdToLoad || !workspaceId) return
    if (loadedParamRef.current === viewIdToLoad) return
    loadedParamRef.current = viewIdToLoad
    getView(workspaceId, viewIdToLoad)
      .then((v) => loadView(v))
      .catch(() => {
        /* missing/forbidden view — stay on current state */
      })
  }, [viewIdToLoad, workspaceId, loadView])

  // Picking a search result starts a fresh ad-hoc exploration anchored on the hit (the class
  // becomes the grain; an individual also pins that instance). Additive to the graph + class
  // pickers below.
  const onPickSearchHit = useCallback(
    (hit: SearchHit) => {
      dispatch({
        type: 'setGrain',
        graphUris: [hit.graph_uri],
        classUri: hit.class_uri,
        classLabel: hit.class_label || hit.label,
        instanceUris: hit.kind === 'individual' ? [hit.uri] : undefined,
      })
      setActiveViewId(null)
      setActiveViewDescription('')
      setEditingDesc(false)
      setSavedSignature(null)
      setSaveError(null)
    },
    [dispatch],
  )

  const graphIdForUri = useCallback(
    (uri: string): string => {
      for (const pack of explore.graphs) {
        const g = pack.graphs.find((x) => x.uri === uri)
        if (g) return g.id
      }
      return uri
    },
    [explore.graphs],
  )

  const onSave = useCallback(
    async (name: string, path: string, description: string) => {
      const graphUri = state.graphUris[0]
      if (!graphUri) {
        setSaveError(msg('graph.explore.workbench.selectGraphFirst'))
        return
      }
      setSaving(true)
      setSaveError(null)
      try {
        const created = await createView({
          workspaceId,
          name,
          path,
          description: description || null,
          graphId: graphIdForUri(graphUri),
          graphUri,
          state: { spec: specFromState(state), spine: state.spine },
        })
        setActiveViewId(created.id ?? null)
        setActiveViewDescription(description)
        setEditingDesc(false)
        setSavedSignature(signatureOf(state))
        setSaveOpen(false)
        afterMutation()
      } catch (err) {
        setSaveError(err instanceof Error ? err.message : msg('graph.explore.workbench.saveFailed'))
      } finally {
        setSaving(false)
      }
    },
    [afterMutation, graphIdForUri, signatureOf, state, workspaceId],
  )

  // Edit the loaded view's description in place (without touching the query spec).
  const onSaveDescription = useCallback(async () => {
    if (!activeViewId) return
    setSavingDesc(true)
    setSaveError(null)
    try {
      await updateView(activeViewId, { workspaceId, description: descDraft.trim() })
      setActiveViewDescription(descDraft.trim())
      setEditingDesc(false)
      afterMutation()
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : msg('graph.explore.workbench.saveDescriptionFailed'))
    } finally {
      setSavingDesc(false)
    }
  }, [activeViewId, afterMutation, descDraft, workspaceId])

  // Overwrite the currently-loaded view in place with the live state.
  const onUpdate = useCallback(async () => {
    if (!activeViewId) return
    setUpdating(true)
    setSaveError(null)
    try {
      await updateView(activeViewId, {
        workspaceId,
        state: { spec: specFromState(state), spine: state.spine },
      })
      setSavedSignature(signatureOf(state))
      afterMutation()
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : msg('graph.explore.workbench.updateFailed'))
    } finally {
      setUpdating(false)
    }
  }, [activeViewId, afterMutation, signatureOf, state, workspaceId])

  const canSave = state.graphUris.length > 0 && state.classUris.length > 0
  const busy = running || explore.discoveredLoading || explore.classesLoading
  const hasFilters = Object.keys(state.filters).length > 0
  const activeView = useMemo(
    () => views.find((v) => v.id === activeViewId) ?? null,
    [views, activeViewId],
  )
  const activeViewName = activeView?.name ?? activeView?.label ?? null
  // A view is "dirty" once the live state diverges from the signature captured on load/save.
  const dirty = activeViewId != null && savedSignature != null && currentSignature !== savedSignature

  // Export the FULL result set (all pages, not just what's loaded in the table) as a CSV.
  const onExportCsv = useCallback(async () => {
    if (exporting) return
    setExporting(true)
    setSaveError(null)
    try {
      const data = await explore.fetchAllRows()
      if (!data || data.rows.length === 0) {
        setSaveError(msg('graph.explore.workbench.nothingToExport'))
        return
      }
      const date = new Date().toISOString().slice(0, 10)
      const base = (activeViewName || 'explore').replace(/[^\w.-]+/g, '_').replace(/^_+|_+$/g, '') || 'explore'
      downloadCsv(`${base}_${date}.csv`, rowsToCsv(data.columns, data.rows))
    } catch {
      setSaveError(msg('graph.explore.workbench.exportFailed'))
    } finally {
      setExporting(false)
    }
  }, [exporting, explore, activeViewName])

  // Start over: no graph, columns or filters.
  const onReset = () => {
    dispatch({ type: 'reset' })
    setActiveViewId(null)
    setActiveViewDescription('')
    setEditingDesc(false)
    setSavedSignature(null)
    setShowSparql(false)
    // Drop ?view_id from the URL so the left menu deselects the view and only the
    // Composer item stays highlighted. Reset the load guard so re-picking the same
    // view in the menu reloads it.
    loadedParamRef.current = null
    if (viewIdToLoad) router.replace(`/workspace/${workspaceId}/graph/explore-next`)
  }

  // Each shared by a toolbar button and its row in the ⋯ menu.
  const canExport = !!result && result.rows.length > 0 && !running && !exporting
  const canRefresh = state.classUris.length > 0 && !running && !explore.discoveredLoading

  const openSave = () => {
    setSaveError(null)
    setSaveOpen(true)
  }

  const setBypassCache = (on: boolean) => {
    explore.setBypassCache(on)
    if (on) explore.refresh()
  }

  return (
    <div className="flex h-full min-h-0 w-full flex-col" data-testid="explore-workbench">
      <div className="border-b px-4 py-2">
        <SearchBar workspaceId={workspaceId} graphUris={state.graphUris} onPick={onPickSearchHit} />
      </div>

      <div className="flex min-h-0 flex-1 flex-col">
        <div className="flex items-center justify-between gap-2 border-b px-4 py-2">
          <div className="flex items-center gap-2 text-sm">
            <span className="font-semibold">{t('title')}</span>
            {result && !busy && (
              <span className="text-xs text-muted-foreground" data-testid="explore-total">
                {t('total', { count: result.count.total, mode: result.mode === 'aggregate' ? 'aggregate' : 'rows' })}
              </span>
            )}
            {busy && (
              <span className="flex items-center gap-1.5 text-xs text-workspace-accent" data-testid="explore-busy">
                <Loader2 size={13} className="animate-spin" />
                {running ? t('runningQuery') : explore.discoveredLoading ? t('loadingColumns') : tc('loading')}
              </span>
            )}
            {activeView && (
              <span
                className="flex items-center gap-1.5 rounded-full border bg-background px-2 py-0.5 text-xs"
                data-testid="explore-active-view"
                title={dirty ? t('unsavedHint') : t('savedHint')}
              >
                <Table2 size={12} className="text-workspace-accent" />
                <span className="max-w-[180px] truncate font-medium">{activeViewName}</span>
                {dirty ? (
                  <span className="flex items-center gap-1 text-amber-600 dark:text-amber-500">
                    <span className="h-1.5 w-1.5 rounded-full bg-amber-500" /> {t('modified')}
                  </span>
                ) : (
                  <span className="text-muted-foreground">{tc('saved')}</span>
                )}
              </span>
            )}
            {saveError && !saveOpen && (
              <span className="text-xs text-destructive" data-testid="explore-view-error">
                {text(saveError)}
              </span>
            )}
          </div>
          <ToolbarItems
            label={t('moreActions')}
            className="flex-1 justify-end gap-1.5"
            items={[
              ...(hasFilters
                ? [
                    {
                      id: 'clear-filters',
                      node: (
                        <button
                          onClick={() => dispatch({ type: 'clearAllFilters' })}
                          className="flex items-center gap-1 rounded border px-2 py-1 text-xs hover:bg-muted"
                          data-testid="explore-clear-filters"
                          title={t('clearFiltersHint')}
                        >
                          <FilterX size={12} /> {t('clearFilters')}
                        </button>
                      ),
                      menu: [
                        {
                          id: 'clear-filters',
                          label: t('clearFilters'),
                          icon: <FilterX size={12} />,
                          onSelect: () => dispatch({ type: 'clearAllFilters' }),
                        },
                      ],
                    },
                  ]
                : []),
              ...(state.graphUris.length > 0 || activeViewId
                ? [
                    {
                      id: 'reset',
                      node: (
                        <button
                          onClick={onReset}
                          className="flex items-center gap-1 rounded border px-2 py-1 text-xs hover:bg-muted"
                          data-testid="explore-reset"
                          title={t('resetHint')}
                        >
                          <RotateCcw size={12} /> {tc('reset')}
                        </button>
                      ),
                      menu: [{ id: 'reset', label: tc('reset'), icon: <RotateCcw size={12} />, onSelect: onReset }],
                    },
                  ]
                : []),
              {
                id: 'sparql',
                node: (
                  <button
                    onClick={() => setShowSparql((p) => !p)}
                    disabled={!result?.resolved_sparql}
                    className={cn(
                      'flex items-center gap-1 rounded border px-2 py-1 text-xs hover:bg-muted disabled:opacity-50',
                      showSparql && 'bg-muted text-workspace-accent',
                    )}
                    data-testid="explore-sparql-toggle"
                    title={t('sparqlHint')}
                  >
                    <Code size={12} /> SPARQL
                  </button>
                ),
                menu: [
                  {
                    id: 'sparql',
                    label: 'SPARQL',
                    icon: <Code size={12} />,
                    checked: showSparql,
                    disabled: !result?.resolved_sparql,
                    onSelect: () => setShowSparql((p) => !p),
                  },
                ],
              },
              {
                id: 'export-csv',
                node: (
                  <button
                    onClick={onExportCsv}
                    disabled={!canExport}
                    className="flex items-center gap-1 rounded border px-2 py-1 text-xs hover:bg-muted disabled:opacity-50"
                    data-testid="explore-export-csv"
                    title={t('exportHint')}
                  >
                    {exporting ? <Loader2 size={12} className="animate-spin" /> : <Download size={12} />} {t('exportCsv')}
                  </button>
                ),
                menu: [
                  {
                    id: 'export-csv',
                    label: t('exportCsv'),
                    icon: <Download size={12} />,
                    disabled: !canExport,
                    onSelect: () => void onExportCsv(),
                  },
                ],
              },
              {
                id: 'refresh',
                node: (
                  <button
                    onClick={explore.refresh}
                    disabled={!canRefresh}
                    className="flex items-center gap-1 rounded border px-2 py-1 text-xs hover:bg-muted disabled:opacity-50"
                    data-testid="explore-refresh"
                  >
                    {running ? <Loader2 size={12} className="animate-spin" /> : <RefreshCw size={12} />}
                    {tc('refresh')}
                  </button>
                ),
                menu: [
                  {
                    id: 'refresh',
                    label: tc('refresh'),
                    icon: <RefreshCw size={12} />,
                    disabled: !canRefresh,
                    onSelect: explore.refresh,
                  },
                ],
              },
              {
                id: 'always-refresh',
                node: (
                  <label
                    className="flex select-none items-center gap-1 rounded border px-2 py-1 text-xs hover:bg-muted"
                    title={t('alwaysRefreshHint')}
                  >
                    <input
                      type="checkbox"
                      checked={explore.bypassCache}
                      onChange={(e) => setBypassCache(e.target.checked)}
                      className="h-3 w-3 cursor-pointer"
                      data-testid="explore-bypass-cache"
                    />
                    {t('alwaysRefresh')}
                  </label>
                ),
                menu: [
                  {
                    id: 'always-refresh',
                    label: t('alwaysRefresh'),
                    checked: explore.bypassCache,
                    onSelect: () => setBypassCache(!explore.bypassCache),
                  },
                ],
              },
              ...(activeViewId
                ? [
                    {
                      id: 'update-view',
                      node: (
                        <button
                          onClick={onUpdate}
                          disabled={!canSave || updating || !dirty}
                          className="flex items-center gap-1 rounded bg-primary px-2 py-1 text-xs text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
                          data-testid="explore-update-view"
                          title={dirty ? t('updateHint') : t('noChanges')}
                        >
                          {updating ? <Loader2 size={12} className="animate-spin" /> : <Save size={12} />} {t('updateView')}
                        </button>
                      ),
                    },
                    {
                      id: 'save-as',
                      node: (
                        <button
                          onClick={openSave}
                          disabled={!canSave}
                          className="flex items-center gap-1 rounded border px-2 py-1 text-xs hover:bg-muted disabled:opacity-50"
                          data-testid="explore-save-as"
                          title={t('saveAsHint')}
                        >
                          <Plus size={12} /> {t('saveAs')}
                        </button>
                      ),
                      menu: [{ id: 'save-as', label: t('saveAs'), icon: <Plus size={12} />, disabled: !canSave, onSelect: openSave }],
                    },
                  ]
                : [
                    {
                      id: 'save-view',
                      node: (
                        <button
                          onClick={openSave}
                          disabled={!canSave}
                          className="flex items-center gap-1 rounded bg-primary px-2 py-1 text-xs text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
                          data-testid="explore-save"
                        >
                          <Save size={12} /> {t('saveView')}
                        </button>
                      ),
                    },
                  ]),
            ]}
          />
        </div>

        {activeViewId && (
          <div
            className="flex items-start gap-2 border-b bg-muted/20 px-4 py-1.5 text-xs"
            data-testid="explore-view-description"
          >
            {editingDesc ? (
              <div className="flex w-full items-start gap-2">
                <textarea
                  value={descDraft}
                  onChange={(e) => setDescDraft(e.target.value)}
                  rows={2}
                  autoFocus
                  placeholder={t('descriptionPlaceholder')}
                  className="flex-1 resize-y rounded border bg-background px-2 py-1 outline-none focus:ring-1 focus:ring-primary"
                  data-testid="explore-view-description-input"
                />
                <div className="flex shrink-0 flex-col gap-1">
                  <button
                    onClick={onSaveDescription}
                    disabled={savingDesc}
                    className="flex items-center justify-center gap-1 rounded bg-primary px-2 py-1 text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
                    data-testid="explore-view-description-save"
                  >
                    {savingDesc ? <Loader2 size={11} className="animate-spin" /> : <Check size={11} />} {tc('save')}
                  </button>
                  <button
                    onClick={() => setEditingDesc(false)}
                    className="flex items-center justify-center gap-1 rounded border px-2 py-1 hover:bg-muted"
                  >
                    <X size={11} /> {tc('cancel')}
                  </button>
                </div>
              </div>
            ) : (
              <>
                <span className="mt-0.5 shrink-0 text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
                  {tc('description')}
                </span>
                <p
                  className={cn(
                    'flex-1 whitespace-pre-wrap',
                    !activeViewDescription && 'italic text-muted-foreground',
                  )}
                >
                  {activeViewDescription || t('noDescription')}
                </p>
                <button
                  onClick={() => {
                    setDescDraft(activeViewDescription)
                    setEditingDesc(true)
                  }}
                  className="flex shrink-0 items-center gap-1 rounded px-1.5 py-0.5 text-muted-foreground hover:bg-muted hover:text-foreground"
                  data-testid="explore-view-description-edit"
                  title={t('editDescription')}
                >
                  <Pencil size={11} /> {tc('edit')}
                </button>
              </>
            )}
          </div>
        )}

        <BuilderPanel
          state={state}
          dispatch={dispatch}
          graphs={explore.graphs}
          graphsLoading={explore.graphsLoading}
          classes={explore.classes}
          classesLoading={explore.classesLoading}
          discovered={discovered}
          discoveredLoading={explore.discoveredLoading}
          discoveryError={explore.discoveryError}
          onRetryDiscovery={explore.retryDiscovery}
          loadFields={explore.discoverColumnsFor}
        />

        {explore.discoveryError && (
          <div className="composer-discovery-error" role="alert">
            <span>{t('columnsFailed', { reason: text(explore.discoveryError) })}</span>
            <button type="button" onClick={explore.retryDiscovery}>{t('retryColumns')}</button>
          </div>
        )}

        {error && (
          <div
            className="flex items-center gap-2 border-b bg-destructive/10 px-4 py-2 text-xs text-destructive"
            data-testid="explore-error"
          >
            <AlertCircle size={13} /> {text(error)}
          </div>
        )}

        {showSparql && result?.resolved_sparql && (
          <div className="border-b bg-muted/30" data-testid="explore-sparql-panel">
            <div className="flex items-center justify-between px-4 py-1 text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
              <span>{t('executedSparql')}</span>
              <button
                onClick={() => {
                  navigator.clipboard?.writeText(result.resolved_sparql ?? '')
                  setCopiedSparql(true)
                  setTimeout(() => setCopiedSparql(false), 1500)
                }}
                className="flex items-center gap-1 rounded px-1 py-0.5 normal-case hover:bg-muted"
              >
                {copiedSparql ? <Check size={11} /> : <Copy size={11} />} {copiedSparql ? tc('copied') : tc('copy')}
              </button>
            </div>
            <pre dir="ltr" className="max-h-44 overflow-auto px-4 pb-2 font-mono text-[11px] leading-relaxed">
              {result.resolved_sparql}
            </pre>
          </div>
        )}

        <div className="flex min-h-0 flex-1 overflow-hidden">
          <div className="relative min-h-0 flex-1 overflow-hidden">
            {result ? (
              <ResultsTable
                result={result}
                state={state}
                dispatch={dispatch}
                running={running}
                rowsLoadingMore={explore.rowsLoadingMore}
                facetableById={facetableById}
                loadFacets={explore.loadColumnFacets}
                onLoadMore={explore.loadMore}
                onInspect={(uri) => setInspectStack([uri])}
                onOpenIndividual={openIndividualFull}
              />
            ) : (
              <div
                className={cn('flex h-full items-center justify-center text-sm text-muted-foreground')}
                data-testid="explore-placeholder"
              >
                {running ? (
                  <span className="flex items-center gap-2">
                    <Loader2 className="animate-spin" /> {t('running')}
                  </span>
                ) : error ? (
                  t('resultsFailed')
                ) : !canSave ? (
                  t('pickGraphAndClass')
                ) : state.columns.length === 0 ? (
                  t('addColumnHint')
                ) : (
                  t('buildingQuery')
                )}
              </div>
            )}
          </div>

          {inspectStack.length > 0 && (
            <InstanceDrawer
              workspaceId={workspaceId}
              trail={inspectStack}
              graphs={state.graphUris}
              onClose={() => setInspectStack([])}
              onOpenFull={openIndividualFull}
              onNavigate={(uri) => setInspectStack((s) => [...s, uri])}
              onJumpTo={(i) => setInspectStack((s) => s.slice(0, i + 1))}
            />
          )}
        </div>
      </div>

      {saveOpen && (
        <SaveViewDialog
          initialDescription={activeViewDescription}
          knownFolders={[...new Set(views.map((v) => v.path).filter(Boolean))]}
          saving={saving}
          error={saveError ? text(saveError) : null}
          onCancel={() => setSaveOpen(false)}
          onSave={onSave}
        />
      )}
    </div>
  )
}
