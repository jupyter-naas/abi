'use client';

import { isBlank, type ColumnFilterState } from '@/lib/graph-query/filters';
import { Fragment, useState, type ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import {
  ArrowUpDown, Check, ChevronDown, Copy, Eye, EyeOff, Filter as FilterIcon, Group,
  MoreHorizontal, Plus, Settings2, Trash2, ArrowUp, ArrowDown, X,
  type LucideIcon,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import type { MenuEntry } from '@/components/ui/menu';
import { ToolbarItems, type ToolbarItem } from '@/components/ui/toolbar';
import { MenuSelect, Popover, ToolbarButton } from './primitives';
import { ViewBarSearch } from './view-bar-search';
import type { DatabaseViewsApi } from './use-database-views';
import {
  isBoundedType, operatorNeedsValue, operatorsFor,
  type DatabaseSchema, type Filter, type FilterOperator, type PropertyDef,
} from './model';

export interface ViewTypeDef<T extends string> {
  type: T;
  label: string;
  icon: LucideIcon;
}

/** A value a filter offers: what it matches, and how the menu names it. */
export interface FilterChoice {
  value: string;
  label: string;
}

/**
 * Filters the server applies, not the page (opt-in; left out, the bar filters the rows it is
 * given, as before). The page reads ``view.filters`` and narrows its query with them: the
 * menu offers only the properties and operators the server reads, and each property's
 * values from ``choices`` (the server's, e.g. a frame's summary) rather than from the rows
 * loaded so far.
 */
export interface ServerFilters<K extends string> {
  properties: K[];
  operators: FilterOperator[];
  choices: Partial<Record<K, FilterChoice[]>>;
}

/** A filter that is on or off, at the top of the Filter menu ("Needs you", "Hide Done"). */
export interface FilterSwitch {
  id: string;
  label: string;
  /** How many rows it keeps. */
  count?: number;
  on: boolean;
  onToggle: () => void;
}

function newFilterId(): string {
  return Math.random().toString(36).slice(2, 10);
}

// ---------------------------------------------------------------------------
// View tabs
// ---------------------------------------------------------------------------

/** A tab that is not a saved view (e.g. "Templates"): the page decides what it shows. */
export interface PinnedTab {
  id: string;
  label: string;
  icon: LucideIcon;
  active: boolean;
  onSelect: () => void;
  /** A saved view was picked: the pinned tab gives way. */
  onLeave: () => void;
  /** After the first view (default) or after the last one. */
  at?: 'first' | 'last';
}

/** The saved views' tabs. A page whose pinned tab has a bar of its own gives them to it
 *  (`ViewBar`'s `tabs`). */
export function ViewTabs<K extends string, T extends string>({
  api,
  viewTypes,
  groupByForType = (_, current) => current,
  flush = false,
  pinned = [],
  leading,
}: {
  /** Drawn before the views (tabs that lead to other views of the page). */
  leading?: ReactNode;
  /** No space before the first tab (a flush bar). */
  flush?: boolean;
  /** Shown right after the first view, or the last (`at`). */
  pinned?: PinnedTab[];
  api: DatabaseViewsApi<K, T>;
  viewTypes: ViewTypeDef<T>[];
  groupByForType?: (type: T, current: K | null) => K | null;
}) {
  const t = useTranslations('ui.databaseView');
  const tc = useTranslations('common');
  const [renaming, setRenaming] = useState<string | null>(null);
  const [draftName, setDraftName] = useState('');
  const iconFor = (type: T) => viewTypes.find((v) => v.type === type)?.icon ?? Settings2;

  const commitRename = (id: string) => {
    api.renameView(id, draftName);
    setRenaming(null);
  };

  return (
    <div className="flex items-center gap-0.5 overflow-x-auto">
      {leading}
      {api.views.map((view, index) => {
        const Icon = iconFor(view.type);
        const isActive = !pinned.some((tab) => tab.active) && view.id === api.activeViewId;
        const pinnedTab = pinned
          .filter((tab) => index === (tab.at === 'last' ? api.views.length - 1 : 0))
          .map((tab) => {
            const PinnedIcon = tab.icon;
            return (
              <button
                key={`pinned-${tab.id}`}
                type="button"
                data-testid={`view-tab-${tab.id}`}
                aria-pressed={tab.active}
                onClick={tab.onSelect}
                className={cn(
                  'flex h-8 items-center gap-1.5 whitespace-nowrap px-2 text-sm transition-colors',
                  tab.active
                    ? 'border-b-2 border-foreground font-medium text-foreground'
                    : 'border-b-2 border-transparent text-muted-foreground hover:text-foreground',
                )}
              >
                <PinnedIcon size={13} />
                {tab.label}
              </button>
            );
          });

        if (renaming === view.id) {
          return (
            <input
              key={view.id}
              autoFocus
              value={draftName}
              onChange={(e) => setDraftName(e.target.value)}
              onBlur={() => commitRename(view.id)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') commitRename(view.id);
                if (e.key === 'Escape') setRenaming(null);
              }}
              className="h-8 w-32 border bg-background px-2 text-sm focus:outline-none focus:ring-1 focus:ring-workspace-accent/40"
            />
          );
        }

        return (
          <Fragment key={view.id}>
          <div className="flex items-center">
            <button
              type="button"
              aria-pressed={isActive}
              onClick={() => {
                pinned.filter((tab) => tab.active).forEach((tab) => tab.onLeave());
                api.selectView(view.id);
              }}
              onDoubleClick={() => {
                setDraftName(view.name);
                setRenaming(view.id);
              }}
              className={cn(
                'flex h-8 items-center gap-1.5 whitespace-nowrap px-2 text-sm transition-colors',
                flush && index === 0 && !leading && 'ps-0',
                isActive
                  ? 'border-b-2 border-foreground font-medium text-foreground'
                  : 'border-b-2 border-transparent text-muted-foreground hover:text-foreground',
              )}
            >
              <Icon size={13} />
              {view.name}
            </button>
            {isActive && (
              <Popover
                portal
                width="w-52"
                trigger={({ toggle }) => (
                  <button
                    type="button"
                    onClick={toggle}
                    title={t('viewOptions')}
                    aria-label={t('viewOptions')}
                    className="flex h-8 w-6 items-center justify-center text-muted-foreground hover:text-foreground"
                  >
                    <ChevronDown size={12} />
                  </button>
                )}
              >
                {(close) => (
                  <div className="space-y-1">
                    <p className="px-2 pb-1 text-caption font-semibold uppercase tracking-wide text-muted-foreground">
                      {tc('layout')}
                    </p>
                    {viewTypes.map(({ type, label, icon: TypeIcon }) => (
                      <button
                        key={type}
                        onClick={() => {
                          api.updateActiveView({ type, groupBy: groupByForType(type, view.groupBy) });
                          close();
                        }}
                        className={cn(
                          'flex w-full items-center gap-2 px-2 py-1.5 text-sm transition-colors',
                          view.type === type
                            ? 'bg-muted text-foreground'
                            : 'text-muted-foreground hover:bg-muted hover:text-foreground',
                        )}
                      >
                        <TypeIcon size={13} />
                        {label}
                      </button>
                    ))}
                    <div className="my-1 border-t border-border/60" />
                    <button
                      onClick={() => {
                        setDraftName(view.name);
                        setRenaming(view.id);
                        close();
                      }}
                      className="flex w-full items-center gap-2 px-2 py-1.5 text-sm text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                    >
                      <MoreHorizontal size={13} /> {tc('rename')}
                    </button>
                    <button
                      onClick={() => {
                        api.duplicateView(view.id);
                        close();
                      }}
                      className="flex w-full items-center gap-2 px-2 py-1.5 text-sm text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                    >
                      <Copy size={13} /> {t('duplicate')}
                    </button>
                    <button
                      disabled={api.views.length <= 1}
                      onClick={() => {
                        api.deleteView(view.id);
                        close();
                      }}
                      className="flex w-full items-center gap-2 px-2 py-1.5 text-sm text-destructive transition-colors hover:bg-destructive/10 disabled:cursor-not-allowed disabled:opacity-40"
                    >
                      <Trash2 size={13} /> {t('deleteView')}
                    </button>
                  </div>
                )}
              </Popover>
            )}
          </div>
          {pinnedTab}
          </Fragment>
        );
      })}

      <Popover
        portal
        width="w-44"
        trigger={({ toggle }) => (
          <button
            onClick={toggle}
            title={t('addView')}
            className="flex h-8 w-7 items-center justify-center text-muted-foreground transition-colors hover:text-foreground"
          >
            <Plus size={14} />
          </button>
        )}
      >
        {(close) => (
          <div className="space-y-1">
            <p className="px-2 pb-1 text-caption font-semibold uppercase tracking-wide text-muted-foreground">
              {t('newView')}
            </p>
            {viewTypes.map(({ type, label, icon: TypeIcon }) => (
              <button
                key={type}
                onClick={() => {
                  api.addView(type);
                  close();
                }}
                className="flex w-full items-center gap-2 px-2 py-1.5 text-sm text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
              >
                <TypeIcon size={13} />
                {label}
              </button>
            ))}
          </div>
        )}
      </Popover>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Filter menu
// ---------------------------------------------------------------------------

function FilterRow<R, K extends string>({
  schema,
  filter,
  records,
  server,
  onChange,
  onRemove,
}: {
  schema: DatabaseSchema<R, K>;
  filter: Filter<K>;
  records: R[];
  server?: ServerFilters<K>;
  onChange: (next: Filter<K>) => void;
  onRemove: () => void;
}) {
  const t = useTranslations('ui.databaseView');
  const def = schema.propertyByKey[filter.property];
  const operatorsOf = (type: PropertyDef<R, K>['type']) =>
    server ? operatorsFor(type).filter((operator) => server.operators.includes(operator)) : operatorsFor(type);
  const operators = operatorsOf(def.type);
  const properties = server
    ? server.properties.map((key) => schema.propertyByKey[key])
    : schema.optionalProperties;
  const choices: FilterChoice[] | null = server
    ? (() => {
        const offered = server.choices[filter.property];
        if (!offered) return null;
        // A value already picked (from a link) stays in the menu.
        return filter.value && !offered.some((c) => c.value === filter.value)
          ? [...offered, { value: filter.value, label: filter.value }]
          : offered;
      })()
    : isBoundedType(def.type)
      ? schema.facetValues(records, filter.property).map((value) => ({ value, label: value }))
      : null;

  return (
    <div className="space-y-1 border border-border/60 bg-muted/20 p-2">
      <div className="flex items-center gap-1">
        <MenuSelect
          className="flex-1"
          value={filter.property}
          onChange={(value) => {
            const nextDef = schema.propertyByKey[value as K];
            const nextOperators = operatorsOf(nextDef.type);
            onChange({
              ...filter,
              property: value as K,
              operator: nextOperators.includes(filter.operator) ? filter.operator : nextOperators[0],
              value: '',
            });
          }}
        >
          {properties.map((property) => (
            <option key={property.key} value={property.key}>
              {property.label}
            </option>
          ))}
        </MenuSelect>
        <button
          onClick={onRemove}
          title={t('removeFilter')}
          className="flex h-7 w-7 flex-shrink-0 items-center justify-center text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
        >
          <X size={12} />
        </button>
      </div>
      <MenuSelect
        value={filter.operator}
        onChange={(value) => onChange({ ...filter, operator: value as FilterOperator })}
      >
        {operators.map((operator) => (
          <option key={operator} value={operator}>
            {t(`operators.${operator}`)}
          </option>
        ))}
      </MenuSelect>
      {operatorNeedsValue(filter.operator) &&
        (choices && filter.operator !== 'contains' && filter.operator !== 'not_contains' ? (
          <MenuSelect value={filter.value} onChange={(value) => onChange({ ...filter, value })}>
            <option value="">{t('selectValue')}</option>
            {choices.map((choice) => (
              <option key={choice.value} value={choice.value}>
                {choice.label}
              </option>
            ))}
          </MenuSelect>
        ) : (
          <input
            value={filter.value}
            onChange={(e) => onChange({ ...filter, value: e.target.value })}
            placeholder={t('valuePlaceholder')}
            className="h-7 w-full border bg-background px-2 text-xs focus:outline-none focus:ring-1 focus:ring-workspace-accent/40"
          />
        ))}
    </div>
  );
}

// ---------------------------------------------------------------------------
function LockedTool({ name, icon: Icon, iconOnly }: { name: string; icon: LucideIcon; iconOnly: boolean }) {
  const t = useTranslations('ui.databaseView');
  return (
    <ToolbarButton
      disabled
      title={t('locked', { name })}
      aria-label={name}
      className="cursor-not-allowed opacity-40 hover:bg-transparent hover:text-muted-foreground"
    >
      <Icon size={13} />
      {!iconOnly && name}
    </ToolbarButton>
  );
}

// View bar
// ---------------------------------------------------------------------------

export function ViewBar<R, K extends string, T extends string>({
  api,
  schema,
  viewTypes,
  records,
  search,
  onSearchChange,
  count,
  countLabel,
  defaultFilterProperty,
  groupedTypes = [],
  drawnTypes = [],
  annotatedTypes = [],
  ownGroups = false,
  defaultGroupBy,
  actions,
  afterViews,
  tabs,
  pinnedTab,
  leadingTabs,
  toolsHidden = false,
  iconOnly = false,
  singleRow = false,
  flush = false,
  serverFilters,
  filterSwitches = [],
  searchOptions,
  className,
}: {
  api: DatabaseViewsApi<K, T>;
  schema: DatabaseSchema<R, K>;
  viewTypes: ViewTypeDef<T>[];
  /** Unfiltered rows — filter menus offer the values that actually exist. */
  records: R[];
  search: string;
  onSearchChange: (value: string) => void;
  /** Records shown; left out, the bar shows no count. */
  count?: number;
  /** "3 apps", "1 task". */
  countLabel?: (count: number) => string;
  defaultFilterProperty: K;
  /** Layouts that always need a grouping axis (a board's columns). */
  groupedTypes?: T[];
  /** Layouts that draw the rows rather than list them (a graph): Sort, Group and Properties disabled. */
  drawnTypes?: T[];
  /** A drawn layout where Properties still adds detail on the drawing. Filter, Sort and Group stay closed. */
  annotatedTypes?: T[];
  /** The layout has groups of its own: no Group in the bar. */
  ownGroups?: boolean;
  /** Axis a grouped layout falls back to when the view has none. */
  defaultGroupBy?: K;
  /** Extra controls at the end of the bar (e.g. a "New" button). */
  actions?: ReactNode;
  /** Sits just to the right of the view tabs (a page's quick filters). */
  afterViews?: ReactNode;
  /** Replaces the saved-view tabs (the page picks what the tabs mean). */
  tabs?: ReactNode;
  /** A tab that is not a saved view, right after the first one (e.g. "Templates"). */
  pinnedTab?: PinnedTab | PinnedTab[];
  /** Only the count and the actions: the page shows something else than the views (a pinned tab). */
  toolsHidden?: boolean;
  /** Tabs drawn before the views. */
  leadingTabs?: ReactNode;
  /** Filter, Sort, Group and Properties as icons only (name in the tooltip). */
  iconOnly?: boolean;
  /** Tabs and tools on one row at any width: the tabs scroll, the tools stay compact. */
  singleRow?: boolean;
  /** No side padding: the first tab lines up with the content under the bar (the last tool
   *  keeps its own padding, so its highlight stays square). */
  flush?: boolean;
  /** The server applies the filters (see ``ServerFilters``); left out, the rows are filtered here. */
  serverFilters?: ServerFilters<K>;
  /** One-click filters of the page, above the rows of the Filter menu. */
  filterSwitches?: FilterSwitch[];
  /** The Search field: its text, `compact` (an icon until it is used), and `focusKey` (it takes the focus when this grows). */
  searchOptions?: { placeholder?: string; compact?: boolean; focusKey?: number };
  className?: string;
}) {
  const t = useTranslations('ui.databaseView');
  const tc = useTranslations('common');
  const view = api.activeView;
  // The table's column funnels count as filters too.
  const activeFilters =
    filterSwitches.filter((item) => item.on).length +
    view.filters.length + Object.values(view.columnFilters ?? {}).filter((state) => !isBlank(state as ColumnFilterState)).length;
  const alwaysGrouped = groupedTypes.includes(view.type);
  const drawn = drawnTypes.includes(view.type);
  const annotated = annotatedTypes.includes(view.type);
  const arrangeLocked = drawn || annotated;
  const propertiesLocked = drawn && !annotated;

  const groupByForType = (type: T, current: K | null): K | null =>
    groupedTypes.includes(type) ? current ?? defaultGroupBy ?? null : current;

  const setFilters = (filters: Filter<K>[]) => api.updateActiveView({ filters });

  const toggleProperty = (key: K) => {
    const visible = view.visible.includes(key)
      ? view.visible.filter((k) => k !== key)
      : [...view.visible, key];
    api.updateActiveView({ visible });
  };

  const moveProperty = (key: K, delta: number) => {
    const index = view.visible.indexOf(key);
    const target = index + delta;
    if (index < 0 || target < 0 || target >= view.visible.length) return;
    const visible = [...view.visible];
    [visible[index], visible[target]] = [visible[target], visible[index]];
    api.updateActiveView({ visible });
  };

  const titleLabel = schema.propertyByKey[schema.titleKey].label;
  // A phone showing the Search field: it takes the room of the tabs, the other tools fold.
  const [searchExpanded, setSearchExpanded] = useState(false);

  // The tools. On a narrow bar Sort, Group and Properties fold into the ⋯ menu.
  const searchNode = (
    <ViewBarSearch
      value={search}
      onChange={onSearchChange}
      onExpandedChange={setSearchExpanded}
      {...searchOptions}
      className={searchExpanded ? 'w-full' : undefined}
      inputClassName={
        searchExpanded
          ? 'w-full'
          : singleRow
            ? // Neutral border while typing: no colored ring.
              'w-32 focus:w-44 focus:ring-0 focus-visible:ring-0 sm:w-48 sm:focus:w-72 md:w-64 md:focus:w-[22rem]'
            : 'w-36 focus:w-52 focus:ring-1 focus:ring-workspace-accent/40'
      }
    />
  );

  // A network view keeps the button and refuses it: only Properties adds detail.
  const filterNode = (
    annotated ? <LockedTool name={tc('filter')} icon={FilterIcon} iconOnly={iconOnly} /> : <Popover
      align="end"
      width="w-80"
      trigger={({ toggle }) => (
        <ToolbarButton onClick={toggle} active={activeFilters > 0} title={tc('filter')} aria-label={tc('filter')}>
          <FilterIcon size={13} />
          {!iconOnly && tc('filter')}
          {activeFilters > 0 && <span className="text-micro">({activeFilters})</span>}
        </ToolbarButton>
      )}
    >
      <div className="space-y-2">
        <p className="px-1 text-caption font-semibold uppercase tracking-wide text-muted-foreground">
          {t('filters')}
        </p>
        {filterSwitches.map((item) => (
          <button
            key={item.id}
            type="button"
            role="switch"
            aria-checked={item.on}
            data-filter-switch={item.id}
            onClick={item.onToggle}
            className="flex min-h-8 w-full items-center gap-2 px-1 text-start text-sm text-foreground transition-colors hover:bg-muted"
          >
            <Check size={14} aria-hidden="true" className={cn('shrink-0', !item.on && 'invisible')} />
            <span className="flex-1">{item.label}</span>
            {item.count !== undefined ? <span className="text-xs tabular-nums text-muted-foreground">{item.count}</span> : null}
          </button>
        ))}
        {view.filters.length === 0 && filterSwitches.length === 0 && (
          <p className="px-1 pb-1 text-xs text-muted-foreground">
            {t('noFilters')}
          </p>
        )}
        {view.filters.map((filter) => (
          <FilterRow
            key={filter.id}
            schema={schema}
            filter={filter}
            records={records}
            server={serverFilters}
            onChange={(next) => setFilters(view.filters.map((f) => (f.id === filter.id ? next : f)))}
            onRemove={() => setFilters(view.filters.filter((f) => f.id !== filter.id))}
          />
        ))}
        <div className="flex items-center justify-between pt-1">
          <button
            onClick={() =>
              setFilters([
                ...view.filters,
                {
                  id: newFilterId(),
                  property: defaultFilterProperty,
                  operator: serverFilters?.operators[0] ?? 'is',
                  value: '',
                },
              ])
            }
            className="flex items-center gap-1 px-1 py-1 text-xs text-muted-foreground transition-colors hover:text-foreground"
          >
            <Plus size={12} /> {t('addFilter')}
          </button>
          {view.filters.length > 0 && (
            <button
              onClick={() => setFilters([])}
              className="px-1 py-1 text-xs text-muted-foreground transition-colors hover:text-foreground"
            >
              {t('clearAll')}
            </button>
          )}
        </div>
      </div>
    </Popover>
  );

  // Sort and Group stay in place. A drawn view, and the network, refuse them.
  const sortNode = (
    arrangeLocked ? <LockedTool name={tc('sort')} icon={ArrowUpDown} iconOnly={iconOnly} /> : (
      <Popover
        align="end"
        width="w-64"
        trigger={({ toggle }) => (
          <ToolbarButton onClick={toggle} active={!!view.sort} title={tc('sort')} aria-label={tc('sort')}>
            <ArrowUpDown size={13} />
            {!iconOnly && tc('sort')}
          </ToolbarButton>
        )}
      >
        <div className="space-y-2">
          <p className="px-1 text-caption font-semibold uppercase tracking-wide text-muted-foreground">
            {t('sortBy')}
          </p>
          <MenuSelect
            value={view.sort?.property ?? schema.titleKey}
            onChange={(value) =>
              api.updateActiveView({
                sort: { property: value as K, direction: view.sort?.direction ?? 'asc' },
              })
            }
          >
            <option value={schema.titleKey}>{titleLabel}</option>
            {schema.optionalProperties.map((property) => (
              <option key={property.key} value={property.key}>
                {property.label}
              </option>
            ))}
          </MenuSelect>
          <MenuSelect
            value={view.sort?.direction ?? 'asc'}
            onChange={(value) =>
              api.updateActiveView({
                sort: {
                  property: view.sort?.property ?? schema.titleKey,
                  direction: value as 'asc' | 'desc',
                },
              })
            }
          >
            <option value="asc">{t('ascending')}</option>
            <option value="desc">{t('descending')}</option>
          </MenuSelect>
          {view.sort && (
            <button
              onClick={() => api.updateActiveView({ sort: null })}
              className="px-1 py-1 text-xs text-muted-foreground transition-colors hover:text-foreground"
            >
              {t('resetTo', { property: titleLabel.toLowerCase() })}
            </button>
          )}
        </div>
      </Popover>
    )
  );

  const groupNode = (
    arrangeLocked ? <LockedTool name={t('group')} icon={Group} iconOnly={iconOnly} /> : (
      <Popover
        align="end"
        width="w-56"
        trigger={({ toggle }) => (
          <ToolbarButton onClick={toggle} active={!!view.groupBy && !(alwaysGrouped && view.groupBy === defaultGroupBy)} title={t('group')} aria-label={t('group')}>
            <Group size={13} />
            {!iconOnly && t('group')}
          </ToolbarButton>
        )}
      >
        {(close) => (
          <div className="space-y-1">
            <p className="px-1 pb-1 text-caption font-semibold uppercase tracking-wide text-muted-foreground">
              {t('groupBy')}
            </p>
            <button
              onClick={() => {
                api.updateActiveView({ groupBy: null });
                close();
              }}
              disabled={alwaysGrouped}
              className={cn(
                'flex w-full items-center px-2 py-1.5 text-sm transition-colors disabled:cursor-not-allowed disabled:opacity-40',
                view.groupBy === null
                  ? 'bg-muted text-foreground'
                  : 'text-muted-foreground hover:bg-muted hover:text-foreground',
              )}
            >
              {tc('none')}
            </button>
            {schema.groupableProperties.map((property) => (
              <button
                key={property.key}
                onClick={() => {
                  api.updateActiveView({ groupBy: property.key });
                  close();
                }}
                className={cn(
                  'flex w-full items-center px-2 py-1.5 text-sm transition-colors',
                  view.groupBy === property.key
                    ? 'bg-muted text-foreground'
                    : 'text-muted-foreground hover:bg-muted hover:text-foreground',
                )}
              >
                {property.label}
              </button>
            ))}
            {alwaysGrouped && (
              <p className="px-2 pt-1 text-caption text-muted-foreground">
                {t('alwaysGrouped')}
              </p>
            )}
          </div>
        )}
      </Popover>
    )
  );

  const propertiesNode = (
    propertiesLocked ? <LockedTool name={t('properties')} icon={Settings2} iconOnly={iconOnly} /> : <Popover
          align="end"
          width="w-64"
          trigger={({ toggle }) => (
            <ToolbarButton onClick={toggle} title={t('properties')} aria-label={t('properties')}>
              <Settings2 size={13} />
              {!iconOnly && t('properties')}
            </ToolbarButton>
          )}
        >
          <div className="space-y-1">
            <p className="px-1 pb-1 text-caption font-semibold uppercase tracking-wide text-muted-foreground">
              {t('shown')}
            </p>
            {view.visible.length === 0 && (
              <p className="px-1 pb-1 text-xs text-muted-foreground">
                {t('onlyTitleShown', { property: titleLabel.toLowerCase() })}
              </p>
            )}
            {view.visible.map((key, index) => (
              <div key={key} className="flex items-center gap-1 px-1 py-0.5">
                <span dir="auto" className="flex-1 truncate text-sm own-direction">{schema.propertyByKey[key].label}</span>
                <button
                  onClick={() => moveProperty(key, -1)}
                  disabled={index === 0}
                  title={t('moveUp')}
                  className="p-1 text-muted-foreground transition-colors hover:text-foreground disabled:opacity-30"
                >
                  <ArrowUp size={11} />
                </button>
                <button
                  onClick={() => moveProperty(key, 1)}
                  disabled={index === view.visible.length - 1}
                  title={t('moveDown')}
                  className="p-1 text-muted-foreground transition-colors hover:text-foreground disabled:opacity-30"
                >
                  <ArrowDown size={11} />
                </button>
                <button
                  onClick={() => toggleProperty(key)}
                  title={t('hideProperty')}
                  className="p-1 text-muted-foreground transition-colors hover:text-foreground"
                >
                  <Eye size={12} />
                </button>
              </div>
            ))}

            <div className="my-1 border-t border-border/60" />
            <p className="px-1 pb-1 text-caption font-semibold uppercase tracking-wide text-muted-foreground">
              {t('hidden')}
            </p>
            {schema.optionalProperties
              .filter((property) => !view.visible.includes(property.key))
              .map((property) => (
                <div key={property.key} className="flex items-center gap-1 px-1 py-0.5">
                  <span dir="auto" className="flex-1 truncate text-sm text-muted-foreground own-direction">{property.label}</span>
                  <button
                    onClick={() => toggleProperty(property.key)}
                    title={t('showProperty')}
                    className="p-1 text-muted-foreground transition-colors hover:text-foreground"
                  >
                    <EyeOff size={12} />
                  </button>
                </div>
              ))}
          </div>
        </Popover>
  );

  // What each folded tool offers in the ⋯ menu: Sort, Group and Properties as sub-menus.
  const locked = (id: string, name: string, Icon: LucideIcon): MenuEntry => ({
    id,
    label: name,
    icon: <Icon size={13} />,
    disabled: true,
    title: t('locked', { name }),
  });
  const sortProperty = view.sort?.property ?? schema.titleKey;
  const sortDirection = view.sort?.direction ?? 'asc';
  const sortEntry: MenuEntry = arrangeLocked
    ? locked('sort', tc('sort'), ArrowUpDown)
    : {
        kind: 'submenu',
        id: 'sort',
        label: tc('sort'),
        icon: <ArrowUpDown size={13} />,
        items: [
          ...[schema.propertyByKey[schema.titleKey], ...schema.optionalProperties].map((property) => ({
            id: `sort-${property.key}`,
            label: property.label,
            checked: sortProperty === property.key,
            onSelect: () => api.updateActiveView({ sort: { property: property.key, direction: sortDirection } }),
          })),
          { kind: 'separator', id: 'sort-direction' },
          ...(['asc', 'desc'] as const).map((direction) => ({
            id: `sort-${direction}`,
            label: direction === 'asc' ? t('ascending') : t('descending'),
            checked: sortDirection === direction,
            onSelect: () => api.updateActiveView({ sort: { property: sortProperty, direction } }),
          })),
        ],
      };
  const groupEntry: MenuEntry = arrangeLocked
    ? locked('group', t('group'), Group)
    : {
        kind: 'submenu',
        id: 'group',
        label: t('group'),
        icon: <Group size={13} />,
        items: [
          {
            id: 'group-none',
            label: tc('none'),
            checked: view.groupBy === null,
            disabled: alwaysGrouped,
            title: alwaysGrouped ? t('alwaysGrouped') : undefined,
            onSelect: () => api.updateActiveView({ groupBy: null }),
          },
          ...schema.groupableProperties.map((property) => ({
            id: `group-${property.key}`,
            label: property.label,
            checked: view.groupBy === property.key,
            onSelect: () => api.updateActiveView({ groupBy: property.key }),
          })),
        ],
      };
  const propertiesEntry: MenuEntry = propertiesLocked
    ? locked('properties', t('properties'), Settings2)
    : {
        kind: 'submenu',
        id: 'properties',
        label: t('properties'),
        icon: <Settings2 size={13} />,
        items: schema.optionalProperties.map((property) => ({
          id: `property-${property.key}`,
          label: property.label,
          checked: view.visible.includes(property.key),
          keepOpen: true,
          onSelect: () => toggleProperty(property.key),
        })),
      };

  const toolItems: ToolbarItem[] = [
    ...(count !== undefined && countLabel
      ? [{ id: 'count', node: <span className="hidden pe-1 text-xs text-muted-foreground sm:inline">{countLabel(count)}</span> }]
      : []),
    ...(toolsHidden
      ? []
      : [
          { id: 'search', node: searchNode, grow: searchExpanded },
          { id: 'filter', node: filterNode },
          { id: 'sort', node: sortNode, menu: [sortEntry] },
          ...(ownGroups ? [] : [{ id: 'group', node: groupNode, menu: [groupEntry] }]),
          { id: 'properties', node: propertiesNode, menu: [propertiesEntry] },
        ]),
    ...(actions ? [{ id: 'actions', node: actions }] : []),
  ];

  return (
    <div
      data-view-bar=""
      className={cn(
        'flex items-center border-b border-border/50',
        singleRow ? 'flex-nowrap gap-2' : 'flex-wrap gap-x-2 gap-y-1',
        flush ? 'px-0' : singleRow ? 'px-2 sm:px-4' : 'px-4',
        className,
      )}
    >
      {singleRow && searchExpanded ? null : singleRow ? (
        // On a phone the tabs keep at most half the bar; the tools fold into the rest.
        <div className="flex min-w-0 flex-1 items-center phone:max-w-[50%] phone:flex-none">
          <div className="min-w-0">
            {tabs ?? <ViewTabs api={api} viewTypes={viewTypes} groupByForType={groupByForType} flush={flush} pinned={pinnedTab === undefined ? undefined : ([] as PinnedTab[]).concat(pinnedTab)} leading={leadingTabs} />}
          </div>
          {afterViews}
        </div>
      ) : (
        <>
          {tabs ?? <ViewTabs api={api} viewTypes={viewTypes} groupByForType={groupByForType} flush={flush} pinned={pinnedTab === undefined ? undefined : ([] as PinnedTab[]).concat(pinnedTab)} leading={leadingTabs} />}
          {afterViews}
        </>
      )}

      <ToolbarItems
        items={toolItems}
        label={t('moreViewOptions')}
        className={cn(
          'ms-auto gap-1 py-1',
          // On a phone the tools take what the tabs leave, and fold what does not fit.
          singleRow ? 'shrink-0 justify-end phone:flex-1' : 'phone:basis-full phone:justify-end',
        )}
      />
    </div>
  );
}
