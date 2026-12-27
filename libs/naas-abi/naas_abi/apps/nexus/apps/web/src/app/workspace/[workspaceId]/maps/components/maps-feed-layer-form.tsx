'use client';

import { useEffect, useMemo, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, useText, type Message, type Text } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input, Select } from '@/components/ui/input';
import { cn } from '@/lib/utils';
import { getAuthHeader } from '@/stores/auth';
import { mapsCustomFeedUrl } from '../lib/datasets';
import {
  LayoutApiError,
  feedLayerDraft,
  feedLayersApi,
  type FeedLayerDraft,
} from '../lib/layouts-api';
import {
  hasFeatureTypes,
  isFeedLayout,
  isStoredFeed,
  type WorkspaceFeedLayer,
  type WorkspaceMapLayout,
} from '../lib/layouts';
import { useMapsStore, workspaceLayoutsOf } from '@/stores/maps';
import { fetchMapsFeedPins } from '../lib/maps-feed';
import { collectClassLabels } from '../lib/maps-layer-class-styles';
import { MapsIconGallery } from './maps-icon-gallery';
import { Notice } from '@/components/ui/notice';

const ID_PATTERN = /^[a-z0-9][a-z0-9-]{0,47}$/;

export function slugifyLayerId(text: string): string {
  return text
    .trim()
    .toLowerCase()
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 48);
}

/**
 * Feature types (pin classLabel) in a feed's live data, with counts. API feeds
 * only: SPARQL feeds have no feature types (every pin belongs to every layer).
 */
export function useFeedTypes(workspaceId: string, feed: WorkspaceMapLayout | null | undefined) {
  const text = useText();
  const [state, setState] = useState<{ types: { label: string; count: number }[] | null; error: Text | null }>(
    { types: null, error: null },
  );
  // Stored feeds: read one of the feed's objects whole (`all`); API feeds: the feed.
  const storedLayerId = useMapsStore((s) => {
    if (!feed || !isStoredFeed(feed)) return null;
    const layers = workspaceLayoutsOf(s, workspaceId).feedLayers.filter(
      (layer) => layer.feed_id === feed.id && layer.storage_path,
    );
    return layers.sort((a, b) => a.order - b.order)[0]?.id ?? null;
  });
  const url = !feed || !workspaceId
    ? null
    : isFeedLayout(feed)
      ? mapsCustomFeedUrl(feed.id, workspaceId)
      : storedLayerId
        ? feedLayersApi.dataUrl(workspaceId, storedLayerId, { all: true })
        : null;
  useEffect(() => {
    if (!url) {
      setState({ types: [], error: null });
      return;
    }
    const controller = new AbortController();
    setState({ types: null, error: null });
    fetchMapsFeedPins(url, controller.signal, getAuthHeader())
      .then((result) => setState({ types: collectClassLabels(result.pins), error: null }))
      .catch((e: unknown) => {
        if (!controller.signal.aborted) {
          setState({ types: [], error: e instanceof Error ? e.message : msg('maps.feedCanvas.unavailable') });
        }
      });
    return () => controller.abort();
  }, [url]);
  // `error` stays a string (Settings › Maps reads this hook too), in the page's language.
  return { types: state.types, error: state.error === null ? null : text(state.error) };
}

/** The API's errors as it sent them, else ours. */
function apiErrorText(error: unknown, fallback: Message): Text {
  if (error instanceof LayoutApiError && error.errors.length) return error.errors.join('\n');
  return error instanceof Error ? error.message : fallback;
}

