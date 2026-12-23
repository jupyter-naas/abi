'use client';

import { useEffect, useMemo, useState } from 'react';
import { useFormatter, useTranslations } from 'next-intl';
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
import { slotName, type LayoutChangeSummary } from './slides-editor-model';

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

/** What a layout change keeps, moves and drops, for the gallery's footer; `droppedValues`: what a
 * reader would lose, slot by slot. */
export type LayoutChangePreview = LayoutChangeSummary & { droppedValues: string[] };

/**
 * The footer's line, in plain words from the slot labels: "Title, kept · Body → Left column ·
 * Dropped: Agenda entries". `null` when everything stays where it was.
 */
function useChangeWords(): (preview: LayoutChangePreview) => { done: string; dropped: string } | null {
  const t = useTranslations('slides.gallery');
  const slots = useTranslations('slides.slots');
  const format = useFormatter();
  const words = {
    has: (key: string) => slots.has(key as never),
    say: (key: string, values?: { n: number }) => slots(key as never, values as never),
  };
  return (preview) => {
    const name = (slot: string) => slotName(slot, words);
    const list = (names: string[]) => format.list(names.map(name), { type: 'conjunction' });
    if (!preview.moved.length && !preview.dropped.length) return null;
    const done = [
      ...(preview.kept.length ? [t('keptSlots', { slots: list(preview.kept), count: preview.kept.length })] : []),
      ...preview.moved.map(({ from, to }) => t('movedSlot', { from: name(from), to: name(to) })),
    ].join(' · ');
    const dropped = preview.dropped.length
      ? t('droppedSlots', { slots: list(preview.dropped), count: preview.dropped.length })
      : '';
    return { done, dropped };
  };
}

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
  const changeWords = useChangeWords();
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
        <div className="me-auto min-w-0 text-xs text-muted-foreground" data-testid="slides-layout-change-preview">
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
            <ChangeLine preview={preview} words={changeWords(preview)} kept={t('kept')} />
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
        <ul className="grid grid-cols-2 gap-x-4 gap-y-4 p-1 pb-2 sm:grid-cols-3 lg:grid-cols-5">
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
                  className="group flex w-full flex-col gap-1.5 text-start disabled:cursor-default"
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

/** One quiet line, two at most: what stays and moves, then what is dropped (its values on hover). */
function ChangeLine({
  preview,
  words,
  kept,
}: {
  preview: LayoutChangePreview;
  words: { done: string; dropped: string } | null;
  kept: string;
}) {
  if (!words) return <p>{kept}</p>;
  const lost = preview.droppedValues.filter(Boolean).map((v) => `“${v}”`).join(', ');
  return (
    <p className="line-clamp-2" title={[words.done, words.dropped, lost].filter(Boolean).join(' · ')}>
      {words.done}
      {words.done && words.dropped ? ' · ' : null}
      {words.dropped ? <span className="text-foreground">{words.dropped}</span> : null}
    </p>
  );
}
