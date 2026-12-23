'use client';

import { useEffect, useMemo, useState } from 'react';
import { useFormatter, useTranslations } from 'next-intl';
import { fileSize } from '@/i18n/format';
import { msg, useText, type Message, type Text } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Input, Select } from '@/components/ui/input';
import { useMapsStore } from '@/stores/maps';
import {
  BASEMAP_PREVIEW_MAX_BYTES,
  BASEMAP_PREVIEW_TYPES,
  basemapsApi,
  type BasemapCategory,
  type BasemapPalette,
  type BasemapRenderer,
  type WorkspaceBasemap,
} from '../lib/basemaps-api';
import { LayoutApiError } from '../lib/layouts-api';

type Template = 'countries' | 'palette' | 'geojson' | 'tile';

/** Styles offered, in order; labels and hints: `maps.newBasemap.templates`. */
const TEMPLATES: readonly Template[] = ['countries', 'palette', 'geojson', 'tile'];

const CATEGORIES: readonly BasemapCategory[] = ['standard', 'organization', 'custom'];

const DEFAULT_PALETTE: Required<BasemapPalette> = {
  fill: '#e2e8f0',
  stroke: '#ffffff',
  background: '#ffffff',
};

function slugifyBasemapId(title: string): string {
  const slug = title
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 40);
  return slug || 'basemap';
}

function templateOf(renderer: BasemapRenderer | undefined): Template {
  if (!renderer) return 'palette';
  if (renderer.kind === 'tile') return 'tile';
  if (renderer.kind === 'geojson') return 'geojson';
  return renderer.palette ? 'palette' : 'countries';
}

/** The API's errors as it sent them, else ours. */
function apiErrorText(error: unknown, fallback: Message): Text {
  if (error instanceof LayoutApiError && error.errors.length) return error.errors.join('\n');
  return error instanceof Error ? error.message : fallback;
}

/**
 * Create or edit a workspace basemap (Settings → Maps and File → New basemap).
 * Everything is saved to `/api/maps/basemaps`, preview image included.
 */
