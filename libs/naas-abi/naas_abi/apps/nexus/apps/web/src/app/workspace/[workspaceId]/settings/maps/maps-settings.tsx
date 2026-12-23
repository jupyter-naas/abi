'use client';

/**
 * Settings → Maps: feeds, the layers drawn from them, and basemaps.
 *
 * A feed is a data source: SPARQL over the workspace graphs, or a Nexus API
 * path (e.g. organization facilities, often seeded by the deployment). A layer
 * is what Maps lists and draws: a view on one feed — every feature, or only some
 * feature types — with its own title, color and icon. A feed keeps one layer at
 * least. The overview lists feeds ("Layers"); a feed's page edits its layers,
 * their colors and which are shown. Access is set per feed; hiding per layer,
 * or per feed from the Feed Layers table (built-in and graph layers are
 * one-layer feeds there).
 */
import { Ltr } from '@/components/ui/ltr';
import { StatusLine } from '@/components/ui/status-line';
import { Suspense, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslations } from 'next-intl';
import { msg, useText, type Message } from '@/i18n/message';
import { useWorkspaceSettingsText } from '@/components/shell/settings-nav';
import { useParams, useRouter, useSearchParams } from 'next/navigation';
import { Loader2, Map as MapIcon, Pencil, Plus, Trash2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { useConfirm } from '@/components/ui/dialogs';
import { InstanceHeader } from '@/components/access/instance-header';
import { InstanceBack } from '@/components/settings/instance-form';
import { SettingsPageHeader, SettingsTableToolbar, settingsExportItem } from '@/components/settings/settings-ui';
import { EmptyState } from '@/components/ui/empty-state';
import { Loading } from '@/components/ui/spinner';
import { Notice } from '@/components/ui/notice';
import { Card } from '@/components/ui/card';
import {
  SettingsTableClear, SettingsTableHead, SettingsTableNoMatch, useSettingsTable,
} from '@/components/settings/users-table/settings-table';
import { downloadTableExport, type UsersExportFormat } from '@/components/settings/users-table/users-table-export';
import { cn } from '@/lib/utils';
import { useMapsStore } from '@/stores/maps';
import {
  hasFeatureTypes, isFeedLayout, isStoredFeed, type WorkspaceFeedLayer, type WorkspaceMapLayout,
} from '@/app/workspace/[workspaceId]/maps/lib/layouts';
import {
  LayoutApiError, feedLayerDraft, feedLayersApi, layoutsApi,
} from '@/app/workspace/[workspaceId]/maps/lib/layouts-api';
import { mapsIconMap } from '@/app/workspace/[workspaceId]/maps/lib/maps-icons';
import { facilityClassIcon } from '@/app/workspace/[workspaceId]/maps/lib/maps-facility-class-symbology';
import { MapsAccessCell, useMapsPermissions } from '@/app/workspace/[workspaceId]/maps/components/maps-settings-access';
import { MapsAccessModePanel } from '@/app/workspace/[workspaceId]/maps/components/maps-access-mode';
import { MapsLayerEditorForm } from '@/app/workspace/[workspaceId]/maps/components/maps-layer-editor-form';
import {
  MapsFeedLayerForm, slugifyLayerId, useFeedTypes,
} from '@/app/workspace/[workspaceId]/maps/components/maps-feed-layer-form';
import { DEFAULT_LAYER_GROUP, layoutGroup } from '@/app/workspace/[workspaceId]/maps/lib/maps-layer-groups';
import {
  mapsLayerPath, mapsPath, mapsSettingsLegacyPath, mapsSettingsPath,
} from '@/app/workspace/[workspaceId]/maps/lib/maps-route';
import { mapsDeploymentRestrictsLayerCatalog } from '@/app/workspace/[workspaceId]/maps/lib/maps-deployment';
import { useMapLayers } from '@/app/workspace/[workspaceId]/maps/lib/use-map-layouts';
import { feedVisibilityRows, type FeedSource } from '@/app/workspace/[workspaceId]/maps/lib/maps-feed-visibility';
import { resolveMapsPinImageUrl } from '@/app/workspace/[workspaceId]/maps/lib/maps-pin-image-url';
import { MapsSettingsBasemapsSection } from '@/app/workspace/[workspaceId]/maps/components/maps-settings-basemaps-section';
import { TablePager } from '@/components/settings/users-table/table-pager';
import { BulkBar, SelectAllCell, SelectRowCell, onOffActions, useRowSelection } from '@/components/settings/bulk-access';
import {
  EVERY_FEATURE, feedCellValues, feedColumns, feedExportHeaders, feedExportRow, feedSearchTexts, feedSortValue,
  feedSourceLabel, layerCellValues, layerColumns, layerSearchTexts, layerSortValue, mapsFeedEntries, mapsLayerEntries,
} from './maps-settings-model';
import { usePolicyHref } from '@/components/settings/use-policy-href';

const NEW = 'new';
const SEEDED_FEED_HINT = msg('settings.workspace.maps.hints.seededFeed');
const SEEDED_LAYER_HINT = msg('settings.workspace.maps.hints.seededLayer');
const LAST_LAYER_HINT = msg('settings.workspace.maps.hints.lastLayer');
const SHARED_HINT = msg('settings.workspace.maps.hints.shared');

/**
 * Settings → Maps at one place: the overview, a feed's page (`feed`, `maps/feeds/<id>`) or a
 * layer's page (`layer`, `maps/layers/<id>`), `new` for one to create. Each route renders it.
 */
export function MapsSettingsView({ feed = null, layer = null }: { feed?: string | null; layer?: string | null }) {
  return <Suspense fallback={null}><MapsSettings selectedFeed={feed} selectedLayer={layer} /></Suspense>;
}

/** An instance's kind beside its name (Seeded layer, API feed, Draft). */
function KindBadge({ children }: { children: React.ReactNode }) {
  return (
    <span className="inline-flex shrink-0 items-center bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary" data-instance-kind="">
      {children}
    </span>
  );
}

function errorText(error: unknown, fallback: string): string {
  if (error instanceof LayoutApiError && error.errors.length) return error.errors.join('\n');
  return error instanceof Error ? error.message : fallback;
}

/** What a feed is (`FeedSource`, shown with `feedSourceLabel`). */
function feedSourceOf(feed: WorkspaceMapLayout): FeedSource {
  if (isStoredFeed(feed)) return 'Stored feed';
  if (isFeedLayout(feed)) return 'API feed';
  return 'SPARQL feed';
}

/** Why a feed layer cannot be deleted, or null when it can. */
function layerDeleteBlock(layer: WorkspaceFeedLayer, siblings: number): Message | null {
  if (layer.shared_from) return SHARED_HINT;
  if (layer.system) return SEEDED_LAYER_HINT;
  if (siblings <= 1) return LAST_LAYER_HINT;
  return null;
}

function MapsSettings({ selectedFeed, selectedLayer }: { selectedFeed: string | null; selectedLayer: string | null }) {
  const t = useTranslations('settings.workspace.maps');
  const tc = useTranslations('common');
  const text = useText();
  const pages = useWorkspaceSettingsText();
  /** The batch actions of the feeds table. */
  const feedActions = useMemo(
    () =>
      onOffActions({ on: t('bulk.enable'), off: t('bulk.disable') }, (on, count) =>
        on ? t('bulk.feedsOnDetail') : t('bulk.feedsOffDetail', { count })
      ),
    [t],
  );
  // Links keep the policy picked (`?policy=`).
  const policyHref = usePolicyHref();
  const workspaceId = useParams().workspaceId as string;
  const router = useRouter();
  const search = useSearchParams();
  const forFeed = search?.get('for') ?? undefined;
  // A former link (`?feed=`, `?layer=`) opens the page it names.
  const legacy = !selectedFeed && !selectedLayer ? mapsSettingsLegacyPath(workspaceId, search) : null;
  useEffect(() => {
    if (legacy) router.replace(policyHref(legacy));
  }, [legacy, router, policyHref]);
  const {
    all, hidden, hiddenFeeds, canEdit, workspaceLayouts: feeds, feedLayers, loading, error, layerGroups,
  } = useMapLayers();
  const applyLayouts = useMapsStore((s) => s.applyLayouts);
  const loadLayouts = useMapsStore((s) => s.loadLayouts);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [tableError, setTableError] = useState<string | null>(null);
  const [notice, setNotice] = useState('');
  const permissions = useMapsPermissions(workspaceId, canEdit);
  const { confirm, dialog: confirmDialog } = useConfirm();

  // Fresh from the server whenever the page opens.
  useEffect(() => { if (workspaceId) void loadLayouts(workspaceId, true); }, [workspaceId, loadLayouts]);

  const go = (options: Parameters<typeof mapsSettingsPath>[1]) =>
    router.push(policyHref(mapsSettingsPath(workspaceId, options)), { scroll: false });
  const reload = () => loadLayouts(workspaceId, true);

  const layersByFeed = useMemo(() => {
    const map = new Map<string, WorkspaceFeedLayer[]>();
    for (const layer of feedLayers) map.set(layer.feed_id, [...(map.get(layer.feed_id) ?? []), layer]);
    return map;
  }, [feedLayers]);
  const layerRecord = (id: string) => feedLayers.find((layer) => layer.id === id) ?? null;
  const takenLayerIds = useMemo(() => new Set(all.map((e) => e.id)), [all]);

  // A table of switches: each change saved at once, and said (`done`).
  const run = async (id: string, action: () => Promise<unknown>, failure: string, done?: string) => {
    setBusyId(id); setTableError(null); setNotice('');
    try {
      await action();
      if (done) setNotice(done);
    } catch (e) {
      setTableError(errorText(e, failure));
    } finally { setBusyId(null); }
  };

  const toggleShown = (layer: WorkspaceFeedLayer) => run(layer.id, async () => {
    const result = await layoutsApi.setHidden(workspaceId, layer.id, !hidden.includes(layer.id));
    applyLayouts(workspaceId, { hidden: result.hidden });
  }, t('errors.layer'), t('notice.layer', { name: layer.title, state: hidden.includes(layer.id) ? 'shown' : 'hidden' }));

  const toggleFeedShown = (feedId: string, title: string) => run(`feed:${feedId}`, async () => {
    const result = await layoutsApi.setFeedHidden(workspaceId, feedId, !hiddenFeeds.includes(feedId));
    applyLayouts(workspaceId, { hiddenFeeds: result.hidden_feeds });
  }, t('errors.feed'), t('notice.feed', { name: title, state: hiddenFeeds.includes(feedId) ? 'on' : 'off' }));

  /** Show or hide `layers` (a feed's, selected), those that would change, one after the other. */
  const setLayersShown = (layers: WorkspaceFeedLayer[], shown: boolean) => {
    const changing = layers.filter((layer) => hidden.includes(layer.id) === shown);
    return run('layer:bulk', async () => {
      for (const layer of changing) {
        const result = await layoutsApi.setHidden(workspaceId, layer.id, !shown);
        applyLayouts(workspaceId, { hidden: result.hidden });
      }
    }, t('errors.layers', { state: shown ? 'shown' : 'hidden' }), t('notice.layers', { count: changing.length, state: shown ? 'shown' : 'hidden' }));
  };

  const setLayerColor = (layer: WorkspaceFeedLayer, color: string) => run(layer.id, async () => {
    const saved = await feedLayersApi.save(workspaceId, layer.id, { ...feedLayerDraft(layer), color });
    applyLayouts(workspaceId, { feedLayers: feedLayers.map((l) => (l.id === saved.id ? saved : l)) });
  }, t('errors.color'));

  const deleteLayer = async (layer: WorkspaceFeedLayer) => {
    const ok = await confirm({
      title: t('deleteLayer.title', { name: layer.title }),
      description: t('deleteLayer.description'),
      confirmLabel: tc('delete'),
      destructive: true,
    });
    if (!ok) return;
    await run(layer.id, async () => {
      await feedLayersApi.remove(workspaceId, layer.id);
      await reload();
      if (selectedLayer === layer.id) go({});
    }, t('errors.deleteLayer'));
  };

  const deleteFeed = async (feed: WorkspaceMapLayout) => {
    const count = layersByFeed.get(feed.id)?.length ?? 0;
    const ok = await confirm({
      title: t('deleteFeed.title', { name: feed.title }),
      description: t('deleteFeed.description', { count }),
      confirmLabel: tc('delete'),
      destructive: true,
    });
    if (!ok) return;
    await run(feed.id, async () => {
      await layoutsApi.remove(workspaceId, feed.id);
      await reload();
      if (selectedFeed === feed.id) go({});
    }, t('errors.deleteFeed'));
  };

  const catalogRestricted = mapsDeploymentRestrictsLayerCatalog();
  const ownFeeds = feeds.filter((feed) => !feed.shared_from);
  const backBar = <InstanceBack href={mapsSettingsPath(workspaceId)} label={pages.item('maps')} />;

  // ── Overview rows (read before an item's page returns: the table's hook comes first) ──
  const feedsById = new Map(feeds.map((feed) => [feed.id, feed]));
  // Every feed with its layers (records, built-ins, graph layers); a record whose layers are not
  // listed yet still gets its row. Deployment feeds this workspace may not use (e.g. set to "No
  // workspace") are listed after them, so their access can be given back.
  const { data: accessData, find: findAccess, names: accessNames } = permissions;
  const feedEntries = useMemo(() => {
    const rows = feedVisibilityRows(all, hiddenFeeds);
    for (const feed of feeds) {
      if (rows.some((row) => row.id === feed.id)) continue;
      rows.push({
        id: feed.id,
        title: feed.title,
        group: layoutGroup(feed),
        source: feedSourceOf(feed),
        layers: layersByFeed.get(feed.id)?.length ?? 0,
        shown: !hiddenFeeds.includes(feed.id),
        logoUrl: feed.logo_url,
      });
    }
    const unavailable = (accessData?.items ?? []).filter(
      (item) => item.kind === 'layout' && item.owner === '' && !feeds.some((feed) => feed.id === item.item_id),
    );
    return mapsFeedEntries({
      rows,
      unavailable,
      feedIds: new Set(feeds.map((feed) => feed.id)),
      canEdit,
      find: (itemId) => findAccess('layout', itemId),
      names: accessNames,
    });
  }, [all, hiddenFeeds, feeds, layersByFeed, accessData, findAccess, accessNames, canEdit]);
  // A page at a time: the search and the column filters reach every feed, and a change of them
  // goes back to the first page.
  const feedColumnList = useMemo(() => feedColumns(text), [text]);
  const feedTable = useSettingsTable({
    rows: feedEntries,
    columns: feedColumnList,
    cellValues: (entry: (typeof feedEntries)[number], column) => feedCellValues(entry, column, text),
    searchTexts: (entry: (typeof feedEntries)[number]) => feedSearchTexts(entry, text),
    sortValue: (entry: (typeof feedEntries)[number], column) => feedSortValue(entry, column, text),
    initialSort: 'group',
  });
  // The feeds checked for a batch change (the rows shown: select all takes those that switch).
  const feedSelection = useRowSelection(useMemo(() => feedTable.shown.map((entry) => entry.id), [feedTable.shown]));
  const bulkBusy = busyId === 'feed:bulk';
  /** The selected feeds an action fits: a feed of the workspace (not one it may not use). */
  const selectedFeeds = () => feedEntries.filter((entry) => feedSelection.selected.has(entry.id) && entry.row);
  /** Enable or disable every selected feed that would change, in one write. */
  const applyFeedsBulk = async (id: string) => {
    const on = id === 'on';
    const ids = selectedFeeds().filter((entry) => entry.shown !== on).map((entry) => entry.id);
    await run('feed:bulk', async () => {
      if (ids.length === 0) return;
      const result = await layoutsApi.setFeedsHidden(workspaceId, ids, !on);
      applyLayouts(workspaceId, { hiddenFeeds: result.hidden_feeds });
    }, t('errors.feeds', { state: on ? 'on' : 'off' }), t('notice.feeds', { count: ids.length, state: on ? 'on' : 'off' }));
  };
  const exportFeeds = (format: UsersExportFormat) => {
    const date = new Date().toISOString().slice(0, 10);
    downloadTableExport(
      feedExportHeaders(text),
      feedTable.shown.map((entry) => feedExportRow(entry, text)),
      format,
      `map_feeds_${date}`,
      t('exportSheet'),
    );
  };

  // ── One feed ──────────────────────────────────────────────────────────────
  if (selectedFeed) {
    const creating = selectedFeed === NEW;
    if (catalogRestricted && creating) { go({}); return null; }
    const feed = creating ? null : feeds.find((f) => f.id === selectedFeed) ?? null;
    return (
      <div className="space-y-6">
        {confirmDialog}
        {backBar}
        {tableError && <Notice tone="error"><span role="alert" className="whitespace-pre-line">{tableError}</span></Notice>}
        <StatusLine marker="maps-notice">{notice}</StatusLine>
        {loading && !creating && !feed ? (
          <Loading />
        ) : !creating && !feed ? (
          <EmptyState framed title={t('feedNotFound', { id: selectedFeed })} />
        ) : (
          <FeedPage
            key={selectedFeed}
            workspaceId={workspaceId}
            feed={feed}
            layers={feed ? layersByFeed.get(feed.id) ?? [] : []}
            takenIds={takenLayerIds}
            canEdit={canEdit}
            layerGroups={layerGroups}
            busyId={busyId}
            onSavedGeoJson={(layerId) => router.push(policyHref(mapsLayerPath(workspaceId, layerId)))}
            onSaved={async (saved) => {
              await reload();
              if (creating) go({ feed: saved.id });
            }}
            onDelete={(f) => void deleteFeed(f)}
            onEditLayer={(id) => go({ layer: id })}
            onNewLayer={(feedId) => go({ layer: NEW, forFeed: feedId })}
            onDeleteLayer={(layer) => void deleteLayer(layer)}
            onLayersChanged={reload}
            hidden={hidden}
            onToggleShown={(layer) => void toggleShown(layer)}
            onSetShown={setLayersShown}
            onColor={(layer, color) => void setLayerColor(layer, color)}
          />
        )}
      </div>
    );
  }

  // ── One layer ─────────────────────────────────────────────────────────────
  if (selectedLayer) {
    const creating = selectedLayer === NEW;
    const layer = creating ? null : layerRecord(selectedLayer);
    const siblings = layer ? layersByFeed.get(layer.feed_id)?.length ?? 0 : 0;
    const feed = layer ? feeds.find((f) => f.id === layer.feed_id) : undefined;
    const block = layer ? layerDeleteBlock(layer, siblings) : null;
    return (
      <div className="space-y-6">
        {confirmDialog}
        {backBar}
        {tableError && <Notice tone="error"><span role="alert" className="whitespace-pre-line">{tableError}</span></Notice>}
        {loading && !creating && !layer ? (
          <Loading />
        ) : !creating && !layer ? (
          <EmptyState framed title={t('layerNotFound', { id: selectedLayer })} />
        ) : (
          <>
            <InstanceHeader
              name={layer ? layer.title : t('newLayer')}
              id={layer ? layer.id : null}
              badge={<KindBadge>{t('layer.kind', { kind: layer ? (layer.system ? 'seeded' : 'layer') : 'draft' })}</KindBadge>}
              meta={
                layer
                  ? t('layer.meta', { feed: feed?.title ?? layer.feed_id, shared: layer.shared_from ? 'yes' : 'no' })
                  : t('layer.newMeta')
              }
              actions={
                layer ? (
                  <>
                    {feed && (
                      <Button variant="secondary" onClick={() => go({ feed: feed.id })}>
                        {t('layer.feedButton', { name: feed.title })}
                      </Button>
                    )}
                    <Button variant="secondary" onClick={() => window.open(mapsLayerPath(workspaceId, layer.id), '_self')}>
                      <MapIcon size={16} /> {t('openInMaps')}
                    </Button>
                    {canEdit && (
                      <Button
                        variant="destructive-ghost"
                        onClick={() => void deleteLayer(layer)}
                        disabled={Boolean(block) || busyId === layer.id}
                        title={block ? text(block) : undefined}
                      >
                        <Trash2 size={16} /> {tc('delete')}
                      </Button>
                    )}
                  </>
                ) : undefined
              }
            />
            {!canEdit && <Notice>{t('layer.readOnly')}</Notice>}
            <Card title={t('layer.card')}>
              <MapsFeedLayerForm
                key={selectedLayer}
                workspaceId={workspaceId}
                layer={layer}
                feeds={layer ? feeds.filter((f) => f.id === layer.feed_id) : ownFeeds}
                initialFeedId={forFeed}
                takenIds={takenLayerIds}
                canEdit={canEdit}
                onSaved={async (saved) => {
                  await reload();
                  if (creating) go({ layer: saved.id });
                }}
              />
            </Card>
          </>
        )}
      </div>
    );
  }

  // ── Overview ──────────────────────────────────────────────────────────────
  return (
    <div className="min-w-0 space-y-6">
      {confirmDialog}
      <SettingsPageHeader
        title={pages.item('maps')}
        // One total: how many feeds (the Enabled column says which are shown).
        badge={t('badge', { count: feedEntries.length })}
        description={t('description')}
        secondary={[settingsExportItem({ onExport: exportFeeds, disabled: feedTable.shown.length === 0 })]}
        actions={
          <>
            {catalogRestricted ? null : (
              <>
                <Button variant="secondary" onClick={() => go({ feed: NEW })}>
                  <Plus size={16} /> {t('newFeed')}
                </Button>
                <Button onClick={() => go({ layer: NEW })} disabled={ownFeeds.length === 0}>
                  <Plus size={16} /> {t('newLayer')}
                </Button>
              </>
            )}
          </>
        }
      />

      {error && <Notice tone="error"><span role="alert">{error}</span></Notice>}
      {permissions.error && <Notice tone="error"><span role="alert">{permissions.error}</span></Notice>}
      {tableError && <Notice tone="error"><span role="alert" className="whitespace-pre-line">{tableError}</span></Notice>}
      <StatusLine marker="maps-notice">{notice}</StatusLine>
      {!canEdit && !loading && <Notice>{t('readOnly')}</Notice>}

      {/* Every deployment feed and basemap, or those named (#1935). */}
      <MapsAccessModePanel workspaceId={workspaceId} canEdit={canEdit} />

      <Card
        title={t('feeds.title')}
        description={t('feeds.description')}
      >
        <SettingsTableToolbar
          className="mb-3"
          search={feedTable.search}
          onSearchChange={feedTable.setSearch}
          searchPlaceholder={t('feeds.searchPlaceholder')}
          // No count above the search: the badge says how many, the pager how many are shown.
          meta={<SettingsTableClear table={feedTable} />}
        />
        {canEdit && (
          <div className="mb-3">
            <BulkBar
              selection={feedSelection}
              noun={t('bulk.feed')}
              plural={t('bulk.feeds')}
              actions={feedActions}
              onApply={applyFeedsBulk}
              skippedFor={() => feedSelection.selected.size - selectedFeeds().length}
              change={t('bulk.change')}
              disabled={bulkBusy}
            />
          </div>
        )}
        <div className="org-settings-users-table-wrap">
          <table className="org-settings-users-table table-fixed">
            <SettingsTableHead
              table={feedTable}
              leading={
                <SelectAllCell
                  selection={feedSelection}
                  keys={feedTable.shown.filter((entry) => entry.row).map((entry) => entry.id)}
                  noun={t('bulk.feed')}
                  disabled={!canEdit || bulkBusy}
                />
              }
              trailing={<th className="w-24" aria-label={tc('actions')} />}
            />
            <tbody>
              {loading && !feedEntries.length && (
                <tr><td colSpan={feedColumnList.length + 2} className="text-muted-foreground"><Loader2 size={14} className="me-2 inline animate-spin" />{tc('loading')}</td></tr>
              )}
              {!loading && feedEntries.length === 0 && (
                <tr><td colSpan={feedColumnList.length + 2} className="org-settings-users-no-match">{t('feeds.empty')}</td></tr>
              )}
              {!loading && feedEntries.length > 0 && feedTable.shown.length === 0 && (
                <SettingsTableNoMatch colSpan={feedColumnList.length + 2} noun={t('bulk.feeds')} />
              )}
              {feedTable.paged.pageRows.map(({ row, unavailable: item }) => {
                if (item) {
                  return (
                    <tr key={`unavailable:${item.item_id}`} data-feed={item.item_id}>
                      <SelectRowCell selection={feedSelection} rowKey={item.item_id} label={item.title} disabled />
                      <td className="max-w-0">
                        <div dir="auto" className="truncate font-medium text-muted-foreground own-direction" title={item.title}>{item.title}</div>
                        <div className="truncate text-xs text-muted-foreground">
                          <Ltr className="inline-block max-w-full truncate align-bottom font-mono">{item.item_id}</Ltr> · {t('feeds.unavailable')}
                        </div>
                      </td>
                      <td className="text-muted-foreground">—</td>
                      <td className="text-muted-foreground">—</td>
                      <td className="max-w-0 text-xs">
                        <MapsAccessCell workspaceId={workspaceId} kind="layout" itemId={item.item_id} permissions={permissions} />
                      </td>
                      <td className="text-muted-foreground">—</td>
                      <td />
                    </tr>
                  );
                }
                if (!row) return null;
                const feed = feedsById.get(row.id);
                const logo = resolveMapsPinImageUrl(row.logoUrl);
                const busy = busyId === `feed:${row.id}`;
                const editable = Boolean(feed && !feed.shared_from);
                return (
                  <tr
                    key={row.id}
                    data-feed={row.id}
                    onClick={feed ? () => go({ feed: feed.id }) : undefined}
                    className={cn(feed && 'cursor-pointer')}
                  >
                    <SelectRowCell selection={feedSelection} rowKey={row.id} label={row.title} disabled={!canEdit || bulkBusy} />
                    <td className="max-w-0">
                      <div className={cn('flex min-w-0 items-center gap-2', !row.shown && 'text-muted-foreground')}>
                        {logo ? (
                          // eslint-disable-next-line @next/next/no-img-element -- feed logo (API or https)
                          <img src={logo} alt="" width={14} height={14} className="shrink-0" />
                        ) : null}
                        <span dir="auto" className="truncate font-medium own-direction" title={row.title}>{row.title}</span>
                      </div>
                      <div className="truncate text-xs text-muted-foreground">
                        <Ltr className="inline-block max-w-full truncate align-bottom font-mono">{row.id}</Ltr>
                        {' · '}{text(feedSourceLabel(row.source))}
                        {feed?.system ? ` · ${t('seeded')}` : ''}{feed?.shared_from ? ` · ${t('shared')}` : ''}
                      </div>
                    </td>
                    <td className="max-w-0 truncate text-muted-foreground" title={row.group}>{row.group}</td>
                    <td className="text-muted-foreground">{row.layers}</td>
                    <td className="max-w-0 text-xs" onClick={(e) => e.stopPropagation()}>
                      {feed && canEdit ? (
                        <MapsAccessCell workspaceId={workspaceId} kind="layout" itemId={feed.id} permissions={permissions} />
                      ) : (
                        <span className="text-muted-foreground" title={feed ? undefined : t('builtIn')}>
                          {feed ? '—' : t('access.allWorkspaces')}
                        </span>
                      )}
                    </td>
                    <td onClick={(e) => e.stopPropagation()}>
                      <span className="inline-flex items-center gap-2">
                        <Checkbox
                          checked={row.shown}
                          disabled={!canEdit || busy}
                          onCheckedChange={() => void toggleFeedShown(row.id, row.title)}
                          aria-label={t('enabledLabel', { name: row.title })}
                        />
                        {busy && <Loader2 size={12} className="animate-spin text-muted-foreground" />}
                      </span>
                    </td>
                    <td onClick={(e) => e.stopPropagation()}>
                      {feed ? (
                        <span className="inline-flex items-center gap-1">
                          <Button variant="ghost" size="icon" onClick={() => go({ feed: feed.id })} aria-label={t('editLabel', { name: feed.title })} title={canEdit ? tc('edit') : tc('view')}>
                            <Pencil size={14} />
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon"
                            disabled={!canEdit || !editable || feed.system || busyId === feed.id}
                            onClick={() => void deleteFeed(feed)}
                            aria-label={tc('deleteNamed', { name: feed.title })}
                            title={text(feed.system ? SEEDED_FEED_HINT : !editable ? SHARED_HINT : msg('settings.workspace.maps.hints.deleteFeed'))}
                          >
                            <Trash2 size={14} />
                          </Button>
                        </span>
                      ) : null}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <TablePager total={feedTable.shown.length} paged={feedTable.paged} />
      </Card>

      <MapsSettingsBasemapsSection workspaceId={workspaceId} canEdit={canEdit} permissions={permissions} />
    </div>
  );
}

function FeedPage({
  workspaceId,
  feed,
  layers,
  takenIds,
  canEdit,
  layerGroups,
  busyId,
  onSaved,
  onSavedGeoJson,
  onDelete,
  onEditLayer,
  onNewLayer,
  onDeleteLayer,
  onLayersChanged,
  hidden,
  onToggleShown,
  onSetShown,
  onColor,
}: {
  workspaceId: string;
  feed: WorkspaceMapLayout | null;
  layers: WorkspaceFeedLayer[];
  takenIds: Set<string>;
  canEdit: boolean;
  layerGroups: readonly string[];
  busyId: string | null;
  onSaved: (feed: WorkspaceMapLayout) => void;
  onSavedGeoJson: (layerId: string) => void;
  onDelete: (feed: WorkspaceMapLayout) => void;
  onEditLayer: (layerId: string) => void;
  onNewLayer: (feedId: string) => void;
  onDeleteLayer: (layer: WorkspaceFeedLayer) => void;
  onLayersChanged: () => Promise<void>;
  hidden: string[];
  onToggleShown: (layer: WorkspaceFeedLayer) => void;
  /** Show or hide the layers selected, asked first. */
  onSetShown: (layers: WorkspaceFeedLayer[], shown: boolean) => Promise<void>;
  onColor: (layer: WorkspaceFeedLayer, color: string) => void;
}) {
  const t = useTranslations('settings.workspace.maps');
  const tc = useTranslations('common');
  const text = useText();
  /** The batch actions of a feed's layers. */
  const layerActions = useMemo(
    () => onOffActions({ on: tc('show'), off: tc('hide') }, (on) => (on ? t('bulk.layersOnDetail') : t('bulk.layersOffDetail'))),
    [t, tc],
  );
  const isNew = feed === null;
  const shared = Boolean(feed?.shared_from);
  const { types } = useFeedTypes(workspaceId, feed);
  const [adding, setAdding] = useState<string | null>(null);
  const [addError, setAddError] = useState<string | null>(null);
  const layerRows = useMemo(() => mapsLayerEntries(layers, hidden), [layers, hidden]);
  const layerColumnList = useMemo(() => layerColumns(text), [text]);
  const layerTable = useSettingsTable({
    rows: layerRows,
    columns: layerColumnList,
    cellValues: (layer: (typeof layerRows)[number], column) => layerCellValues(layer, column, text),
    searchTexts: (layer: (typeof layerRows)[number]) => layerSearchTexts(layer, text),
    sortValue: (layer: (typeof layerRows)[number], column) => layerSortValue(layer, column, text),
    initialSort: 'order',
  });
  // The layers checked for a batch change (the rows shown: select all takes them).
  const layerSelection = useRowSelection(useMemo(() => layerTable.shown.map((layer) => layer.id), [layerTable.shown]));
  const layerBusy = busyId === 'layer:bulk';

  // Feature types no layer of this feed lists yet (a layer with no types already shows them all).
  const covered = new Set(layers.flatMap((layer) => layer.class_labels));
  const showsAll = layers.some((layer) => layer.class_labels.length === 0);
  const uncovered = (types ?? []).filter((t) => !covered.has(t.label));

  const addTypeLayer = async (label: string) => {
    if (!feed) return;
    setAdding(label); setAddError(null);
    let id = slugifyLayerId(`${feed.id}-${label}`);
    for (let n = 2; takenIds.has(id); n += 1) id = slugifyLayerId(`${feed.id}-${label}-${n}`);
    try {
      await feedLayersApi.save(workspaceId, id, {
        feed_id: feed.id,
        title: label,
        description: '',
        color: feed.color,
        icon: facilityClassIcon(label) ?? '',
        order: 100 + layers.length,
        class_labels: [label],
      });
      await onLayersChanged();
    } catch (e) {
      setAddError(errorText(e, t('errors.addLayer')));
    } finally { setAdding(null); }
  };

  const initialGroup = feed ? layoutGroup(feed) : DEFAULT_LAYER_GROUP;

  return (
    <div className="space-y-6">
      <InstanceHeader
        name={feed ? feed.title : t('newFeed')}
        id={feed ? feed.id : null}
        badge={
          <KindBadge>
            {feed
              ? t('feed.kind', { seeded: feed.system ? 'yes' : 'no', source: text(feedSourceLabel(feedSourceOf(feed))) })
              : t('draft')}
          </KindBadge>
        }
        meta={t('feed.meta', { state: isNew ? 'new' : shared ? 'shared' : feed!.system ? 'seeded' : 'own' })}
        actions={
          feed ? (
            <>
              <Button variant="secondary" onClick={() => window.open(mapsPath(workspaceId, layers.map((l) => l.id)), '_self')}>
                <MapIcon size={16} /> {t('openInMaps')}
              </Button>
              {canEdit && (
                <Button
                  variant="destructive-ghost"
                  onClick={() => onDelete(feed)}
                  disabled={feed.system || shared || busyId === feed.id}
                  title={text(feed.system ? SEEDED_FEED_HINT : shared ? SHARED_HINT : msg('settings.workspace.maps.hints.deleteFeed'))}
                >
                  <Trash2 size={16} /> {tc('delete')}
                </Button>
              )}
            </>
          ) : undefined
        }
      />

      {!canEdit && <Notice>{t('feed.readOnly')}</Notice>}

      <Card title={t('feed.card')}>
        <MapsLayerEditorForm
          key={feed?.id ?? 'new'}
          variant="page"
          workspaceId={workspaceId}
          takenIds={takenIds}
          layerGroups={layerGroups}
          canEdit={canEdit && !shared}
          workspaceLayout={feed}
          initialGroup={initialGroup}
          initialSource="feed"
          onSavedWorkspace={onSaved}
          onSavedGeoJson={onSavedGeoJson}
        />
      </Card>

      {feed ? (
        <Card
          title={t('columns.layers')}
          actions={canEdit && !shared ? (
            <Button variant="secondary" onClick={() => onNewLayer(feed.id)}>
              <Plus size={16} /> {t('newLayer')}
            </Button>
          ) : undefined}
        >
          <SettingsTableToolbar
            className="mb-3"
            search={layerTable.search}
            onSearchChange={layerTable.setSearch}
            searchPlaceholder={t('layers.searchPlaceholder')}
            meta={<SettingsTableClear table={layerTable} />}
          />
          {canEdit && (
            <div className="mb-3">
              <BulkBar
                selection={layerSelection}
                noun={t('bulk.layer')}
                plural={t('bulk.layers')}
                actions={layerActions}
                onApply={(id) => onSetShown(layers.filter((layer) => layerSelection.selected.has(layer.id)), id === 'on')}
                change={t('bulk.change')}
                disabled={layerBusy}
              />
            </div>
          )}
          <div className="org-settings-users-table-wrap">
            <table className="org-settings-users-table table-fixed">
              <SettingsTableHead
                table={layerTable}
                leading={
                  <SelectAllCell
                    selection={layerSelection}
                    keys={layerTable.shown.map((layer) => layer.id)}
                    noun={t('bulk.layer')}
                    disabled={!canEdit || layerBusy}
                  />
                }
                trailing={canEdit ? <th className="w-24" aria-label={tc('actions')} /> : undefined}
              />
              <tbody>
                {layerRows.length > 0 && layerTable.shown.length === 0 && (
                  <SettingsTableNoMatch colSpan={layerColumnList.length + (canEdit ? 2 : 1)} noun={t('bulk.layers')} />
                )}
                {layerTable.paged.pageRows.map((layer) => {
                  const Icon = mapsIconMap[layer.icon] ?? null;
                  const block = layerDeleteBlock(layer, layers.length);
                  return (
                    <tr key={layer.id} data-layer={layer.id} onClick={() => onEditLayer(layer.id)} className="cursor-pointer">
                      <SelectRowCell selection={layerSelection} rowKey={layer.id} label={layer.title} disabled={!canEdit || layerBusy} />
                      <td className="max-w-0">
                        <span className="inline-flex min-w-0 items-center gap-2">
                          <span className="flex h-6 w-6 shrink-0 items-center justify-center text-white" style={{ background: layer.color }}>
                            {Icon ? <Icon size={14} aria-hidden /> : null}
                          </span>
                          <span className="min-w-0">
                            <span dir="auto" className="block truncate font-medium own-direction">{layer.title}</span>
                            <span className="block truncate font-mono text-xs text-muted-foreground"><Ltr>{layer.id}</Ltr>{layer.system ? ` · ${t('seeded')}` : ''}</span>
                          </span>
                        </span>
                      </td>
                      <td className="max-w-0 truncate text-muted-foreground" title={layer.class_labels.join(', ')}>
                        {layer.class_labels.length ? layer.class_labels.join(', ') : text(EVERY_FEATURE)}
                      </td>
                      <td className="text-muted-foreground">{layer.order}</td>
                      <td onClick={(e) => e.stopPropagation()}>
                        {canEdit && !shared ? (
                          <LayerColorInput
                            color={layer.color}
                            label={t('colorLabel', { name: layer.title })}
                            title={layer.color}
                            onCommit={(next) => onColor(layer, next)}
                          />
                        ) : (
                          <span className="inline-block h-4 w-4 border border-border" style={{ background: layer.color }} aria-label={layer.color} />
                        )}
                      </td>
                      <td onClick={(e) => e.stopPropagation()}>
                        <span className="inline-flex items-center gap-2">
                          <Checkbox
                            checked={layer.shown}
                            disabled={!canEdit || busyId === layer.id}
                            onCheckedChange={() => onToggleShown(layer)}
                            aria-label={t('shownLabel', { name: layer.title })}
                          />
                          {busyId === layer.id && <Loader2 size={12} className="animate-spin text-muted-foreground" />}
                        </span>
                      </td>
                      {canEdit && (
                        <td onClick={(e) => e.stopPropagation()}>
                          <span className="inline-flex items-center gap-1">
                            <Button variant="ghost" size="icon" onClick={() => onEditLayer(layer.id)} aria-label={t('editLabel', { name: layer.title })} title={tc('edit')}>
                              <Pencil size={14} />
                            </Button>
                            <Button
                              variant="ghost"
                              size="icon"
                              disabled={Boolean(block) || busyId === layer.id}
                              onClick={() => onDeleteLayer(layer)}
                              aria-label={tc('deleteNamed', { name: layer.title })}
                              title={block ? text(block) : tc('delete')}
                            >
                              <Trash2 size={14} />
                            </Button>
                          </span>
                        </td>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <TablePager total={layerTable.shown.length} paged={layerTable.paged} />

          {canEdit && !shared && hasFeatureTypes(feed) && uncovered.length > 0 ? (
            <div className="mt-4 space-y-2">
              <p className="text-sm text-muted-foreground">
                {t('layers.uncovered', { all: showsAll ? 'yes' : 'no' })}
              </p>
              {addError ? <Notice tone="error">{addError}</Notice> : null}
              <div className="flex flex-wrap gap-2">
                {uncovered.map((t) => (
                  <Button key={t.label} variant="secondary" size="sm" disabled={adding !== null} onClick={() => void addTypeLayer(t.label)}>
                    {adding === t.label ? <Loader2 size={12} className="animate-spin" /> : <Plus size={12} />}
                    {t.label} <span className="text-muted-foreground">({t.count})</span>
                  </Button>
                ))}
              </div>
            </div>
          ) : null}
        </Card>
      ) : null}
    </div>
  );
}

/** Color swatch that saves once the pick settles (the native input fires on every drag step). */
function LayerColorInput({
  color,
  label,
  title,
  onCommit,
}: {
  color: string;
  label: string;
  title: string;
  onCommit: (color: string) => void;
}) {
  const [value, setValue] = useState(color);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => setValue(color), [color]);
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);
  return (
    <input
      type="color"
      className="h-6 w-8 cursor-pointer border border-border bg-transparent p-0"
      value={value}
      aria-label={label}
      title={title}
      onChange={(e) => {
        const next = e.target.value;
        setValue(next);
        if (timer.current) clearTimeout(timer.current);
        timer.current = setTimeout(() => { if (next !== color) onCommit(next); }, 400);
      }}
    />
  );
}
