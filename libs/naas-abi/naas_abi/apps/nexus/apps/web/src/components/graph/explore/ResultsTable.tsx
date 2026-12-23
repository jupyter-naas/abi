'use client'

import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { useTranslations } from 'next-intl'
import { ChevronDown, ChevronUp, ExternalLink, Filter, GripVertical, Loader2, PanelRight } from 'lucide-react'
import { cn } from '@/lib/utils'
import { isBlank, type ColumnFilterState } from '@/lib/graph-query/filters'
import type { ExploreAction, ExploreState } from '@/lib/graph-query/explore-state'
import type { Datatype, FacetBucket, GraphQueryResponse } from '@/lib/graph-query/types'
import { ColumnFilterPopover } from '@/components/ui/column-filter-popover'
import { isRtlElement } from '@/i18n/bidi'
import { formatCell } from './format'

import { useGraphTableSizing } from '../table/use-graph-table-sizing'
import { ColumnResizeHandle } from '../table/column-resize-handle'

export interface ResultsTableProps {
  result: GraphQueryResponse
  state: ExploreState
  dispatch: (action: ExploreAction) => void
  running: boolean
  rowsLoadingMore: boolean
  facetableById: Record<string, boolean>
  loadFacets: (columnId: string, search: string) => Promise<FacetBucket[]>
  onLoadMore: () => void
  /** Open the inline inspect drawer for an individual IRI (cell click / row menu). */
  onInspect?: (uri: string) => void
  /** Navigate to the full Individuals view for an individual IRI (row menu). */
  onOpenIndividual?: (uri: string) => void
}

