'use client';

import { useCallback, useState, type ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import { ChevronDown, ChevronRight, ChevronUp, Filter as FilterIcon } from 'lucide-react';
import { cn } from '@/lib/utils';
import { ColumnFilterPopover, filterAnchor, type FilterAnchor } from '@/components/ui/column-filter-popover';
import { countFacets } from '@/app/settings/lib/page-helpers';
import { isBlank } from '@/lib/graph-query/filters';
import type { FacetBucket } from '@/lib/graph-query/types';
import type { DatabaseSchema, RecordGroup, ViewConfig } from './model';
// The header cells of Settings' tables (sort button, filter funnel).
import '@/app/organizations/[orgId]/settings/users/users.css';
import './database-view.css';
import { CalendarView } from './calendar';
import { isRecordDrag, readDraggedRecordId, startRowDrag } from './drag';
import { useScrollEdges } from '@/hooks/use-scroll-edges';

export type ViewLayout = 'gallery' | 'table' | 'list' | 'board' | 'calendar';

export interface DatabaseBodyProps<R, K extends string, T extends ViewLayout> {
  schema: DatabaseSchema<R, K>;
  view: ViewConfig<K, T>;
  groups: RecordGroup<R>[];
  getId: (record: R) => string;
  /** Left out, the rows open nothing: a table's do not look as if they did. */
  onOpen?: (record: R) => void;
  /** Card used by gallery and board layouts. */
  renderCard: (record: R, visible: K[]) => ReactNode;
  /** One property value of a row (list and table cells). */
  renderValue: (record: R, key: K, className?: string) => ReactNode;
  /** Icon or marker before the title in list and table rows. */
  renderLeading?: (record: R) => ReactNode;
  /** Last table cell (e.g. an "open" hint). */
  renderTableTrailing?: (record: R) => ReactNode;
  /** The table's title column at most this wide (e.g. '25%'); the rest share what is left. */
  titleWidth?: string;
  /** Given, the table's headers sort on a click and filter from a funnel (as Settings' tables),
   *  saved in the view: ``sort`` and ``columnFilters``. */
  onViewChange?: (patch: Partial<Pick<ViewConfig<K, T>, 'sort' | 'columnFilters'>>) => void;
  /** Every row before the view's filters: the funnels' values. Defaults to the rows shown. */
  facetRecords?: R[];
  /** Board only: called when a card is dropped on another column. */
  onMoveToGroup?: (record: R, groupKey: string) => void;
  /** Rows and cards can be dragged out, e.g. onto tabs (see `readDraggedRecordId`). */
  draggableRows?: boolean;
  /** Board only: framed columns sharing the available width (stacked on narrow screens). */
  fitColumns?: boolean;
  /** Calendar only: the day a row sits on, and what dropping it on a day does. */
  calendar?: {
    getDate: (record: R) => string | null;
    dateLabel: string;
    onMoveToDate?: (record: R, day: string) => void;
  };
  /** Board only: extra content under a column's cards (e.g. "New task"). */
  renderColumnFooter?: (group: RecordGroup<R>) => ReactNode;
  /** Board only: a marker next to the column title (e.g. a stage dot). */
  renderColumnMarker?: (group: RecordGroup<R>) => ReactNode;
}

/** A group's name in the page's language: its value, or "No status" for the rows without one. */
export function useGroupLabel(): <R>(group: RecordGroup<R>) => string {
  const t = useTranslations('ui.databaseView');
  return useCallback(
    <R,>(group: RecordGroup<R>) =>
      group.emptyOf !== undefined ? t('emptyGroup', { property: group.emptyOf.toLowerCase() }) : group.label,
    [t],
  );
}

// ---------------------------------------------------------------------------
// Group wrapper
// ---------------------------------------------------------------------------

function GroupSection<R>({
  group,
  collapsed,
  onToggle,
  children,
}: {
  group: RecordGroup<R>;
  collapsed: boolean;
  onToggle: () => void;
  children: ReactNode;
}) {
  const groupLabel = useGroupLabel();
  // Ungrouped views render their rows straight through, no header.
  if (group.key === '__all__') return <>{children}</>;

  return (
    <section className="space-y-2">
      <button
        onClick={onToggle}
        className="flex items-center gap-1.5 text-sm font-medium text-muted-foreground transition-colors hover:text-foreground"
      >
        <ChevronRight size={12} className={cn('transition-transform', !collapsed && 'rotate-90')} />
        <span>{groupLabel(group)}</span>
        <span className="text-xs text-muted-foreground/70">{group.records.length}</span>
      </button>
      {!collapsed && children}
    </section>
  );
}

// ---------------------------------------------------------------------------
// Layouts
// ---------------------------------------------------------------------------

type RowsProps<R, K extends string, T extends ViewLayout> = Omit<DatabaseBodyProps<R, K, T>, 'groups'> & {
  records: R[];
};

function GalleryRows<R, K extends string, T extends ViewLayout>({
  records, view, getId, renderCard, draggableRows,
}: RowsProps<R, K, T>) {
  return (
    <div className="database-gallery grid gap-4 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4">
      {records.map((record) => (
        <div
          key={getId(record)}
          draggable={draggableRows}
          onDragStart={draggableRows ? (e) => startRowDrag(e, getId(record)) : undefined}
        >
          {renderCard(record, view.visible)}
        </div>
      ))}
    </div>
  );
}

function ListRows<R, K extends string, T extends ViewLayout>({
  records, view, schema, getId, onOpen, renderValue, renderLeading, draggableRows,
}: RowsProps<R, K, T>) {
  return (
    <div className="divide-y divide-border/50 border border-border/50">
      {records.map((record) => (
        <div
          key={getId(record)}
          role="button"
          tabIndex={0}
          draggable={draggableRows}
          onDragStart={draggableRows ? (e) => startRowDrag(e, getId(record)) : undefined}
          onClick={() => onOpen?.(record)}
          onKeyDown={(e) => e.key === 'Enter' && onOpen?.(record)}
          className="flex cursor-pointer items-center gap-3 px-3 py-2 transition-colors hover:bg-muted/40 focus:outline-none focus-visible:bg-muted/40"
        >
          {renderLeading?.(record)}
          <span className="min-w-0 flex-1 truncate text-sm font-medium">
            {schema.propertyText(record, schema.titleKey)}
          </span>
          {view.visible.map((key) => (
            <span key={key} className="hidden max-w-[16rem] truncate md:block">
              {renderValue(record, key)}
            </span>
          ))}
        </div>
      ))}
    </div>
  );
}

const HEADER_CLASS = 'px-3 py-2 text-start text-xs font-semibold uppercase tracking-wide text-muted-foreground';

/** A table's header cell: its label, or (with ``onViewChange``) a sort button and a filter
 *  funnel with the column's values, as in Settings' tables. */
function HeaderCell<R, K extends string, T extends ViewLayout>({
  propertyKey,
  label,
  view,
  schema,
  records,
  onViewChange,
}: {
  propertyKey: K;
  label: string;
  view: ViewConfig<K, T>;
  schema: DatabaseSchema<R, K>;
  records: R[];
  onViewChange?: (patch: Partial<Pick<ViewConfig<K, T>, 'sort' | 'columnFilters'>>) => void;
}) {
  const tc = useTranslations('common');
  const [open, setOpen] = useState<FilterAnchor | null>(null);
  const loadFacets = useCallback(
    async (_column: string, query: string): Promise<FacetBucket[]> => {
      const needle = query.trim().toLowerCase();
      return countFacets(records.flatMap((record) => schema.propertyValues(record, propertyKey))).filter((bucket) =>
        bucket.value.toLowerCase().includes(needle),
      );
    },
    [records, schema, propertyKey],
  );
  if (!onViewChange) return <th className={HEADER_CLASS}>{label}</th>;

  const sorted = view.sort?.property === propertyKey ? view.sort.direction : null;
  const state = view.columnFilters?.[propertyKey];
  const setFilter = (next: typeof state | null) => {
    const rest = { ...(view.columnFilters ?? {}) } as NonNullable<ViewConfig<K, T>['columnFilters']>;
    if (next && !isBlank(next)) rest[propertyKey] = next;
    else delete rest[propertyKey];
    onViewChange({ columnFilters: rest });
  };
  return (
    <th className={HEADER_CLASS}>
      <div className="org-settings-users-th">
        <button
          type="button"
          className="org-settings-users-sort"
          data-sort={propertyKey}
          title={tc('sort')}
          onClick={() =>
            onViewChange({
              sort:
                sorted === 'asc'
                  ? { property: propertyKey, direction: 'desc' }
                  : sorted === 'desc'
                    ? null
                    : { property: propertyKey, direction: 'asc' },
            })
          }
        >
          <span>{label}</span>
          {sorted === 'asc' && <ChevronUp size={12} />}
          {sorted === 'desc' && <ChevronDown size={12} />}
        </button>
        <button
          type="button"
          className={`org-settings-users-filter${isBlank(state) ? '' : ' is-active'}`}
          data-filter-trigger={propertyKey}
          title={tc('filter')}
          onClick={(event) => {
            if (open) {
              setOpen(null);
              return;
            }
            setOpen(filterAnchor(event.currentTarget));
          }}
        >
          <FilterIcon size={11} />
        </button>
      </div>
      {open && (
        <ColumnFilterPopover
          columnId={propertyKey}
          label={label}
          datatype="string"
          facetable
          anchor={open}
          state={state}
          onChange={(next) => setFilter(next)}
          onClear={() => setFilter(null)}
          loadFacets={loadFacets}
          onClose={() => setOpen(null)}
        />
      )}
    </th>
  );
}

function TableRows<R, K extends string, T extends ViewLayout>({
  records, view, schema, getId, onOpen, renderValue, renderLeading, renderTableTrailing, draggableRows,
  onViewChange, facetRecords, titleWidth,
}: RowsProps<R, K, T>) {
  const { ref, fadeProps } = useScrollEdges<HTMLDivElement>();
  // A phone reads the rows as cards (database-view.css): the title on its line, the values
  // under it. Wider, the table scrolls sideways when it does not fit, its hidden side faded.
  return (
    <div
      ref={ref}
      className="database-view-table scroll-fade overflow-x-auto border border-border/50"
      data-empty={records.length ? undefined : ''}
      {...fadeProps}
    >
      <table className="w-full min-w-[640px] border-collapse text-sm">
        {titleWidth ? (
          <colgroup>
            <col style={{ width: titleWidth }} />
          </colgroup>
        ) : null}
        <thead>
          <tr className="border-b border-border/50 bg-muted/30">
            {[schema.titleKey, ...view.visible].map((key) => (
              <HeaderCell
                key={key}
                propertyKey={key}
                label={schema.propertyByKey[key].label}
                view={view}
                schema={schema}
                records={facetRecords ?? records}
                onViewChange={onViewChange}
              />
            ))}
            {renderTableTrailing && <th className="w-10 px-3 py-2" />}
          </tr>
        </thead>
        <tbody>
          {records.map((record) => (
            <tr
              key={getId(record)}
              tabIndex={onOpen ? 0 : undefined}
              draggable={draggableRows}
              onDragStart={draggableRows ? (e) => startRowDrag(e, getId(record)) : undefined}
              onClick={() => onOpen?.(record)}
              onKeyDown={(e) => e.key === 'Enter' && onOpen?.(record)}
              className={cn(
                'border-b border-border/30 last:border-0',
                onOpen && 'cursor-pointer transition-colors hover:bg-muted/40 focus:bg-muted/40 focus:outline-none',
              )}
            >
              <td className={cn('database-view-title px-3 py-2', titleWidth && 'max-w-0')}>
                <div className="flex min-w-0 items-center gap-2" title={titleWidth ? schema.propertyText(record, schema.titleKey) : undefined}>
                  {renderLeading?.(record)}
                  <span dir="auto" className="truncate font-medium own-direction">{schema.propertyText(record, schema.titleKey)}</span>
                </div>
              </td>
              {view.visible.map((key) => {
                const text = schema.propertyText(record, key);
                return (
                  // `data-empty`: a card leaves out a value the row does not have.
                  <td key={key} className="database-view-value max-w-[22rem] px-3 py-2" data-empty={text ? undefined : ''}>
                    {/* An IRI or a URL is cut at its end, on a right-to-left page too. */}
                    <div dir={/^\w+:\/\//.test(text) ? 'ltr' : undefined} className="truncate own-direction" title={text}>
                      {renderValue(record, key)}
                    </div>
                  </td>
                );
              })}
              {renderTableTrailing && (
                <td className="database-view-trailing px-3 py-2 text-end">{renderTableTrailing(record)}</td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}


function BoardView<R, K extends string, T extends ViewLayout>({
  view, groups, getId, renderCard, onMoveToGroup, renderColumnFooter, renderColumnMarker,
  draggableRows, fitColumns,
}: DatabaseBodyProps<R, K, T>) {
  const tc = useTranslations('common');
  const groupLabel = useGroupLabel();
  const [dropTarget, setDropTarget] = useState<string | null>(null);
  const [dragging, setDragging] = useState<string | null>(null);
  const byId = new Map(groups.flatMap((g) => g.records.map((r) => [getId(r), r] as const)));
  const droppable = !!onMoveToGroup;
  const draggable = droppable || !!draggableRows;

  return (
    <div
      className={cn(
        'pb-2',
        fitColumns
          ? 'grid grid-cols-1 gap-3 md:auto-cols-[minmax(0,1fr)] md:grid-flow-col'
          : 'flex gap-4 overflow-x-auto',
      )}
    >
      {groups.map((group) => (
        <div
          key={group.key}
          onDragOver={(e) => {
            if (!droppable || !isRecordDrag(e)) return;
            e.preventDefault();
            e.dataTransfer.dropEffect = 'move';
            if (dropTarget !== group.key) setDropTarget(group.key);
          }}
          onDragLeave={(e) => {
            if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDropTarget(null);
          }}
          onDrop={(e) => {
            setDropTarget(null);
            const id = readDraggedRecordId(e) ?? '';
            const record = byId.get(id);
            if (!record || !onMoveToGroup) return;
            e.preventDefault();
            if (!group.records.some((r) => getId(r) === id)) onMoveToGroup(record, group.key);
          }}
          className={cn(
            'flex flex-col gap-2 transition-colors',
            // Fitted columns are framed so each stage reads as its own lane.
            fitColumns ? 'min-w-0 border border-border bg-muted/20 p-2' : 'w-72 flex-shrink-0 p-1',
            dropTarget === group.key && 'border-workspace-accent/50 bg-workspace-accent/5 ring-1 ring-workspace-accent/30',
          )}
        >
          <div className="flex items-center gap-2 px-1">
            {renderColumnMarker?.(group)}
            <span className="truncate text-sm font-medium">{groupLabel(group) || tc('all')}</span>
            <span className="text-xs text-muted-foreground">{group.records.length}</span>
          </div>
          {group.records.length > 0 && (
            <div className="flex flex-col gap-2">
              {group.records.map((record) => (
                <div
                  key={getId(record)}
                  draggable={draggable}
                  onDragStart={(e) => {
                    startRowDrag(e, getId(record));
                    setDragging(getId(record));
                  }}
                  onDragEnd={() => setDragging(null)}
                  className={cn(draggable && 'cursor-grab active:cursor-grabbing', dragging === getId(record) && 'opacity-40')}
                >
                  {renderCard(record, view.visible)}
                </div>
              ))}
            </div>
          )}
          {renderColumnFooter?.(group)}
        </div>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Body
// ---------------------------------------------------------------------------

export function DatabaseBody<R, K extends string, T extends ViewLayout>(props: DatabaseBodyProps<R, K, T>) {
  const { view, groups } = props;
  const [collapsedGroups, setCollapsedGroups] = useState<string[]>([]);

  if (view.type === 'board') {
    return <BoardView {...props} />;
  }
  if (view.type === 'calendar' && props.calendar) {
    const { schema, getId, onOpen, renderLeading, draggableRows, calendar } = props;
    return (
      <CalendarView
        records={groups.flatMap((g) => g.records).filter((r, i, all) => all.indexOf(r) === i)}
        getId={getId}
        getDate={calendar.getDate}
        dateLabel={calendar.dateLabel}
        onOpen={(record) => onOpen?.(record)}
        draggable={draggableRows || !!calendar.onMoveToDate}
        onMoveToDate={calendar.onMoveToDate}
        renderItem={(record) => (
          <>
            {renderLeading?.(record)}
            <span className="truncate">{schema.propertyText(record, schema.titleKey)}</span>
          </>
        )}
      />
    );
  }

  const toggleGroup = (key: string) =>
    setCollapsedGroups((prev) =>
      prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key],
    );

  return (
    <div className="space-y-5">
      {/* Empty groups only make sense as board columns (a drop target). */}
      {/* A filtered-out table keeps its header: its funnels are where the filters come off. */}
      {view.type === 'table' && props.onViewChange && groups.every((group) => group.records.length === 0) ? (
        <TableRows {...props} records={[]} />
      ) : null}
      {groups.filter((group) => group.records.length > 0).map((group) => {
        const groupKey = `${view.id}:${group.key}`;
        const rowsProps = { ...props, records: group.records };
        const rows =
          view.type === 'table' ? (
            <TableRows {...rowsProps} />
          ) : view.type === 'list' ? (
            <ListRows {...rowsProps} />
          ) : (
            <GalleryRows {...rowsProps} />
          );
        return (
          <GroupSection
            key={group.key}
            group={group}
            collapsed={collapsedGroups.includes(groupKey)}
            onToggle={() => toggleGroup(groupKey)}
          >
            {rows}
          </GroupSection>
        );
      })}
    </div>
  );
}
