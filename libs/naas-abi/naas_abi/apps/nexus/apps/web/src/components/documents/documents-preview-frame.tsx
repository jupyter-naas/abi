'use client';

import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { Loader2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { exportFailed, exportNotReady, exportTimedOut } from '@/components/office/office-export';
import { cn } from '@/lib/utils';
import { resolveDocumentsPreviewAssets } from '@/components/office/office-assets';
import {
  computeSectionsPreviewScale,
  isSectionsPreviewMessage,
  prepareSectionsPreviewHtml,
  sectionsPreviewIndexFromScroll,
  sectionsPreviewScrollTop,
  SLIDES_PDF_EXPORT_ACK_MS,
  SLIDES_PREVIEW_IMAGES_READY_TIMEOUT_MS,
  SLIDES_PREVIEW_MESSAGE_SOURCE,
  DOCUMENTS_PAGE_MIN_HEIGHT,
  documentsPageSize,
  type SectionsPreviewFromParentMessage,
  type DocumentsTextEdit,
} from './documents-preview-fit';

export interface DocumentsPreviewFrameHandle {
  exportPptx: () => Promise<void>;
  exportPdf: () => Promise<void>;
}

export interface DocumentsPreviewFrameProps {
  html: string;
  workspaceId?: string;
  slug?: string;
  className?: string;
  title?: string;
  selectedIndex?: number;
  onSelectedIndexChange?: (index: number) => void;
  manualEdit?: boolean;
  onManualEditCommit?: (edits: DocumentsTextEdit[]) => void;
  /**
   * A phone's reading view: one column at the screen's width, the template's type at its
   * own size, no A4 sheet. `footer` follows the text.
   */
  read?: boolean;
  footer?: ReactNode;
}

/**
 * Word-like preview: stacked A4 sheets (210 x 297 mm) with a desk gap.
 * Soft pagination fills a sheet; a .page-break starts the next one.
 * Outline click jumps scroll; host scroll updates the selected heading.
 *
 * Sandbox omits allow-same-origin. Height, PDF, PDF, and Manual edit use
 * the postMessage bridge. allow-modals is required so File, Print / Save as
 * PDF can open the browser print dialog. Viewport-fit is stripped in
 * prepareSectionsPreviewHtml so the parent contain-scale is the only scale.
 *
 * Relative ``assets/`` paths 404 inside srcDoc. The parent fetches the sections
 * asset route with Bearer auth and inlines data-URLs before setting srcDoc.
 *
 * The iframe stays transparent (and a spinner shows) until the in-frame
 * bridge reports every ``<img>`` has loaded/errored, or the ready timeout.
 *
 * ``read`` (a phone) drops the sheets: the frame is the host's width at scale 1 and
 * as tall as the text, so the page scrolls like a web article.
 */
export const DocumentsPreviewFrame = forwardRef<
  DocumentsPreviewFrameHandle,
  DocumentsPreviewFrameProps
>(function DocumentsPreviewFrame(
  {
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
  },
  ref,
) {
  const t = useTranslations('documents.preview');
  const frameTitle = title ?? t('title');
  const { width: pageWidth, height: sheetHeight } = documentsPageSize(html);
  // A reading column is as tall as its text: no sheet sets a floor.
  const pageHeight = read ? 0 : sheetHeight;
  const hostRef = useRef<HTMLDivElement>(null);
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const manualEditRef = useRef(manualEdit);
  const onManualEditCommitRef = useRef(onManualEditCommit);
  const acceptEditsUntilRef = useRef(0);
  const [scale, setScale] = useState(1);
  const [docHeight, setDocHeight] = useState(DOCUMENTS_PAGE_MIN_HEIGHT);
  const [sectionTops, setSectionTops] = useState<number[]>([]);
  const [previewHtml, setPreviewHtml] = useState<string | null>(null);
  const [imagesReady, setImagesReady] = useState(false);

  manualEditRef.current = manualEdit;
  onManualEditCommitRef.current = onManualEditCommit;

  useEffect(() => {
    let cancelled = false;
    setImagesReady(false);
    setDocHeight(pageHeight);
    void resolveDocumentsPreviewAssets(html, workspaceId, slug).then((resolved) => {
      if (cancelled) return;
      setPreviewHtml(prepareSectionsPreviewHtml(resolved, { read }));
    });
    return () => {
      cancelled = true;
    };
  }, [html, workspaceId, slug, pageHeight, read]);

  useEffect(() => {
    if (imagesReady) return;
    const timer = window.setTimeout(
      () => setImagesReady(true),
      SLIDES_PREVIEW_IMAGES_READY_TIMEOUT_MS,
    );
    return () => window.clearTimeout(timer);
  }, [previewHtml, imagesReady]);

  const exportWaiters = useRef<
    Array<{
      resolve: () => void;
      reject: (error: Error) => void;
      timer: number;
    }>
  >([]);

  const measureHost = useCallback(() => {
    const host = hostRef.current;
    if (!host) return;
    const { width } = host.getBoundingClientRect();
    setScale(read ? 1 : computeSectionsPreviewScale(width, undefined, pageWidth));
  }, [pageWidth, read]);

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
    const msg: SectionsPreviewFromParentMessage = {
      source: SLIDES_PREVIEW_MESSAGE_SOURCE,
      type: 'set-manual-edit',
      enabled,
    };
    win.postMessage(msg, '*');
  }, []);

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      if (event.source !== iframeRef.current?.contentWindow) return;
      if (!isSectionsPreviewMessage(event.data)) return;
      if (
        event.data.type === 'metrics' ||
        event.data.type === 'ready' ||
        event.data.type === 'images-ready'
      ) {
        if (typeof event.data.height === 'number' && event.data.height > 0) {
          setDocHeight(Math.max(event.data.height, pageHeight));
        }
        if (Array.isArray(event.data.sectionTops)) {
          setSectionTops(
            event.data.sectionTops.filter((n): n is number => typeof n === 'number'),
          );
        }
        if (event.data.type === 'images-ready') setImagesReady(true);
        if (event.data.type === 'ready' && manualEditRef.current) {
          postManualEdit(true);
        }
        return;
      }
      if (event.data.type === 'edit-commit') {
        if (!manualEditRef.current && Date.now() > acceptEditsUntilRef.current) return;
        onManualEditCommitRef.current?.(event.data.edits);
        return;
      }
      if (event.data.type === 'export-pdf-result') {
        const payload = event.data;
        const waiters = exportWaiters.current.splice(0);
        waiters.forEach((w) => window.clearTimeout(w.timer));
        if (payload.ok) {
          waiters.forEach((w) => w.resolve());
        } else {
          const err = exportFailed('PDF', payload.error);
          waiters.forEach((w) => w.reject(err));
        }
      }
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [postManualEdit, pageHeight]);

  useEffect(() => {
    if (!previewHtml || !imagesReady) return;
    postManualEdit(manualEdit);
  }, [manualEdit, previewHtml, imagesReady, postManualEdit]);

  const ignoreScrollRef = useRef(false);
  const scrollSelectedIndexRef = useRef<number | null>(null);

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    if (scrollSelectedIndexRef.current === selectedIndex) return;
    scrollSelectedIndexRef.current = selectedIndex;
    const target = sectionsPreviewScrollTop(
      selectedIndex,
      scale,
      sectionTops[selectedIndex] ?? 0,
    );
    ignoreScrollRef.current = true;
    if (Math.abs(host.scrollTop - target) >= 48) {
      host.scrollTo({ top: target });
    }
    const timer = window.setTimeout(() => {
      ignoreScrollRef.current = false;
    }, 250);
    return () => window.clearTimeout(timer);
  }, [selectedIndex, scale, previewHtml, sectionTops]);

  useImperativeHandle(
    ref,
    () => ({
      exportPptx: () =>
        new Promise<void>((resolve, reject) => {
          const win = iframeRef.current?.contentWindow;
          if (!win) {
            reject(exportNotReady('PDF'));
            return;
          }
          const waiter = {
            resolve,
            reject,
            timer: window.setTimeout(() => {
              const idx = exportWaiters.current.indexOf(waiter);
              if (idx >= 0) {
                exportWaiters.current.splice(idx, 1);
                reject(exportTimedOut('PDF'));
              }
            }, 15000),
          };
          exportWaiters.current.push(waiter);
          const msg: SectionsPreviewFromParentMessage = {
            source: SLIDES_PREVIEW_MESSAGE_SOURCE,
            type: 'export-pdf',
          };
          win.postMessage(msg, '*');
        }),
      exportPdf: () =>
        new Promise<void>((resolve, reject) => {
          const win = iframeRef.current?.contentWindow;
          if (!win) {
            reject(exportNotReady('PDF'));
            return;
          }
          const waiter = {
            resolve,
            reject,
            timer: window.setTimeout(() => {
              const idx = exportWaiters.current.indexOf(waiter);
              if (idx >= 0) {
                exportWaiters.current.splice(idx, 1);
                reject(exportTimedOut('PDF'));
              }
            }, SLIDES_PDF_EXPORT_ACK_MS),
          };
          exportWaiters.current.push(waiter);
          const msg: SectionsPreviewFromParentMessage = {
            source: SLIDES_PREVIEW_MESSAGE_SOURCE,
            type: 'export-pdf',
          };
          win.postMessage(msg, '*');
        }),
    }),
    [],
  );

  const scaledW = read ? '100%' : pageWidth * scale;
  const scaledH = docHeight * scale;
  const topPad = read ? 0 : 24;

  return (
    <div
      ref={hostRef}
      className={cn('absolute inset-0 overflow-auto', read ? 'bg-background' : 'bg-muted', className)}
      onScroll={() => {
        if (!onSelectedIndexChange || ignoreScrollRef.current) return;
        const host = hostRef.current;
        if (!host) return;
        const next = sectionsPreviewIndexFromScroll(host.scrollTop, scale, sectionTops);
        if (next !== selectedIndex) {
          scrollSelectedIndexRef.current = next;
          onSelectedIndexChange(next);
        }
      }}
    >
      <div
        className="relative mx-auto overflow-hidden"
        style={{
          width: scaledW,
          height: scaledH,
          marginTop: topPad,
          // Until the text is measured, the spinner fills the screen.
          minHeight: read && !imagesReady ? '100%' : undefined,
        }}
      >
        {previewHtml ? (
          <iframe
            ref={iframeRef}
            title={frameTitle}
            sandbox="allow-scripts allow-downloads allow-modals"
            srcDoc={previewHtml}
            className={cn(
              'block border-0 transition-opacity duration-150',
              imagesReady ? 'opacity-100' : 'opacity-0',
            )}
            style={{
              width: read ? '100%' : pageWidth,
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
});
