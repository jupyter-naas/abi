'use client';

import { useMemo, useState } from 'react';
import { ChevronDown, ChevronRight, Layers, LayoutGrid, Map } from 'lucide-react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import { cn } from '@/lib/utils';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { useWorkspaceStore } from '@/stores/workspace';
import { CollapsibleSection } from '@/components/shell/sidebar/collapsible-section';
import { SearchPicker } from '@/components/shell/sidebar/search-picker';
import { getWorkspacePath } from '@/components/shell/sidebar/utils';
import { MapsLayerBrandIcon } from './maps-layer-brand-icon';
import { mapsIconMap } from '../lib/maps-icons';
import { groupFeedLayers, groupLayerEntries, type LayoutEntry } from '../lib/layouts';
import { mapsLayerPath, mapsLibraryPath, mapsPath } from '../lib/maps-route';
import { layerPinColor } from '../lib/maps-layer-colors';
import {
  filterSidebarEntries,
  sidebarFeedOptions,
  sidebarFilterLabel,
  sidebarGroupOptions,
  toggleValue,
} from '../lib/maps-sidebar-filter';
import { resolveMapsPinImageUrl } from '../lib/maps-pin-image-url';
import { useMapsLayerParams } from '../lib/use-maps-layer-params';
import { useMapLayers } from '../lib/use-map-layouts';
import { useMapsSidebarLayerCounts } from '../lib/use-maps-sidebar-layer-counts';
import { layerGroupText } from '../lib/maps-layer-groups';
import { useMapsStore } from '@/stores/maps';
import './maps-components.css';

export { mapsIconMap } from '../lib/maps-icons';

function LayerSwitch({
  label,
  on,
  onChange,
}: {
  label: string;
  on: boolean;
  onChange: () => void;
}) {
  const t = useTranslations('shell.sidebar.maps.layerSwitch');
  const title = on ? t('on', { label }) : t('off', { label });
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={t('label', { label })}
      title={title}
      onClick={onChange}
      className={cn(
        'relative h-[14px] w-[25px] flex-shrink-0 rounded-none transition-colors',
        on ? 'bg-workspace-accent' : 'bg-muted-foreground/30',
      )}
    >
      <span
        className={cn(
          'absolute top-[2px] h-[10px] w-[10px] rounded-none bg-white shadow transition-all',
          on ? 'start-[13px]' : 'start-[2px]',
        )}
      />
    </button>
  );
}

/** Swatch in the layer's color with its icon (feed layers). */
function LayerSwatch({ entry }: { entry: LayoutEntry }) {
  const Icon = mapsIconMap[entry.icon] ?? mapsIconMap.MapPin;
  return (
    <span
      className="flex h-[14px] w-[14px] shrink-0 items-center justify-center text-white"
      style={{ background: layerPinColor(entry) }}
      aria-hidden
    >
      {Icon ? <Icon size={10} /> : null}
    </span>
  );
}

function PointCount({ count }: { count: number | undefined }) {
  const t = useTranslations('shell.sidebar.maps');
  return count === undefined ? null : (
    <span className="text-[10px] tabular-nums text-muted-foreground" title={t('dataPoints', { count })}>
      {count}
    </span>
  );
}

function LayerRow({
  entry,
  workspaceId,
  on,
  active,
  count,
  nested = false,
  onToggle,
  onSelect,
}: {
  entry: LayoutEntry;
  workspaceId: string | null;
  on: boolean;
  active: boolean;
  count?: number;
  nested?: boolean;
  onToggle: () => void;
  onSelect: () => void;
}) {
  return (
    <div className={cn(rowClass(active), nested && 'ps-5')}>
      <Link
        href={mapsLayerPath(workspaceId, entry.id)}
        aria-current={active ? 'page' : undefined}
        title={entry.feedTitle && nested ? `${entry.feedTitle} · ${entry.title}` : entry.description}
        onClick={onSelect}
        className={cn('flex min-w-0 flex-1 items-center gap-2', !on && 'text-muted-foreground')}
      >
        {nested ? <LayerSwatch entry={entry} /> : <MapsLayerBrandIcon entry={entry} size={14} />}
        <span dir="auto" className="flex-1 truncate own-direction">{entry.title}</span>
        <PointCount count={count} />
      </Link>
      <LayerSwitch label={entry.title} on={on} onChange={onToggle} />
    </div>
  );
}

const NO_SELECTION: string[] = [];