export function MapsNewBasemapModal({
  open,
  onClose,
  workspaceId,
  takenIds,
  basemap = null,
  onCreated,
}: {
  open: boolean;
  onClose: () => void;
  workspaceId: string;
  takenIds: ReadonlySet<string>;
  /** Edit this basemap instead of creating one. */
  basemap?: WorkspaceBasemap | null;
  onCreated?: (basemapId: string) => void;
}) {
  const t = useTranslations('maps.newBasemap');
  const tc = useTranslations('common');
  const tCategory = useTranslations('maps.basemapsSettings.category');
  const text = useText();
  const format = useFormatter();
  const loadLayouts = useMapsStore((s) => s.loadLayouts);
  const editing = basemap !== null;
  const [title, setTitle] = useState('');
  const [category, setCategory] = useState<BasemapCategory>('custom');
  const [order, setOrder] = useState(100);
  const [template, setTemplate] = useState<Template>('palette');
  const [palette, setPalette] = useState<Required<BasemapPalette>>(DEFAULT_PALETTE);
  const [geoJsonRaw, setGeoJsonRaw] = useState('');
  const [tileUrl, setTileUrl] = useState('');
  const [attribution, setAttribution] = useState('');
  const [preview, setPreview] = useState<File | null>(null);
  const [error, setError] = useState<Text | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    const renderer = basemap?.renderer;
    setTitle(basemap?.title ?? '');
    setCategory(basemap?.category ?? 'custom');
    setOrder(basemap?.order ?? 100);
    setTemplate(templateOf(renderer));
    setPalette({
      ...DEFAULT_PALETTE,
      ...(renderer && renderer.kind !== 'tile' ? renderer.palette : {}),
    });
    setGeoJsonRaw(
      renderer?.kind === 'geojson' ? JSON.stringify(renderer.feature_collection, null, 2) : '',
    );
    setTileUrl(renderer?.kind === 'tile' ? renderer.url : '');
    setAttribution(renderer?.kind === 'tile' ? renderer.attribution ?? '' : '');
    setPreview(null);
    setError(null);
    setBusy(false);
  }, [open, basemap]);

  const basemapId = useMemo(() => {
    if (basemap) return basemap.id;
    const base = slugifyBasemapId(title || 'basemap');
    if (!takenIds.has(base)) return base;
    let n = 2;
    while (takenIds.has(`${base}-${n}`)) n += 1;
    return `${base}-${n}`;
  }, [basemap, title, takenIds]);

  if (!open) return null;

  const buildRenderer = (): BasemapRenderer | Message => {
    if (template === 'countries') return { kind: 'countries' };
    if (template === 'palette') {
      const previous = basemap?.renderer.kind === 'countries' ? basemap.renderer : undefined;
      return { kind: 'countries', palette, stroke_width: previous?.stroke_width ?? 0.5 };
    }
    if (template === 'tile') {
      const previous = basemap?.renderer.kind === 'tile' ? basemap.renderer : undefined;
      return {
        ...(previous ?? {}),
        kind: 'tile',
        url: tileUrl.trim(),
        attribution: attribution.trim(),
        ...(tileUrl.includes('{s}') && !previous?.subdomains ? { subdomains: ['a', 'b', 'c'] } : {}),
      };
    }
    try {
      const parsed = JSON.parse(geoJsonRaw) as GeoJSON.FeatureCollection;
      if (parsed.type !== 'FeatureCollection' || !Array.isArray(parsed.features)) {
        return msg('maps.newBasemap.notFeatureCollection');
      }
      return { kind: 'geojson', feature_collection: parsed };
    } catch {
      return msg('maps.newBasemap.invalidGeoJson');
    }
  };

  const onPickPreview = (file: File | null) => {
    setError(null);
    if (!file) return setPreview(null);
    if (!(BASEMAP_PREVIEW_TYPES as readonly string[]).includes(file.type)) {
      return setError(msg('maps.newBasemap.previewType'));
    }
    if (file.size > BASEMAP_PREVIEW_MAX_BYTES) {
      return setError(msg('maps.newBasemap.previewSize', { size: fileSize(format, BASEMAP_PREVIEW_MAX_BYTES) }));
    }
    setPreview(file);
  };

  const onSubmit = async () => {
    const trimmed = title.trim();
    if (!trimmed) return setError(msg('maps.newBasemap.titleRequired'));
    const renderer = buildRenderer();
    if ('key' in renderer) return setError(renderer);
    setBusy(true);
    setError(null);
    try {
      await basemapsApi.save(workspaceId, basemapId, { title: trimmed, category, order, renderer });
      if (preview) await basemapsApi.uploadPreview(workspaceId, basemapId, preview);
      await loadLayouts(workspaceId, true);
      onCreated?.(basemapId);
      onClose();
    } catch (e) {
      setError(apiErrorText(e, msg('maps.newBasemap.saveFailed')));
      setBusy(false);
    }
  };

  const paletteField = (key: keyof BasemapPalette, label: string) => (
    <label className="maps-form-field maps-form-field--inline" key={key}>
      <span className="maps-form-field__label">{label}</span>
      <input
        type="color"
        value={palette[key]}
        onChange={(e) => setPalette((current) => ({ ...current, [key]: e.target.value }))}
        aria-label={label}
      />
    </label>
  );

  return (
    <Dialog
      size="xl"
      title={editing ? t('editTitle') : t('newTitle')}
      description={t.rich('description', { id: basemapId, code: (chunks) => <code dir="ltr">{chunks}</code> })}
      onClose={onClose}
      onSubmit={busy ? undefined : () => void onSubmit()}
      data-testid="maps-new-basemap-modal"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            {tc('cancel')}
          </Button>
          <Button onClick={() => void onSubmit()} disabled={busy}>
            {editing ? t('saveChanges') : t('save')}
          </Button>
        </>
      }
    >
      <label className="maps-form-field">
        <span className="maps-form-field__label">{tc('name')}</span>
        <Input value={title} onChange={(e) => setTitle(e.target.value)} placeholder={t('namePlaceholder')} />
      </label>
      <div className="flex gap-3">
        <label className="maps-form-field flex-1">
          <span className="maps-form-field__label">{t('column')}</span>
          <Select value={category} onChange={(e) => setCategory(e.target.value as BasemapCategory)}>
            {CATEGORIES.map((value) => (
              <option key={value} value={value}>
                {tCategory(value)}
              </option>
            ))}
          </Select>
        </label>
        <label className="maps-form-field w-24">
          <span className="maps-form-field__label">{t('order')}</span>
          <Input
            type="number"
            value={order}
            onChange={(e) => setOrder(Number.parseInt(e.target.value, 10) || 0)}
          />
        </label>
      </div>
      <label className="maps-form-field">
        <span className="maps-form-field__label">{t('style')}</span>
        <Select value={template} onChange={(e) => setTemplate(e.target.value as Template)}>
          {TEMPLATES.map((value) => (
            <option key={value} value={value}>
              {t(`templates.${value}.label`)}
            </option>
          ))}
        </Select>
        <span className="maps-form-field__hint">
          {t(`templates.${template}.hint`, { placeholders: '{z} {x} {y}', optional: '{s}' })}
        </span>
      </label>
      {template === 'palette' || template === 'geojson' ? (
        <div className="flex flex-wrap gap-4">
          {paletteField('fill', t('palette.fill'))}
          {paletteField('stroke', t('palette.stroke'))}
          {paletteField('background', t('palette.background'))}
        </div>
      ) : null}
      {template === 'geojson' ? (
        <label className="maps-form-field">
          <span className="maps-form-field__label">GeoJSON</span>
          <textarea
            className="maps-geojson-textarea"
            rows={8}
            value={geoJsonRaw}
            onChange={(e) => setGeoJsonRaw(e.target.value)}
            placeholder='{ "type": "FeatureCollection", "features": [ … ] }'
          />
        </label>
      ) : null}
      {template === 'tile' ? (
        <>
          <label className="maps-form-field">
            <span className="maps-form-field__label">{t('tileUrl')}</span>
            <Input
              value={tileUrl}
              onChange={(e) => setTileUrl(e.target.value)}
              dir="ltr"
              placeholder="https://tiles.example.com/{z}/{x}/{y}.png"
            />
          </label>
          <label className="maps-form-field">
            <span className="maps-form-field__label">{t('attribution')}</span>
            <Input value={attribution} onChange={(e) => setAttribution(e.target.value)} />
          </label>
        </>
      ) : null}
      <label className="maps-form-field">
        <span className="maps-form-field__label">
          {editing && basemap?.preview_content_type ? t('previewReplace') : t('preview')}
        </span>
        <input
          type="file"
          accept={BASEMAP_PREVIEW_TYPES.join(',')}
          onChange={(e) => onPickPreview(e.target.files?.[0] ?? null)}
        />
        <span className="maps-form-field__hint">
          {t('previewHint', { size: fileSize(format, BASEMAP_PREVIEW_MAX_BYTES) })}
        </span>
      </label>
      {error ? <p className="maps-form-field__error whitespace-pre-line">{text(error)}</p> : null}
    </Dialog>
  );
}
