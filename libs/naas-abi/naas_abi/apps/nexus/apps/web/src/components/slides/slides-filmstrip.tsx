'use client';

import { useEffect, useRef, useState } from 'react';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { resolveSlidesPreviewAssets } from '@/components/office/office-assets';
import { OfficePartThumb } from '@/components/office/office-cover-thumb';
import { SLIDES_KIND } from '@/components/office/office-kinds';
import { type SlideOutlineItem } from './slides-outline';
import { SLIDES_COVER_FIT } from './slides-preview-fit';

export function SlidesFilmstrip({
  html,
  workspaceId,
  slug,
  slides,
  selectedIndex,
  disabled,
  failing = [],
  onSelect,
  onReorder,
}: {
  html: string;
  workspaceId: string;
  slug: string;
  slides: SlideOutlineItem[];
  selectedIndex: number;
  disabled?: boolean;
  /** Slides a refused save flags, by id: marked until the save goes through (#2207). */
  failing?: string[];
  onSelect: (index: number) => void;
  onReorder: (fromIndex: number, toIndex: number) => void;
}) {
  const t = useTranslations('slides.filmstrip');
  const [dragging, setDragging] = useState<number | null>(null);
  const [thumbHtml, setThumbHtml] = useState(html);
  const scrollerRef = useRef<HTMLOListElement>(null);
  const selectedRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    let cancelled = false;
    setThumbHtml(html);
    if (!html || !workspaceId || !slug) return;
    void resolveSlidesPreviewAssets(html, workspaceId, slug).then((resolved) => {
      if (!cancelled) setThumbHtml(resolved);
    });
    return () => {
      cancelled = true;
    };
  }, [html, workspaceId, slug]);

  useEffect(() => {
    const scroller = scrollerRef.current;
    const selected = selectedRef.current;
    if (!scroller || !selected) return;
    const reveal = () => {
      if (scroller.clientHeight < selected.offsetHeight) return;
      selected.scrollIntoView({
        behavior: 'smooth',
        block: 'nearest',
      });
    };
    reveal();
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => reveal());
    ro.observe(scroller);
    return () => ro.disconnect();
  }, [selectedIndex, slides.length]);

  return (
    <div
      className="flex min-h-0 min-w-0 flex-1 flex-col"
      aria-label={t('label')}
      data-testid="slides-filmstrip"
      data-orientation="vertical"
    >
      <ol
        ref={scrollerRef}
        className="flex min-h-0 flex-1 flex-col items-center gap-2 overflow-y-auto px-2 py-2"
      >
        {slides.map((slide) => {
          const active = slide.index === selectedIndex;
          const fails = Boolean(slide.id && failing.includes(slide.id));
          const label = fails
            ? t('failing', { title: slide.title || t('untitledSlide', { number: slide.index + 1 }) })
            : slide.title || t('untitledSlide', { number: slide.index + 1 });
          return (
            <li key={`${slide.index}-${slide.id || 'slide'}`} className="w-full max-w-[12rem]">
              <button
                ref={active ? selectedRef : undefined}
                type="button"
                title={label}
                aria-current={active ? 'true' : undefined}
                draggable={!disabled}
                onClick={() => onSelect(slide.index)}
                onDragStart={() => setDragging(slide.index)}
                onDragEnd={() => setDragging(null)}
                onDragOver={(event) => {
                  event.preventDefault();
                }}
                onDrop={(event) => {
                  event.preventDefault();
                  if (dragging == null || dragging === slide.index) return;
                  onReorder(dragging, slide.index);
                  setDragging(null);
                }}
                className={cn(
                  'flex w-full flex-col items-center gap-1 rounded-sm text-left',
                  dragging === slide.index && 'opacity-50',
                )}
              >
                <span
                  className={cn(
                    'block aspect-video w-full overflow-hidden rounded-[2px] bg-muted/30',
                    active
                      ? 'ring-2 ring-workspace-accent ring-offset-1 ring-offset-card'
                      : fails
                        ? 'ring-1 ring-destructive/70'
                        : 'ring-1 ring-border hover:ring-muted-foreground/50',
                  )}
                >
                  <OfficePartThumb fit={SLIDES_COVER_FIT} testId={SLIDES_KIND.partThumbTestId} html={thumbHtml} index={slide.index} title={label} />
                </span>
                <span
                  className={cn(
                    'inline-flex items-center gap-1 text-[10px] tabular-nums leading-none',
                    active ? 'font-semibold text-workspace-accent' : 'text-muted-foreground',
                  )}
                  data-failing={fails ? 'true' : undefined}
                >
                  {fails ? <span className="h-1.5 w-1.5 bg-destructive" aria-hidden /> : null}
                  {slide.index + 1}
                </span>
              </button>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