function rowClass(active: boolean) {
  return cn(
    'flex w-full items-center gap-2 rounded-md px-2 py-1 text-start search-sidebar-list-row transition-colors hover:bg-workspace-accent-10',
    active ? 'bg-workspace-accent-15 text-workspace-accent' : 'text-foreground',
  );
}

/**
 * Sidebar: Active layers, the Groups / Feeds filters, then each group's feeds
 * and layers.
 */
export function MapsDatasetGroups({
  dense,
}: {
  dense?: boolean;
}) {
  const t = useTranslations('shell.sidebar.maps');
  const tc = useTranslations('common');
  const text = useText();
  const { workspaceId, layerIds, hasLayerChoice, isOn, setLayerOn, setLayersOn, selectLayerExclusive } =
    useMapsLayerParams();
  const { entries, error, loading } = useMapLayers();
  useMapsSidebarLayerCounts(workspaceId, entries, loading);
  const layerCounts = useMapsStore((s) => s.layerCounts);
  // Feeds start expanded while one of their layers is on; a click overrides.
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  // Sidebar filters (empty = all); they narrow the list, not the map.
  const [filter, setFilter] = useState<{ workspaceId: string | null; groups: string[]; feeds: string[] }>({
    workspaceId,
    groups: [],
    feeds: [],
  });
  const sameWorkspace = filter.workspaceId === workspaceId;
  const groups = sameWorkspace ? filter.groups : NO_SELECTION;
  const feeds = sameWorkspace ? filter.feeds : NO_SELECTION;
  const groupOptions = useMemo(() => sidebarGroupOptions(entries, text), [entries, text]);
  const feedOptions = useMemo(() => sidebarFeedOptions(entries, text, groups), [entries, text, groups]);
  const listed = useMemo(() => filterSidebarEntries(entries, { groups, feeds }), [entries, groups, feeds]);
  const setGroups = (next: string[]) => {
    // Feeds outside the chosen groups leave the selection with them.
    const offered = new Set(sidebarFeedOptions(entries, text, next).map((option) => option.value));
    setFilter({ workspaceId, groups: next, feeds: feeds.filter((feed) => offered.has(feed)) });
  };
  const setFeeds = (next: string[]) => setFilter({ workspaceId, groups, feeds: next });
  const combinable = entries.filter((e) => e.combinable);
  const onCount = layerIds.length;
  const allActive = layerIds.length !== 1;

  return (
    <div className={cn('maps-section-list', dense && 'maps-section-list--dense')}>
      {error && <p className="maps-status maps-status--error">{error}</p>}
      <Link
        href={mapsPath(workspaceId, layerIds, { explicit: hasLayerChoice })}
        aria-current={allActive ? 'page' : undefined}
        className="shell-sidebar-home"
      >
        <LayoutGrid size={14} aria-hidden="true" />
        <span>{t('activeLayers')}</span>
        <span className="text-[10px] text-muted-foreground">
          {t('onCount', { on: onCount, total: combinable.length })}
        </span>
      </Link>

      <div className="search-picker-stack shell-sidebar-home-gutter mb-2">
        <SearchPicker
          key={`groups:${workspaceId}`}
          items={groupOptions}
          value={groups}
          onToggle={(value) => setGroups(toggleValue(groups, value))}
          onClear={() => setGroups([])}
          loading={loading}
          error={null}
          label={sidebarFilterLabel(groups, groupOptions, 'groups', text)}
          noun={t('filter.groups.noun')}
          allLabel={t('filter.groups.all')}
        />
        <SearchPicker
          key={`feeds:${workspaceId}`}
          items={feedOptions}
          value={feeds}
          onToggle={(value) => setFeeds(toggleValue(feeds, value))}
          onClear={() => setFeeds([])}
          loading={loading}
          error={null}
          label={sidebarFilterLabel(feeds, feedOptions, 'feeds', text)}
          noun={t('filter.feeds.noun')}
          allLabel={t('filter.feeds.all')}
        />
      </div>

      {!loading && listed.length === 0 && entries.length > 0 && (
        <p className="maps-status">{t('noMatch')}</p>
      )}

      {groupLayerEntries(listed).map((group) => {
        const groupCombinable = group.entries.filter((e) => e.combinable);
        const allOn = groupCombinable.length > 0 && groupCombinable.every(isOn);
        return (
          <div key={group.id} className="shell-sidebar-home-gutter mb-2 space-y-0.5">
            <div className="flex items-center justify-between px-2 py-1 text-xs font-medium text-muted-foreground">
              <span>{text(layerGroupText(group.label))}</span>
              {groupCombinable.length > 1 && (
                <button
                  type="button"
                  className="text-[10px] hover:text-foreground"
                  onClick={() => setLayersOn(groupCombinable.map((e) => e.id), !allOn)}
                >
                  {allOn ? tc('none') : tc('all')}
                </button>
              )}
            </div>
            {groupFeedLayers(group.entries).map((item) => {
              if (item.type === 'layer') {
                return (
                  <LayerRow
                    key={item.entry.id}
                    entry={item.entry}
                    count={layerCounts[item.entry.id]}
                    workspaceId={workspaceId}
                    on={isOn(item.entry)}
                    active={layerIds.length === 1 && layerIds[0] === item.entry.id}
                    onToggle={() => setLayerOn(item.entry.id, !isOn(item.entry))}
                    onSelect={() => selectLayerExclusive(item.entry.id)}
                  />
                );
              }
              const ids = item.layers.map((layer) => layer.id);
              const onCount = item.layers.filter(isOn).length;
              const open = expanded[item.feedId] ?? onCount > 0;
              const logo = resolveMapsPinImageUrl(item.logoUrl);
              return (
                <div key={`feed:${item.feedId}`}>
                  <div className={rowClass(false)}>
                    <button
                      type="button"
                      className={cn(
                        'flex min-w-0 flex-1 items-center gap-2 text-start',
                        onCount === 0 && 'text-muted-foreground',
                      )}
                      aria-expanded={open}
                      aria-label={open ? t('feed.hideLayers', { title: item.title }) : t('feed.showLayers', { title: item.title })}
                      title={t('feed.layersOn', { title: item.title, on: onCount, count: item.layers.length })}
                      onClick={() => setExpanded((current) => ({ ...current, [item.feedId]: !open }))}
                    >
                      {logo ? (
                        // eslint-disable-next-line @next/next/no-img-element -- feed logo (API or https)
                        <img src={logo} alt="" width={14} height={14} className="shrink-0" />
                      ) : (
                        <Layers size={14} aria-hidden />
                      )}
                      <span dir="auto" className="min-w-0 truncate own-direction">{item.title}</span>
                      {open ? (
                        <ChevronDown size={12} className="shrink-0 text-muted-foreground" aria-hidden />
                      ) : (
                        <ChevronRight size={12} className="shrink-0 text-muted-foreground" aria-hidden />
                      )}
                      <span className="flex-1" />
                      <PointCount count={layerCounts[`feed:${item.feedId}`]} />
                    </button>
                    <LayerSwitch
                      label={t('feed.allLayers', { title: item.title })}
                      on={onCount === item.layers.length}
                      onChange={() => setLayersOn(ids, onCount !== item.layers.length)}
                    />
                  </div>
                  {open
                    ? item.layers.map((layer) => (
                        <LayerRow
                          key={layer.id}
                          entry={layer}
                          nested
                          count={layerCounts[layer.id]}
                          workspaceId={workspaceId}
                          on={isOn(layer)}
                          active={layerIds.length === 1 && layerIds[0] === layer.id}
                          onToggle={() => setLayerOn(layer.id, !isOn(layer))}
                          onSelect={() => selectLayerExclusive(layer.id)}
                        />
                      ))
                    : null}
                </div>
              );
            })}
          </div>
        );
      })}
    </div>
  );
}

export function MapsSection({
  collapsed,
  detailOnly,
}: {
  collapsed: boolean;
  detailOnly?: boolean;
}) {
  const router = useRouter();
  const isMobile = useIsMobile();
  const isMobilePanel = isMobile && !!detailOnly;
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const t = useTranslations('shell.sidebar.maps');
  const tCommon = useTranslations('common');

  const openLibrary = () => {
    router.push(mapsLibraryPath(currentWorkspaceId));
  };

  return (
    <CollapsibleSection
      id="maps"
      icon={<Map size={18} />}
      label={tCommon('maps')}
      description={t('description')}
      href={getWorkspacePath(currentWorkspaceId, '/maps')}
      collapsed={collapsed}
      detailOnly={detailOnly}
      onNavigate={openLibrary}
    >
      <MapsDatasetGroups dense={isMobilePanel} />
    </CollapsibleSection>
  );
}