export function ResultsTable({
  result,
  state,
  dispatch,
  running,
  rowsLoadingMore,
  facetableById,
  loadFacets,
  onLoadMore,
  onInspect,
  onOpenIndividual,
}: ResultsTableProps) {
  const t = useTranslations('graph.explore.resultsTable')
  const tc = useTranslations('common')
  const [openFilter, setOpenFilter] = useState<{ id: string; left: number; right: number; top: number } | null>(null)
  // Right-click context menu. `cell` (when set) offers "filter by this value"; `uri` (the row
  // grain IRI, when set) offers the row actions. Either may be present independently.
  const [menu, setMenu] = useState<{
    /** From the viewport's start edge to the pointer: the menu opens toward the end of the line. */
    start: number
    y: number
    uri: string | null
    cell: { columnId: string; value: string; label: string } | null
  } | null>(null)
  // Drag-to-reorder column header state.
  const [dragCol, setDragCol] = useState<string | null>(null)
  const [dragOverCol, setDragOverCol] = useState<string | null>(null)
  const [dragInsertAfter, setDragInsertAfter] = useState(false)
  const sort = state.sort[0]

  const sizing = useGraphTableSizing(result.columns)
  const { tableRef, thRefs, resizingRef, colWidths, measured, totalWidth } = sizing

  const onColumnDrop = (targetId: string, insertAfter: boolean) => {
    setDragOverCol(null)
    const dragged = dragCol
    setDragCol(null)
    if (!dragged || dragged === targetId) return
    const cols = result.columns
    const from = cols.findIndex((c) => c.id === dragged)
    let to = cols.findIndex((c) => c.id === targetId)
    if (from === -1 || to === -1) return
    if (from < to) to-- // index in post-removal coordinates
    dispatch({ type: 'reorderColumn', columnId: dragged, toIndex: insertAfter ? to + 1 : to })
  }

  // Close the right-click row menu on any click / scroll / resize.
  useEffect(() => {
    if (!menu) return
    const close = () => setMenu(null)
    window.addEventListener('click', close)
    window.addEventListener('scroll', close, true)
    window.addEventListener('resize', close)
    return () => {
      window.removeEventListener('click', close)
      window.removeEventListener('scroll', close, true)
      window.removeEventListener('resize', close)
    }
  }, [menu])

  // The popover is portalled with fixed coords, so close it if the page/table scrolls
  // (it would otherwise detach from its column). BUT a scroll *inside* the popover's own
  // value list must not close it — the capture-phase listener fires for those too, so we
  // ignore scroll events that originate within the portalled popover.
  useEffect(() => {
    if (!openFilter) return
    const onScroll = (e: Event) => {
      const target = e.target as Element | null
      if (target?.closest?.('[data-testid^="column-filter-popover-"]')) return
      setOpenFilter(null)
    }
    const onResize = () => setOpenFilter(null)
    window.addEventListener('scroll', onScroll, true)
    window.addEventListener('resize', onResize)
    return () => {
      window.removeEventListener('scroll', onScroll, true)
      window.removeEventListener('resize', onResize)
    }
  }, [openFilter])

  const setFilter = (columnId: string, next: ColumnFilterState) =>
    dispatch({ type: 'setFilter', columnId, state: next })

  return (
    <div className="flex h-full min-h-0 min-w-0 flex-col" data-testid="explore-results">
      <div className="graph-table-scroll">
        <table
          ref={tableRef}
          className={cn('border-collapse text-xs', measured ? 'table-fixed' : 'w-full')}
          style={measured ? { width: totalWidth } : undefined}
        >
          <colgroup>
            {result.columns.map((col) => (
              <col key={col.id} style={measured ? { width: colWidths[col.id] ?? 160 } : undefined} />
            ))}
          </colgroup>
          <thead className="sticky top-0 z-20 bg-card">
            <tr className="bg-workspace-accent-10 text-muted-foreground">
              {result.columns.map((col) => {
                const sorted = sort?.column_id === col.id
                const dir = sorted ? sort.direction : null
                const filterState = state.filters[col.id]
                const active = !isBlank(filterState)
                const isDragging = dragCol === col.id
                const isDropTarget = dragOverCol === col.id && dragCol !== col.id
                return (
                  <th
                    key={col.id}
                    ref={(el) => {
                      thRefs.current[col.id] = el
                    }}
                    data-col-id={col.id}
                    draggable
                    onDragStart={(e) => {
                      // Grabbing the resize handle must not also start a column reorder-drag.
                      if (resizingRef.current) {
                        e.preventDefault()
                        return
                      }
                      setDragCol(col.id)
                      e.dataTransfer.effectAllowed = 'move'
                    }}
                    onDragOver={(e) => {
                      e.preventDefault()
                      e.dataTransfer.dropEffect = 'move'
                      if (col.id === dragCol) return
                      const rect = e.currentTarget.getBoundingClientRect()
                      setDragOverCol(col.id)
                      // After: past the middle toward the end of the line (the left half right to left).
                      setDragInsertAfter(e.clientX > rect.left + rect.width / 2 !== isRtlElement(e.currentTarget))
                    }}
                    onDragLeave={(e) => {
                      if (!e.currentTarget.contains(e.relatedTarget as Node)) setDragOverCol(null)
                    }}
                    onDrop={(e) => {
                      e.preventDefault()
                      const rect = e.currentTarget.getBoundingClientRect()
                      onColumnDrop(col.id, e.clientX > rect.left + rect.width / 2 !== isRtlElement(e.currentTarget))
                    }}
                    onDragEnd={() => {
                      setDragCol(null)
                      setDragOverCol(null)
                    }}
                    className={cn(
                      'relative cursor-grab select-none whitespace-nowrap border-b border-e p-0 text-start align-middle',
                      isDragging && 'opacity-40',
                      isDropTarget && !dragInsertAfter && 'border-s-[3px] border-s-workspace-accent',
                      isDropTarget && dragInsertAfter && 'border-e-[3px] border-e-workspace-accent',
                    )}
                  >
                    <div className="flex items-stretch">
                      <button
                        onClick={() => dispatch({ type: 'toggleSort', columnId: col.id })}
                        className={cn(
                          'flex min-w-0 flex-1 items-center gap-1 px-2 py-2 text-start font-semibold uppercase tracking-wide transition-colors hover:bg-workspace-accent-10',
                          sorted && 'text-foreground',
                        )}
                        data-testid={`column-sort-${col.id}`}
                        title={t('sortHint')}
                      >
                        <GripVertical size={11} className="shrink-0 text-muted-foreground/40" />
                        <span className="truncate">{col.label || col.id}</span>
                        {dir === 'asc' && <ChevronUp size={12} className="shrink-0" />}
                        {dir === 'desc' && <ChevronDown size={12} className="shrink-0" />}
                      </button>
                      <button
                        onClick={(e) => {
                          if (openFilter?.id === col.id) {
                            setOpenFilter(null)
                            return
                          }
                          const r = e.currentTarget.getBoundingClientRect()
                          setOpenFilter({ id: col.id, left: r.left, right: r.right, top: r.bottom + 4 })
                        }}
                        className={cn(
                          'flex shrink-0 items-center border-s border-border px-1.5 py-2 transition-colors hover:bg-workspace-accent-10',
                          active ? 'bg-workspace-accent-10 text-workspace-accent' : 'text-muted-foreground hover:text-foreground',
                        )}
                        data-testid={`column-filter-${col.id}`}
                        data-filter-trigger=""
                        title={tc('filter')}
                      >
                        <Filter size={11} />
                      </button>
                    </div>
                    {openFilter?.id === col.id && (
                      <ColumnFilterPopover
                        columnId={col.id}
                        label={col.label || col.id}
                        datatype={(col.datatype as Datatype) ?? 'string'}
                        facetable={facetableById[col.id] ?? false}
                        anchor={{ left: openFilter.left, top: openFilter.top, right: openFilter.right }}
                        state={filterState}
                        onChange={(next) => setFilter(col.id, next)}
                        onClear={() => dispatch({ type: 'clearFilter', columnId: col.id })}
                        loadFacets={loadFacets}
                        onClose={() => setOpenFilter(null)}
                      />
                    )}
                    <ColumnResizeHandle id={col.id} label={col.label || col.id} sizing={sizing} />
                  </th>
                )
              })}
            </tr>
          </thead>
          <tbody>
            {result.rows.map((row, i) => {
              const rowUri = result.row_uris?.[i] ?? null
              return (
                <tr
                  key={i}
                  className="hover:bg-muted/40"
                  data-testid="explore-row"
                  onDoubleClick={() => {
                    if (!rowUri || !onInspect) return
                    window.getSelection()?.removeAllRanges() // drop the accidental text selection
                    onInspect(rowUri)
                  }}
                >
                  {result.columns.map((col) => {
                    const cell = formatCell(row[col.id])
                    return (
                      <td
                        key={col.id}
                        // max-w-xs only matters in the pre-measure auto-layout frame (keeps initial
                        // widths sane); once table-fixed, the <colgroup> width is the sole authority
                        // so the user can resize a column wider than 20rem.
                        className={cn('truncate border-b border-e px-3 py-1', !measured && 'max-w-xs')}
                        title={cell.uri ?? cell.text}
                        onContextMenu={(e) => {
                          // Canonical filter value: the IRI for entity cells, else the literal —
                          // matching what the facet checkbox stores in `selected`.
                          const raw = row[col.id]
                          const rawVal = raw?.value
                          const value = raw?.uri ?? (rawVal != null && rawVal !== '' ? String(rawVal) : null)
                          const cellCtx = value != null ? { columnId: col.id, value, label: cell.text || value } : null
                          // Nothing actionable here → let the native menu through.
                          if (!cellCtx && (!rowUri || (!onInspect && !onOpenIndividual))) return
                          e.preventDefault()
                          const width = document.documentElement.clientWidth
                          const start = isRtlElement(e.currentTarget) ? width - e.clientX : e.clientX
                          setMenu({ start, y: e.clientY, uri: rowUri, cell: cellCtx })
                        }}
                      >
                        {cell.isEmpty ? (
                          <span className="text-muted-foreground/50">—</span>
                        ) : cell.uri ? (
                          onInspect ? (
                            <button
                              onClick={() => onInspect(cell.uri!)}
                              className="max-w-full truncate font-mono text-[11px] text-workspace-accent hover:underline"
                              title={t('inspectUri', { uri: cell.uri })}
                            >
                              {cell.text}
                            </button>
                          ) : (
                            <span className="font-mono text-[11px] text-workspace-accent">{cell.text}</span>
                          )
                        ) : (
                          cell.text
                        )}
                      </td>
                    )
                  })}
                </tr>
              )
            })}
            {result.rows.length === 0 && !running && (
              <tr>
                <td
                  colSpan={Math.max(1, result.columns.length)}
                  className="px-3 py-8 text-center text-muted-foreground"
                  data-testid="explore-empty"
                >
                  {t('empty')}
                </td>
              </tr>
            )}
          </tbody>
        </table>
        {running && (
          <div className="absolute inset-0 flex items-center justify-center bg-background/60">
            <Loader2 className="animate-spin text-muted-foreground" />
          </div>
        )}
      </div>

      <div className="flex shrink-0 items-center justify-between border-t px-3 py-1.5 text-xs text-muted-foreground">
        <span data-testid="explore-count">
          {t('count', { shown: result.rows.length, total: result.count.total, status: result.count.status || 'exact' })}
        </span>
        <div className="flex items-center gap-2">
          {result.page.offset_fallback && <span title={t('offsetPagingHint')}>{t('offsetPaging')}</span>}
          {result.page.has_more && (
            <button
              onClick={onLoadMore}
              disabled={rowsLoadingMore}
              data-testid="explore-load-more"
              className="flex items-center gap-1 rounded border px-2 py-0.5 hover:bg-muted disabled:opacity-50"
            >
              {rowsLoadingMore && <Loader2 size={12} className="animate-spin" />}
              {tc('loadMore')}
            </button>
          )}
        </div>
      </div>

      {menu &&
        createPortal(
          <div
            className="fixed z-50 min-w-[190px] max-w-[280px] rounded-md border bg-popover p-1 text-xs shadow-lg"
            style={{ insetInlineStart: menu.start, top: menu.y }}
            data-testid="explore-row-menu"
            onClick={(e) => e.stopPropagation()}
          >
            {menu.cell && (
              <button
                onClick={() => {
                  const { columnId, value } = menu.cell!
                  const current = state.filters[columnId]
                  const selected = Array.from(new Set([...(current?.selected ?? []), value]))
                  setFilter(columnId, { ...current, selected })
                  setMenu(null)
                }}
                className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-start hover:bg-accent"
                data-testid="explore-cell-menu-filter"
                title={t('filterToHint', { value: menu.cell.label })}
              >
                <Filter size={12} className="shrink-0" />
                <span className="truncate">
                  {t.rich('filterBy', { value: menu.cell.label, strong: (chunks) => <span className="font-medium">{chunks}</span> })}
                </span>
              </button>
            )}
            {menu.cell && menu.uri && (onInspect || onOpenIndividual) && <div className="my-1 border-t" />}
            {menu.uri && onInspect && (
              <button
                onClick={() => {
                  onInspect(menu.uri!)
                  setMenu(null)
                }}
                className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-start hover:bg-accent"
                data-testid="explore-row-menu-inspect"
              >
                <PanelRight size={12} /> {tc('inspect')}
              </button>
            )}
            {menu.uri && onOpenIndividual && (
              <button
                onClick={() => {
                  onOpenIndividual(menu.uri!)
                  setMenu(null)
                }}
                className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-start hover:bg-accent"
                data-testid="explore-row-menu-open"
              >
                <ExternalLink size={12} /> {t('openFull')}
              </button>
            )}
          </div>,
          document.body,
        )}
    </div>
  )
}
