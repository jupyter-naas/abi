'use client';

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { Loader2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { resolveSlidesPreviewAssets } from '@/components/office/office-assets';
import {
  computeSlidesPreviewScale,
  countSlideSections,
  isSlidesPreviewMessage,
  prepareSlidesPreviewHtml,
  slidesPreviewIndexFromScroll,
  slidesPreviewScrollTop,
  slidesPreviewStep,
  SLIDES_PREVIEW_IMAGES_READY_TIMEOUT_MS,
  SLIDES_PREVIEW_MESSAGE_SOURCE,
  SLIDES_STAGE_HEIGHT,
  SLIDES_STAGE_WIDTH,
  type SlidesPreviewFromParentMessage,
  type SlidesTextEdit,
} from './slides-preview-fit';
import {
  isSlotBridgeMessage,
  type SlotEditState,
  type SlotTarget,
  type SlotViolationMark,
} from './slides-slot-bridge';

/** Room around the slides of the editor's preview, in screen pixels. */
const SLOTS_MARGIN = 24;

/** The stacked deck's height: `count` slides, a step apart, no gap after the last. */
function deckHeight(count: number, step: number): number {
  const gap = step - SLIDES_STAGE_HEIGHT;
  return Math.max(1, count) * step - gap;
}

export interface SlidesPreviewFrameProps {
  html: string;
  workspaceId?: string;
  slug?: string;
  className?: string;
  title?: string;
  selectedIndex?: number;
  onSelectedIndexChange?: (index: number) => void;
  manualEdit?: boolean;
  onManualEditCommit?: (edits: SlidesTextEdit[]) => void;
  /** A phone's reading view: the slides apart, one under the other. `footer` follows them. */
  read?: boolean;
  footer?: ReactNode;
  /**
   * A deck on layouts in the editor (#2207): its slots are typed in place, the slides apart.
   * `slotEdit` says what is editable and how much fits; `report` places the violations of a
   * refused save at their boxes; `focus` puts the caret in a box once the render is in.
   */
  slotEdit?: SlotEditState | null;
  report?: SlotViolationMark[];
  focus?: SlotTarget | null;
  onSlotCommit?: (target: SlotTarget, value: string | string[]) => void;
  onSlotSelect?: (target: SlotTarget | null, editing: boolean) => void;
}

/**
 * Present-style preview: fixed 1280x720 stage scaled with object-fit:contain
 * into the available center pane (letterbox OK). The full deck scrolls at
 * that scale (PowerPoint Normal view). Filmstrip click jumps scroll; host
 * scroll updates the selected index.
 *
 * Sandbox omits allow-same-origin. Height, image readiness and Manual edit use
 * the postMessage bridge; exports are made on the server (#2208). Viewport-fit is
 * stripped in prepareSlidesPreviewHtml so the parent contain-scale is the only
 * scale.
 *
 * Relative ``assets/`` paths 404 inside srcDoc. The parent fetches the slides
 * asset route with Bearer auth and inlines data-URLs before setting srcDoc.
 *
 * The iframe stays transparent (and a spinner shows) until the in-frame
 * bridge reports every ``<img>`` has loaded/errored, or the ready timeout.
 *
 * ``read`` (a phone) keeps the contain-fit, so a phone held upright shows the slides at
 * the screen's width and one held sideways shows one slide at a time, and spaces them.
 */
export function SlidesPreviewFrame({
    html,
    workspaceId = '',
    slug = '',
    className,
    title,
    selectedIndex = 0,
    onSelectedIndexChange,
    manualEdit = false,
    onManualEditCommit,
    read = false,
    footer,
    slotEdit = null,
    report,
    focus = null,
    onSlotCommit,
    onSlotSelect,
}: SlidesPreviewFrameProps) {
  const t = useTranslations('slides.preview');
  const frameTitle = title ?? t('title');
  const slots = Boolean(slotEdit);
  const step = slidesPreviewStep(read || slots);
  const margin = slots ? SLOTS_MARGIN : 0;
  const slotEditRef = useRef(slotEdit);
  const reportRef = useRef(report);
  const onSlotCommitRef = useRef(onSlotCommit);
  const onSlotSelectRef = useRef(onSlotSelect);
  slotEditRef.current = slotEdit;
  reportRef.current = report;
  onSlotCommitRef.current = onSlotCommit;
  onSlotSelectRef.current = onSlotSelect;
  const hostRef = useRef<HTMLDivElement>(null);
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const manualEditRef = useRef(manualEdit);
  const onManualEditCommitRef = useRef(onManualEditCommit);
  const acceptEditsUntilRef = useRef(0);
  const slideCountRef = useRef(1);
  const [scale, setScale] = useState(1);
  const [docHeight, setDocHeight] = useState(SLIDES_STAGE_HEIGHT);
  const [hostHeight, setHostHeight] = useState(0);
  const [previewHtml, setPreviewHtml] = useState<string | null>(null);
  const [imagesReady, setImagesReady] = useState(false);

  manualEditRef.current = manualEdit;
  onManualEditCommitRef.current = onManualEditCommit;

  useEffect(() => {
    let cancelled = false;
    setImagesReady(false);
    const count = Math.max(1, countSlideSections(html));
    slideCountRef.current = count;
    setDocHeight(deckHeight(count, step));
    void resolveSlidesPreviewAssets(html, workspaceId, slug).then((resolved) => {
      if (cancelled) return;
      const nextCount = Math.max(1, countSlideSections(resolved));
      slideCountRef.current = nextCount;
      setDocHeight(deckHeight(nextCount, step));
      setPreviewHtml(prepareSlidesPreviewHtml(resolved, { read, slots }));
    });
    return () => {
      cancelled = true;
    };
  }, [html, workspaceId, slug, read, slots, step]);

  useEffect(() => {
    if (imagesReady) return;
    const timer = window.setTimeout(
      () => setImagesReady(true),
      SLIDES_PREVIEW_IMAGES_READY_TIMEOUT_MS,
    );
    return () => window.clearTimeout(timer);
  }, [previewHtml, imagesReady]);

  const measureHost = useCallback(() => {
    const host = hostRef.current;
    if (!host) return;
    const { width, height } = host.getBoundingClientRect();
    setHostHeight(height);
    setScale(computeSlidesPreviewScale(width - 2 * margin, height - 2 * margin));
  }, [margin]);

  useLayoutEffect(() => {
    measureHost();
  }, [measureHost]);

  useEffect(() => {
    const host = hostRef.current;
    if (!host || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => measureHost());
    ro.observe(host);
    return () => ro.disconnect();
  }, [measureHost]);

  const postManualEdit = useCallback((enabled: boolean) => {
    const win = iframeRef.current?.contentWindow;
    if (!win) return;
    if (!enabled) acceptEditsUntilRef.current = Date.now() + 1500;
    const msg: SlidesPreviewFromParentMessage = {
      source: SLIDES_PREVIEW_MESSAGE_SOURCE,
      type: 'set-manual-edit',
      enabled,
    };
    win.postMessage(msg, '*');
  }, []);

  const postSlots = useCallback(() => {
    const win = iframeRef.current?.contentWindow;
    if (!win) return;
    const state = slotEditRef.current;
    win.postMessage({ source: SLIDES_PREVIEW_MESSAGE_SOURCE, type: 'set-slot-edit', ...(state ?? { enabled: false }) }, '*');
    win.postMessage({ source: SLIDES_PREVIEW_MESSAGE_SOURCE, type: 'set-report', violations: reportRef.current ?? [] }, '*');
  }, []);

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      if (event.source !== iframeRef.current?.contentWindow) return;
      if (isSlotBridgeMessage(event.data)) {
        if (event.data.type === 'slot-commit') onSlotCommitRef.current?.(event.data.target, event.data.value);
        else onSlotSelectRef.current?.(event.data.target, event.data.editing);
        return;
      }
      if (!isSlidesPreviewMessage(event.data)) return;
      if (
        event.data.type === 'metrics' ||
        event.data.type === 'ready' ||
        event.data.type === 'images-ready'
      ) {
        if (typeof event.data.height === 'number' && event.data.height > 0) {
          setDocHeight(
            Math.max(event.data.height, deckHeight(slideCountRef.current, step)),
          );
        }
        if (event.data.type === 'images-ready') setImagesReady(true);
        if (event.data.type === 'ready' && manualEditRef.current) {
          postManualEdit(true);
        }
        if (event.data.type === 'ready' && slotEditRef.current) postSlots();
        return;
      }
      if (event.data.type === 'edit-commit') {
        if (!manualEditRef.current && Date.now() > acceptEditsUntilRef.current) return;
        onManualEditCommitRef.current?.(event.data.edits);
        return;
      }
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [postManualEdit, postSlots, step]);

  // What is editable, and the report, follow the page; the render stays as it is.
  useEffect(() => {
    if (!previewHtml || !slots) return;
    postSlots();
  }, [slotEdit, report, previewHtml, slots, postSlots]);

  useEffect(() => {
    const win = iframeRef.current?.contentWindow;
    if (!win || !focus || !imagesReady) return;
    win.postMessage({ source: SLIDES_PREVIEW_MESSAGE_SOURCE, type: 'focus-slot', target: focus }, '*');
  }, [focus, imagesReady, previewHtml]);

  // A deck on layouts is edited in its slots only: the free Manual edit stays off, or turning
  // it off would take the slots' contenteditable away.
  useEffect(() => {
    if (!previewHtml || !imagesReady || slots) return;
    postManualEdit(manualEdit);
  }, [manualEdit, previewHtml, imagesReady, postManualEdit, slots]);

  const ignoreScrollRef = useRef(false);

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    const target = slidesPreviewScrollTop(selectedIndex, scale, step);
    ignoreScrollRef.current = true;
    if (Math.abs(host.scrollTop - target) >= SLIDES_STAGE_HEIGHT * scale * 0.25) {
      host.scrollTo({ top: target });
    }
    const timer = window.setTimeout(() => {
      ignoreScrollRef.current = false;
    }, 250);
    return () => window.clearTimeout(timer);
  }, [selectedIndex, scale, previewHtml, step]);

  const scaledW = SLIDES_STAGE_WIDTH * scale;
  const scaledH = docHeight * scale;
  const fitsInHost = hostHeight > 0 && scaledH + 2 * margin <= hostHeight + 0.5;
  const topPad = fitsInHost ? Math.max(0, (hostHeight - scaledH) / 2) : margin;
  // A phone's swipe rests on a slide: one at a time when the phone is held sideways.
  const slideTops = read
    ? Array.from({ length: Math.round((docHeight + step - SLIDES_STAGE_HEIGHT) / step) }, (_, i) => i * step * scale)
    : [];

  return (
    <div
      ref={hostRef}
      className={cn('absolute inset-0 overflow-auto bg-muted', read && 'snap-y snap-proximity', className)}
      onScroll={() => {
        if (!onSelectedIndexChange || ignoreScrollRef.current) return;
        const host = hostRef.current;
        if (!host) return;
        const next = slidesPreviewIndexFromScroll(host.scrollTop, scale, step);
        if (next !== selectedIndex) onSelectedIndexChange(next);
      }}
    >
      <div
        className="relative mx-auto overflow-hidden"
        style={{
          width: scaledW,
          height: scaledH,
          marginTop: topPad,
          marginBottom: margin,
        }}
      >
        {slideTops.map((top, i) => (
          <div key={i} aria-hidden="true" className="absolute left-0 w-px snap-start" style={{ top, height: SLIDES_STAGE_HEIGHT * scale }} />
        ))}
        {previewHtml ? (
          <iframe
            ref={iframeRef}
            title={frameTitle}
            sandbox="allow-scripts"
            srcDoc={previewHtml}
            className={cn(
              'block border-0 transition-opacity duration-150',
              imagesReady ? 'opacity-100' : 'opacity-0',
            )}
            style={{
              width: SLIDES_STAGE_WIDTH,
              height: docHeight,
              transform: `scale(${scale})`,
              transformOrigin: 'top left',
            }}
          />
        ) : null}
        {!imagesReady && (
          <div
            className="absolute inset-0 flex items-center justify-center gap-2 bg-muted text-sm text-muted-foreground"
            aria-hidden="true"
          >
            <Loader2 size={16} className="animate-spin" />
            {t('loading')}
          </div>
        )}
      </div>
      {read && imagesReady ? footer : null}
    </div>
  );
}
