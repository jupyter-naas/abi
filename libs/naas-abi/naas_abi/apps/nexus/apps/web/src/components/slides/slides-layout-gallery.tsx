'use client';

import { useEffect, useMemo, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Loader2 } from 'lucide-react';
import { Dialog } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { OfficePartThumb } from '@/components/office/office-cover-thumb';
import { SLIDES_KIND } from '@/components/office/office-kinds';
import { useText, type Text } from '@/i18n/message';
import { officeErrorText } from '@/components/office/office-page';
import type { LayoutEntry } from '@/lib/slides-deck';
import { cn } from '@/lib/utils';
import { SLIDES_COVER_FIT } from './slides-preview-fit';

/** The gallery's order: a deck's, from its cover to its end; a tenant's own layouts follow. */
export const SLIDE_LAYOUT_ORDER = [
  'cover',
  'cover-image',
  'agenda',
  'section',
  'title-subtitle',
  'frame',
  'one-column',
  'two-columns',
  'comparison',
  'three-columns',
  'four-cells',
  'text-picture',
  'key-figures',
  'workflow',
  'graph',
  'org-chart',
  'profile',
  'closing',
  'blank',
];

/** The catalogue's layouts in the gallery's order, each with its sample's index in `html`. */
export function galleryLayouts(layouts: LayoutEntry[]): Array<{ layout: LayoutEntry; sample: number }> {
  const rank = (id: string) => {
    const at = SLIDE_LAYOUT_ORDER.indexOf(id);
    return at < 0 ? SLIDE_LAYOUT_ORDER.length : at;
  };
  return layouts
    .map((layout, sample) => ({ layout, sample }))
    .sort((a, b) => rank(a.layout.id) - rank(b.layout.id) || a.sample - b.sample);
}

/** A layout's name in the page's language; a tenant's own layout keeps the name it was given. */
export function useLayoutName(): (layout: Pick<LayoutEntry, 'id' | 'name'>) => string {
  const t = useTranslations('slides.layouts');
  return (layout) => (t.has(layout.id as never) ? t(layout.id as never) : layout.name);
}

/** What a layout change keeps and drops, for the gallery's footer. */
export type LayoutChangePreview = { moves: string[]; dropped: string[] };

/**
 * Insert = a gallery of the deck's layouts, drawn from the real render: one sample slide per
 * layout on the deck's theme (`GET /layouts`). `insert` adds the one clicked; `change` previews
 * what a layout change keeps and drops before it is applied (#2207).
 */
export function SlidesLayoutGallery({
  open,
  mode,
  layouts,
  html,
  current,
  onClose,
  onPick,
  onPreview,
}: {
  open: boolean;
  mode: 'insert' | 'change';
  layouts: LayoutEntry[];
  html: string;
  /** The slide's layout, in `change` mode. */
  current?: string | null;
  onClose: () => void;
  onPick: (layout: LayoutEntry) => void;
  onPreview?: (layout: LayoutEntry) => Promise<LayoutChangePreview>;
}) {
  const t = useTranslations('slides.gallery');
  const text = useText();
  const name = useLayoutName();
  const items = useMemo(() => galleryLayouts(layouts), [layouts]);
  const [chosen, setChosen] = useState<LayoutEntry | null>(null);
  const [preview, setPreview] = useState<LayoutChangePreview | null>(null);
  const [previewError, setPreviewError] = useState<Text | null>(null);
  const [previewing, setPreviewing] = useState(false);

  useEffect(() => {
    if (!open) {
      setChosen(null);
      setPreview(null);
      setPreviewError(null);
    }
  }, [open]);

  const choose = (layout: LayoutEntry) => {
    if (mode === 'insert') {
      onPick(layout);
      return;
    }
    if (layout.id === current) return;
    setChosen(layout);
    setPreview(null);
    setPreviewError(null);
    if (!onPreview) return;
    setPreviewing(true);
    onPreview(layout)
      .then((result) => setPreview(result))
      .catch((error) => setPreviewError(officeErrorText(error)))
      .finally(() => setPreviewing(false));
  };

  const footer =
    mode === 'change' ? (
      <>
        <div className="mr-auto min-w-0 text-xs text-muted-foreground" data-testid="slides-layout-change-preview">
          {!chosen ? (
            t('changeHint')
          ) : previewing ? (
            <span className="inline-flex items-center gap-2">
              <Loader2 size={12} className="animate-spin" />
              {t('previewing')}
            </span>
          ) : previewError ? (
            <span className="text-destructive">{text(previewError)}</span>
          ) : preview ? (
            <div className="flex min-w-0 flex-col gap-0.5">
              {preview.moves.length ? (
                <span className="truncate" title={preview.moves.join(' · ')}>
                  {preview.moves.join(' · ')}
                </span>
              ) : null}
              {preview.dropped.length ? (
                <span className="truncate text-foreground">
                  {t('dropped', { count: preview.dropped.length })}{' '}
                  <span className="text-muted-foreground">{preview.dropped.map((v) => `“${v}”`).join(', ')}</span>
                </span>
              ) : (
                <span>{t('kept')}</span>
              )}
            </div>
          ) : null}
        </div>
        <Button variant="ghost" size="sm" onClick={onClose}>
          {t('cancel')}
        </Button>
        <Button
          size="sm"
          disabled={!chosen || previewing || Boolean(previewError)}
          onClick={() => chosen && onPick(chosen)}
          data-testid="slides-layout-change-apply"
        >
          {t('apply')}
        </Button>
      </>
    ) : undefined;

  return (
    <Dialog
      open={open}
      title={mode === 'insert' ? t('insertTitle') : t('changeTitle')}
      size="xl"
      onClose={onClose}
      footer={footer}
      data-testid="slides-layout-gallery"
    >
      {!layouts.length ? (
        <div className="flex items-center justify-center gap-2 py-16 text-sm text-muted-foreground">
          <Loader2 size={14} className="animate-spin" />
          {t('loading')}
        </div>
      ) : (
        <ul className="grid grid-cols-2 gap-x-4 gap-y-5 p-1 pb-2 sm:grid-cols-3 lg:grid-cols-4">
          {items.map(({ layout, sample }) => {
            const label = name(layout);
            const isCurrent = mode === 'change' && layout.id === current;
            const selected = chosen?.id === layout.id;
            return (
              <li key={layout.id}>
                <button
                  type="button"
                  onClick={() => choose(layout)}
                  disabled={isCurrent}
                  title={label}
                  aria-pressed={mode === 'change' ? selected : undefined}
                  data-testid={`slides-layout-${layout.id}`}
                  className="group flex w-full flex-col gap-1.5 text-left disabled:cursor-default"
                >
                  <span
                    className={cn(
                      'block aspect-video w-full overflow-hidden bg-muted/30 ring-1 ring-border transition-shadow',
                      selected
                        ? 'ring-2 ring-workspace-accent'
                        : isCurrent
                          ? 'opacity-60'
                          : 'group-hover:ring-muted-foreground/50',
                    )}
                  >
                    {html ? (
                      <OfficePartThumb
                        fit={SLIDES_COVER_FIT}
                        testId={SLIDES_KIND.partThumbTestId}
                        html={html}
                        index={sample}
                        title={label}
                      />
                    ) : null}
                  </span>
                  <span className="truncate text-xs text-foreground">
                    {label}
                    {isCurrent ? <span className="text-muted-foreground"> · {t('current')}</span> : null}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </Dialog>
  );
}