/** Settings → Maps layer editor: a view on one feed (title, feed, feature types, color, icon, order). */
export function MapsFeedLayerForm({
  workspaceId,
  layer,
  feeds,
  initialFeedId,
  takenIds,
  canEdit,
  onSaved,
}: {
  workspaceId: string;
  /** Null when creating. */
  layer: WorkspaceFeedLayer | null;
  /** Feeds the layer can draw from (this workspace's own). */
  feeds: WorkspaceMapLayout[];
  initialFeedId?: string;
  takenIds: ReadonlySet<string>;
  canEdit: boolean;
  onSaved: (layer: WorkspaceFeedLayer) => void;
}) {
  const t = useTranslations('maps.feedLayer');
  const tc = useTranslations('common');
  const text = useText();
  const isNew = layer === null;
  const startFeed = feeds.find((f) => f.id === (layer?.feed_id ?? initialFeedId)) ?? feeds[0];
  const [draft, setDraft] = useState<FeedLayerDraft>(() =>
    layer
      ? feedLayerDraft(layer)
      : {
          feed_id: startFeed?.id ?? '',
          title: '',
          description: '',
          color: startFeed?.color ?? '#2563eb',
          icon: '',
          order: 100,
          class_labels: [],
        },
  );
  const [id, setId] = useState(layer?.id ?? '');
  const [idTouched, setIdTouched] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Text | null>(null);
  const readOnly = !canEdit || busy || Boolean(layer?.shared_from);
  const feed = feeds.find((f) => f.id === draft.feed_id) ?? null;
  const { types, error: typesError } = useFeedTypes(workspaceId, feed);
  const set = <K extends keyof FeedLayerDraft>(key: K, value: FeedLayerDraft[K]) =>
    setDraft((current) => ({ ...current, [key]: value }));

  useEffect(() => {
    if (!isNew || idTouched) return;
    setId(slugifyLayerId(`${draft.feed_id}-${draft.title || 'layer'}`));
  }, [isNew, idTouched, draft.feed_id, draft.title]);

  // Selected types first (even if not in the live data), then the rest of the feed.
  const typeRows = useMemo(() => {
    const rows = new Map<string, number | undefined>();
    for (const label of draft.class_labels) rows.set(label, undefined);
    for (const type of types ?? []) rows.set(type.label, type.count);
    return [...rows].map(([label, count]) => ({ label, count }));
  }, [draft.class_labels, types]);

  const toggleType = (label: string, on: boolean) =>
    set(
      'class_labels',
      on ? [...draft.class_labels, label] : draft.class_labels.filter((value) => value !== label),
    );

  const save = async () => {
    const layerId = id.trim();
    if (!draft.title.trim()) return setError(msg('maps.layerEditor.titleRequired'));
    if (!draft.feed_id) return setError(msg('maps.feedLayer.pickFeed'));
    if (isNew && !ID_PATTERN.test(layerId)) return setError(msg('maps.feedLayer.idFormat'));
    if (isNew && takenIds.has(layerId)) return setError(msg('maps.feedLayer.idTaken', { id: layerId }));
    setBusy(true);
    setError(null);
    try {
      onSaved(await feedLayersApi.save(workspaceId, layerId, draft));
    } catch (e) {
      setError(apiErrorText(e, msg('maps.layerEditor.saveFailed')));
    } finally {
      setBusy(false);
    }
  };

  if (isNew && feeds.length === 0) {
    return <Notice>{t('noFeeds')}</Notice>;
  }

  return (
    <div className="maps-new-layer-form space-y-4">
      {error ? (
        <Notice tone="error">
          <span role="alert" className="whitespace-pre-line">{text(error)}</span>
        </Notice>
      ) : null}
      <div className="grid gap-4 md:grid-cols-2">
        <label className="maps-new-layer-form__field">
          <span>{t('title')}</span>
          <Input value={draft.title} disabled={readOnly} onChange={(e) => set('title', e.target.value)} placeholder={t('titlePlaceholder')} />
        </label>
        <label className="maps-new-layer-form__field">
          <span>{t('feed')}</span>
          <Select
            value={draft.feed_id}
            disabled={readOnly || !isNew}
            onChange={(e) => {
              set('feed_id', e.target.value);
              set('class_labels', []);
            }}
            title={isNew ? undefined : t('feedLocked')}
          >
            {feeds.map((f) => (
              <option key={f.id} value={f.id}>
                {f.title}
              </option>
            ))}
          </Select>
        </label>
        {isNew ? (
          <label className="maps-new-layer-form__field">
            <span>{t('id')}</span>
            <Input
              value={id}
              disabled={readOnly}
              dir="ltr"
              className="font-mono"
              spellCheck={false}
              onChange={(e) => {
                setIdTouched(true);
                setId(e.target.value.trim().toLowerCase());
              }}
            />
            <span className="maps-new-layer-form__hint-block">{t('idHint')}</span>
          </label>
        ) : null}
        <label className="maps-new-layer-form__field">
          <span>{t('order')}</span>
          <Input
            type="number"
            value={draft.order}
            disabled={readOnly}
            onChange={(e) => set('order', Number.parseInt(e.target.value, 10) || 0)}
          />
          <span className="maps-new-layer-form__hint-block">{t('orderHint')}</span>
        </label>
        <label className="maps-new-layer-form__field md:col-span-2">
          <span>{tc('description')}</span>
          <Input value={draft.description} disabled={readOnly} onChange={(e) => set('description', e.target.value)} placeholder={tc('optional')} />
        </label>
      </div>

      <div className="maps-new-layer-form__field">
        <span>{t('types')}</span>
        <span className="maps-new-layer-form__hint-block">
          {t.rich('typesHint', { field: 'classLabel', code: (chunks) => <code>{chunks}</code> })}
        </span>
        {feed && !hasFeatureTypes(feed) ? (
          <p className="text-xs text-muted-foreground">{t('sparqlNoTypes')}</p>
        ) : types === null ? (
          <p className="text-xs text-muted-foreground">
            <Loader2 size={12} className="me-1 inline animate-spin" />
            {t('reading')}
          </p>
        ) : (
          <>
            {typesError ? <p className="text-xs text-destructive">{t('readFailed', { error: typesError })}</p> : null}
            {typeRows.length === 0 ? (
              <p className="text-xs text-muted-foreground">{t('noTypes')}</p>
            ) : (
              <div className="grid gap-1 sm:grid-cols-2">
                {typeRows.map(({ label, count }) => (
                  <label key={label} className={cn('flex items-center gap-2 text-sm', readOnly && 'opacity-70')}>
                    <Checkbox
                      checked={draft.class_labels.includes(label)}
                      disabled={readOnly}
                      onCheckedChange={(on) => toggleType(label, on === true)}
                      aria-label={label}
                    />
                    <span dir="auto" className="truncate own-direction">{label}</span>
                    <span className="text-xs text-muted-foreground">{count ?? '—'}</span>
                  </label>
                ))}
              </div>
            )}
          </>
        )}
      </div>

      <div className="maps-new-layer-form__row">
        <label className="maps-new-layer-form__field">
          <span>{t('color')}</span>
          <Input
            type="color"
            value={draft.color}
            disabled={readOnly}
            onChange={(e) => set('color', e.target.value)}
            className="maps-new-layer-form__color"
          />
          <span className="maps-new-layer-form__hint-block">{t('colorHint')}</span>
        </label>
      </div>

      <div className="maps-new-layer-form__field">
        <span>{t('icon')}</span>
        <label className="flex items-center gap-2 text-sm">
          <Checkbox
            checked={!draft.icon}
            disabled={readOnly}
            onCheckedChange={(on) => set('icon', on === true ? '' : feed?.icon || 'MapPin')}
          />
          {t('useFeedLogo')}
        </label>
        {draft.icon ? <MapsIconGallery value={draft.icon} onChange={(icon) => set('icon', icon)} /> : null}
      </div>

      {canEdit && !layer?.shared_from ? (
        <div className="flex gap-2">
          <Button onClick={() => void save()} disabled={busy}>
            {busy ? <Loader2 size={14} className="animate-spin" /> : null}
            {isNew ? t('create') : t('save')}
          </Button>
        </div>
      ) : null}
    </div>
  );
}
